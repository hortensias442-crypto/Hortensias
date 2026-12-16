// Danané Go — compte : changer de mot de passe, connexion par QR code, animation de vérification de code, mes appareils connectés,
// mode sombre, QR de prise en charge de la course (repris de NVD).
// Chargé par les 4 pages après le bloc commun (api, esc, $, token, KEY, ROLE, me, start, authView).
//  · verifierCodeAvecAnimation(appel) : anneau qui tourne, puis ✓ (code bon) ou tremblement rouge (code refusé).
//  · Account.menu()    : « Mon compte » (changer de mot de passe, connecter un autre appareil).
//  · Account.qrShow()  : depuis la page de connexion, affiche un QR à scanner avec un appareil déjà connecté.
const Account = (() => {
  const css = document.createElement('style');
  css.textContent = `
.cv-overlay{position:fixed;inset:0;z-index:300;background:rgba(15,74,58,.55);display:flex;align-items:center;justify-content:center;opacity:0;transition:opacity .2s ease}
.cv-overlay.show{opacity:1}
.cv-card{background:var(--card);border-radius:20px;padding:32px 28px;display:flex;flex-direction:column;align-items:center;gap:14px;box-shadow:0 10px 40px rgba(0,0,0,.25);min-width:190px}
.cv-card.cv-shake{animation:cvShake .4s ease}
.cv-ring{position:relative;width:56px;height:56px;animation:cvSpin 1s linear infinite}
.cv-ring.cv-collapse{animation:cvSpin 1s linear infinite,cvCollapse .28s ease forwards}
.cv-dot{position:absolute;width:11px;height:11px;border-radius:50%;background:var(--forest);top:50%;left:50%;margin:-5.5px}
.cv-dot:nth-child(1){transform:translate(0,-22px)}.cv-dot:nth-child(2){transform:translate(22px,0);opacity:.75}
.cv-dot:nth-child(3){transform:translate(0,22px);opacity:.5}.cv-dot:nth-child(4){transform:translate(-22px,0);opacity:.75}
.cv-check{position:relative;width:56px;height:56px;border-radius:50%;background:var(--forest);color:#fff;font-size:26px;font-weight:700;display:none;align-items:center;justify-content:center;transform:scale(.4);opacity:0}
.cv-check.show{display:flex;animation:cvCheckPop .38s cubic-bezier(.34,1.56,.64,1) forwards}
.cv-spark{position:absolute;top:50%;left:50%;width:5px;height:5px;border-radius:50%;background:var(--taxi);animation:cvSpark .7s ease-out forwards}
.cv-label{font-size:14px;font-weight:600;color:var(--ink);text-align:center;margin:0}.cv-label.cv-ok{color:var(--forest)}.cv-label.cv-err{color:var(--red)}
@keyframes cvSpin{to{transform:rotate(360deg)}}
@keyframes cvCollapse{to{transform:scale(0);opacity:0}}
@keyframes cvCheckPop{0%{transform:scale(.4);opacity:0}60%{transform:scale(1.15);opacity:1}100%{transform:scale(1);opacity:1}}
@keyframes cvSpark{from{transform:translate(0,0) scale(1);opacity:1}to{transform:translate(var(--sx),var(--sy)) scale(0);opacity:0}}
@keyframes cvShake{10%,90%{transform:translateX(-1px)}20%,80%{transform:translateX(2px)}30%,50%,70%{transform:translateX(-4px)}40%,60%{transform:translateX(4px)}}
@media (prefers-reduced-motion:reduce){.cv-ring,.cv-ring.cv-collapse{animation:none}.cv-card.cv-shake{animation:none}.cv-spark{display:none}}
.code-boxes{display:flex;gap:8px;margin:0 0 6px}
.code-box{flex:1 1 0;min-width:0;max-width:52px;height:54px;padding:0;text-align:center;font-size:22px;font-weight:700;border:1.5px solid #cfcabb;border-radius:10px;background:#fff;color:var(--ink)}
.acm-qr{display:flex;justify-content:center;padding:14px;background:#fff;border:1px solid var(--line);border-radius:12px;min-height:232px;align-items:center}
.acm-qr img,.acm-qr canvas{max-width:100%;height:auto}
.acm video{width:100%;border-radius:12px;background:#000;max-height:60vh}
.acm .big{display:block;width:100%;text-align:left;margin:0 0 8px;padding:14px 16px}
.acm .areq{background:#fff;border:1px solid var(--line);border-radius:8px;padding:8px 10px;margin:8px 0;font-size:14px}`;
  document.head.append(css);

  // ---------------- Mode sombre : Auto (réglage du téléphone) / Clair / Sombre ----------------
  const TK = 'dg_theme';
  const darkCss = p => `${p}{--ink:#EDEBE4;--chalk:#0F1512;--card:#18211D;--line:#2C3932;--mute:#98A79F;--red:#EB6A4F;--forest:#1C6B54;color-scheme:dark}
${p} input,${p} select,${p} textarea,${p} .code-box{background:#0F1512;color:var(--ink);border-color:#3A4A42}
${p} button.g,${p} .tabs button{background:var(--card);color:var(--ink);border-color:#3A4A42}
${p} .tabs button.on{background:#EDEBE4;color:#16211C}
${p} a{color:#7BD9B3}${p} .ok{color:#7BD9B3}
${p} .tag{background:#213A30;color:#8FE0BE}${p} .tag.w{background:#3D3315;color:#F6C94C}${p} .tag.x{background:#4A2018;color:#F2917B}
${p} .chat,${p} .pwchat,${p} .areq{background:#0F1512;border-color:var(--line)}
${p} .msg,${p} .pwmsg{background:#25332C;color:var(--ink)}${p} .msg.me,${p} .pwmsg.me{background:var(--taxi);color:#16211C}
${p} .modal{background:rgba(0,0,0,.75)}${p} .av{background:#2C3932}`;
  const themeStyle = document.createElement('style');
  themeStyle.textContent = darkCss(':root[data-theme=dark]') + '\n@media (prefers-color-scheme:dark){' + darkCss(':root:not([data-theme=light])') + '}';
  document.head.append(themeStyle);
  const getTheme = () => { try { return localStorage[TK] || 'auto'; } catch { return 'auto'; } };
  function applyTheme() { const t = getTheme(); if (t == 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t; }
  function setTheme(t) { try { localStorage[TK] = t; } catch {} applyTheme(); menu(); }
  applyTheme();

  // ---------------- Animation de vérification de code ----------------
  const wait = ms => new Promise(r => setTimeout(r, ms));
  function cvOverlay() {
    const el = document.createElement('div'); el.className = 'cv-overlay'; el.setAttribute('role', 'status'); el.setAttribute('aria-live', 'polite');
    el.innerHTML = `<div class="cv-card"><div class="cv-ring"><span class="cv-dot"></span><span class="cv-dot"></span><span class="cv-dot"></span><span class="cv-dot"></span></div><div class="cv-check"></div><p class="cv-label">Vérification du code…</p></div>`;
    document.body.appendChild(el); requestAnimationFrame(() => el.classList.add('show')); return el;
  }
  function sparks(n) {
    let h = '';
    for (let i = 0; i < n; i++) {
      const a = Math.PI * 2 * i / n + (Math.random() * .5 - .25), d = 28 + Math.random() * 20;
      h += `<span class="cv-spark" style="--sx:${(Math.cos(a) * d).toFixed(1)}px;--sy:${(Math.sin(a) * d).toFixed(1)}px;animation-delay:${(Math.random() * 75) | 0}ms"></span>`;
    }
    return h;
  }
  function cvFinish(el, ok) {
    const ring = el.querySelector('.cv-ring'), check = el.querySelector('.cv-check'), label = el.querySelector('.cv-label');
    if (ok) {
      ring.classList.add('cv-collapse');
      setTimeout(() => { ring.style.display = 'none'; check.innerHTML = '✓' + sparks(8); check.classList.add('show'); label.textContent = 'Code vérifié'; label.classList.add('cv-ok'); }, 140);
    } else {
      label.textContent = 'Code incorrect'; label.classList.add('cv-err'); el.querySelector('.cv-card').classList.add('cv-shake');
    }
    setTimeout(() => { el.classList.remove('show'); setTimeout(() => el.remove(), 250); }, ok ? 525 : 450);
  }
  // Enveloppe l'appel réel : l'animation dure au moins 1,15 s, puis l'appel est rendu tel quel (résultat ou erreur) à celui qui l'a lancé.
  window.verifierCodeAvecAnimation = async function (apiCall) {
    const el = cvOverlay(), t0 = Date.now(), MIN = 1150;
    try {
      const r = await apiCall(); await wait(MIN - (Date.now() - t0)); cvFinish(el, true); await wait(275); return r;
    } catch (e) {
      await wait(MIN - (Date.now() - t0)); cvFinish(el, false); await wait(275); throw e;
    }
  };

  // ---------------- Cases pour le code à 6 chiffres ----------------
  function boxes(id) {
    let b = ''; for (let i = 0; i < 6; i++) b += `<input type="text" inputmode="numeric" pattern="[0-9]*" maxlength="1" class="code-box" aria-label="Chiffre ${i + 1}" autocomplete="${i ? 'off' : 'one-time-code'}">`;
    return `<div class="code-boxes" id="${id}_b">${b}</div><input type="hidden" id="${id}">`;
  }
  function wire(id) {
    const wrap = document.getElementById(id + '_b'), hid = document.getElementById(id); if (!wrap || !hid) return;
    const bs = [...wrap.querySelectorAll('.code-box')], sync = () => { hid.value = bs.map(b => b.value).join(''); };
    bs.forEach((b, i) => {
      b.addEventListener('input', () => { b.value = b.value.replace(/\D/g, '').slice(-1); sync(); if (b.value && bs[i + 1]) bs[i + 1].focus(); });
      b.addEventListener('keydown', e => { if (e.key === 'Backspace' && !b.value && bs[i - 1]) bs[i - 1].focus(); else if (e.key === 'Enter') pwSubmit(); });
      b.addEventListener('paste', e => {
        e.preventDefault(); const p = ((e.clipboardData || window.clipboardData).getData('text') || '').replace(/\D/g, ''); if (!p) return;
        bs.forEach((x, j) => { x.value = p[j] || ''; }); sync(); bs[Math.min(p.length, 5)].focus();
      });
    });
  }
  function fill(id, code) {
    const hid = document.getElementById(id), bs = document.querySelectorAll('#' + id + '_b .code-box'); if (!hid) return;
    [...code].forEach((c, i) => { if (bs[i]) bs[i].value = c; }); hid.value = code;
  }

  // ---------------- Fenêtre ----------------
  let cleanup = null;
  function close() { if (cleanup) { try { cleanup(); } catch {} cleanup = null; } document.getElementById('acm')?.remove(); }
  function modal(html, onClose) {
    close(); cleanup = onClose || null;
    const m = document.createElement('div'); m.className = 'modal acm'; m.id = 'acm'; m.setAttribute('role', 'dialog'); m.setAttribute('aria-modal', 'true');
    m.innerHTML = `<div>${html}</div>`; m.addEventListener('mousedown', e => { if (e.target === m) close(); });
    document.body.appendChild(m); return m;
  }
  const closeBtn = '<p style="margin:14px 0 0"><button class="g" onclick="Account.close()">Fermer</button></p>';
  const loadScript = src => new Promise((ok, ko) => {
    const s = document.createElement('script'); s.src = src; s.onload = ok; s.onerror = () => ko(new Error('Chargement impossible. Vérifiez votre connexion et réessayez.')); document.head.append(s);
  });

  function menu() {
    modal(`<h3>Mon compte</h3><p class="mute">${esc(me ? me.name : '')}</p>
    <button class="big g" onclick="Account.pwView('current')">🔑 Changer mon mot de passe</button>
    <button class="big g" onclick="Account.scan()">📷 Connecter un autre appareil (scanner un QR code)</button>
    <button class="big g" onclick="Account.devices()">📱 Mes appareils connectés</button>
    <label>Apparence</label><div class="tabs">${[['auto', 'Auto'], ['light', 'Clair'], ['dark', '🌙 Sombre']].map(([k, n]) => `<button class="${getTheme() == k ? 'on' : ''}" onclick="Account.setTheme('${k}')">${n}</button>`).join('')}</div>${closeBtn}`);
  }

  // ---------------- Changer mon mot de passe ----------------
  let mode = 'current', req = null, reqTimer = null;
  function stopReq() { clearInterval(reqTimer); reqTimer = null; }
  function pwView(m) {
    mode = ROLE == 'admin' ? 'current' : (m || mode);
    const first = !document.getElementById('anw');
    const keep = { nw: first ? '' : $('#anw').value, nw2: first ? '' : $('#anw2').value };
    modal(`<h3>Changer mon mot de passe</h3>
    ${ROLE == 'admin' ? '' : `<div class="tabs"><button class="${mode == 'current' ? 'on' : ''}" onclick="Account.pwView('current')">Mot de passe actuel</button><button class="${mode == 'code' ? 'on' : ''}" onclick="Account.pwView('code')">Code temporaire</button></div>`}
    ${mode == 'current' ? `<label>Mot de passe actuel</label><input id="apw" type="password" autocomplete="current-password">` : `
      <label>Code temporaire (6 chiffres)</label>${boxes('apcode')}
      <p class="mute">Ce code change toutes les 5 minutes. L’administration vous l’envoie ; vous pouvez aussi le lui demander ici.</p>
      <button class="g sm" id="areqb" onclick="Account.askCode()">Demander le code à l’administration</button><div class="areq" id="areq" hidden></div>`}
    <label>Nouveau mot de passe (6 caractères minimum)</label><input id="anw" type="password" autocomplete="new-password" value="${esc(keep.nw)}">
    <label>Confirmer le nouveau mot de passe</label><input id="anw2" type="password" autocomplete="new-password" value="${esc(keep.nw2)}" onkeydown="if(event.key=='Enter')Account.pwSubmit()">
    <div class="err" id="aerr" role="alert"></div>
    <div class="row"><button onclick="Account.pwSubmit()">Modifier le mot de passe</button><button class="g" onclick="Account.close()">Annuler</button></div>`, stopReq);
    if (mode == 'code') wire('apcode');
    else setTimeout(() => $('#apw') && $('#apw').focus(), 50);
    if (mode == 'code' && req) { showReq(); poll(); startPoll(); }
  }
  // Demande du code à l'administration : même messagerie que « Mot de passe oublié », sans quitter la fenêtre. Le code reçu remplit les cases tout seul.
  const BASE = '/api/support/mot-de-passe-oublie';
  async function raw(path, m, b, tok) {
    const r = await fetch(path, { method: m, headers: { 'Content-Type': 'application/json', 'X-Pw-Token': tok || '' }, body: b ? JSON.stringify(b) : undefined });
    const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || 'Erreur'); return j;
  }
  async function askCode() {
    const e = $('#aerr'); e.textContent = '';
    try {
      const j = await raw(BASE + '/demarrer', 'POST', { phone: me.phone, message: 'Bonjour, je suis connecté et je souhaite changer mon mot de passe. Pouvez-vous m’envoyer mon code temporaire ?' });
      req = { id: j.id, token: j.token, msgs: [] }; showReq(); startPoll(); poll();
    } catch (x) { e.textContent = x.message; }
  }
  function showReq() {
    const b = $('#areqb'), a = $('#areq'); if (!a) return; if (b) b.hidden = true; a.hidden = false;
    const last = req && req.msgs.filter(m => !m.mine).pop();
    a.innerHTML = last ? `<b>Administration :</b> ${esc(last.body)}` : 'Demande envoyée. La réponse de l’administration s’affichera ici, le code sera saisi automatiquement.';
  }
  function startPoll() { stopReq(); reqTimer = setInterval(poll, 4000); }
  async function poll() {
    if (!req || !document.getElementById('apcode')) return stopReq();
    try {
      const j = await raw(`${BASE}/${req.id}/messages`, 'GET', null, req.token); req.msgs = j.messages; showReq();
      const hit = [...j.messages].reverse().find(m => !m.mine && /code[^0-9]*[0-9]{6}/i.test(m.body));
      if (hit && !$('#apcode').value) fill('apcode', hit.body.match(/code[^0-9]*([0-9]{6})/i)[1]);
    } catch { stopReq(); req = null; }
  }
  async function pwSubmit() {
    const e = $('#aerr'); if (!e) return; e.textContent = '';
    try {
      const nw = $('#anw').value; if (nw.length < 6) throw new Error('Mot de passe : 6 caractères minimum');
      if (nw !== $('#anw2').value) throw new Error('Les deux mots de passe sont différents');
      const b = { new: nw };
      if (mode == 'current') { b.current = $('#apw').value; if (!b.current) throw new Error('Saisissez votre mot de passe actuel'); }
      else { b.code = $('#apcode').value; if (!/^\d{6}$/.test(b.code)) throw new Error('Le code contient exactement 6 chiffres'); }
      const call = () => api('/profil/mot-de-passe', 'POST', b);
      const j = mode == 'code' ? await verifierCodeAvecAnimation(call) : await call();   // l'animation accompagne la vérification du code temporaire
      token = j.token; localStorage[KEY] = token;   // cet appareil reste connecté, les autres sont déconnectés
      if (typeof Notif !== 'undefined' && ROLE != 'partner') Notif.subscribe();   // ré-abonne cet appareil aux alertes (les autres abonnements ont été retirés)
      req = null; modal(`<h3>Mot de passe modifié ✓</h3><p class="ok">Vos autres appareils ont été déconnectés.</p>${closeBtn}`);
    } catch (x) { e.textContent = x.message; }
  }

  // ---------------- Connexion par QR code : côté appareil à connecter ----------------
  const QR_PREFIX = 'DGQR:';
  let qrTimer = null;
  const qrStop = () => { clearInterval(qrTimer); qrTimer = null; };
  async function qrShow() {
    modal(`<h3>Connexion par QR code</h3>
    <p class="mute">Sur un appareil déjà connecté à votre compte, ouvrez <b>Mon compte → Connecter un autre appareil</b> et scannez ce code.</p>
    <div class="acm-qr" id="aqr" aria-label="QR code de connexion"></div><p class="mute" id="aqs" role="status" style="text-align:center">Génération du code…</p>${closeBtn}`, qrStop);
    const st = t => { const el = $('#aqs'); if (el) el.textContent = t; };
    try {
      await (window.QRCode ? 0 : loadScript('/qrcode.min.js'));
      const r = await fetch('/api/auth/qr/creer', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role: ROLE }) });
      const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || 'Erreur');
      const box = $('#aqr'); if (!box) return; box.innerHTML = '';
      new QRCode(box, { text: QR_PREFIX + j.code, width: 208, height: 208, correctLevel: QRCode.CorrectLevel.M });
      const end = Date.now() + j.expires_in * 1000, again = '<br><button class="sm" style="margin-top:8px" onclick="Account.qrShow()">Nouveau code</button>';
      const expired = () => { qrStop(); const el = $('#aqs'); if (el) el.innerHTML = 'Code expiré.' + again; };
      let busy = false;
      qrTimer = setInterval(async () => {
        const left = Math.round((end - Date.now()) / 1000); if (left <= 0) return expired();
        st('En attente du scan… (' + left + ' s)'); if (busy) return; busy = true;
        try {
          const s = await (await fetch('/api/auth/qr/statut/' + encodeURIComponent(j.code), { headers: { 'X-Qr-Secret': j.secret } })).json();
          if (s.status == 'confirmed') { qrStop(); token = s.token; localStorage[KEY] = token; close(); start(); }
          else if (s.status == 'expired') expired();
        } catch {} busy = false;
      }, 2000);
      st('En attente du scan…');
    } catch (x) { st(x.message); }
  }

  // ---------------- Connexion par QR code : côté appareil déjà connecté (scanner) ----------------
  let stream = null, raf = null;
  function scanStop() { if (raf) cancelAnimationFrame(raf); raf = null; if (stream) stream.getTracks().forEach(t => t.stop()); stream = null; }
  async function scanner(opt) {
    modal(`<h3>${opt.title}</h3><p class="mute">${opt.intro}</p>
    <video id="asv" playsinline muted></video><canvas id="asc" hidden></canvas><p class="mute" id="ass" role="status" style="text-align:center">Ouverture de la caméra…</p>${closeBtn}`, scanStop);
    const st = t => { const el = $('#ass'); if (el) el.textContent = t; };
    try {
      await Promise.all([window.jsQR ? 0 : loadScript('/jsqr.min.js'), (async () => { stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } }); })()]);
      const v = $('#asv'); if (!v) return scanStop(); v.srcObject = stream; await v.play(); st('Visez le QR code…');
      const c = $('#asc'), x = c.getContext('2d', { willReadFrequently: true });
      const tick = () => {
        if (!stream) return;
        if (v.readyState === v.HAVE_ENOUGH_DATA && v.videoWidth) {
          c.width = v.videoWidth; c.height = v.videoHeight; x.drawImage(v, 0, 0, c.width, c.height);
          const im = x.getImageData(0, 0, c.width, c.height), r = jsQR(im.data, im.width, im.height);
          if (r && r.data) {
            if (r.data.startsWith(opt.prefix)) { try { navigator.vibrate && navigator.vibrate(60); } catch {} if (opt.onCode(r.data.slice(opt.prefix.length))) return; }
            else st('Ce QR code n’est pas celui attendu ici.');
          }
        }
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    } catch (x) { st(x && x.name == 'NotAllowedError' ? 'Accès à la caméra refusé. Autorisez-le dans les réglages du navigateur.' : (x && x.message && !/^(Requested|Permission)/.test(x.message) ? x.message : 'Impossible d’ouvrir la caméra.')); }
  }
  const scan = () => scanner({ title: 'Connecter un autre appareil', prefix: QR_PREFIX,
    intro: `Scannez le QR code affiché sur la page de connexion de l’autre appareil (même espace : ${esc(META[ROLE][2])}).`,
    onCode: code => { if (/^[\w-]{10,64}$/.test(code)) { ask(code); return true; } } });

  // ---------------- QR de prise en charge / d'arrivée de la course ----------------
  async function drawQr(box, text) {
    await (window.QRCode ? 0 : loadScript('/qrcode.min.js')); box.innerHTML = '';
    new QRCode(box, { text, width: 208, height: 208, correctLevel: QRCode.CorrectLevel.M });
  }
  // Client : montre ce QR au taximètre. Le QR change tout seul quand la course passe à l'étape suivante.
  async function courseQr(id) {
    let t = null, last = '';
    modal(`<h3>Mon QR de course #${id}</h3><p class="mute" id="cqt">Chargement…</p><div class="acm-qr" id="cqr" aria-label="QR code de la course"></div>${closeBtn}`, () => clearInterval(t));
    const texts = { picked: 'Montrez ce code au taximètre pour confirmer qu’il vous a pris en charge.', done: 'Montrez ce code au taximètre pour confirmer votre arrivée.' };
    const load = async () => {
      const box = $('#cqr'); if (!box) return clearInterval(t);
      try {
        const j = await api(`/requests/${id}/qr`);
        if (j.code != last) { last = j.code; await drawQr(box, j.code); } $('#cqt').textContent = texts[j.step];
      } catch (x) { clearInterval(t); box.innerHTML = '<b class="ok">✓ Étape confirmée</b>'; $('#cqt').textContent = 'Plus de QR à présenter pour le moment.'; if (typeof refresh == 'function') refresh(); }
    };
    await load(); t = setInterval(load, 4000);
  }
  // Taximètre : scanne le QR du client pour passer à l'étape suivante.
  const scanCourse = id => scanner({ title: 'Scanner le QR du client', prefix: 'DGR:',
    intro: 'Demandez au client d’ouvrir « Mon QR » sur sa demande, puis visez son écran.',
    onCode: data => {
      scanStop(); const e = $('#ass'); if (e) e.textContent = 'Vérification…';
      api(`/requests/${id}/scan`, 'POST', { code: 'DGR:' + data }).then(j => {
        modal(`<h3>${j.status == 'picked' ? 'Client pris en charge ✓' : 'Course terminée ✓'}</h3>${closeBtn}`); if (typeof refresh == 'function') refresh();
      }).catch(x => modal(`<h3>QR refusé</h3><p class="err">${esc(x.message)}</p><div class="row"><button onclick="Account.scanCourse(${id})">Réessayer</button><button class="g" onclick="Account.close()">Fermer</button></div>`));
      return true;
    } });

  // ---------------- Mes appareils connectés ----------------
  const since = iso => { const m = Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000)); return m < 2 ? 'à l’instant' : m < 60 ? 'il y a ' + m + ' min' : m < 1440 ? 'il y a ' + Math.round(m / 60) + ' h' : 'il y a ' + Math.round(m / 1440) + ' j'; };
  async function devices() {
    modal(`<h3>Mes appareils connectés</h3><p class="mute">Les appareils où votre compte est ouvert. Déconnectez ceux que vous ne reconnaissez pas.</p><div id="adv">Chargement…</div><div class="err" id="aerr" role="alert"></div>${closeBtn}`);
    try {
      const l = await api('/devices'), box = $('#adv'); if (!box) return;
      box.innerHTML = l.map(d => `<div class="card"><div class="row"><b>${esc(d.label)}</b>${d.current ? '<span class="tag">Cet appareil</span>' : ''}</div>
        <div class="mute">Connecté ${new Date(d.created_at).toLocaleDateString('fr-FR')} · actif ${since(d.last_seen)}</div>
        ${d.current ? '' : `<button class="g sm" style="margin-top:8px" onclick="Account.revoke('${esc(d.id)}')">Déconnecter</button>`}</div>`).join('') || '<p class="mute">Aucun appareil enregistré.</p>';
      if (l.some(d => !d.current)) box.insertAdjacentHTML('beforeend', '<button class="r" onclick="Account.revokeOthers()">Déconnecter tous les autres appareils</button>');
    } catch (x) { const e = $('#aerr'); if (e) e.textContent = x.message; }
  }
  async function revoke(id) { try { await api(`/devices/${encodeURIComponent(id)}/revoke`, 'POST'); devices(); } catch (x) { const e = $('#aerr'); if (e) e.textContent = x.message; } }
  async function revokeOthers() {
    if (!confirm('Déconnecter tous les autres appareils ?')) return;
    try { await api('/devices/revoke-others', 'POST'); if (typeof Notif !== 'undefined' && ROLE != 'partner') Notif.subscribe(); devices(); } catch (x) { const e = $('#aerr'); if (e) e.textContent = x.message; }
  }

  // Confirmation avant de connecter : on n'autorise que l'appareil qu'on a soi-même sous les yeux.
  function ask(code) {
    scanStop();
    modal(`<h3>Connecter cet appareil ?</h3><p>Un autre appareil demande à se connecter à votre compte <b>${esc(me ? me.name : '')}</b>.</p>
    <p class="mute">Confirmez seulement si c’est bien vous qui venez d’afficher ce QR code. Sinon, annulez.</p><div class="err" id="aerr" role="alert"></div>
    <div class="row"><button onclick="Account.confirm('${esc(code)}')">Oui, connecter</button><button class="g" onclick="Account.close()">Annuler</button></div>`);
  }
  async function confirm(code) {
    try { await api('/auth/qr/confirmer', 'POST', { code }); modal(`<h3>Appareil connecté ✓</h3><p class="ok">L’autre appareil est maintenant connecté à votre compte.</p>${closeBtn}`); }
    catch (x) { const e = $('#aerr'); if (e) e.textContent = x.message; }
  }

  return { menu, pwView, pwSubmit, askCode, qrShow, scan, confirm, close, courseQr, scanCourse, devices, revoke, revokeOthers, setTheme };
})();
