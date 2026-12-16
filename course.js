// Danané Go — suivi du taxi, messagerie client ↔ taximètre, notation de la course et bouton SOS.
// Chargé par les pages client et taximètre, après notif.js (utilise api, esc, map, holdRefresh, refresh, ROLE du bloc commun).
(() => {
  const css = document.createElement('style');
  css.textContent = `.chat{max-height:42vh;min-height:90px;overflow:auto;background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px;display:flex;flex-direction:column;gap:6px}
.msg{max-width:82%;padding:8px 12px;border-radius:12px;background:#E8EFEA;align-self:flex-start;overflow-wrap:anywhere}.msg.me{background:var(--taxi);align-self:flex-end}.msg small{display:block;color:var(--mute);font-size:11px}
#sosfab{position:fixed;right:16px;bottom:16px;z-index:15;width:64px;height:64px;border-radius:50%;padding:0;background:var(--red);color:#fff;font-weight:800;font-size:17px;border:3px solid #fff;box-shadow:0 4px 16px rgba(0,0,0,.35)}
#sosbar{position:fixed;left:0;right:0;bottom:0;z-index:15;background:var(--red);color:#fff;padding:12px 16px;display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;font-weight:600}
body.hassos{padding-bottom:96px}.stars button{font-size:26px;flex:0 0 auto;padding:4px 10px;color:#B07A00}`;
  document.head.append(css);
})();

const ago = s => s < 60 ? s + ' s' : Math.round(s / 60) + ' min';
const hhmm = t => new Date(t).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
const stars = n => '★'.repeat(n) + '☆'.repeat(5 - n);

// ----- Fenêtre d'une course : suivi du taximètre (client) + messagerie -----
function openCourse(id) {
  holdRefresh = true; window.OPEN_CHAT = String(id);
  let timer = null, lastKey = '';
  const m = document.createElement('div'); m.className = 'modal';
  m.innerHTML = `<div><div class="row"><h2 style="margin:0">Course #${id}</h2><button class="g sm" id="cx">Fermer</button></div>
    ${ROLE == 'user' ? '<div class="card" id="trk" style="margin-top:12px">Chargement du suivi…</div>' : ''}
    <h3 style="margin-top:14px">Messages</h3><div class="chat" id="chat" aria-live="polite"></div>
    <div class="row" id="cin" style="margin-top:8px"><input id="cmsg" maxlength="500" placeholder="Votre message" autocomplete="off"><button class="y" id="csend">Envoyer</button></div><div class="err" id="cerr"></div></div>`;
  const close = () => { clearInterval(timer); m.remove(); holdRefresh = false; window.OPEN_CHAT = null; refresh(); };
  m.onclick = e => { if (e.target == m) close(); };
  document.body.append(m);
  m.querySelector('#cx').onclick = close;

  async function chat() {
    try {
      const j = await api(`/requests/${id}/messages`), box = m.querySelector('#chat'), last = j.messages[j.messages.length - 1];
      m.querySelector('#cin').style.display = j.open ? '' : 'none';   // course terminée : lecture seule
      const key = j.messages.length + ':' + (last ? last.id : 0);
      if (key !== lastKey) {
        const stick = !lastKey || box.scrollHeight - box.scrollTop - box.clientHeight < 40; lastKey = key;
        box.innerHTML = j.messages.map(x => `<div class="msg ${x.mine ? 'me' : ''}">${esc(x.body)}<small>${hhmm(x.at)}</small></div>`).join('') || '<span class="mute">Aucun message. Écrivez le premier.</span>';
        if (stick) box.scrollTop = box.scrollHeight;
      }
    } catch (e) { m.querySelector('#chat').textContent = e.message; }
  }
  async function track() {
    if (ROLE != 'user') return;
    const box = m.querySelector('#trk');
    try {
      const t = await api(`/requests/${id}/suivi`); let h;
      if (!t.driver) h = 'Aucun taximètre n’a encore été choisi.';
      else if (!t.live) h = ['done', 'cancelled'].includes(t.status) ? 'Course terminée.' : `<b>${esc(t.driver.name)}</b> a été choisi pour votre course. Vous pourrez le suivre dès qu’il sera parti.`;
      else {
        h = `<b>${esc(t.driver.name)}</b> est en route.`;
        if (t.pos) h += (t.km != null ? `<br>À environ <b>${t.km} km</b> de vous (à vol d’oiseau) · ≈ ${t.eta} min` : '')
          + `<br><span class="mute">Position mise à jour${t.pos.age == null ? '' : ' il y a ' + ago(t.pos.age)}</span><br>${map(t.pos.lat, t.pos.lng)}`;
        else h += '<br><span class="mute">Position GPS du taximètre indisponible pour le moment.</span>';
      }
      box.innerHTML = t.driver && t.driver.photo ? `<div class="who"><img class="av" src="${esc(t.driver.photo)}" alt=""><div>${h}</div></div>` : h;
    } catch (e) { box.textContent = e.message; }
  }
  async function send() {
    const i = m.querySelector('#cmsg'), t = i.value.trim(), err = m.querySelector('#cerr');
    if (!t) return; err.textContent = '';
    try { await api(`/requests/${id}/messages`, 'POST', { body: t }); i.value = ''; chat(); } catch (e) { err.textContent = e.message; }
  }
  m.querySelector('#csend').onclick = send;
  m.querySelector('#cmsg').onkeydown = e => { if (e.key == 'Enter') send(); };
  chat(); track(); timer = setInterval(() => { chat(); track(); }, 4000);
  m.querySelector('#cmsg').focus();
}

