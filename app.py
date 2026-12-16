# Danané Go — serveur Python (Flask + PostgreSQL).
# Un seul serveur, quatre sites : / (client), /taximetre, /partenaire, /admin
import os, re, math, logging, json, base64, threading, time, hmac, hashlib, secrets
from urllib.parse import urlparse
from functools import wraps
import bcrypt, jwt, psycopg2, psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool
from flask import Flask, request, jsonify, send_from_directory, g, abort
from pywebpush import webpush, WebPushException
from werkzeug.exceptions import HTTPException

app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 15 * 1024 * 1024   # photos compressées en base64
SECRET = os.environ.get('JWT_SECRET', 'CHANGE-MOI')
# Mot de passe oublié (repris de NVD) : code à 6 chiffres calculé à la volée, jamais stocké, qui change toutes les 5 minutes.
RESET_SECRET = os.environ.get('RESET_CODE_SECRET') or hmac.new(SECRET.encode(), b'danane-go-reset-code', hashlib.sha256).hexdigest()
RESET_WINDOW = 300                              # le code change toutes les 5 minutes
RESET_TRIES_FIRST, RESET_TRIES_NEXT = 4, 2      # essais avant le 1er verrou, puis avant chaque verrou suivant
RESET_LOCK_BASE, RESET_LOCK_MAX = 10 * 60, 24 * 3600
LOGIN_TRIES, LOGIN_LOCK_BASE = 3, 15 * 60       # connexion : 3 échecs puis verrou de 15 min, ×2 à chaque palier   # verrou : 10 min, puis ×2 à chaque palier, plafond 24 h
POOL = ThreadedConnectionPool(1, 10, os.environ['DATABASE_URL'])
PUBLIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'public')

def q(sql, params=None, one=False):
    conn = POOL.getconn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
        conn.commit()
        return (rows[0] if rows else None) if one else rows
    except Exception:
        conn.rollback(); raise
    finally:
        POOL.putconn(conn)

