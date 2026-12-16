// Danané Go — alertes (son + vibration + bandeau dans la page, puis notifications push).
// Chargé par les pages client, taximètre et admin, après le bloc commun (api, token, refresh, holdRefresh, ROLE).
// Qui est prévenu : admin → nouvelle demande et SOS · taximètre → course envoyée par l'admin · client → taxi parti · client et taximètre → nouveau message.
const Notif = (() => {
  const MUTE = 'n_mute', EVERY = 4000;
  let ctx = null, prev = null, timer = null, started = false, busy = false, flash = null, alerted = {};
  const muted = () => localStorage[MUTE] === '1';
  const pushOK = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  const standalone = (window.matchMedia && matchMedia('(display-mode: standalone)').matches) || navigator.standalone;

  const css = document.createElement('style');
  css.textContent = `#ntoast{position:fixed;left:12px;right:12px;top:64px;max-width:520px;margin:0 auto;background:#16211C;color:#fff;border-left:6px solid #F6B100;padding:14px 16px;border-radius:10px;font-weight:600;box-shadow:0 6px 24px rgba(0,0,0,.3);z-index:20;transform:translateY(-160%);transition:transform .25s;cursor:pointer}#ntoast.show{transform:none}
#nbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;justify-content:space-between;background:#FFF1C9;color:#5c4200;padding:10px 16px;font-size:15px}#nbar div{display:flex;gap:8px}#nbar button{padding:6px 12px}`;
  document.head.append(css);

  // ----- Son (généré dans la page, aucun fichier audio) -----
  function unlock() { try { ctx = ctx || new (window.AudioContext || window.webkitAudioContext)(); if (ctx.state === 'suspended') ctx.resume(); } catch {} }
  ['pointerdown', 'keydown', 'touchstart'].forEach(ev => addEventListener(ev, unlock, { passive: true }));   // le navigateur exige un geste de l'utilisateur
  function tone(f, t, d) {
    const o = ctx.createOscillator(), g = ctx.createGain(), a = ctx.currentTime + t;
    o.type = 'sine'; o.frequency.value = f; o.connect(g); g.connect(ctx.destination);
    g.gain.setValueAtTime(0, a); g.gain.linearRampToValueAtTime(.4, a + .02); g.gain.exponentialRampToValueAtTime(.001, a + d);
    o.start(a); o.stop(a + d + .05);
  }
  function beep(n) {
    if (!ctx || ctx.state !== 'running') return;
    for (let i = 0; i < n; i++) { const s = i * .9; tone(880, s, .25); tone(1175, s + .28, .25); tone(880, s + .56, .3); }
  }
  const vibrate = urgent => { try { navigator.vibrate && navigator.vibrate(urgent ? [400, 200, 400, 200, 600] : [300, 150, 300]); } catch {} };

  // ----- Bandeau + titre de l'onglet -----
  function toast(msg) {
    let t = document.getElementById('ntoast');
    if (!t) { t = document.createElement('div'); t.id = 'ntoast'; t.setAttribute('role', 'alert'); t.onclick = () => t.classList.remove('show'); document.body.append(t); }
    t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 9000);
  }
  const clean = () => document.title.replace(/^🔔 /, '');
  function blink(msg) {
    if (!document.hidden) return;
    clearInterval(flash); let on = false;
    flash = setInterval(() => { const base = clean(); document.title = (on = !on) ? '🔔 ' + msg : base; }, 1000);
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { clearInterval(flash); document.title = clean(); poll(); }   // retour sur la page : mise à jour immédiate
  });

  // ----- Une alerte (une seule fois par événement, même si le push et le sondage la voient tous les deux) -----
  function ring(kind, id, st, msg, urgent) {
    const k = kind + ':' + id;
    if (alerted[k] && alerted[k][0] === st) return;
    alerted[k] = [st, Date.now()];
    if (!muted()) { beep(urgent ? 3 : 1); vibrate(urgent); }
    toast(msg); blink(msg);
  }

  // ----- Sondage léger (/api/pulse) : détecte les changements sans recharger toute la page -----
  function diff(d) {
    const rows = d.r || [], sos = d.s || [], pwl = d.p || [];
    const cur = {}, curU = {}, curP = {}, sosIds = new Set(sos.map(x => String(x.id)));
    pwl.forEach(x => { curP[x.id] = x.u | 0; });
    rows.forEach(r => { cur[r.id] = r.status; curU[r.id] = r.u | 0; });
    if (prev) {
      rows.forEach(r => {
        const o = prev.st[r.id], taxi = r.type == 'taxi';
        if (ROLE == 'admin' && o === undefined) ring('new', r.id, 'new', (taxi ? 'Nouveau taxi' : 'Nouvelle commande') + ' #' + r.id, true);
        else if (ROLE == 'driver' && r.status == 'assigned' && o != 'assigned') ring('assigned', r.id, 'assigned', 'Nouvelle course #' + r.id + ' : le client vous attend', true);
        else if (ROLE == 'user' && r.status == 'accepted' && o != 'accepted') ring('accepted', r.id, 'accepted', taxi ? 'Votre taxi est en route 🚕' : 'Votre taximètre est parti chercher votre commande', false);
        // nouveau message : pas d'alerte si la conversation de cette course est ouverte à l'écran
        if ((ROLE == 'user' || ROLE == 'driver') && (r.u | 0) > (prev.u[r.id] | 0) && String(window.OPEN_CHAT) !== String(r.id))
          ring('msg', r.id, String(r.u), '💬 Nouveau message · course #' + r.id, false);
      });
      sos.forEach(x => { if (!prev.sos.has(String(x.id))) ring('sos', x.id, 'active', '🆘 ALERTE SOS : ' + x.name, true); });
      // admin : message d'un visiteur qui a oublié son mot de passe (pas d'alerte si cette conversation est ouverte à l'écran)
      if (ROLE == 'admin') pwl.forEach(x => { if ((x.u | 0) > (prev.p[x.id] | 0) && String(window.OPEN_PW) !== String(x.id)) ring('pw', x.id, String(x.u), '🔑 Mot de passe oublié · demande #' + x.id, false); });
      const sig = x => JSON.stringify([x.st, x.u, [...x.sos], x.p]);
      if (sig({ st: cur, u: curU, sos: sosIds, p: curP }) !== sig(prev) && !holdRefresh) refresh();
    }
    prev = { st: cur, u: curU, sos: sosIds, p: curP };
    // on oublie une alerte quand son état a changé (elle pourra sonner à nouveau plus tard)
    const now = (kind, id) => kind == 'sos' ? (sosIds.has(id) ? 'active' : undefined)
      : kind == 'pw' ? (id in curP ? String(curP[id]) : undefined)
      : kind == 'msg' ? (id in cur ? String(curU[id]) : undefined)
      : kind == 'new' ? (id in cur ? 'new' : undefined) : cur[id];
    for (const k in alerted) {
      const [kind, id] = k.split(':');
      if (Date.now() - alerted[k][1] > 15000 && now(kind, id) !== alerted[k][0]) delete alerted[k];
    }
  }
  async function poll() {
    if (busy || !started) return;
    busy = true;
    try { diff(await api('/pulse')); } catch {} finally { busy = false; }
  }
  if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', e => {   // push reçu pendant que la page est ouverte
    const d = e.data || {};
    if (d.type !== 'push' || !d.key) return;
    const [kind, id] = d.key.split(':');
    ring(kind, id, d.st, d.title + (d.body ? ' : ' + d.body : ''), d.urgent);
    if (!holdRefresh) refresh();
  });

  // ----- Notifications push (application fermée) -----
  const b64 = s => { const r = atob((s + '='.repeat((4 - s.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/')); return Uint8Array.from(r, c => c.charCodeAt(0)); };
  async function subscribe() {
    if (!pushOK() || Notification.permission !== 'granted') return;
    try {
      const reg = await navigator.serviceWorker.register('/sw.js'); await navigator.serviceWorker.ready;
      const { key } = await api('/push/key');
      let sub = await reg.pushManager.getSubscription();
      if (sub && localStorage.n_vk !== key) { await sub.unsubscribe(); sub = null; }   // clés du serveur changées
      if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64(key) });
      localStorage.n_vk = key;
      await api('/push/subscribe', 'POST', sub.toJSON());   // rattache cet appareil au compte connecté
    } catch (e) { console.warn('push', e); }
  }

  // ----- Interface : cloche (son/vibration) + bandeau d'activation -----
  function bell() {
    const w = document.getElementById('who');
    if (!w || document.getElementById('bell')) return;
    const b = document.createElement('button'); b.id = 'bell';
    b.style.cssText = 'background:transparent;color:#fff;border:1px solid rgba(255,255,255,.4);margin-right:8px;padding:4px 10px';
    const paint = () => { b.textContent = muted() ? '🔕' : '🔔'; b.title = muted() ? 'Son et vibration désactivés' : 'Son et vibration activés'; b.setAttribute('aria-label', b.title); };
    b.onclick = () => { localStorage[MUTE] = muted() ? '' : '1'; paint(); if (!muted()) { unlock(); setTimeout(() => { beep(1); vibrate(false); }, 60); } };
    paint(); w.prepend(b);
  }
  function banner() {
    document.getElementById('nbar')?.remove();
    if (sessionStorage.n_later === '1') return;
    let msg, ask = false;
    if (ios && !standalone) msg = 'Sur iPhone, pour être prévenu application fermée : touchez Partager, puis « Sur l’écran d’accueil », et ouvrez Danané Go depuis cette icône.';
    else if (pushOK() && Notification.permission === 'default') { msg = 'Activez les notifications pour être prévenu, avec un son, même quand l’application est fermée.'; ask = true; }
    else return;
    const d = document.createElement('div'); d.id = 'nbar';
    d.innerHTML = `<span>🔔 ${msg}</span><div>${ask ? '<button id="non">Activer</button>' : ''}<button id="nlater" class="g">Plus tard</button></div>`;
    document.querySelector('header').after(d);
    document.getElementById('nlater').onclick = () => { sessionStorage.n_later = '1'; d.remove(); };
    if (ask) document.getElementById('non').onclick = async () => {
      unlock(); d.remove();
      if (await Notification.requestPermission() === 'granted') { await subscribe(); toast('Notifications activées ✓'); }
    };
  }

  function start() {
    if (ROLE == 'partner') return;
    bell(); banner();
    if (started) return;
    started = true; unlock(); subscribe();
    timer = setInterval(poll, EVERY); poll();
  }
  function stop() {   // à la déconnexion : cet appareil ne reçoit plus les alertes de ce compte
    const t = token;
    started = false; clearInterval(timer); prev = null; alerted = {};
    document.getElementById('bell')?.remove(); document.getElementById('nbar')?.remove();
    if (!t || !pushOK()) return;
    navigator.serviceWorker.getRegistration('/').then(r => r && r.pushManager.getSubscription())
      .then(s => s && fetch('/api/push/unsubscribe', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + t }, body: JSON.stringify({ endpoint: s.endpoint }) }))
      .catch(() => {});
  }
  return { start, stop, ring, subscribe };
})();