// ----- Notation de la course -----
function rateModal(id) {
  holdRefresh = true; let note = 0;
  const m = document.createElement('div'); m.className = 'modal';
  m.innerHTML = `<div><h2>Noter la course #${id}</h2><div class="row stars" id="stars" style="gap:2px">${[1, 2, 3, 4, 5].map(i => `<button class="g" data-n="${i}" aria-label="${i} sur 5">☆</button>`).join('')}</div>
    <label>Un commentaire ? (facultatif)</label><textarea id="rc" rows="3" maxlength="300"></textarea><div class="err" id="re"></div>
    <div class="row" style="margin-top:10px"><button id="rs">Envoyer ma note</button><button class="g" id="rx">Plus tard</button></div></div>`;
  const close = () => { m.remove(); holdRefresh = false; refresh(); };
  m.onclick = e => { if (e.target == m) close(); };
  document.body.append(m);
  m.querySelectorAll('#stars button').forEach(b => b.onclick = () => {
    note = +b.dataset.n; m.querySelectorAll('#stars button').forEach(x => x.textContent = +x.dataset.n <= note ? '★' : '☆');
  });
  m.querySelector('#rx').onclick = close;
  m.querySelector('#rs').onclick = async () => {
    if (!note) { m.querySelector('#re').textContent = 'Touchez une étoile pour noter de 1 à 5.'; return; }
    try { await api(`/requests/${id}/review`, 'POST', { note, comment: m.querySelector('#rc').value }); close(); }
    catch (e) { m.querySelector('#re').textContent = e.message; }
  };
}

// ----- Bouton SOS (client et taximètre) : prévient l'administrateur et partage la position en direct -----
const Sos = (() => {
  let cur = null, wid = null, last = 0, btn = null, bar = null, busy = false;
  const fix = () => new Promise(r => navigator.geolocation
    ? navigator.geolocation.getCurrentPosition(p => r({ lat: p.coords.latitude, lng: p.coords.longitude }), () => r(null), { enableHighAccuracy: true, timeout: 4000, maximumAge: 60000 })
    : r(null));
  function render() {
    if (btn) btn.remove(); if (bar) bar.remove(); btn = bar = null;
    if (cur) {
      bar = document.createElement('div'); bar.id = 'sosbar'; bar.setAttribute('role', 'alert');
      bar.innerHTML = '<span>🆘 Alerte SOS envoyée : l’administrateur reçoit votre position en direct.</span><button class="g">Terminer l’alerte</button>';
      bar.querySelector('button').onclick = end; document.body.append(bar);
    } else {
      btn = document.createElement('button'); btn.id = 'sosfab'; btn.textContent = 'SOS';
      btn.setAttribute('aria-label', 'Envoyer une alerte SOS à l’administrateur'); btn.onclick = trigger; document.body.append(btn);
    }
  }
  async function trigger() {
    if (busy || !confirm('Envoyer une alerte SOS à l’administrateur, avec votre position ?')) return;
    busy = true; btn.textContent = '…';
    try { const p = await fix(); cur = (await api('/sos', 'POST', p || {})).id; follow(); } catch (e) { alert(e.message); }
    busy = false; render();
  }
  function follow() {
    if (wid != null || !navigator.geolocation) return;
    wid = navigator.geolocation.watchPosition(p => {
      if (!cur || Date.now() - last < 8000) return; last = Date.now();
      api(`/sos/${cur}/position`, 'POST', { lat: p.coords.latitude, lng: p.coords.longitude }).then(j => { if (!j.active) reset(); }).catch(() => {});
    }, () => {}, { enableHighAccuracy: true });
  }
  function unfollow() { if (wid != null) navigator.geolocation.clearWatch(wid); wid = null; }
  function reset() { cur = null; unfollow(); render(); }
  async function end() { if (!cur) return; try { await api(`/sos/${cur}/cancel`, 'POST'); } catch {} reset(); }
  function start() {
    if (ROLE != 'user' && ROLE != 'driver') return;
    document.body.classList.add('hassos'); render();
    api('/sos/active').then(a => { if (a) { cur = a.id; follow(); render(); } }).catch(() => {});   // alerte déjà en cours : on la reprend
  }
  function stop() {   // à la déconnexion on garde l'alerte active côté serveur : la personne est peut-être en danger
    unfollow(); cur = null;
    if (btn) btn.remove(); if (bar) bar.remove(); btn = bar = null; document.body.classList.remove('hassos');
  }
  return { start, stop };
})();