def init():
    conn = psycopg2.connect(os.environ['DATABASE_URL']); conn.autocommit = True
    cur = conn.cursor(); cur.execute('SELECT pg_advisory_lock(424242)')   # évite les conflits entre workers
    cur.execute('''CREATE TABLE IF NOT EXISTS users(
      id SERIAL PRIMARY KEY, role TEXT NOT NULL, name TEXT NOT NULL, phone TEXT UNIQUE NOT NULL, pass TEXT NOT NULL,
      quartier TEXT, landmark TEXT, status TEXT DEFAULT 'pending', photo TEXT, id_front TEXT, id_back TEXT,
      business_name TEXT, service TEXT, lat DOUBLE PRECISION, lng DOUBLE PRECISION, last_seen TIMESTAMPTZ,
      available BOOLEAN DEFAULT false, note TEXT, created_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('''CREATE TABLE IF NOT EXISTS requests(
      id SERIAL PRIMARY KEY, type TEXT NOT NULL, user_id INT REFERENCES users(id), partner_id INT REFERENCES users(id),
      driver_id INT REFERENCES users(id), status TEXT DEFAULT 'new', pickup TEXT, lat DOUBLE PRECISION, lng DOUBLE PRECISION,
      dest TEXT, details TEXT, items_total INT DEFAULT 0, delivery_fee INT DEFAULT 0, commission INT DEFAULT 0, total INT DEFAULT 0,
      paid BOOLEAN DEFAULT false, pay_method TEXT, created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('''CREATE TABLE IF NOT EXISTS push_subs(
      id SERIAL PRIMARY KEY, user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE, endpoint TEXT UNIQUE NOT NULL,
      p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE TABLE IF NOT EXISTS app_settings(k TEXT PRIMARY KEY, v TEXT NOT NULL)')
    cur.execute('''CREATE TABLE IF NOT EXISTS messages(
      id SERIAL PRIMARY KEY, request_id INT NOT NULL REFERENCES requests(id) ON DELETE CASCADE, driver_id INT NOT NULL REFERENCES users(id),
      sender TEXT NOT NULL, body TEXT NOT NULL, seen BOOLEAN DEFAULT false, created_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE INDEX IF NOT EXISTS messages_req ON messages(request_id)')
    cur.execute('''CREATE TABLE IF NOT EXISTS reviews(
      id SERIAL PRIMARY KEY, request_id INT UNIQUE NOT NULL REFERENCES requests(id) ON DELETE CASCADE, user_id INT NOT NULL REFERENCES users(id),
      driver_id INT NOT NULL REFERENCES users(id), note INT NOT NULL CHECK (note BETWEEN 1 AND 5), comment TEXT, created_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE INDEX IF NOT EXISTS reviews_driver ON reviews(driver_id)')
    cur.execute('''CREATE TABLE IF NOT EXISTS sos_alerts(
      id SERIAL PRIMARY KEY, user_id INT NOT NULL REFERENCES users(id), status TEXT NOT NULL DEFAULT 'active', lat DOUBLE PRECISION, lng DOUBLE PRECISION,
      created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now(), ended_at TIMESTAMPTZ, handled_by INT REFERENCES users(id))''')
    cur.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS pw_epoch BIGINT DEFAULT 0')   # date du dernier changement de mot de passe : coupe les anciennes sessions
    cur.execute('''CREATE TABLE IF NOT EXISTS reset_attempts(
      phone TEXT PRIMARY KEY, tries INT NOT NULL DEFAULT 0, locks INT NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ, last_try TIMESTAMPTZ DEFAULT now())''')
    cur.execute('''CREATE TABLE IF NOT EXISTS pw_convs(
      id SERIAL PRIMARY KEY, phone TEXT NOT NULL, user_id INT REFERENCES users(id) ON DELETE SET NULL, token TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'open', created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE INDEX IF NOT EXISTS pw_convs_phone ON pw_convs(phone)')
    cur.execute('''CREATE TABLE IF NOT EXISTS pw_msgs(
      id SERIAL PRIMARY KEY, conv_id INT NOT NULL REFERENCES pw_convs(id) ON DELETE CASCADE, sender TEXT NOT NULL, body TEXT NOT NULL,
      seen_admin BOOLEAN DEFAULT false, seen_user BOOLEAN DEFAULT false, created_at TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE INDEX IF NOT EXISTS pw_msgs_conv ON pw_msgs(conv_id)')
    cur.execute('''CREATE TABLE IF NOT EXISTS qr_sessions(
      id TEXT PRIMARY KEY, secret TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'waiting',
      user_id INT REFERENCES users(id) ON DELETE CASCADE, expires_at TIMESTAMPTZ NOT NULL)''')
    cur.execute('''CREATE TABLE IF NOT EXISTS device_sessions(
      id TEXT PRIMARY KEY, user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE, label TEXT NOT NULL,
      created_at TIMESTAMPTZ DEFAULT now(), last_seen TIMESTAMPTZ DEFAULT now())''')
    cur.execute('CREATE INDEX IF NOT EXISTS device_sessions_user ON device_sessions(user_id)')
    if not (os.environ.get('VAPID_PUBLIC_KEY') and os.environ.get('VAPID_PRIVATE_KEY')):   # clés push : générées une seule fois et gardées en base
        cur.execute("SELECT 1 FROM app_settings WHERE k='vapid_priv'")
        if not cur.fetchone():
            pub, priv = gen_vapid()
            cur.execute("INSERT INTO app_settings(k,v) VALUES('vapid_pub',%s),('vapid_priv',%s) ON CONFLICT DO NOTHING", (pub, priv))
    phone, pw = os.environ.get('ADMIN_PHONE', '').strip(), os.environ.get('ADMIN_PASSWORD', '')
    cur.execute("SELECT 1 FROM users WHERE role='admin'")
    if phone and pw and not cur.fetchone():
        cur.execute("INSERT INTO users(role,name,phone,pass,status,quartier,landmark) VALUES('admin','Administrateur',%s,%s,'approved','Danané','Centre')", (phone, hash_pw(pw)))
    cur.execute('SELECT pg_advisory_unlock(424242)'); conn.close()

def hash_pw(p): return bcrypt.hashpw(p.encode()[:72], bcrypt.gensalt()).decode()
def check_pw(p, h):
    try: return bcrypt.checkpw(p.encode()[:72], h.encode())
    except Exception: return False
def err(msg, code=400): return jsonify(error=msg), code
def body(): return request.get_json(silent=True) or {}

@app.errorhandler(Exception)
def on_error(e):
    if isinstance(e, HTTPException): return err(e.description, e.code)
    logging.exception(e); return err('Erreur serveur', 500)

def auth(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            try: tok = jwt.decode(request.headers.get('Authorization', '').replace('Bearer ', ''), SECRET, algorithms=['HS256'])
            except Exception: return err('Connexion requise', 401)
            u = q('SELECT id,role,status,pw_epoch FROM users WHERE id=%s', (tok['id'],), one=True)   # un compte suspendu est coupé immédiatement
            if not u or u['status'] != 'approved': return err('Connexion requise', 401)
            if int(tok.get('iat', 0)) < (u['pw_epoch'] or 0): return err('Connexion requise', 401)   # mot de passe changé depuis : session fermée
            sid = tok.get('sid')   # jeton lié à un appareil : coupé dès que l'appareil est déconnecté (anciens jetons sans « sid » : toujours acceptés)
            if sid:
                d = q("SELECT last_seen<now()-interval '1 minute' stale FROM device_sessions WHERE id=%s AND user_id=%s", (sid, u['id']), one=True)
                if not d: return err('Connexion requise', 401)
                if d['stale']: q('UPDATE device_sessions SET last_seen=now() WHERE id=%s', (sid,))
            g.sid = sid
            if roles and u['role'] not in roles: return err('Accès refusé', 403)
            g.u = u; return f(*a, **k)
        return w
    return deco

def km(a, b, c, d):
    if None in (a, b, c, d): return None
    r = math.radians; h = math.sin(r(c - a) / 2) ** 2 + math.cos(r(a)) * math.cos(r(c)) * math.sin(r(d - b) / 2) ** 2
    return round(12742 * math.asin(math.sqrt(h)), 2)

LET = lambda s: bool(s) and all(w.isalpha() for w in s.split(' '))          # lettres et espaces uniquement
CAP = lambda s: ' '.join(w.capitalize() for w in s.split(' '))              # première lettre de chaque mot en majuscule
def to_int(v):
    try: return max(0, int(float(v or 0)))
    except Exception: return 0

# ---------- Notifications push (Web Push / VAPID) ----------
PUSH_HOSTS = ('.googleapis.com', '.mozilla.com', '.push.apple.com', '.windows.com')   # services push des navigateurs (évite d'appeler n'importe quelle adresse)
def push_ok(url):
    try: u = urlparse(str(url))
    except Exception: return False
    return u.scheme == 'https' and any((u.hostname or '').endswith(h) for h in PUSH_HOSTS)

def gen_vapid():
    from py_vapid import Vapid
    from cryptography.hazmat.primitives import serialization as S
    v = Vapid(); v.generate_keys()
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
    return (b64(v.public_key.public_bytes(S.Encoding.X962, S.PublicFormat.UncompressedPoint)),
            b64(v.private_key.private_numbers().private_value.to_bytes(32, 'big')))

_VK = {}
def vapid():   # variables VAPID_* si présentes, sinon les clés générées au démarrage
    if not _VK:
        pub, priv = os.environ.get('VAPID_PUBLIC_KEY'), os.environ.get('VAPID_PRIVATE_KEY')
        if not (pub and priv):
            d = {r['k']: r['v'] for r in q("SELECT k,v FROM app_settings WHERE k IN ('vapid_pub','vapid_priv')")}
            pub, priv = d.get('vapid_pub'), d.get('vapid_priv')
        _VK.update(pub=pub, priv=priv)
    return _VK

def _push_send(who, payload):
    try:
        ids = [a['id'] for a in q("SELECT id FROM users WHERE role='admin' AND status='approved'")] if who == 'admin' else who
        k = vapid()
        if not ids or not (k['pub'] and k['priv']): return
        for s in q('SELECT endpoint,p256dh,auth FROM push_subs WHERE user_id=ANY(%s)', (ids,)):
            try:
                webpush({'endpoint': s['endpoint'], 'keys': {'p256dh': s['p256dh'], 'auth': s['auth']}}, payload, vapid_private_key=k['priv'],
                        vapid_claims={'sub': os.environ.get('VAPID_SUBJECT', 'mailto:contact@danane-go.app')}, ttl=900, headers={'Urgency': 'high'}, timeout=10)
            except WebPushException as e:
                if e.response is not None and e.response.status_code in (404, 410):   # appareil désabonné : on le retire
                    q('DELETE FROM push_subs WHERE endpoint=%s', (s['endpoint'],))
                else: logging.warning('push refusé : %s', e)
            except Exception as e: logging.warning('push échoué : %s', e)
    except Exception: logging.exception('push')

def push(who, title, text, url, key, st, urgent=False):
    """Envoie une notification en arrière-plan (ne ralentit jamais la requête et n'échoue jamais).
    who : liste d'identifiants, ou 'admin' pour tous les administrateurs. key/st : identifient l'événement (évite les doublons côté page)."""
    threading.Thread(target=_push_send, args=(who, json.dumps(dict(title=title, body=text, url=url, key=key, st=st, urgent=urgent))), daemon=True).start()

# ---------- Pages ----------
for route, name in [('/', 'client'), ('/taximetre', 'taximetre'), ('/partenaire', 'partenaire'), ('/admin', 'admin')]:
    app.add_url_rule(route, name, (lambda n: lambda: send_from_directory(PUBLIC, n + '.html'))(name))

for f, age in [('sw.js', 0), ('notif.js', 0), ('course.js', 0), ('pwreset.js', 0), ('account.js', 0), ('qrcode.min.js', 86400), ('jsqr.min.js', 86400), ('icon-192.png', 86400), ('icon-512.png', 86400)]:   # service worker à la racine : il doit couvrir tout le site
    app.add_url_rule('/' + f, 'static_' + f.replace('.', '_'), (lambda n, a: lambda: send_from_directory(PUBLIC, n, max_age=a))(f, age))

APPS = {'client': ('Danané Go', 'Danané Go', '/'), 'taximetre': ('Danané Go Taximètre', 'Go Taximètre', '/taximetre'),
        'partenaire': ('Danané Go Partenaire', 'Go Partenaire', '/partenaire'), 'admin': ('Danané Go Administration', 'Go Admin', '/admin')}
@app.get('/manifest/<n>.webmanifest')   # permet d'ajouter chaque espace à l'écran d'accueil (obligatoire pour les push sur iPhone)
def manifest(n):
    if n not in APPS: abort(404)
    name, short, start = APPS[n]
    r = jsonify(id=start, name=name, short_name=short, start_url=start, scope='/', display='standalone', background_color='#FAF8F2', theme_color='#0F4A3A',
                icons=[{'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'}, {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'}])
    r.mimetype = 'application/manifest+json'; r.cache_control.max_age = 3600; return r

# ---------- Compte ----------
@app.post('/api/register')
def register():
    b = body(); role = b.get('role')
    if role not in ('user', 'driver', 'partner'): return err('Type de compte invalide')
    f = lambda k: str(b.get(k) or '').strip()
    if not all([f('name'), f('phone'), b.get('password'), f('quartier'), f('landmark')]):
        return err('Nom, téléphone, mot de passe, quartier et lieu connu sont obligatoires')
    if len(b['password']) < 6: return err('Mot de passe : 6 caractères minimum')
    phone = re.sub(r'\s', '', f('phone'))
    if not re.fullmatch(r'[0-9]{10}', phone): return err('Le numéro doit contenir exactement 10 chiffres')
    if not LET(f('name')): return err('Le nom doit contenir uniquement des lettres')
    if role != 'user' and not (b.get('photo') and b.get('id_front') and b.get('id_back')):
        return err('Photo, pièce d’identité recto et verso obligatoires')
    biz = None
    if role == 'partner':
        if not f('business_name'): return err('Nom de l’activité obligatoire')
        if not LET(f('business_name')): return err('Le nom de l’activité doit contenir uniquement des lettres')
        biz = CAP(f('business_name'))
    if q('SELECT 1 FROM users WHERE phone=%s', (phone,)): return err('Ce numéro a déjà un compte', 409)
    q('''INSERT INTO users(role,name,phone,pass,quartier,landmark,status,photo,id_front,id_back,business_name,service)
         VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
      (role, CAP(f('name')), phone, hash_pw(b['password']), f('quartier'), f('landmark'), 'approved' if role == 'user' else 'pending',
       b.get('photo'), b.get('id_front'), b.get('id_back'), biz, f('service') or None))
    return jsonify(ok=True, pending=role != 'user')

def pub(u): return {k: u[k] for k in ('id', 'role', 'name', 'phone', 'quartier', 'landmark', 'photo', 'business_name', 'available')}

@app.post('/api/login')
def login():
    b = body(); phone = clean_phone(b.get('phone')); role = b.get('role')
    # Anti-brute-force (repris de NVD) : 3 échecs → blocage de 15 min côté serveur, puis la durée double à chaque palier (plafond 24 h).
    # Sur /admin, l'adresse IP est aussi bloquée (changer de numéro ne contourne rien) et les administrateurs sont prévenus.
    keys = (['login:%s:%s' % (role, phone)] + (['loginip:' + client_ip()] if role == 'admin' else [])) if re.fullmatch(r'[0-9]{10}', phone) else []
    for k in keys:
        m = reset_lock_msg(k)
        if m: return err(m, 429)
    u = q('SELECT * FROM users WHERE phone=%s', (phone,), one=True)
    if not u or not check_pw(str(b.get('password') or ''), u['pass']):
        for k in keys:
            lock = reset_register(k, False, LOGIN_TRIES, LOGIN_TRIES, LOGIN_LOCK_BASE)
            if lock and role == 'admin' and k.startswith('login:'): push('admin', 'Alerte sécurité 🔒', 'Connexion admin bloquée %d min après des échecs répétés (numéro %s).' % (lock // 60, phone), '/admin', 'bf:%s' % int(time.time()), 'bf', True)
        return err('Numéro ou mot de passe incorrect', 401)
    for k in keys: reset_register(k, True)
    if u['role'] != b.get('role'): return err('Ce numéro n’a pas de compte sur cet espace. Utilisez l’espace qui correspond à votre compte.', 403)
    if u['status'] == 'pending': return err('Votre compte est en attente de validation par l’administrateur', 403)
    if u['status'] != 'approved': return err('Compte refusé ou suspendu. ' + (u['note'] or ''), 403)
    return jsonify(token=make_token(u['id'], u['role']), me=pub(u))

@app.get('/api/me')
@auth()
def me():
    o = pub(q('SELECT * FROM users WHERE id=%s', (g.u['id'],), one=True))
    if g.u['role'] == 'driver': o.update(q('SELECT round(avg(note),1)::float rating, count(*) nrev FROM reviews WHERE driver_id=%s', (g.u['id'],), one=True))
    return jsonify(o)

@app.post('/api/location')
@auth('user', 'driver')
def location():
    try: lat, lng = float(body()['lat']), float(body()['lng'])
    except Exception: return err('Position invalide')
    q('UPDATE users SET lat=%s,lng=%s,last_seen=now() WHERE id=%s', (lat, lng, g.u['id'])); return jsonify(ok=True)

@app.post('/api/driver/available')
@auth('driver')
def available():
    q('UPDATE users SET available=%s WHERE id=%s', (bool(body().get('available')), g.u['id'])); return jsonify(ok=True)

@app.get('/api/partners')   # liste visible par les clients : jamais de téléphone
@auth('user')
def partners():
    return jsonify(q("SELECT id,business_name,service,quartier FROM users WHERE role='partner' AND status='approved' ORDER BY business_name"))

# ---------- Demandes ----------
@app.post('/api/requests')
@auth('user')
def new_request():
    b = body()
    if b.get('type') not in ('taxi', 'order') or not b.get('pickup'): return err('Indiquez où vous êtes')
    if b['type'] == 'order' and not b.get('details'): return err('Décrivez votre commande')
    r = q('''INSERT INTO requests(type,user_id,partner_id,pickup,lat,lng,dest,details) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
          (b['type'], g.u['id'], b.get('partner_id') or None, b['pickup'], b.get('lat'), b.get('lng'), b.get('dest') or None, b.get('details') or None), one=True)
    push('admin', 'Nouveau taxi' if b['type'] == 'taxi' else 'Nouvelle commande', '#%s · %s' % (r['id'], str(b['pickup'])[:80]),
         '/admin', 'new:%s' % r['id'], 'new', urgent=True)
    return jsonify(id=r['id'])

SQL = '''SELECT r.*, u.name uname,u.phone uphone,u.photo uphoto,u.quartier uquartier,
  d.name dname,d.phone dphone,d.photo dphoto,d.lat dlat,d.lng dlng,
  p.business_name pbiz,p.name pname,p.phone pphone,p.quartier pquartier,p.landmark plandmark
  ,rv.note rnote,rv.comment rcomment,
  (SELECT count(*) FROM messages m WHERE m.request_id=r.id AND m.driver_id=r.driver_id AND NOT m.seen AND m.sender='driver') mu_user,
  (SELECT count(*) FROM messages m WHERE m.request_id=r.id AND m.driver_id=r.driver_id AND NOT m.seen AND m.sender='user') mu_driver
  FROM requests r JOIN users u ON u.id=r.user_id LEFT JOIN users d ON d.id=r.driver_id LEFT JOIN users p ON p.id=r.partner_id
  LEFT JOIN reviews rv ON rv.request_id=r.id'''

def view(r, role):
    o = {k: r[k] for k in ('id', 'type', 'status', 'pickup', 'dest', 'details', 'items_total', 'delivery_fee', 'total', 'paid', 'created_at')}
    has_d, has_p = r['driver_id'] is not None, r['partner_id'] is not None
    if role == 'admin':
        o.update(commission=r['commission'], lat=r['lat'], lng=r['lng'], driver_id=r['driver_id'], partner_id=r['partner_id'],
                 user={'name': r['uname'], 'phone': r['uphone'], 'quartier': r['uquartier']},
                 driver={'name': r['dname'], 'phone': r['dphone'], 'photo': r['dphoto']} if has_d else None,
                 partner={'business': r['pbiz'], 'name': r['pname'], 'phone': r['pphone'], 'quartier': r['pquartier'], 'landmark': r['plandmark']} if has_p else None)
    elif role == 'user':   # le client voit la photo et le nom du taximètre, jamais son numéro
        o.update(driver={'name': r['dname'], 'photo': r['dphoto']} if has_d else None, partner={'business': r['pbiz']} if has_p else None)
    elif role == 'driver':
        o.update(lat=r['lat'], lng=r['lng'], user={'name': r['uname'], 'phone': r['uphone'], 'photo': r['uphoto']},
                 partner={'business': r['pbiz'], 'quartier': r['pquartier'], 'landmark': r['plandmark']} if has_p else None)
    else:                  # partenaire : jamais d'information sur le client
        o = {k: r[k] for k in ('id', 'status', 'details', 'items_total', 'paid', 'created_at')}
        o['driver'] = {'name': r['dname'], 'photo': r['dphoto']} if has_d else None
    if role in ('admin', 'user'): o['review'] = {'note': r['rnote'], 'comment': r['rcomment']} if r['rnote'] else None
    if role == 'user': o['unread'] = r['mu_user']
    if role == 'driver': o['unread'] = r['mu_driver']
    return o

@app.get('/api/requests')
@auth()
def list_requests():
    uid, role = g.u['id'], g.u['role']
    if role == 'admin': rows = q(SQL + ' ORDER BY r.id DESC LIMIT 200')
    elif role == 'user': rows = q(SQL + ' WHERE r.user_id=%s ORDER BY r.id DESC LIMIT 50', (uid,))
    elif role == 'driver': rows = q(SQL + " WHERE r.driver_id=%s AND r.status NOT IN ('done','cancelled') ORDER BY r.id DESC", (uid,))  # seulement si choisi par l'admin
    else: rows = q(SQL + " WHERE r.partner_id=%s AND r.paid=true AND r.status NOT IN ('done','cancelled') ORDER BY r.id DESC", (uid,))
    return jsonify([view(r, role) for r in rows])

@app.post('/api/requests/<int:rid>/pay')
@auth('user')
def pay(rid):
    # PAIEMENT : point d'intégration Mobile Money (CinetPay, Wave, Orange Money...). Ici : confirmation simulée.
    r = q('SELECT * FROM requests WHERE id=%s AND user_id=%s', (rid, g.u['id']), one=True)
    if not r or r['paid'] or not r['total']: return err('Paiement impossible')
    q("UPDATE requests SET paid=true,pay_method=%s,status=CASE WHEN status='priced' THEN 'paid' ELSE status END,updated_at=now() WHERE id=%s", (body().get('method') or 'mobile_money', rid))
    return jsonify(ok=True)

@app.post('/api/requests/<int:rid>/cancel')
@auth('user')
def cancel(rid):
    q("UPDATE requests SET status='cancelled',updated_at=now() WHERE id=%s AND user_id=%s AND status IN ('new','priced')", (rid, g.u['id'])); return jsonify(ok=True)

NEXT = {'assigned': 'accepted', 'accepted': 'picked', 'picked': 'done'}
@app.post('/api/requests/<int:rid>/progress')
@auth('driver')
def progress(rid):
    r = q('SELECT * FROM requests WHERE id=%s AND driver_id=%s', (rid, g.u['id']), one=True)
    s = body().get('status')
    if not r or NEXT.get(r['status']) != s: return err('Étape invalide')
    q('UPDATE requests SET status=%s,updated_at=now() WHERE id=%s', (s, rid))
    if s == 'accepted':   # « J'accepte, je pars » : le client est prévenu que le taxi est en route
        taxi = r['type'] == 'taxi'
        push([r['user_id']], 'Votre taxi est en route' if taxi else 'Votre taximètre est parti',
             ('Il arrive vers vous (course #%s).' if taxi else 'Il va chercher votre commande #%s.') % rid, '/', 'accepted:%s' % rid, 'accepted')
    return jsonify(ok=True)

# ---------- Alertes ----------
@app.get('/api/pulse')   # état minimal : léger, sondé toutes les 4 s par la page pour déclencher son/vibration
@auth('admin', 'user', 'driver')
def pulse():
    uid, role = g.u['id'], g.u['role']
    if role == 'admin':
        return jsonify(r=q('SELECT id,status,type FROM requests ORDER BY id DESC LIMIT 200'),
                       s=q("SELECT s.id,u.name FROM sos_alerts s JOIN users u ON u.id=s.user_id WHERE s.status='active' ORDER BY s.id DESC"),
                       p=q("SELECT c.id,(SELECT count(*) FROM pw_msgs m WHERE m.conv_id=c.id AND m.sender='user' AND NOT m.seen_admin)::int u FROM pw_convs c WHERE c.status='open' ORDER BY c.id DESC LIMIT 50"))
    side, who = ('driver', 'r.user_id') if role == 'user' else ('user', 'r.driver_id')
    cond = "r.user_id=%s ORDER BY r.id DESC LIMIT 50" if role == 'user' else "r.driver_id=%s AND r.status NOT IN ('done','cancelled') ORDER BY r.id DESC"
    return jsonify(r=q("SELECT r.id,r.status,r.type,(SELECT count(*) FROM messages m WHERE m.request_id=r.id AND m.driver_id=r.driver_id AND NOT m.seen AND m.sender='" + side + "') u FROM requests r WHERE " + cond, (uid,)))

@app.get('/api/push/key')
@auth()
def push_key(): return jsonify(key=vapid()['pub'])

@app.post('/api/push/subscribe')   # rattache l'appareil au compte connecté (un appareil = un seul compte à la fois)
@auth()
def push_subscribe():
    b = body(); k = b.get('keys') or {}
    if not (push_ok(b.get('endpoint')) and k.get('p256dh') and k.get('auth')): return err('Abonnement invalide')
    q('''INSERT INTO push_subs(user_id,endpoint,p256dh,auth) VALUES(%s,%s,%s,%s)
         ON CONFLICT (endpoint) DO UPDATE SET user_id=EXCLUDED.user_id,p256dh=EXCLUDED.p256dh,auth=EXCLUDED.auth''', (g.u['id'], b['endpoint'], k['p256dh'], k['auth']))
    return jsonify(ok=True)

@app.post('/api/push/unsubscribe')
@auth()
def push_unsubscribe():
    q('DELETE FROM push_subs WHERE endpoint=%s AND user_id=%s', (body().get('endpoint'), g.u['id'])); return jsonify(ok=True)

# ---------- Suivi du taxi, messagerie et avis (client ↔ taximètre) ----------
CHAT_OPEN = ('assigned', 'accepted', 'picked')   # conversation ouverte tant que la course n'est pas terminée

@app.get('/api/requests/<int:rid>/suivi')
@auth('user')
def suivi(rid):
    r = q(SQL + ' WHERE r.id=%s AND r.user_id=%s', (rid, g.u['id']), one=True)
    if not r: return err('Introuvable', 404)
    if not r['driver_id']: return jsonify(driver=None, status=r['status'])
    live = r['status'] in ('accepted', 'picked')   # la position n'est visible que quand le taximètre est parti
    d = q('SELECT lat,lng,extract(epoch from now()-last_seen)::int age FROM users WHERE id=%s', (r['driver_id'],), one=True)
    o = dict(status=r['status'], driver={'name': r['dname'], 'photo': r['dphoto']}, live=live, pos=None, km=None, eta=None)
    if live and d['lat'] is not None:
        o['pos'] = {'lat': d['lat'], 'lng': d['lng'], 'age': d['age']}
        if r['type'] == 'taxi' and r['status'] == 'accepted':   # distance à vol d'oiseau jusqu'au client ; estimation à 25 km/h en ville
            k = km(r['lat'], r['lng'], d['lat'], d['lng'])
            if k is not None: o['km'] = k; o['eta'] = max(1, round(k / 25 * 60))
    return jsonify(o)

def chat_ctx(rid):
    r = q('SELECT id,user_id,driver_id,status FROM requests WHERE id=%s', (rid,), one=True)
    if not r or not r['driver_id']: return None, None
    if g.u['role'] == 'user' and r['user_id'] == g.u['id']: return r, 'user'
    if g.u['role'] == 'driver' and r['driver_id'] == g.u['id']: return r, 'driver'
    return None, None

@app.get('/api/requests/<int:rid>/messages')
@auth('user', 'driver')
def chat_list(rid):
    r, side = chat_ctx(rid)
    if not r: return err('Messagerie indisponible pour cette course', 404)
    q('UPDATE messages SET seen=true WHERE request_id=%s AND driver_id=%s AND sender=%s AND NOT seen', (rid, r['driver_id'], 'driver' if side == 'user' else 'user'))
    rows = q('SELECT id,sender,body,created_at FROM messages WHERE request_id=%s AND driver_id=%s ORDER BY id LIMIT 300', (rid, r['driver_id']))
    return jsonify(open=r['status'] in CHAT_OPEN, messages=[{'id': m['id'], 'mine': m['sender'] == side, 'body': m['body'], 'at': m['created_at'].isoformat()} for m in rows])

@app.post('/api/requests/<int:rid>/messages')
@auth('user', 'driver')
def chat_send(rid):
    r, side = chat_ctx(rid)
    if not r: return err('Messagerie indisponible pour cette course', 404)
    if r['status'] not in CHAT_OPEN: return err('Cette course est terminée : la conversation est en lecture seule')
    text = str(body().get('body') or '').strip()[:500]
    if not text: return err('Message vide')
    m = q('INSERT INTO messages(request_id,driver_id,sender,body) VALUES(%s,%s,%s,%s) RETURNING id', (rid, r['driver_id'], side, text), one=True)
    n = q('SELECT count(*) n FROM messages WHERE request_id=%s AND driver_id=%s AND sender=%s AND NOT seen', (rid, r['driver_id'], side), one=True)['n']
    who = q('SELECT name FROM users WHERE id=%s', (g.u['id'],), one=True)['name']
    push([r['driver_id'] if side == 'user' else r['user_id']], '💬 ' + who, text[:120], '/taximetre' if side == 'user' else '/', 'msg:%s' % rid, str(n))
    return jsonify(id=m['id'])

@app.post('/api/requests/<int:rid>/review')   # le client note le taximètre une fois la course terminée (une seule fois)
@auth('user')
def review(rid):
    b = body(); note = to_int(b.get('note'))
    if not 1 <= note <= 5: return err('La note doit être de 1 à 5')
    r = q('SELECT id,driver_id,status FROM requests WHERE id=%s AND user_id=%s', (rid, g.u['id']), one=True)
    if not r or r['status'] != 'done' or not r['driver_id']: return err('Vous pouvez noter une course terminée')
    ok = q('INSERT INTO reviews(request_id,user_id,driver_id,note,comment) VALUES(%s,%s,%s,%s,%s) ON CONFLICT (request_id) DO NOTHING RETURNING id',
           (rid, g.u['id'], r['driver_id'], note, str(b.get('comment') or '').strip()[:300] or None), one=True)
    if not ok: return err('Cette course est déjà notée', 409)
    return jsonify(ok=True)

# ---------- Alerte SOS (client et taximètre) ----------
@app.post('/api/sos')
@auth('user', 'driver')
def sos_start():
    b = body()
    try: lat, lng = float(b['lat']), float(b['lng'])
    except Exception:   # pas de position fournie : dernière position connue (peut être vide)
        u = q('SELECT lat,lng FROM users WHERE id=%s', (g.u['id'],), one=True); lat, lng = u['lat'], u['lng']
    a = q("SELECT id FROM sos_alerts WHERE user_id=%s AND status='active'", (g.u['id'],), one=True)
    if a:   # une seule alerte à la fois (double appui accidentel)
        if lat is not None: q('UPDATE sos_alerts SET lat=%s,lng=%s,updated_at=now() WHERE id=%s', (lat, lng, a['id']))
        return jsonify(id=a['id'])
    sid = q('INSERT INTO sos_alerts(user_id,lat,lng) VALUES(%s,%s,%s) RETURNING id', (g.u['id'], lat, lng), one=True)['id']
    u = q('SELECT name,phone,role FROM users WHERE id=%s', (g.u['id'],), one=True)
    push('admin', '🆘 Alerte SOS', '%s (%s) · %s' % (u['name'], 'taximètre' if u['role'] == 'driver' else 'client', u['phone']), '/admin', 'sos:%s' % sid, 'active', urgent=True)
    return jsonify(id=sid)

@app.post('/api/sos/<int:sid>/position')   # position en direct tant que l'alerte est active
@auth('user', 'driver')
def sos_position(sid):
    try: lat, lng = float(body()['lat']), float(body()['lng'])
    except Exception: return err('Position invalide')
    a = q("UPDATE sos_alerts SET lat=%s,lng=%s,updated_at=now() WHERE id=%s AND user_id=%s AND status='active' RETURNING id", (lat, lng, sid, g.u['id']), one=True)
    if a: q('UPDATE users SET lat=%s,lng=%s,last_seen=now() WHERE id=%s', (lat, lng, g.u['id']))
    return jsonify(active=bool(a))

@app.post('/api/sos/<int:sid>/cancel')
@auth('user', 'driver')
def sos_cancel(sid):
    a = q("UPDATE sos_alerts SET status='cancelled',ended_at=now() WHERE id=%s AND user_id=%s AND status='active' RETURNING id", (sid, g.u['id']), one=True)
    if a:
        u = q('SELECT name FROM users WHERE id=%s', (g.u['id'],), one=True)
        push('admin', 'Alerte SOS terminée', '%s a mis fin à son alerte.' % u['name'], '/admin', 'sos:%s' % sid, 'ended')
    return jsonify(ok=True)

@app.get('/api/sos/active')   # restaure le bouton après un rechargement de la page
@auth('user', 'driver')
def sos_active():
    a = q("SELECT id FROM sos_alerts WHERE user_id=%s AND status='active'", (g.u['id'],), one=True)
    return jsonify(a)

@app.get('/api/admin/sos')
@auth('admin')
def admin_sos():
    return jsonify(q('''SELECT s.id,s.lat,s.lng,u.name,u.role,u.phone,extract(epoch from now()-s.updated_at)::int age_s,extract(epoch from now()-s.created_at)::int since_s
      FROM sos_alerts s JOIN users u ON u.id=s.user_id WHERE s.status='active' ORDER BY s.id DESC'''))

@app.post('/api/admin/sos/<int:sid>/close')
@auth('admin')
def admin_sos_close(sid):
    q("UPDATE sos_alerts SET status='closed',ended_at=now(),handled_by=%s WHERE id=%s AND status='active'", (g.u['id'], sid)); return jsonify(ok=True)

# ---------- Administrateur ----------
@app.get('/api/admin/users')
@auth('admin')
def admin_users():
    return jsonify(q('''SELECT id,role,name,phone,quartier,landmark,status,business_name,service,photo,available,last_seen,lat,lng,created_at,
      (SELECT round(avg(note),1)::float FROM reviews WHERE driver_id=users.id) rating,(SELECT count(*) FROM reviews WHERE driver_id=users.id) nrev
      FROM users WHERE role<>'admin' AND (%(r)s::text IS NULL OR role=%(r)s) AND (%(s)s::text IS NULL OR status=%(s)s) ORDER BY id DESC''',
      {'r': request.args.get('role'), 's': request.args.get('status')}))

@app.get('/api/admin/users/<int:uid>')   # dossier complet avec pièces d'identité
@auth('admin')
def admin_user(uid):
    u = q('SELECT * FROM users WHERE id=%s', (uid,), one=True)
    if not u: return err('Introuvable', 404)
    u.pop('pass'); u.pop('pw_epoch', None); return jsonify(u)

@app.post('/api/admin/users/<int:uid>/status')
@auth('admin')
def admin_user_status(uid):
    b = body()
    if b.get('status') not in ('approved', 'rejected', 'suspended', 'pending'): return err('Statut invalide')
    q("UPDATE users SET status=%(s)s,note=%(n)s,available=CASE WHEN %(s)s::text='approved' THEN available ELSE false END WHERE id=%(i)s AND role<>'admin'",
      {'s': b['status'], 'n': b.get('note') or None, 'i': uid}); return jsonify(ok=True)

@app.get('/api/admin/requests')
@auth('admin')
def admin_requests(): return jsonify([view(r, 'admin') for r in q(SQL + ' ORDER BY r.id DESC LIMIT 200')])

@app.get('/api/admin/requests/<int:rid>/nearby')
@auth('admin')
def nearby(rid):
    r = q('SELECT * FROM requests WHERE id=%s', (rid,), one=True)
    if not r: return err('Introuvable', 404)
    ref = (r['lat'], r['lng']) if r['lat'] is not None else None
    if r['type'] == 'order' and r['partner_id']:
        p = q('SELECT lat,lng FROM users WHERE id=%s', (r['partner_id'],), one=True)
        if p and p['lat'] is not None: ref = (p['lat'], p['lng'])
    ds = q('''SELECT id,name,phone,photo,quartier,lat,lng,last_seen,(SELECT round(avg(note),1)::float FROM reviews WHERE driver_id=users.id) rating,(SELECT count(*) FROM reviews WHERE driver_id=users.id) nrev FROM users WHERE role='driver' AND status='approved' AND available=true
      AND id NOT IN (SELECT driver_id FROM requests WHERE driver_id IS NOT NULL AND status IN ('assigned','accepted','picked'))''')
    for d in ds: d['km'] = km(ref[0], ref[1], d['lat'], d['lng']) if ref else None
    return jsonify(sorted(ds, key=lambda d: d['km'] if d['km'] is not None else 1e9))

@app.post('/api/admin/requests/<int:rid>/price')
@auth('admin')
def price(rid):
    b = body(); i, f, c = to_int(b.get('items_total')), to_int(b.get('delivery_fee')), to_int(b.get('commission'))
    q("UPDATE requests SET items_total=%s,delivery_fee=%s,commission=%s,total=%s,status=CASE WHEN status='new' THEN 'priced' ELSE status END,updated_at=now() WHERE id=%s", (i, f, c, i + f + c, rid))
    return jsonify(ok=True)

@app.post('/api/admin/requests/<int:rid>/assign')
@auth('admin')
def assign(rid):
    r = q('SELECT * FROM requests WHERE id=%s', (rid,), one=True)
    if not r: return err('Introuvable', 404)
    if r['type'] == 'order' and not r['paid']: return err('La commande n’est pas encore payée par le client')
    d = q("SELECT 1 FROM users WHERE id=%s AND role='driver' AND status='approved'", (body().get('driver_id'),), one=True)
    if not d: return err('Taximètre invalide')
    q("UPDATE requests SET driver_id=%s,status='assigned',updated_at=now() WHERE id=%s", (body()['driver_id'], rid))
    push([int(body()['driver_id'])], 'Nouvelle course #%s' % rid, 'Le client vous attend : %s' % str(r['pickup'])[:80], '/taximetre', 'assigned:%s' % rid, 'assigned', urgent=True)
    return jsonify(ok=True)

@app.post('/api/admin/requests/<int:rid>/status')
@auth('admin')
def set_status(rid):
    s = body().get('status')
    if s not in ('new', 'priced', 'paid', 'assigned', 'accepted', 'picked', 'done', 'cancelled'): return err('Statut invalide')
    q("UPDATE requests SET status=%(s)s,driver_id=CASE WHEN %(s)s::text IN ('new','priced') THEN NULL ELSE driver_id END,updated_at=now() WHERE id=%(i)s", {'s': s, 'i': rid})
    return jsonify(ok=True)

@app.get('/api/admin/stats')
@auth('admin')
def stats():
    return jsonify(q('''SELECT (SELECT count(*) FROM users WHERE status='pending') pending,
      (SELECT count(*) FROM requests WHERE status IN ('new','priced','paid')) open,
      (SELECT count(*) FROM users WHERE role='driver' AND available AND status='approved') drivers_online,
      (SELECT count(*) FROM pw_msgs m JOIN pw_convs c ON c.id=m.conv_id WHERE c.status='open' AND m.sender='user' AND NOT m.seen_admin) pw_unread,
      (SELECT coalesce(sum(commission),0) FROM requests WHERE paid AND status='done') commissions''', one=True))

# ---------- Mot de passe oublié (système repris de NVD) ----------
# Le visiteur écrit à l'administration depuis la page de connexion ; l'admin lui envoie un code à 6 chiffres (valable 5 à 10 minutes) ;
# le visiteur saisit ce code + son nouveau mot de passe. Les essais de code sont limités par numéro, avec des verrouillages de plus en plus longs.
PW_PATH = {'user': '/', 'driver': '/taximetre', 'partner': '/partenaire'}
def clean_phone(v): return re.sub(r'\s', '', str(v or ''))
def client_ip():   # derrière Railway : la dernière adresse de X-Forwarded-For est celle ajoutée par le proxy (non falsifiable)
    return (request.headers.get('X-Forwarded-For', '').split(',')[-1].strip() or request.remote_addr or '?')

def reset_code(uid, window=None):
    w = int(time.time() // RESET_WINDOW) if window is None else window
    d = hmac.new(RESET_SECRET.encode(), ('%s:%s' % (uid, w)).encode(), hashlib.sha256).hexdigest()
    return str(int(d[:8], 16) % 1000000).zfill(6)

def reset_code_info(uid):
    now = time.time(); w = int(now // RESET_WINDOW)
    return {'code': reset_code(uid, w), 'expires_in': RESET_WINDOW - int(now % RESET_WINDOW)}

def reset_code_ok(uid, code):   # fenêtre courante ET précédente : pas de pénalité si le code change pendant la saisie
    code = str(code or '').strip()
    if not re.fullmatch(r'[0-9]{6}', code): return False
    w = int(time.time() // RESET_WINDOW)
    return any(hmac.compare_digest(reset_code(uid, x), code) for x in (w, w - 1))

def reset_lock_msg(phone):   # verrou tenu côté serveur, par numéro : incontournable depuis le navigateur
    r = q('SELECT extract(epoch from locked_until-now()) rest FROM reset_attempts WHERE phone=%s AND locked_until>now()', (phone,), one=True)
    return ('Trop de tentatives incorrectes. Réessayez dans %d minute(s).' % max(1, math.ceil(r['rest'] / 60))) if r else None

def reset_register(phone, ok, first=RESET_TRIES_FIRST, nxt=RESET_TRIES_NEXT, base=RESET_LOCK_BASE):
    """Code correct : on remet tout à zéro. Sinon : 4 essais avant le premier verrou (10 min), puis 2 essais avant chaque verrou suivant (durée ×2, plafond 24 h)."""
    conn = POOL.getconn(); locked = 0
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM reset_attempts WHERE last_try<now()-interval '3 days' AND (locked_until IS NULL OR locked_until<now())")   # ménage
            if ok: cur.execute('DELETE FROM reset_attempts WHERE phone=%s', (phone,))
            else:
                cur.execute('INSERT INTO reset_attempts(phone) VALUES(%s) ON CONFLICT DO NOTHING', (phone,))
                cur.execute('SELECT tries,locks FROM reset_attempts WHERE phone=%s FOR UPDATE', (phone,))
                tries, locks = cur.fetchone(); tries += 1
                if tries >= (first if locks == 0 else nxt):
                    locked = min(base * 2 ** locks, RESET_LOCK_MAX)
                    cur.execute("UPDATE reset_attempts SET tries=0,locks=locks+1,locked_until=now()+%s*interval '1 second',last_try=now() WHERE phone=%s",
                                (locked, phone))
                else: cur.execute('UPDATE reset_attempts SET tries=%s,last_try=now() WHERE phone=%s', (tries, phone))
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally: POOL.putconn(conn)
    return locked   # durée du verrou déclenché par cet échec (en secondes), 0 sinon

@app.post('/api/auth/reset-password')
def reset_password():
    b = body(); phone = clean_phone(b.get('phone')); pw = str(b.get('password') or '')
    if not re.fullmatch(r'[0-9]{10}', phone): return err('Le numéro doit contenir exactement 10 chiffres')
    if len(pw) < 6: return err('Mot de passe : 6 caractères minimum')
    m = reset_lock_msg(phone)
    if m: return err(m, 429)
    u = q("SELECT id FROM users WHERE phone=%s AND role<>'admin'", (phone,), one=True)
    if not u or not reset_code_ok(u['id'], b.get('code')):   # même message si le numéro n'existe pas : on ne révèle pas quels numéros ont un compte
        reset_register(phone, False)
        return err('Code incorrect ou expiré. Demandez le code actuel à l’administration via la messagerie.')
    reset_register(phone, True)
    q('UPDATE users SET pass=%s,pw_epoch=%s WHERE id=%s', (hash_pw(pw), int(time.time()), u['id']))   # pw_epoch : toutes les sessions ouvertes sont fermées
    q('DELETE FROM push_subs WHERE user_id=%s', (u['id'],))   # les appareils (peut-être perdus) ne reçoivent plus les alertes du compte
    q("UPDATE pw_convs SET status='resolved',updated_at=now() WHERE phone=%s AND status='open'", (phone,))
    return jsonify(ok=True)

# -- côté visiteur (non connecté) : la conversation est protégée par un jeton secret, envoyé dans l'en-tête X-Pw-Token --
def pw_conv(cid):
    c = q('SELECT * FROM pw_convs WHERE id=%s', (cid,), one=True)
    return c if c and hmac.compare_digest(c['token'], request.headers.get('X-Pw-Token', '')) else None

def pw_notify_admin(c, text):
    n = q("SELECT count(*)::int n FROM pw_msgs WHERE conv_id=%s AND sender='user' AND NOT seen_admin", (c['id'],), one=True)['n']
    push('admin', 'Mot de passe oublié 🔑', '%s : %s' % (c['phone'], text[:120]), '/admin', 'pw:%s' % c['id'], str(n))

@app.post('/api/support/mot-de-passe-oublie/demarrer')
def pw_start():
    b = body(); phone = clean_phone(b.get('phone'))
    if not re.fullmatch(r'[0-9]{10}', phone): return err('Le numéro doit contenir exactement 10 chiffres')
    if q("SELECT count(*)::int n FROM pw_convs WHERE phone=%s AND created_at>now()-interval '1 hour'", (phone,), one=True)['n'] >= 5:
        return err('Trop de demandes récentes pour ce numéro. Merci de patienter avant de réessayer.', 429)
    u = q("SELECT id FROM users WHERE phone=%s AND role<>'admin'", (phone,), one=True)
    tok = secrets.token_urlsafe(32)
    c = q('INSERT INTO pw_convs(phone,user_id,token) VALUES(%s,%s,%s) RETURNING id,phone', (phone, u and u['id'], tok), one=True)
    text = str(b.get('message') or '').strip()[:500] or 'Bonjour, j’ai oublié mon mot de passe et je souhaite le réinitialiser.'
    q("INSERT INTO pw_msgs(conv_id,sender,body,seen_user) VALUES(%s,'user',%s,true)", (c['id'], text))
    pw_notify_admin(c, text)
    return jsonify(id=c['id'], token=tok)   # volontairement : aucune indication sur l'existence du compte

@app.get('/api/support/mot-de-passe-oublie/<int:cid>/messages')
def pw_user_list(cid):
    c = pw_conv(cid)
    if not c: return err('Conversation introuvable', 403)
    q("UPDATE pw_msgs SET seen_user=true WHERE conv_id=%s AND sender='admin' AND NOT seen_user", (cid,))
    rows = q('SELECT id,sender,body,created_at FROM pw_msgs WHERE conv_id=%s ORDER BY id LIMIT 300', (cid,))
    return jsonify(status=c['status'], messages=[{'id': m['id'], 'mine': m['sender'] == 'user', 'body': m['body'], 'at': m['created_at'].isoformat()} for m in rows])

@app.post('/api/support/mot-de-passe-oublie/<int:cid>/messages')
def pw_user_send(cid):
    c = pw_conv(cid)
    if not c: return err('Conversation introuvable', 403)
    if c['status'] != 'open': return err('Cette demande est terminée. Faites une nouvelle demande si besoin.')
    text = str(body().get('body') or '').strip()[:500]
    if not text: return err('Message vide')
    q("INSERT INTO pw_msgs(conv_id,sender,body,seen_user) VALUES(%s,'user',%s,true)", (cid, text))
    q('UPDATE pw_convs SET updated_at=now() WHERE id=%s', (cid,))
    pw_notify_admin(c, text)
    return jsonify(ok=True)

# -- côté administrateur --
@app.get('/api/admin/pw')
@auth('admin')
def admin_pw_list():
    return jsonify(q("""SELECT c.id,c.phone,c.status,c.updated_at,u.name,u.role,
      (SELECT body FROM pw_msgs m WHERE m.conv_id=c.id ORDER BY m.id DESC LIMIT 1) last,
      (SELECT count(*) FROM pw_msgs m WHERE m.conv_id=c.id AND m.sender='user' AND NOT m.seen_admin)::int unread
      FROM pw_convs c LEFT JOIN users u ON u.id=c.user_id ORDER BY (c.status='open') DESC, c.updated_at DESC LIMIT 100"""))

@app.get('/api/admin/pw/<int:cid>')
@auth('admin')
def admin_pw_get(cid):
    c = q('SELECT c.id,c.phone,c.status,u.name,u.role FROM pw_convs c LEFT JOIN users u ON u.id=c.user_id WHERE c.id=%s', (cid,), one=True)
    if not c: return err('Conversation introuvable', 404)
    q("UPDATE pw_msgs SET seen_admin=true WHERE conv_id=%s AND sender='user' AND NOT seen_admin", (cid,))
    rows = q('SELECT id,sender,body,created_at FROM pw_msgs WHERE conv_id=%s ORDER BY id LIMIT 300', (cid,))
    return jsonify(conv=c, messages=[{'id': m['id'], 'mine': m['sender'] == 'admin', 'body': m['body'], 'at': m['created_at'].isoformat()} for m in rows])

def pw_admin_say(c, text):
    q("INSERT INTO pw_msgs(conv_id,sender,body,seen_admin) VALUES(%s,'admin',%s,true)", (c['id'], text))
    q('UPDATE pw_convs SET updated_at=now() WHERE id=%s', (c['id'],))
    if c['user_id']:   # si un appareil du compte est abonné aux alertes
        u = q('SELECT role FROM users WHERE id=%s', (c['user_id'],), one=True)
        push([c['user_id']], 'Réponse de l’administration', text[:120], PW_PATH.get(u['role'], '/'), 'pwa:%s' % c['id'], str(int(time.time())))

@app.post('/api/admin/pw/<int:cid>/messages')
@auth('admin')
def admin_pw_send(cid):
    c = q('SELECT id,user_id FROM pw_convs WHERE id=%s', (cid,), one=True)
    if not c: return err('Conversation introuvable', 404)
    text = str(body().get('body') or '').strip()[:500]
    if not text: return err('Message vide')
    pw_admin_say(c, text); return jsonify(ok=True)

@app.post('/api/admin/pw/<int:cid>/code')   # raccourci : envoie le code courant du compte directement dans la conversation
@auth('admin')
def admin_pw_code(cid):
    c = q('SELECT id,user_id FROM pw_convs WHERE id=%s', (cid,), one=True)
    if not c: return err('Conversation introuvable', 404)
    if not c['user_id']: return err('Aucun compte Danané Go ne correspond à ce numéro', 404)
    i = reset_code_info(c['user_id'])
    pw_admin_say(c, 'Voici votre code de réinitialisation : %s. Il est valable encore environ %d minute(s) : saisissez-le rapidement ci-dessous avec votre nouveau mot de passe. S’il expire, redemandez-le simplement ici.' % (i['code'], max(1, i['expires_in'] // 60)))
    return jsonify(code=i['code'], expires_in=i['expires_in'])

@app.post('/api/admin/pw/<int:cid>/status')
@auth('admin')
def admin_pw_status(cid):
    st = body().get('status')
    if st not in ('open', 'resolved'): return err('Statut invalide')
    q('UPDATE pw_convs SET status=%s,updated_at=now() WHERE id=%s', (st, cid)); return jsonify(ok=True)

@app.get('/api/admin/users/<int:uid>/reset-code')   # code courant d'un compte (par exemple pour le donner par téléphone)
@auth('admin')
def admin_reset_code(uid):
    if not q("SELECT 1 FROM users WHERE id=%s AND role<>'admin'", (uid,), one=True): return err('Introuvable', 404)
    return jsonify(reset_code_info(uid))

# ---------- Connexion par QR code et changement de mot de passe (repris de NVD) ----------
# Connexion par QR (façon WhatsApp Web) : l'appareil non connecté demande un code et l'affiche en QR ; un appareil déjà connecté au même
# espace le scanne et confirme ; l'autre appareil est alors connecté. Le code du QR ne permet que de CONFIRMER : seul l'appareil qui l'a créé
# connaît le secret nécessaire pour récupérer la session (un curieux qui voit le QR ne peut pas voler la connexion). Usage unique, 2 minutes.
QR_TTL = 120
def device_label():   # « Chrome · Android » : seul nom montré dans « Mes appareils connectés »
    ua = request.headers.get('User-Agent', '')
    os_ = next((n for k, n in (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'), ('Mac OS', 'Mac'), ('Linux', 'Linux')) if k in ua), 'Appareil')
    br = 'Edge' if 'Edg' in ua else 'Opera' if 'OPR/' in ua else 'Firefox' if ('Firefox/' in ua or 'FxiOS' in ua) else 'Chrome' if ('Chrome/' in ua or 'CriOS' in ua) else 'Safari' if 'Safari/' in ua else 'Navigateur'
    return '%s · %s' % (br, os_)

def make_token(uid, role, iat=None, sid=None):
    # Jeton de session. Sans sid fourni, un nouvel appareil est enregistré (visible et déconnectable dans « Mes appareils connectés »).
    iat = int(time.time()) if iat is None else iat
    if not sid:
        sid = secrets.token_urlsafe(12)
        q("DELETE FROM device_sessions WHERE last_seen<now()-interval '30 days'")
        q('INSERT INTO device_sessions(id,user_id,label) VALUES(%s,%s,%s)', (sid, uid, device_label()))
    return jwt.encode({'id': uid, 'role': role, 'sid': sid, 'iat': iat, 'exp': time.time() + 30 * 86400}, SECRET, algorithm='HS256')

@app.post('/api/auth/qr/creer')
def qr_create():
    role = body().get('role')
    if role not in ('user', 'driver', 'partner', 'admin'): return err('Espace invalide')
    q('DELETE FROM qr_sessions WHERE expires_at<now()')
    if q('SELECT count(*)::int n FROM qr_sessions', one=True)['n'] >= 5000: return err('Trop de demandes en ce moment, réessayez dans un instant.', 429)
    code, secret = secrets.token_urlsafe(18), secrets.token_urlsafe(32)
    q("INSERT INTO qr_sessions(id,secret,role,expires_at) VALUES(%s,%s,%s,now()+%s*interval '1 second')", (code, secret, role, QR_TTL))
    return jsonify(code=code, secret=secret, expires_in=QR_TTL)

@app.get('/api/auth/qr/statut/<code>')   # sondé toutes les 2 s par l'appareil qui affiche le QR
def qr_status(code):
    s = q('SELECT * FROM qr_sessions WHERE id=%s', (code,), one=True)
    if not s or not hmac.compare_digest(s['secret'], request.headers.get('X-Qr-Secret', '')): return jsonify(status='expired')
    if s['expires_at'].timestamp() < time.time():
        q('DELETE FROM qr_sessions WHERE id=%s', (code,)); return jsonify(status='expired')
    if s['status'] != 'confirmed': return jsonify(status='waiting')
    done = q("DELETE FROM qr_sessions WHERE id=%s AND status='confirmed' RETURNING user_id", (code,), one=True)   # usage unique
    u = done and q('SELECT * FROM users WHERE id=%s', (done['user_id'],), one=True)
    if not u or u['status'] != 'approved' or u['role'] != s['role']: return jsonify(status='expired')
    return jsonify(status='confirmed', token=make_token(u['id'], u['role']), me=pub(u))

@app.post('/api/auth/qr/confirmer')   # appelé par l'appareil déjà connecté, après scan et confirmation de la personne
@auth()
def qr_confirm():
    code = str(body().get('code') or '')
    s = q('SELECT role,status,expires_at FROM qr_sessions WHERE id=%s', (code,), one=True)
    if not s or s['expires_at'].timestamp() < time.time(): return err('Ce code QR a expiré. Demandez à l’autre appareil d’en afficher un nouveau.')
    if s['role'] != g.u['role']: return err('Ce code est affiché sur un autre espace que votre compte (%s). Scannez-le depuis un compte de cet espace.' % {'user': 'client', 'driver': 'taximètre', 'partner': 'partenaire', 'admin': 'administrateur'}[s['role']], 403)
    if not q("UPDATE qr_sessions SET status='confirmed',user_id=%s WHERE id=%s AND status='waiting' RETURNING 1", (g.u['id'], code), one=True): return err('Ce code QR a déjà été utilisé.')
    return jsonify(ok=True)

@app.post('/api/profil/mot-de-passe')   # changement depuis le compte : mot de passe actuel OU code temporaire (celui du « mot de passe oublié »)
@auth()
def change_password():
    b = body(); new = str(b.get('new') or ''); cur = str(b.get('current') or ''); code = str(b.get('code') or '')
    if len(new) < 6: return err('Mot de passe : 6 caractères minimum')
    if not cur and not code: return err('Indiquez votre mot de passe actuel ou le code temporaire reçu de l’administration.')
    u = q('SELECT id,role,phone,pass FROM users WHERE id=%s', (g.u['id'],), one=True)
    if cur:
        key = 'pwc:' + u['phone']   # verrou séparé de celui du code, mêmes paliers
        m = reset_lock_msg(key)
        if m: return err(m, 429)
        ok = check_pw(cur, u['pass']); reset_register(key, ok)
        if not ok: return err('Mot de passe actuel incorrect')
    else:
        if u['role'] == 'admin': return err('Le compte administrateur se change avec son mot de passe actuel.')
        m = reset_lock_msg(u['phone'])
        if m: return err(m, 429)
        ok = reset_code_ok(u['id'], code); reset_register(u['phone'], ok)
        if not ok: return err('Code incorrect ou expiré. Demandez le code actuel à l’administration.')
    now = int(time.time())
    q('UPDATE users SET pass=%s,pw_epoch=%s WHERE id=%s', (hash_pw(new), now, u['id']))   # toutes les AUTRES sessions sont fermées ; celle-ci reçoit un jeton neuf
    q('DELETE FROM push_subs WHERE user_id=%s', (u['id'],))   # les autres appareils ne reçoivent plus les alertes (celui-ci se ré-abonne)
    q('DELETE FROM device_sessions WHERE user_id=%s AND id IS DISTINCT FROM %s', (u['id'], g.sid))
    return jsonify(ok=True, token=make_token(u['id'], u['role'], now, g.sid))

# ---------- Mes appareils connectés (repris de NVD) ----------
@app.get('/api/devices')
@auth()
def devices():
    rows = q('SELECT id,label,created_at,last_seen FROM device_sessions WHERE user_id=%s ORDER BY last_seen DESC', (g.u['id'],))
    return jsonify([{'id': d['id'], 'label': d['label'], 'created_at': d['created_at'].isoformat(), 'last_seen': d['last_seen'].isoformat(), 'current': d['id'] == g.sid} for d in rows])

@app.post('/api/devices/<sid>/revoke')
@auth()
def device_revoke(sid):
    q('DELETE FROM device_sessions WHERE id=%s AND user_id=%s', (sid, g.u['id'])); return jsonify(ok=True)

@app.post('/api/devices/revoke-others')
@auth()
def device_revoke_others():
    n = len(q('DELETE FROM device_sessions WHERE user_id=%s AND id IS DISTINCT FROM %s RETURNING 1', (g.u['id'], g.sid)))
    q('DELETE FROM push_subs WHERE user_id=%s', (g.u['id'],))   # les autres appareils ne reçoivent plus les alertes (celui-ci se ré-abonne)
    return jsonify(ok=True, count=n)

@app.post('/api/logout')   # à la déconnexion, l'appareil disparaît de la liste
@auth()
def logout_device():
    if g.sid: q('DELETE FROM device_sessions WHERE id=%s AND user_id=%s', (g.sid, g.u['id']))
    return jsonify(ok=True)

# ---------- QR de prise en charge et d'arrivée (repris du double QR de livraison de NVD) ----------
# Le client montre un QR, le taximètre le scanne : la prise en charge (puis l'arrivée) est prouvée. Le QR est signé (HMAC) et propre à la course,
# à l'étape attendue et au client : un QR d'une autre course, d'une autre étape ou recopié ailleurs est refusé. Les boutons manuels restent possibles.
QR_STEP = {'accepted': 'picked', 'picked': 'done'}
def course_sig(rid, step, uid):
    return hmac.new(RESET_SECRET.encode(), ('course:%s:%s:%s' % (rid, step, uid)).encode(), hashlib.sha256).hexdigest()[:20]

@app.get('/api/requests/<int:rid>/qr')
@auth('user')
def course_qr(rid):
    r = q('SELECT status,driver_id FROM requests WHERE id=%s AND user_id=%s', (rid, g.u['id']), one=True)
    step = r and QR_STEP.get(r['status'])
    if not step or not r['driver_id']: return err('Pas de QR à présenter pour le moment.')
    return jsonify(code='DGR:%s:%s:%s' % (rid, step, course_sig(rid, step, g.u['id'])), step=step)

@app.post('/api/requests/<int:rid>/scan')
@auth('driver')
def course_scan(rid):
    r = q('SELECT * FROM requests WHERE id=%s AND driver_id=%s', (rid, g.u['id']), one=True)
    parts = str(body().get('code') or '').split(':')
    if not r or len(parts) != 4 or parts[0] != 'DGR' or parts[1] != str(rid): return err('Ce QR code n’est pas celui de cette course.')
    step = QR_STEP.get(r['status'])
    if not step: return err('Cette course n’attend plus de scan.')
    if parts[2] != step or not hmac.compare_digest(course_sig(rid, step, r['user_id']), parts[3]):
        return err('Ce QR code n’est pas valable pour cette étape. Le client doit afficher le QR actuel de sa course.')
    q('UPDATE requests SET status=%s,updated_at=now() WHERE id=%s AND status=%s', (step, rid, r['status']))
    return jsonify(ok=True, status=step)

init()
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 3000)))
