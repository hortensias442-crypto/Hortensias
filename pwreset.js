// Danané Go — « Mot de passe oublié » (système repris de NVD).
// Chargé par les 4 pages après le bloc commun (api, esc, $, authView, checkTel, ROLE).
// Côté visiteur : PwReset.view() affiche la messagerie avec l'administration + la saisie du code et du nouveau mot de passe.
const PwReset = (() => {
  const K = 'pw_conv', BASE = '/api/support/mot-de-passe-oublie';
  let timer = null;

  const css = document.createElement('style');
  css.textContent = `.pwchat{max-height:42vh;min-height:90px;overflow:auto;background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px;display:flex;flex-direction:column;gap:6px;margin:8px 0}
.pwmsg{max-width:82%;padding:8px 12px;border-radius:12px;background:#E8EFEA;align-self:flex-start;overflow-wrap:anywhere;white-space:pre-wrap}.pwmsg.me{background:var(--taxi);align-self:flex-end}.pwmsg small{display:block;color:var(--mute);font-size:11px}
.pwcode{font-size:30px;font-weight:800;letter-spacing:6px;text-align:center}`;
  document.head.append(css);

  const load = () => { try { return JSON.parse(localStorage[K] || 'null'); } catch { return null; } };
  const stop = () => { clearInterval(timer); timer = null; };
  async function call(path, method = 'GET', b, tok) {
    const h = { 'Content-Type': 'application/json' }; if (tok) h['X-Pw-Token'] = tok;
    const r = await fetch(path, { method, headers: h, body: b ? JSON.stringify(b) : undefined });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || 'Erreur'); e.status = r.status; throw e; }
    return j;
  }
  const hm = iso => new Date(iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  const back = '<p><a href="#" onclick="PwReset.leave();return false">← Retour à la connexion</a></p>';

  function leave() { stop(); authView('login'); }

  function view() { stop(); const c = load(); c ? chat(c) : start(); }

  // Étape 1 : écrire à l'administration (ou saisir directement un code déjà reçu, par exemple par téléphone)
  function start() {
    $('#box').innerHTML = `<h3>Mot de passe oublié</h3>
    <p class="mute">Écrivez à l’administration. Elle vous enverra ici un code à 6 chiffres, valable quelques minutes, à saisir avec votre nouveau mot de passe.</p>
    <label>Votre numéro de téléphone</label><input id="pwphone" type="tel" inputmode="numeric" maxlength="10" data-k="tel" placeholder="10 chiffres" autocomplete="username">
    <label>Message (facultatif)</label><textarea id="pwtext" rows="2" maxlength="500" placeholder="Ex : j’ai changé de téléphone, je ne me souviens plus de mon mot de passe"></textarea>
    <div class="err" id="e"></div><button onclick="PwReset.begin()">Contacter l’administration</button>
    <p class="mute" style="margin-top:14px">Vous avez déjà un code ? <a href="#" onclick="PwReset.codeOnly();return false">Je saisis mon code</a></p>${back}`;
  }
  async function begin() {
    try {
      checkTel('pwphone'); const phone = $('#pwphone').value; $('#e').textContent = '';
      const j = await call(BASE + '/demarrer', 'POST', { phone, message: $('#pwtext').value });
      localStorage[K] = JSON.stringify({ id: j.id, token: j.token, phone }); view();
    } catch (e) { $('#e').textContent = e.message; }
  }

  // Étape 2 : conversation + formulaire du code
  function resetForm(phone) {
    return `<h3 style="margin-top:16px">J’ai reçu mon code</h3>
    ${phone ? '' : '<label>Votre numéro de téléphone</label><input id="rphone" type="tel" inputmode="numeric" maxlength="10" data-k="tel" placeholder="10 chiffres" autocomplete="username">'}
    <label>Code à 6 chiffres</label><input id="rcode" type="text" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="123456" oninput="this.value=this.value.replace(/\\D/g,'')">
    <label>Nouveau mot de passe (6 caractères minimum)</label><input id="rpw" type="password" autocomplete="new-password">
    <label>Confirmer le mot de passe</label><input id="rpw2" type="password" autocomplete="new-password">
    <div class="err" id="re"></div><button onclick="PwReset.submit(${phone ? "'" + phone + "'" : 'null'})">Changer mon mot de passe</button>`;
  }
  function codeOnly() {
    stop();
    $('#box').innerHTML = `<h3>Mot de passe oublié</h3><p class="mute">Saisissez le code reçu de l’administration (valable quelques minutes).</p>${resetForm(null)}
    <p class="mute" style="margin-top:14px">Pas de code ? <a href="#" onclick="PwReset.view();return false">Écrire à l’administration</a></p>${back}`;
  }
  function chat(c) {
    $('#box').innerHTML = `<h3>Mot de passe oublié</h3><p class="mute">Conversation avec l’administration · numéro ${esc(c.phone)}</p>
    <div class="pwchat" id="pwm" aria-live="polite">Chargement…</div>
    <div id="pwsend"><div class="row"><input id="pwin" maxlength="500" placeholder="Votre message…" onkeydown="if(event.key=='Enter')PwReset.say()"><button class="y" onclick="PwReset.say()">Envoyer</button></div><div class="err" id="e"></div></div>
    <div id="pwform">${resetForm(c.phone)}</div>
    <p class="mute" style="margin-top:14px"><a href="#" onclick="PwReset.fresh();return false">Faire une nouvelle demande ou changer de numéro</a></p>${back}`;
    refresh(c); timer = setInterval(() => refresh(c), 5000);
  }
  async function refresh(c) {
    const box = document.getElementById('pwm'); if (!box) return stop();
    try {
      const j = await call(`${BASE}/${c.id}/messages`, 'GET', null, c.token);
      const down = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
      box.innerHTML = j.messages.map(m => `<div class="pwmsg ${m.mine ? 'me' : ''}">${esc(m.body)}<small>${m.mine ? 'Vous' : 'Administration'} · ${hm(m.at)}</small></div>`).join('') || '<span class="mute">Aucun message.</span>';
      if (down) box.scrollTop = box.scrollHeight;
      const s = document.getElementById('pwsend'); if (s) s.style.display = j.status == 'open' ? '' : 'none';
      const ci = document.getElementById('rcode');   // le code envoyé par l’administration est proposé automatiquement
      if (ci && !ci.value) { const last = [...j.messages].reverse().find(m => !m.mine && /code[^0-9]*[0-9]{6}/i.test(m.body)); if (last) ci.value = last.body.match(/code[^0-9]*([0-9]{6})/i)[1]; }
    } catch (e) { if (e.status === 403) fresh(); }   // jeton invalide : on repart à zéro
  }
  async function say() {
    const c = load(), i = document.getElementById('pwin'), t = i.value.trim(); if (!c || !t) return;
    try { await call(`${BASE}/${c.id}/messages`, 'POST', { body: t }, c.token); i.value = ''; document.getElementById('e').textContent = ''; refresh(c); }
    catch (e) { document.getElementById('e').textContent = e.message; }
  }
  function fresh() { stop(); localStorage.removeItem(K); start(); }

  async function submit(phone) {
    const e = document.getElementById('re');
    try {
      if (!phone) { checkTel('rphone'); phone = $('#rphone').value; }
      const code = $('#rcode').value.trim(), pw = $('#rpw').value;
      if (!/^\d{6}$/.test(code)) throw new Error('Le code contient exactement 6 chiffres');
      if (pw.length < 6) throw new Error('Mot de passe : 6 caractères minimum');
      if (pw !== $('#rpw2').value) throw new Error('Les deux mots de passe sont différents');
      e.textContent = ''; await verifierCodeAvecAnimation(() => call('/api/auth/reset-password', 'POST', { phone, code, password: pw }));   // animation de vérification du code (comme NVD)
      stop(); localStorage.removeItem(K); authView('login');
      $('#box').insertAdjacentHTML('afterbegin', '<p class="ok">Mot de passe modifié ✓ Connectez-vous avec votre nouveau mot de passe.</p>'); $('#phone').value = phone;
    } catch (x) { e.textContent = x.message; }
  }
  return { view, leave, begin, codeOnly, say, fresh, submit };
})();
