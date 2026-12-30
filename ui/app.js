/* Pilgrim Garage UI — vanilla JS, no external resources. */
const T = window.I18N.en;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const t = (path, fallback) => { let v = T; for (const k of path.split('.')) { if (v && k in v) v = v[k]; else return fallback || path; } return v; };

let state = null;
let saveState = null;
let fieldFilter = '';
let fieldGroup = 'all';
let fieldLimit = 400;
let screen = 'home';
let homeSig = '';
let editTab = 'skills';
let itemFilter = '';
let rowFilter = 'all';
let itemLimit = 300;
let weaponSourceIdx = null;
let weaponTargetId = null;
let busy = false;

const WEAPON_PRESETS = [
  {id: 'wpn_15hs_m_fpp_wisekatana_Rare', name: 'Wise Katana — Rare', label: 'Wise Katana (Rare)'},
  {id: 'wpn_15hs_m_fpp_wisekatana', name: 'Wise Katana — Ronin DLC', label: 'Wise Katana'},
  {id: 'wpn_15hs_b_fpp_redkatana', name: 'Red Katana', label: 'Red Katana'},
  {id: 'wpn_15hs_d_fpp_r6', name: '1.5H Sword — high-level r6', label: '1.5H Sword (r6)'},
  {id: 'wpn_2hs_i_fpp_r6', name: '2H Sword (r6)', label: '2H Sword (r6)'},
  {id: 'wpn_2hb_n_fpp_r6', name: '2H Blunt / Hammer (r6)', label: '2H Blunt (r6)'},
  {id: 'wpn_1hs_axe_p_fpp_r6_dukes', name: '1H Axe — Dukes (r6)', label: '1H Axe — Dukes'},
  {id: 'wpn_1hs_mach_s_fpp_r6_dukes', name: '1H Machete — Dukes (r6)', label: '1H Machete — Dukes'},
  {id: 'wpn_1hb_mace_b_fpp_r5_renegades', name: '1H Mace — Renegades (r5)', label: '1H Mace — Renegades'},
];

function weaponDisplayName(id) {
  const names = {
    'Melee_Fists': 'Fists (unarmed)',
    'wpn_15hs_m_fpp_wisekatana_Rare': 'Wise Katana (Rare)',
    'wpn_15hs_m_fpp_wisekatana': 'Wise Katana',
    'wpn_15hs_b_fpp_redkatana': 'Red Katana',
    'wpn_15hs_b_fpp_redkatana_Exotic': 'Red Katana (Exotic)',
    'wpn_15hs_m_fpp_wisekatana_Legendary': 'Wise Katana (Legendary)',
    'wpn_15hs_d_fpp_r6': '1.5H Sword (r6)',
    'wpn_15hs_d_fpp_r5': '1.5H Sword (r5)',
    'wpn_2hs_i_fpp_r6': '2H Sword (r6)',
    'wpn_2hs_i_Rare': '2H Sword (Rare)',
    'wpn_2hb_n_fpp_r6': '2H Blunt (r6)',
  };
  if (names[id]) return names[id];
  let t = String(id || '').replace(/^wpn_/, '').replace(/_fpp_/g, ' · ');
  t = t.replace(/_dukes$/i, ' — Dukes').replace(/_renegades$/i, ' — Renegades').replace(/_pk$/i, ' — PK');
  t = t.replace(/^1hs\b/i, '1H Slash').replace(/^1hb\b/i, '1H Blunt').replace(/^2hs\b/i, '2H Slash')
       .replace(/^2hb\b/i, '2H Blunt').replace(/^15hs\b/i, '1.5H Slash');
  t = t.replace(/_mach_/i, ' Machete ').replace(/_axe_/i, ' Axe ').replace(/_mace_/i, ' Mace ')
       .replace(/_ham_/i, ' Hammer ').replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
  return t;
}

function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add('hidden'), 4200);
}

async function api(path, opts = {}) {
  let res;
  try {
    res = await fetch(path, opts);
  } catch (e) {
    toast('Network error: ' + e.message);
    throw e;
  }
  const ct = res.headers.get('content-type') || '';
  let data = null;
  if (ct.includes('application/json')) data = await res.json();
  if (!res.ok) {
    const msg = (data && (data.message || data.error)) || ('HTTP ' + res.status + ' on ' + path);
    if (data && data.error) showGlobalError(data.error, msg);
    toast(msg);
    throw new Error(msg);
  }
  return data;
}
function postJSON(path, obj) {
  return api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(obj || {})});
}
function showGlobalError(code, msg) {
  const el = $('#global-error');
  el.textContent = (code ? code + ': ' : '') + msg;
  el.classList.remove('hidden');
  clearTimeout(showGlobalError._t);
  showGlobalError._t = setTimeout(() => el.classList.add('hidden'), 9000);
}

/* ---------------------------------------------------------------- navigation */
const SCREENS = [
  ['home', 'home'], ['connect', 'connect'], ['signin', 'signin'], ['pair', 'pair'],
  ['download', 'download'], ['edit', 'edit'], ['send', 'send'], ['library', 'library'], ['safety', 'safety']
];
const NAV_GROUPS = [
  {label: 'Workspace', items: [['home', '⌂'], ['connect', '◎'], ['signin', '⚿'], ['pair', '⇄']]},
  {label: 'Save flow', items: [['download', '⇣'], ['edit', '✎'], ['send', '⇡']]},
  {label: 'Library', items: [['library', '▤']]},
  {label: 'Info', items: [['safety', 'ⓘ']]}
];
const PAGE_META = {
  home: ['WORKSHOP', 'Home'],
  connect: ['SETUP', 'Connect to your console'],
  signin: ['SETUP', 'Sign in to GarlicSaves'],
  pair: ['SETUP', 'Pair with your PS5'],
  download: ['SAVE FLOW', 'Download your save'],
  edit: ['SAVE FLOW', 'Edit your save'],
  send: ['SAVE FLOW', 'Send your save back'],
  library: ['LIBRARY', 'Saved Saves'],
  safety: ['INFO', 'Safety / About']
};
function updateTopbar() {
  const m = PAGE_META[screen] || PAGE_META.home;
  const k = $('#page-kicker'), ti = $('#page-title');
  if (k) k.textContent = m[0];
  if (ti) ti.textContent = m[1];
}
function renderNav() {
  const nav = $('#nav');
  if (!nav) return;
  const done = new Set();
  if (state) {
    if (state.signedIn) done.add('signin');
    if (state.paired) done.add('pair');
    if (state.open || state.stage === 'downloaded') done.add('download');
    if (state.open) done.add('edit');
    if (state.open && state.open.changes > 0) done.add('send');
  }
  nav.innerHTML = NAV_GROUPS.map(g =>
    `<div class="nav-group-label">${esc(g.label)}</div>` +
    g.items.map(([id, ico]) =>
      `<button role="tab" data-screen="${id}" class="${screen === id ? 'active' : ''} ${done.has(id) ? 'done' : ''}">
        <span class="nav-ico">${ico}</span><span>${esc(t('nav.' + id))}</span>
      </button>`).join('')).join('');
  $$('#nav button').forEach(b => b.onclick = () => go(b.dataset.screen));
}
function go(name) {
  screen = SCREENS.some(([id]) => id === name) ? name : 'home';
  $$('.screen').forEach(s => s.classList.add('hidden'));
  const el = $('#screen-' + screen);
  if (el) el.classList.remove('hidden');
  updateTopbar();
  renderNav();
  renderCurrent();
  if (screen === 'edit') loadSaveState();
  const main = $('#main');
  if (main) main.scrollTop = 0;
  window.scrollTo({top: 0});
}

/* ---------------------------------------------------------------- home */
function _openOrEditTarget() {
  if (state && state.open) return {label: 'Continue editing', screen: 'edit'};
  if (state && state.signedIn && state.paired) return {label: 'Download from PS5', screen: 'download'};
  if (state && state.signedIn && !state.paired) return {label: 'Connect & pair PS5', screen: 'connect'};
  return {label: 'Sign in to GarlicSaves', screen: 'signin'};
}
function renderHome() {
  const box = $('#home-body');
  if (!box || !state) return;
  const lib = (state.library || []).slice().sort((a, b) => String(b.createdAt || '').localeCompare(String(a.createdAt || '')));
  const open = state.open;
  const con = state.console;
  const d = state.download || {};
  const send = state.send || {};
  const sig = JSON.stringify([
    state.signedIn, state.username, state.paired, con && [con.name, con.host, con.firmwareDisplay],
    open && [open.sessionId, open.gameName, open.changes, open.source], d.running, d.stage, d.needPower, d.message,
    send.stage, state.stage, lib.slice(0, 4).map(e => [e.id, e.createdAt, e.sentAt, e.edited, e.downloadNumber, e.changes && e.changes.length])
  ]);
  if (sig === homeSig) return;
  homeSig = sig;

  const primary = _openOrEditTarget();
  let heroTitle = 'Your Dying Light save workshop';
  let heroText = 'Download a save from your PS5, open a PC save, make precise edits, and send it back to your console. Untouched originals are always kept on this computer.';
  if (open) {
    heroTitle = `Editing ${open.gameName || 'your save'}`;
    heroText = `${open.changes || 0} change(s) saved · CRC ${open.crcOk ? 'OK' : 'mismatch'} · ${open.source === 'pc' ? 'PC file' : (open.source === 'ps4' ? 'PS4 USB save' : 'PS5 download')}. Continue editing or prepare the send-back.`;
  } else if (state.signedIn && state.paired) {
    heroTitle = `Ready for ${con ? (con.name || 'your PS5') : 'your PS5'}`;
    heroText = 'Your console is paired and GarlicSaves is signed in. Save your game, return to the PS5 home screen, then start a download.';
  } else if (state.signedIn) {
    heroTitle = 'Connect your PlayStation';
    heroText = 'Signed in to GarlicSaves. Search for your PS5 on the local network, or open a PC / PS4 USB save directly.';
  }
  const recent = lib.slice(0, 4);
  const journey = [
    ['signin', 'Sign in to GarlicSaves', !!state.signedIn, state.signedIn ? (state.username || 'signed in') : 'required for console decrypt/encrypt'],
    ['pair', 'Pair your console', !!state.paired, state.paired ? ((con && con.name) || 'paired') : 'one time per PS5'],
    ['download', 'Download or open a save', !!open, open ? (open.source || 'open') : 'PS5 Data Transfer, PS4 USB or PC .sav'],
    ['edit', 'Make your edits', !!(open && (open.changes || 0) > 0), open ? `${open.changes || 0} change(s)` : 'skills, progression, inventory'],
    ['send', 'Send back to console', !!(send.stage === 'sent' || (open && lib.some(e => e.id === open.sessionId && e.sentAt))), send.stage || 'prepare + PS5 transfer']
  ];
  const curIdx = journey.findIndex(j => !j[2]);
  const journeyHtml = journey.map(([scr, label, done, note], i) =>
    `<div class="journey-step ${done ? 'done' : (i === curIdx ? 'current' : '')}" data-go="${scr}">
      <span class="j-dot">${done ? '✓' : i + 1}</span>
      <span class="j-label">${esc(label)}</span>
      <span class="j-state">${esc(note)}</span>
    </div>`).join('');
  const recentHtml = recent.length ? `<div class="recent-list">${recent.map(e => {
    const title = `${e.gameName ? e.gameName + ' · ' : ''}${e.title || e.progressFile || 'Save'}${e.titleRegion ? ' (' + e.titleRegion + ')' : ''}`;
    const sub = `Download ${e.downloadNumber || 1}${e.isLatest === false ? ' (older)' : ''} · ${e.changes ? e.changes.length : 0} change(s)${e.sentAt ? ' · sent' : ''} · ${e.createdAt || ''}`;
    const badge = e.isLatest === false ? '<span class="badge warn">OLDER</span>' : (e.sentAt ? '<span class="badge ok">SENT</span>' : '<span class="badge">LATEST</span>');
    return `<div class="recent-item" data-load="${esc(e.id)}">
      <div class="r-main"><div class="r-title">${esc(title)}</div><div class="r-sub">${esc(sub)}</div></div>${badge}
    </div>`;
  }).join('')}</div>` : `<div class="empty-state">No saves yet. Download a PS5 save or open a PC .sav to begin.</div>`;

  box.innerHTML = `
    <div class="home-hero">
      <div class="hero-kicker">${esc(state.signedIn ? ('GARLICSAVES · ' + (state.username || 'SIGNED IN')) : 'RETAIL PS5 · PS4 · PC')}</div>
      <h2>${esc(heroTitle)}</h2>
      <p>${esc(heroText)}</p>
      <div class="hero-actions">
        <button class="primary" id="home-primary" data-go="${primary.screen}">${esc(primary.label)}</button>
        <button id="home-open-pc">Open PC .sav</button>
        <button data-go="library">Saved Saves</button>
        ${open ? `<button data-go="send">Send back</button>` : ''}
      </div>
      <div class="hero-meta">
        <span class="badge ${state.signedIn ? 'ok' : ''}">GarlicSaves: ${esc(state.signedIn ? (state.username || 'signed in') : 'not signed in')}</span>
        <span class="badge ${state.paired ? 'ok' : (con ? 'warn' : '')}">${esc(con ? ((con.name || 'PS5') + ' · ' + (con.firmwareDisplay || '?')) : 'No console selected')}${state.paired ? ' · paired' : ''}</span>
        ${d.running ? `<span class="badge warn">Download: ${esc(d.stage || 'running')}</span>` : ''}
        ${open ? `<span class="badge ${open.crcOk ? 'ok' : 'bad'}">CRC ${open.crcOk ? 'OK' : 'MISMATCH'}</span>` : ''}
      </div>
    </div>
    <div class="home-grid">
      <div>
        <div class="panel">
          <div class="panel-head"><h3>Quick actions</h3></div>
          <div class="quick-grid">
            <button class="quick-card" data-go="connect"><span class="q-ico">◎</span><b>Connect console</b><span>Search local network for PS5</span></button>
            <button class="quick-card" data-go="download"><span class="q-ico">⇣</span><b>Download save</b><span>PS5 Data Transfer</span></button>
            <button class="quick-card" id="home-quick-pc"><span class="q-ico">▤</span><b>Open PC .sav</b><span>Offline editor for all 3 games</span></button>
            <button class="quick-card" data-go="connect" data-scroll="ps4-panel"><span class="q-ico">⇄</span><b>PS4 USB import</b><span>Save + .bin encrypted pair</span></button>
            <button class="quick-card" data-go="library"><span class="q-ico">▤</span><b>Saved Saves</b><span>Versions, edits and originals</span></button>
            <button class="quick-card" data-go="safety"><span class="q-ico">ⓘ</span><b>Safety / About</b><span>Network use and credits</span></button>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h3>Your workflow</h3><span class="muted">${state.signedIn && state.paired ? 'Console ready' : 'Guided setup'}</span></div>
          <div class="journey">${journeyHtml}</div>
        </div>
      </div>
      <div>
        <div class="panel">
          <div class="panel-head"><h3>Console</h3><span class="badge ${state.paired ? 'ok' : ''}">${state.paired ? 'PAIRED' : 'NOT PAIRED'}</span></div>
          ${con ? `<div><b>${esc(con.name || 'PS5')}</b></div><div class="muted">${esc(con.host || '')} · firmware ${esc(con.firmwareDisplay || '?')}</div>` : '<div class="muted">No console selected yet.</div>'}
          <div class="row"><button class="small" data-go="connect">Manage connection</button><button class="small" data-go="pair">Pairing</button></div>
        </div>
        <div class="panel">
          <div class="panel-head"><h3>Recent saves</h3><button class="small" data-go="library">View all</button></div>
          ${recentHtml}
        </div>
      </div>
    </div>`;
  $$('#home-body [data-go]').forEach(el => el.onclick = () => {
    const target = el.dataset.go;
    go(target);
    if (el.dataset.scroll) setTimeout(() => { const t = $('#' + el.dataset.scroll); if (t) t.scrollIntoView({behavior: 'smooth', block: 'start'}); }, 60);
  });
  const opc = $('#home-open-pc'), qpc = $('#home-quick-pc');
  [opc, qpc].filter(Boolean).forEach(b => b.onclick = () => { const f = $('#file-pc'); if (f) f.click(); });
  $$('#home-body .recent-item[data-load]').forEach(el => el.onclick = async () => {
    try { state = await postJSON('/api/library/load', {id: el.dataset.load}); go('edit'); } catch (e) {}
  });
}

function renderCurrent() {
  if (!state) return;
  updateTopbar();
  $('#pill-signin').textContent = state.signedIn ? ('GarlicSaves: ' + (state.username || 'signed in')) : 'GarlicSaves: not signed in';
  $('#pill-signin').className = 'pill ' + (state.signedIn ? 'ok' : '');
  const con = state.console;
  $('#pill-console').textContent = con ? ((con.name || 'PS5') + ' · ' + (con.firmwareDisplay || '?') + (state.paired ? ' · paired' : ' · unpaired')) : 'No PS5 selected';
  $('#pill-console').className = 'pill ' + (state.paired ? 'ok' : (con ? 'warn' : ''));
  const fw = $('#firmware-warning');
  if (state.firmwareWarning) { fw.textContent = state.firmwareWarning; fw.classList.remove('hidden'); }
  else fw.classList.add('hidden');
  $('#credits').textContent = state.credits || '';
  const err = state.error;
  if (err && err.message && !$('#global-error').textContent.includes(err.message)) {
    $('#global-error').textContent = (err.code ? err.code + ': ' : '') + err.message;
    $('#global-error').classList.remove('hidden');
  }
  if (screen === 'home') renderHome();
  else if (screen === 'connect') renderConnect();
  else if (screen === 'signin') renderSignin();
  else if (screen === 'pair') renderPair();
  else if (screen === 'download') renderDownload();
  else if (screen === 'edit') renderEditMetaOnly();
  else if (screen === 'send') renderSend();
  else if (screen === 'library') renderLibrary();
  else if (screen === 'safety') renderSafety();
}

/* ---------------------------------------------------------------- connect */
function renderPs4Status() {
  const el = $('#ps4-status');
  if (!el) return;
  const ps = state.ps4 || {};
  let html = '';
  if (ps.running) html += `<div class="callout">${esc(ps.message || 'Working…')}</div>`;
  else if (ps.stage === 'done') html += `<div class="callout ok">${esc(ps.message || 'PS4 save ready.')}</div>`;
  else if (ps.error) html += `<div class="callout danger">${esc(ps.error)}</div>`;
  el.innerHTML = html;
}
function renderConnect() {
  renderPs4Status();
  const box = $('#consoles');
  const cs = $('#connect-status');
  if (cs) cs.textContent = state.message || '';
  const list = state.consoles || [];
  if (!list.length) {
    box.innerHTML = `<p class="muted">${esc(t('connect.empty'))}</p>`;
    return;
  }
  box.innerHTML = list.map(c => {
    const sel = state.console && state.console.host === c.host;
    return `<div class="card ${sel ? 'selected' : ''}">
      <h3>${esc(c.name || 'PS5')}</h3>
      <div class="kv">${esc(c.host)}</div>
      <div class="kv">${esc(t('connect.firmware'))}: <b>${esc(c.firmwareDisplay || '?')}</b>
        ${c.badSend ? `<span class="badge warn">send-back caveat</span>` : ''}</div>
      <div class="kv">${c.paired ? `<span class="badge ok">${esc(t('connect.paired'))}</span>` : `<span class="badge">${esc(t('connect.unpaired'))}</span>`}</div>
      <div class="actions"><button class="primary small" data-host="${esc(c.host)}">${esc(t('connect.select'))}</button></div>
    </div>`;
  }).join('');
  $$('#consoles button[data-host]').forEach(b => b.onclick = async () => {
    try {
      state = await postJSON('/api/select-console', {host: b.dataset.host});
      if (!state.signedIn) go('signin'); else go('pair');
    } catch (e) {}
  });
}

/* ---------------------------------------------------------------- signin */
function renderSignin() {
  const box = $('#signin-box');
  if (state.signedIn) {
    box.innerHTML = `<div class="callout ok">${esc(t('signin.signedIn'))} <b>${esc(state.username || 'unknown')}</b></div>
      <button id="btn-signout">${esc(t('signin.signOut'))}</button>`;
    $('#btn-signout').onclick = async () => {
      try { state = await postJSON('/api/signout', {}); toast('Signed out'); renderSignin(); } catch (e) {}
    };
    return;
  }
  const si = state.signin || {};
  const gs = state.garlicsaves || {};
  let html = '';
  if (si.status === 'waiting' && si.code) {
    html += `<div class="callout"><div>${esc(t('signin.code'))}</div>
      <h2 style="margin:.4rem 0;border:none;padding:0;letter-spacing:.12em">${esc(si.code)}</h2>
      <div><a href="${esc(si.link)}" target="_blank" rel="noopener">${esc(si.link)}</a></div>
      <p class="muted">${esc(t('signin.waiting'))}</p>
      <button id="btn-signin-cancel">${esc(t('common.cancel'))}</button></div>`;
  } else if (si.status === 'starting') {
    html += `<p>${esc(t('common.working'))}</p>`;
  } else {
    if (si.error) html += `<div class="callout danger">${esc(si.error)}</div>`;
    html += `<div class="row"><button id="btn-signin-start" class="primary">${esc(t('signin.start'))}</button>
      <button id="btn-gs-check">${esc(t('signin.check'))}</button></div>`;
  }
  if (gs.checkedAt) {
    if (gs.ok) html += `<div class="callout ok">${esc(t('signin.checkOk'))} ${gs.stats ? '<pre>' + esc(JSON.stringify(gs.stats, null, 2)) + '</pre>' : ''}</div>`;
    else html += `<div class="callout danger">${esc(t('signin.checkFail'))} ${esc(gs.message || '')}</div>`;
  }
  html += `<p class="muted">Open <a href="https://garlicsaves.com" target="_blank" rel="noopener">garlicsaves.com</a> to create or manage your GarlicSaves account. Never enter your PSN password or 2FA code here.</p>`;
  box.innerHTML = html;
  const bs = $('#btn-signin-start');
  if (bs) bs.onclick = async () => { try { state = await postJSON('/api/signin/start', {}); renderSignin(); } catch (e) {} };
  const bc = $('#btn-signin-cancel');
  if (bc) bc.onclick = async () => { try { state = await postJSON('/api/signin/cancel', {}); renderSignin(); } catch (e) {} };
  const gc = $('#btn-gs-check');
  if (gc) gc.onclick = async () => {
    gc.disabled = true; gc.textContent = t('signin.checking');
    try { state = await postJSON('/api/garlicsaves/check', {}); } catch (e) {}
    renderSignin();
  };
}

/* ---------------------------------------------------------------- pair */
function renderPair() {
  const c = state.console;
  const con = $('#pair-console');
  con.innerHTML = c ? `<b>${esc(c.name || 'PS5')}</b> · ${esc(c.host)} · ${esc(t('connect.firmware'))} ${esc(c.firmwareDisplay || '?')}
    ${state.paired ? '<span class="badge ok">Paired</span>' : '<span class="badge">Not paired</span>'}`
    : `<span class="muted">${esc(t('connect.empty'))}</span>`;
  const p = state.pairing || {};
  const st = $('#pair-status');
  let prereq = '';
  if (!state.signedIn) {
    prereq = `<div class="callout danger">${esc(t('pair.needSignIn'))}
      <div class="row"><button id="btn-pair-gosignin" class="primary small">${esc(t('pair.goSignIn'))}</button></div></div>`;
  } else {
    prereq = `<div class="callout ok">${esc(t('pair.signedInAs'))} <b>${esc(state.username || 'unknown')}</b></div>`;
  }
  st.innerHTML = prereq + `<b>${esc(p.running ? 'Pairing…' : (p.status === 'paired' ? 'Paired' : 'Not pairing'))}</b>
    <p>${esc(p.message || (state.paired ? 'This console is paired.' : 'Click Start pairing, then open Data Transfer on the PS5 and choose "Pilgrim Garage Pairing".'))}</p>
    ${p.error ? `<div class="callout danger">${esc(p.error)}</div>` : ''}`;
  const gs = $('#btn-pair-gosignin');
  if (gs) gs.onclick = () => go('signin');
  $('#btn-pair-start').disabled = !c || !state.signedIn || p.running;
  $('#btn-pair-forget').disabled = !state.paired || p.running;
  $('#btn-pair-start').onclick = async () => { try { state = await postJSON('/api/pair/start', {}); renderPair(); } catch (e) {} };
  $('#btn-pair-forget').onclick = async () => { try { state = await postJSON('/api/pair/forget', {}); renderPair(); } catch (e) {} };
}

/* ---------------------------------------------------------------- download */
function renderDownload() {
  $('#download-steps').innerHTML = t('download.steps').map(s => `<li>${esc(s)}</li>`).join('');
  const d = state.download || {};
  $('#btn-download-start').disabled = !state.paired || !state.signedIn || d.running;
  $('#btn-download-cancel').classList.toggle('hidden', !d.running);
  const st = $('#download-status');
  let html = '';
  if (d.needPower) html += `<div class="callout">${esc(t('download.needPower'))}</div>`;
  if (d.message) html += `<p>${esc(d.message)}</p>`;
  if (d.error) html += `<div class="callout danger">${esc(d.error)}</div>`;
  const lay = d.layout;
  if (lay) {
    html += `<h3>${esc(t('download.files'))}</h3><table><thead><tr><th>Path</th><th>Size</th></tr></thead><tbody>` +
      lay.files.map(f => `<tr><td>${esc(f.path)}</td><td>${f.size}</td></tr>`).join('') + `</tbody></table>`;
    if (lay.param) html += `<h3>param.sfo</h3><pre>${esc(JSON.stringify(lay.param.fields || lay.param, null, 2))}</pre>`;
    if (lay.progress && lay.progress.length) html += `<h3>${esc(t('download.layout'))}</h3><pre>${esc(JSON.stringify(lay.progress, null, 2))}</pre>`;
  }
  st.innerHTML = html;
  const acc = $('#download-accounts');
  if (d.accounts && d.accounts.length) {
    acc.classList.remove('hidden');
    acc.innerHTML = `<h3>${esc(t('download.accounts'))}</h3>` + d.accounts.map((a, i) =>
      `<div class="row"><button data-i="${i}">${a.gameName ? esc(a.gameName) + ' · ' : ''}${esc(a.name)} · ${esc(a.title)}${a.titleRegion ? ' (' + esc(a.titleRegion) + ')' : ''}</button></div>`).join('');
    $$('#download-accounts button').forEach(b => b.onclick = async () => {
      const a = d.accounts[+b.dataset.i];
      try { state = await postJSON('/api/download/choose', {owner: a.owner, title: a.title}); renderDownload(); } catch (e) {}
    });
  } else acc.classList.add('hidden');
  const res = $('#download-result');
  if (state.stage === 'downloaded' || (d.stage === 'done' && state.open)) {
    res.classList.remove('hidden');
    res.innerHTML = `<div class="callout ok">${esc(t('download.originalKept'))}</div>
      <button id="btn-continue-edit" class="primary">${esc(t('download.openEditor'))}</button>`;
    $('#btn-continue-edit').onclick = () => go('edit');
  } else res.classList.add('hidden');
  $('#btn-download-start').onclick = async () => { try { state = await postJSON('/api/download/start', {}); renderDownload(); } catch (e) {} };
  $('#btn-download-cancel').onclick = async () => { try { state = await postJSON('/api/download/cancel', {}); renderDownload(); } catch (e) {} };
}

/* ---------------------------------------------------------------- edit */
async function loadSaveState() {
  try {
    saveState = await api('/api/save/state');
    renderEdit();
  } catch (e) {}
}
function renderEditMetaOnly() {
  renderEditMeta();
}
function renderEditMeta() {
  const wrap = $('#edit-wrap'), empty = $('#edit-empty');
  const open = state.open;
  const actions = $('#edit-actions'), hint = $('#edit-hint');
  if (actions) actions.classList.toggle('hidden', !open);
  if (hint) hint.classList.toggle('hidden', !open);
  if (!open) {
    empty.classList.remove('hidden');
    wrap.classList.add('hidden');
    empty.innerHTML = `<p class="muted">${esc(t('edit.noOpen'))}</p>`;
    return;
  }
  empty.classList.add('hidden');
  wrap.classList.remove('hidden');
  const exp = $('#btn-export');
  if (exp) exp.classList.toggle('hidden', open.source !== 'pc');
  const meta = $('#edit-meta');
  const generic = open.game && open.game !== 'dl2';
  const extra = generic
    ? `<span><b>Fields</b> ${open.fields || 0}</span>`
    : `<span><b>Skills</b> ${open.skills ? open.skills.base + '+' + open.skills.legend : 0}</span><span><b>Items</b> ${open.items || 0}</span>`;
  meta.innerHTML = `
    <span class="badge ok" title="${esc(open.gameName || '')}">${esc(open.gameName || 'Dying Light 2')}</span>
    <span><b>${esc(t('edit.version'))}</b> ${esc(open.version)}</span>
    <span><b>${esc(t('edit.parser'))}</b> ${esc(open.parser)}</span>
    <span><b>${esc(t('edit.gzip'))}</b> ${open.gzipped ? 'yes' : 'no'}</span>
    <span><b>${esc(t('edit.crc'))}</b> ${open.crcOk ? `<span class="badge ok">${esc(t('edit.ok'))}</span>` : `<span class="badge bad">${esc(t('edit.mismatch'))}</span>`}</span>
    <span><b>Length</b> ${open.length} ${open.sizePreserved ? '✓' : '✗'}</span>
    ${extra}
    <span><b>${esc(t('edit.changes'))}</b> ${open.changes}</span>`;
}
function renderEdit() {
  renderEditMeta();
  if (!saveState || !saveState.save) return;
  const save = saveState.save;
  const isGeneric = !!(save.fields && !save.baseSkills);
  const tabs = $('#edit-tabs');
  const tabDefs = isGeneric
    ? [['fields', 'fields'], ['changes', 'changes']]
    : [['skills', 'skills'], ['inventory', 'inventory'], ['unlockables', 'unlockables'], ['segments', 'segments'], ['changes', 'changes']];
  if (!tabDefs.some(([id]) => id === editTab)) editTab = isGeneric ? 'fields' : 'skills';
  tabs.innerHTML = tabDefs.map(([id, label]) =>
    `<button data-tab="${id}" class="${editTab === id ? 'active' : ''}">${esc(t('edit.tabs.' + label))}</button>`).join('');
  $$('#edit-tabs button').forEach(b => b.onclick = () => { editTab = b.dataset.tab; renderEdit(); });
  const body = $('#edit-body');
  if (isGeneric && editTab === 'fields') {
    const fields = save.fields || [];
    const groups = save.groups || [];
    const q = fieldFilter.trim().toLowerCase();
    const filtered = fields.filter(f => {
      if (fieldGroup !== 'all' && f.group !== fieldGroup) return false;
      if (!q) return true;
      return String(f.path || '').toLowerCase().includes(q) || String(f.label || '').toLowerCase().includes(q) || String(f.group || '').toLowerCase().includes(q);
    });
    body.innerHTML = `<div class="tab-body">
      <div class="row">
        <input type="text" id="field-filter" placeholder="${esc(t('edit.searchFields'))}" value="${esc(fieldFilter)}" style="min-width:260px">
        <select id="group-filter"><option value="all">${esc(t('edit.allGroups'))}</option>${groups.map(g => `<option value="${esc(g)}" ${fieldGroup === g ? 'selected' : ''}>${esc(g)}</option>`).join('')}</select>
        <span class="muted">${filtered.length} field(s)</span>
      </div>
      <p class="muted">${esc(save.note || '')}</p>
      <div class="item-table-wrap"><table>
        <thead><tr><th>Group</th><th>${esc(t('edit.field'))}</th><th>${esc(t('edit.value'))}</th><th></th></tr></thead>
        <tbody>${filtered.slice(0, fieldLimit).map(f => `<tr data-path="${esc(f.path)}">
          <td>${esc(f.group || '')}</td>
          <td><b>${esc(f.label || f.path)}</b><div class="muted">${esc(f.field || f.path)} · ${esc(f.kind || '')} ${esc(String(f.min))}–${esc(String(f.max))}</div></td>
          <td><input type="number" class="f-value" step="${f.kind === 'f32' ? '0.1' : '1'}" min="${esc(String(f.min))}" max="${esc(String(f.max))}" value="${esc(String(f.value))}"></td>
          <td><button class="small" data-action="field-apply">${esc(t('common.apply'))}</button></td>
        </tr>`).join('')}</tbody></table></div>
      ${filtered.length > fieldLimit ? `<div class="row"><button id="btn-more-fields">Show more (${filtered.length - fieldLimit} left)</button></div>` : ''}
    </div>`;
    const ff = $('#field-filter');
    if (ff) ff.oninput = (e) => { fieldFilter = e.target.value; fieldLimit = 400; renderEdit(); $('#field-filter').focus(); };
    const gf = $('#group-filter');
    if (gf) gf.onchange = (e) => { fieldGroup = e.target.value; fieldLimit = 400; renderEdit(); };
    const moreF = $('#btn-more-fields');
    if (moreF) moreF.onclick = () => { fieldLimit += 400; renderEdit(); };
    $$('#edit-body [data-action="field-apply"]').forEach(b => b.onclick = async () => {
      const tr = b.closest('tr');
      const value = Number(tr.querySelector('.f-value').value);
      if (Number.isNaN(value)) { toast('Enter a number'); return; }
      try {
        saveState = await postJSON('/api/save/field', {path: tr.dataset.path, value});
        state.open = saveState.open; renderEdit(); toast('Updated');
      } catch (e) {}
    });
    return;
  }
  if (editTab === 'skills') {
    const renderSkills = (list, kind, title) => `<h3>${esc(title)} (${list.length})</h3>
      <div class="skill-grid">` + list.map(sk => `<div class="skill-row">
        <span class="name" title="${esc(sk.name)}">${esc(sk.name)}</span>
        <input type="number" min="0" max="32767" value="${sk.value}" data-kind="${kind}" data-name="${esc(sk.name)}">
        <button class="small" data-action="skill-apply" data-kind="${kind}" data-name="${esc(sk.name)}">${esc(t('common.apply'))}</button>
      </div>`).join('') + `</div>`;
    body.innerHTML = `<div class="tab-body">${renderSkills(save.baseSkills, 'base', t('edit.base'))}${renderSkills(save.legendSkills, 'legend', t('edit.legend'))}
      <p class="muted">${esc(t('edit.skillsHint'))}</p>${renderBuckets(save.buckets)}</div>`;
  } else if (editTab === 'inventory') {
    const rows = save.rows || [];
    const items = [];
    rows.forEach((row, ri) => row.items.forEach((it, si) => {
      const hay = (it.name || '').toLowerCase();
      if (itemFilter && !hay.includes(itemFilter.toLowerCase())) return;
      if (rowFilter !== 'all' && rowFilter !== String(ri)) return;
      items.push({ri, si, it, rowName: row.name});
    }));
    const wRowIdx = rows.findIndex(r => String(r.name).toLowerCase() === 'weapons');
    let weaponPanel = '';
    if (wRowIdx >= 0 && rows[wRowIdx].items.length) {
      const wItems = rows[wRowIdx].items.map((it, si) => ({si, it}));
      if (weaponSourceIdx === null || !wItems.some(w => w.si === weaponSourceIdx)) {
        // Default to a weak weapon whose record capacity can hold a katana (>= 25 chars)
        // when one exists; otherwise the weakest fitting weapon >= 16.
        const katanaPool = wItems.filter(w => w.it.nameCapacity >= 25 && w.it.chunk.level < 2000);
        const pool = katanaPool.length ? katanaPool : wItems.filter(w => w.it.nameCapacity >= 16);
        const pick = (pool.length ? pool : wItems).slice().sort((a, b) =>
          (a.it.chunk.level - b.it.chunk.level) || ((a.it.chunk.durability ?? 0) - (b.it.chunk.durability ?? 0)))[0];
        weaponSourceIdx = pick ? pick.si : null;
      }
      const src = wItems.find(w => w.si === weaponSourceIdx);
      if (src) {
        const fits = WEAPON_PRESETS.filter(p => p.id.length <= src.it.nameCapacity);
        if (!fits.some(p => p.id === weaponTargetId)) weaponTargetId = fits.length ? fits[0].id : null;
        const sortedSources = wItems.slice().sort((a, b) =>
          (b.it.nameCapacity - a.it.nameCapacity) || (a.it.chunk.level - b.it.chunk.level));
        weaponPanel = `<div class="panel"><div class="row">
          <b>Weapon quick replace</b>
          <label>Replace <select id="wp-source">${sortedSources.map(w => `<option value="${w.si}" ${w.si === weaponSourceIdx ? 'selected' : ''}>${esc(weaponDisplayName(w.it.name))} (${esc(w.it.name)}) · capacity ${w.it.nameCapacity} · Level ${w.it.chunk.level} · Durability ${Math.round(w.it.chunk.durability ?? 0)}</option>`).join('')}</select></label>
          <label>with <select id="wp-target">${fits.map(p => `<option value="${esc(p.id)}" ${p.id === weaponTargetId ? 'selected' : ''}>${esc(p.name)} — needs capacity ≥ ${p.id.length} (${esc(p.id)})</option>`).join('')}</select></label>
          <button id="wp-apply" class="primary" ${fits.length ? '' : 'disabled'}>Swap + max stats</button>
          <span class="muted">Auto-sets weapon ID + Level 5519 + Seed 22352 + Durability 250 (max). Click Save edits afterwards.</span>
        </div>${fits.length ? '' : '<p class="muted">No preset ID fits this weapon\'s record capacity. Pick a weapon with a larger capacity (e.g. 26–31) to select a katana.</p>'}</div>`;
      }
    }
    body.innerHTML = `<div class="tab-body">
      <div class="row">
        <input type="text" id="item-filter" placeholder="${esc(t('edit.searchItems'))}" value="${esc(itemFilter)}" style="min-width:260px">
        <select id="row-filter"><option value="all">${esc(t('edit.allRows'))}</option>${rows.map((r, i) => `<option value="${i}" ${rowFilter === String(i) ? 'selected' : ''}>${esc(r.name)} (${r.items.length})</option>`).join('')}</select>
        <span class="muted">${items.length} item(s)</span>
        <button id="btn-fix-crc">${esc(t('common.fixCrc'))}</button>
      </div>
      ${weaponPanel}
      <div class="item-table-wrap"><table>
        <thead><tr><th>Tab</th><th>Item ID</th><th>${esc(t('edit.level'))}</th><th>${esc(t('edit.seed'))}</th><th>${esc(t('edit.amount'))}</th><th>${esc(t('edit.durability'))}</th><th>New ID (≤ capacity)</th><th></th></tr></thead>
        <tbody>${items.slice(0, itemLimit).map(({ri, si, it, rowName}) => `<tr data-r="${ri}" data-s="${si}">
          <td>${esc(rowName)}</td>
          <td><b>${esc(it.name)}</b><div class="muted">cap ${it.nameCapacity}${it.mods && it.mods.length ? ' · mods ' + it.mods.length : ''}</div></td>
          <td><input type="number" class="f-level" value="${it.chunk.level}"></td>
          <td><input type="number" class="f-seed" value="${it.chunk.seed}"></td>
          <td><input type="number" class="f-amount" value="${it.chunk.amount}"></td>
          <td><input type="number" step="0.1" class="f-dur" value="${it.chunk.durability == null ? 0 : Math.round(it.chunk.durability * 10) / 10}"></td>
          <td><input type="text" class="id-input f-newid" placeholder="Token_ID" maxlength="${it.nameCapacity}"></td>
          <td><button class="small" data-action="item-apply" data-r="${ri}" data-s="${si}">${esc(t('common.apply'))}</button>
              <button class="small" data-action="item-swap" data-r="${ri}" data-s="${si}">${esc(t('edit.swap'))}</button></td>
        </tr>`).join('')}</tbody></table></div>
      ${items.length > itemLimit ? `<div class="row"><button id="btn-more-items">Show more (${items.length - itemLimit} left)</button></div>` : ''}
    </div>`;
    $('#item-filter').oninput = (e) => { itemFilter = e.target.value; itemLimit = 300; renderEdit(); $('#item-filter').focus(); };
    $('#row-filter').onchange = (e) => { rowFilter = e.target.value; itemLimit = 300; renderEdit(); };
    const wpSource = $('#wp-source');
    if (wpSource) wpSource.onchange = (e) => { weaponSourceIdx = parseInt(e.target.value, 10); weaponTargetId = null; renderEdit(); };
    const wpTarget = $('#wp-target');
    if (wpTarget) wpTarget.onchange = (e) => { weaponTargetId = e.target.value; };
    const wpApply = $('#wp-apply');
    if (wpApply) wpApply.onclick = async () => {
      const curRows = saveState.save.rows || [];
      const ri = curRows.findIndex(r => String(r.name).toLowerCase() === 'weapons');
      if (ri < 0 || weaponSourceIdx === null || !weaponTargetId) { toast('Pick a weapon and replacement first'); return; }
      try {
        saveState = await postJSON('/api/save/weapon-preset', {ref: [ri, weaponSourceIdx], id: weaponTargetId});
        state.open = saveState.open; renderEdit(); toast('Weapon replaced + preset stats applied');
      } catch (e) {}
    };
    const more = $('#btn-more-items');
    if (more) more.onclick = () => { itemLimit += 300; renderEdit(); };
    $('#btn-fix-crc').onclick = async () => { try { saveState = await postJSON('/api/save/fixcrc', {}); state.open = saveState.open; renderEdit(); toast('CRCs fixed'); } catch (e) {} };
  } else if (editTab === 'unlockables') {
    const u = save.unlockables || [];
    body.innerHTML = `<div class="tab-body"><p class="muted">${esc(t('edit.unlockNote'))} (${u.length})</p>
      <div style="columns:3;font-size:.8rem">${u.slice(0, 600).map(x => `<div>${esc(x.name)}</div>`).join('')}</div>
      ${u.length > 600 ? `<p class="muted">… ${u.length - 600} more</p>` : ''}</div>`;
  } else if (editTab === 'segments') {
    const segs = save.segments || [];
    body.innerHTML = `<div class="tab-body"><h3>${esc(t('edit.segments'))} (${segs.length})</h3>
      <div class="item-table-wrap"><table><thead><tr><th>#</th><th>${esc(t('edit.offset'))}</th><th>${esc(t('edit.type'))}</th><th>${esc(t('edit.size'))}</th><th>${esc(t('edit.crc'))}</th><th>${esc(t('edit.status'))}</th></tr></thead>
      <tbody>${segs.map((s, i) => `<tr><td>${i}</td><td>0x${Number(s.offset).toString(16).toUpperCase()}</td><td>${s.type}</td><td>${s.size}</td>
        <td>${s.type === 2 ? esc((s.stored_crc || '') + ' / ' + (s.crc || '')) : '—'}</td>
        <td>${s.type === 2 ? (s.ok ? `<span class="badge ok">${esc(t('edit.ok'))}</span>` : `<span class="badge bad">${esc(t('edit.mismatch'))}</span>`) : `<span class="badge">${esc(t('edit.skipped'))}</span>`}</td></tr>`).join('')}</tbody></table></div></div>`;
  } else if (editTab === 'changes') {
    const ch = save.changes || [];
    body.innerHTML = `<div class="tab-body"><h3>${esc(t('edit.changes'))} (${ch.length})</h3>
      <div class="changes-list">${ch.length ? ch.slice().reverse().map((c, i) => `<div>#${ch.length - i} · <b>${esc(c.kind)}</b> · ${esc(c.target || '')} · ${esc(c.field || '')}: ${esc(c.old)} → ${esc(c.new)}</div>`).join('') : `<p class="muted">${esc(t('edit.noChanges'))}</p>`}</div></div>`;
  }
  // apply/swap/skill handlers (delegated)
  $$('#edit-body [data-action="bucket-apply"]').forEach(b => b.onclick = async () => {
    const card = b.closest('[data-bucket]');
    const points = parseInt(card.querySelector('.b-points').value, 10);
    const levelEl = card.querySelector('.b-level');
    const level = levelEl ? parseInt(levelEl.value, 10)
      : (String(b.dataset.name).toLowerCase() === 'inhibitors' ? points + 1 : NaN);
    if (Number.isNaN(level) || Number.isNaN(points)) { toast('Enter level and points'); return; }
    try {
      saveState = await postJSON('/api/save/progression', {name: b.dataset.name, level, points});
      state.open = saveState.open; renderEdit(); toast('Progression updated');
    } catch (e) {}
  });
  $$('#edit-body [data-action="skill-apply"]').forEach(b => b.onclick = async () => {
    const inp = $(`#edit-body input[data-name="${CSS.escape(b.dataset.name)}"][data-kind="${b.dataset.kind}"]`);
    const v = parseInt(inp.value, 10);
    if (Number.isNaN(v)) { toast('Enter a number'); return; }
    try {
      saveState = await postJSON('/api/save/skill', {kind: b.dataset.kind, name: b.dataset.name, value: v});
      state.open = saveState.open; renderEdit(); toast('Skill updated');
    } catch (e) {}
  });
  $$('#edit-body [data-action="item-apply"]').forEach(b => b.onclick = async () => {
    const tr = b.closest('tr');
    const ref = [parseInt(tr.dataset.r, 10), parseInt(tr.dataset.s, 10)];
    const fields = [
      ['level', parseInt(tr.querySelector('.f-level').value, 10)],
      ['seed', parseInt(tr.querySelector('.f-seed').value, 10)],
      ['amount', parseInt(tr.querySelector('.f-amount').value, 10)],
      ['durability', parseFloat(tr.querySelector('.f-dur').value)]
    ];
    try {
      for (const [field, value] of fields) {
        if (Number.isNaN(value)) continue;
        saveState = await postJSON('/api/save/item', {ref, field, value});
      }
      state.open = saveState.open; renderEdit(); toast('Item updated');
    } catch (e) {}
  });
  $$('#edit-body [data-action="item-swap"]').forEach(b => b.onclick = async () => {
    const tr = b.closest('tr');
    const ref = [parseInt(tr.dataset.r, 10), parseInt(tr.dataset.s, 10)];
    const id = tr.querySelector('.f-newid').value.trim();
    if (!id) { toast('Enter the new item ID'); return; }
    try {
      saveState = await postJSON('/api/save/item', {ref, field: 'id', value: id});
      state.open = saveState.open; renderEdit(); toast('Item ID swapped');
    } catch (e) {}
  });
}
function renderBuckets(buckets) {
  if (!buckets || !buckets.length) return '';
  return `<h3>${esc(t('edit.buckets'))}</h3><p class="muted">${esc(t('edit.bucketsHint'))}</p><div class="cards">` + buckets.map(b => {
    const bname = String(b.name || '').toLowerCase();
    if (bname === 'inhibitors') {
      return `<div class="card" data-bucket="${esc(b.name)}"><h3>Inhibitors — Health &amp; Stamina</h3>
        <div class="kv">Inhibitors used <input type="number" class="b-points" min="0" max="156" value="${b.points}"></div>
        <div class="muted">Level ${b.level} (always points + 1; max 156 points = Level 157 = health 26 + stamina 26)</div>
        <button class="small" data-action="bucket-apply" data-name="${esc(b.name)}">${esc(t('common.apply'))}</button></div>`;
    }
    const editable = ['traversal', 'combat', 'legendpoints'].includes(bname);
    if (editable) {
      const maxLv = bname === 'legendpoints' ? 300 : 25;
      const maxPts = bname === 'legendpoints' ? 11118000 : 330500;
      const label = bname === 'legendpoints' ? 'LegendPoints — Legend Level &amp; XP' : (esc(b.name) + (bname === 'traversal' ? ' (parkour)' : ''));
      return `<div class="card" data-bucket="${esc(b.name)}"><h3>${label}</h3>
        <div class="kv">Level <input type="number" class="b-level" min="1" max="${maxLv}" value="${b.level}"></div>
        <div class="kv">Points <input type="number" class="b-points" min="0" max="${maxPts}" value="${b.points}"></div>
        ${bname === 'legendpoints' ? `<div class="muted">Reference max: Level 300 · Points 11118000 (older patch max 250 · 7968000).</div>` : ''}
        <button class="small" data-action="bucket-apply" data-name="${esc(b.name)}">${esc(t('common.apply'))}</button></div>`;
    }
    return `<div class="card"><h3>${esc(b.name)}</h3><div class="kv">Level ${b.level}</div><div class="kv">Points ${b.points}</div></div>`;
  }).join('') + `</div>`;
}

/* ---------------------------------------------------------------- send */
function renderSend() {
  const s = state.send || {};
  const body = $('#send-body');
  if (!s.sessionId) {
    body.innerHTML = `<div class="panel"><p class="muted">${esc(t('send.openFirst'))}</p></div>`;
    return;
  }
  if ((state.open && state.open.source === 'ps4') || s.platform === 'ps4') {
    const acc = (state.open && state.open.accountId) || s.accountId || '';
    const files = s.outputFiles || [];
    let html = `<div class="callout"><b>PS4 save: encrypted files for USB</b><br>Your PS4 reads the save from a USB drive pair (save file + .bin). This page encrypts the edited save on GarlicSaves (1 job) for your PS4 account.</div>`;
    html += `<div class="row"><label>PS4 account ID (16 hex) <input id="ps4-send-account" type="text" maxlength="16" value="${esc(acc)}" placeholder="account id"></label>
      <button id="btn-ps4-prepare" class="primary" ${s.stage === 'preparing' ? 'disabled' : ''}>${esc(s.stage === 'preparing' ? 'Encrypting…' : 'Prepare encrypted PS4 files (1 GarlicSaves job)')}</button></div>`;
    html += `<div class="panel"><p>${esc(s.message || '')}</p>${s.error ? `<div class="callout danger">${esc(s.error)}</div>` : ''}</div>`;
    if (s.encrypted && files.length) {
      html += `<div class="callout ok"><b>Encrypted PS4 files ready:</b> ${esc(files.join(', '))}</div>
        <ol><li>Open the output folder and copy both files into your USB folder <code>PS4/SAVEDATA/&lt;account&gt;/&lt;CUSA title&gt;/</code>, replacing the old files (keep a backup of the original pair).</li>
        <li>Safely eject the USB drive, plug it into the PS4, then go to Settings → Application Saved Data Management → Saved Data on USB Storage Device → Copy to System Storage → pick the game and confirm.</li>
        <li>Launch the game and load your save to verify the edit.</li></ol>
        <div class="row"><button id="btn-ps4-open-result">Open output folder</button></div>`;
    }
    html += `<div class="log-box">${esc((state.logs || []).slice(-20).join('\n'))}</div>`;
    body.innerHTML = html;
    const prep = $('#btn-ps4-prepare');
    if (prep) prep.onclick = async () => {
      const acct = ($('#ps4-send-account') || {}).value || '';
      try { state = await postJSON('/api/ps4/prepare', {sessionId: s.sessionId, accountId: acct.trim()}); renderSend(); } catch (e) {}
    };
    const of = $('#btn-ps4-open-result');
    if (of) of.onclick = async () => { try { const r = await api('/api/ps4/open-result', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: s.sessionId})}); toast('Folder: ' + r.folder); } catch (e) {} };
    return;
  }
  const restore = !!s.restoreMode;
  let html = '';
  if (s.firmwareBad) html += `<div class="callout danger">${esc(t('send.firmwareBad'))}</div>`;
  if (s.stale && !restore) {
    html += `<div class="callout danger"><b>${esc(t('send.staleTitle'))}</b> ${esc(t('send.staleHelp').replace('{m}', String(s.downloadNumber || '?')).replace('{n}', String(s.totalDownloads || '?')).replace('{k}', String(s.newerNumber || '?')))}</div>`;
    html += `<label class="inline"><input type="checkbox" id="chk-stale" ${s.allowStale ? 'checked' : ''}> ${esc(t('send.allowStale'))}</label>`;
  }
  if (restore) {
    html += `<div class="callout">${esc(t('send.restoreHelp'))}</div>`;
  } else {
    html += `<div class="callout danger"><b>${esc(t('send.step1'))}</b></div>`;
    html += `<div class="row"><button id="btn-prepare" class="primary">${esc(t('send.prepare'))}</button>
      <span class="muted">${s.encrypted ? esc(t('send.prepared')) : ''}</span></div>`;
  }
  html += `<div class="panel"><p>${esc(s.message || '')}</p>${s.error ? `<div class="callout danger">${esc(s.error)}</div>` : ''}</div>`;
  if (s.canStart || ['preparing', 'sending', 'sent'].includes(s.stage)) {
    html += `<label class="inline"><input type="checkbox" id="chk-delete" ${s.deleteConfirmed ? 'checked' : ''}> ${esc(t('send.checkbox'))}</label>`;
    html += `<div class="callout"><b>${esc(t('send.step2'))}</b></div>`;
    html += `<div class="row"><button id="btn-send" class="primary" ${s.canStart ? '' : 'disabled'}>${esc(t('send.send'))}</button>
      <button id="btn-send-cancel" class="${['preparing','sending'].includes(s.stage) ? '' : 'hidden'}">${esc(t('common.cancel'))}</button></div>`;
  }
  html += `<div class="log-box">${esc((state.logs || []).slice(-25).join('\n'))}</div>`;
  body.innerHTML = html;
  const staleChk = $('#chk-stale');
  const allowStaleNow = () => !!(staleChk && staleChk.checked);
  if (staleChk) staleChk.onchange = async () => {
    const want = staleChk.checked;
    try { state = await postJSON('/api/send/confirm', {allowStale: want}); renderSend(); }
    catch (e) { staleChk.checked = !want; }
  };
  const prep = $('#btn-prepare');
  if (prep) prep.onclick = async () => { try { state = await postJSON('/api/send/prepare', {allowStale: allowStaleNow()}); renderSend(); } catch (e) {} };
  const chk = $('#chk-delete');
  const sendBtn = $('#btn-send');
  if (chk && sendBtn) {
    const update = () => { sendBtn.disabled = !(chk.checked && s.canStart); };
    chk.onchange = async () => {
      const want = chk.checked;
      s.deleteConfirmed = want;
      update();
      try {
        state = await postJSON('/api/send/confirm', {deleteConfirmed: want});
        renderSend();
      } catch (e) {
        s.deleteConfirmed = !want;
        chk.checked = !want;
        update();
      }
    };
    update();
    sendBtn.onclick = async () => {
      if (!chk.checked) { toast('Confirm the PS5 save is deleted first'); return; }
      try { state = await postJSON('/api/send/start', {deleteConfirmed: true, allowStale: allowStaleNow()}); renderSend(); } catch (e) {}
    };
  }
  const bc = $('#btn-send-cancel');
  if (bc) bc.onclick = async () => { try { state = await postJSON('/api/send/cancel', {}); renderSend(); } catch (e) {} };
}

/* ---------------------------------------------------------------- library */
function _modTarget(raw) {
  return String(raw || '').replace(/^item\[\d+:\d+\]\s*/, '').replace(/^progression:/, '');
}
function _modGroup(ch) {
  const kind = String(ch.kind || '');
  const target = String(ch.target || '');
  if (kind === 'progression') return 'Progression';
  if (kind === 'skill' || kind === 'skill-set') return 'Skills';
  if (kind === 'item-id' || /(^|\s)(wpn_|Melee_|Weapon|EasterEgg_)/i.test(target)) return 'Weapons';
  return 'Inventory';
}
function _modsTree(changes) {
  const list = Array.isArray(changes) ? changes : [];
  if (!list.length) return `<p class="muted">${esc(t('library.noMods'))}</p>`;
  const groups = {};
  for (const ch of list) {
    const g = _modGroup(ch);
    const target = _modTarget(ch.target);
    if (!groups[g]) groups[g] = {count: 0, targets: {}};
    groups[g].count++;
    if (!groups[g].targets[target]) groups[g].targets[target] = [];
    groups[g].targets[target].push(ch);
  }
  const order = ['Progression', 'Weapons', 'Inventory', 'Skills'];
  const keys = Object.keys(groups).sort((a, b) => (order.indexOf(a) < 0 ? 9 : order.indexOf(a)) - (order.indexOf(b) < 0 ? 9 : order.indexOf(b)));
  return `<div class="mod-tree">` + keys.map(g => {
    const grp = groups[g];
    const targets = Object.entries(grp.targets).map(([target, chs]) => {
      const leaf = chs.map(ch => `<li>${esc(ch.field || '')}: ${esc(ch.old)} → <b>${esc(ch.new)}</b></li>`).join('');
      return `<details class="tree-leaf"><summary>${esc(target)} <span class="muted">(${chs.length})</span></summary><ul>${leaf}</ul></details>`;
    }).join('');
    return `<details class="tree-group" open><summary><b>${esc(g)}</b> <span class="muted">(${grp.count})</span></summary>${targets}</details>`;
  }).join('') + `</div>`;
}
function _versionTimeline(e) {
  const rows = [];
  if (e.createdAt) rows.push([t('library.tDownloaded'), e.createdAt]);
  const n = Array.isArray(e.changes) ? e.changes.length : 0;
  if (n > 0) rows.push([t('library.tEdited'), `${n} change(s)${e.updatedAt ? ' · ' + e.updatedAt : ''}`]);
  if (e.preparedAt) rows.push([t('library.tPrepared'), e.preparedAt]);
  if (e.sentAt) rows.push([t('library.tSent'), e.sentAt]);
  if (e.restoredAt) rows.push([t('library.tRestored'), e.restoredAt]);
  return `<ul class="timeline">` + rows.map(([k, v]) => `<li><b>${esc(k)}</b> <span class="muted">${esc(v)}</span></li>`).join('') + `</ul>`;
}
function renderLibrary() {
  const box = $('#library-list');
  const list = state.library || [];
  if (!list.length) { box.innerHTML = `<p class="muted">${esc(t('library.empty'))}</p>`; return; }
  const groupMap = {};
  const groups = [];
  for (const e of list) {
    const k = e.groupKey || ('one|' + e.id);
    if (!groupMap[k]) {
      groupMap[k] = {key: k, label: e.groupLabel || (e.source === 'pc' ? e.progressFile : (e.title || 'Save')), entries: []};
      groups.push(groupMap[k]);
    }
    groupMap[k].entries.push(e);
  }
  box.innerHTML = groups.map(g => {
    const entries = g.entries.slice().sort((a, b) =>
      ((b.downloadNumber || 0) - (a.downloadNumber || 0)) || String(b.createdAt || '').localeCompare(String(a.createdAt || '')));
    const total = entries.length;
    const nodes = entries.map(e => {
      const latest = e.isLatest !== false;
      const st = t('library.statuses.' + (e.sentAt ? 'sent' : (e.edited ? 'edited' : (e.status === 'unsupported_layout' ? 'unsupported_layout' : 'downloaded'))));
      const title = (e.gameName ? e.gameName + ' · ' : '') + (e.title ? `${e.title}${e.titleRegion ? ' (' + e.titleRegion + ')' : ''}` : (e.progressFile || ''));
      const changes = Array.isArray(e.changes) ? e.changes : [];
      const n = changes.length;
      const num = e.downloadNumber || 1;
      const staleWarn = !latest && e.newerNumber
        ? `<div class="callout danger"><b>${esc(t('library.olderBadge'))}</b> ${esc(t('library.olderWarn').replace('{n}', String(e.newerNumber)).replace('{m}', String(num)))}</div>`
        : '';
      return `<div class="tree-node ${latest ? 'latest' : 'older'}" data-id="${esc(e.id)}">
        <div class="tree-head">
          <span class="badge ${latest ? 'ok' : 'warn'}">${esc(latest ? t('library.latestBadge') : t('library.olderBadge'))}</span>
          <b>Download ${num}${total > 1 ? ' of ' + total : ''}</b>
          <span class="muted">${esc(e.createdAt || '')}</span>
          <span class="badge ${e.sentAt ? 'ok' : (e.edited ? 'warn' : '')}">${esc(st)}</span>
          ${e.restoredAt ? `<span class="badge ok">${esc(t('library.restoreDone'))}</span>` : ''}
        </div>
        <div class="kv muted">${esc(title)}${e.version ? ' · ' + esc(e.version) : ''}${e.parser ? ' · ' + esc(e.parser) : ''}${e.ownerName || e.owner ? ' · ' + esc(e.ownerName || e.owner) : ''} · ${e.files ? e.files.length : (e.originalFiles ? e.originalFiles.length : 0)} file(s)</div>
        ${staleWarn}
        <div class="tree-children">
          <div class="tree-section"><b>${esc(t('library.versionHistory'))}</b>${_versionTimeline(e)}</div>
          <details class="mod-tree-wrap" ${n ? '' : ''}><summary><b>${esc(t('library.modifications'))} (${n})</b></summary>${_modsTree(changes)}</details>
        </div>
        <div class="actions">
          <button class="small" data-act="open" data-id="${esc(e.id)}">${esc(t('common.openFolder'))}</button>
          <button class="small primary" data-act="load" data-id="${esc(e.id)}">${esc(latest ? t('library.editLatest') : t('library.openOlder'))}</button>
          ${e.source === 'ps5' && e.imageFile && e.progressFile ? `<button class="small" data-act="restore" data-id="${esc(e.id)}">${esc(t('common.putBack'))}</button>` : ''}
        </div>
      </div>`;
    }).join('');
    return `<div class="version-group panel">
      <h3>${esc(g.label)} <span class="badge">${total} download${total === 1 ? '' : 's'}</span></h3>
      <div class="tree">${nodes}</div>
    </div>`;
  }).join('');
  $$('#library-list button[data-act]').forEach(b => b.onclick = async () => {
    const id = b.dataset.id;
    try {
      if (b.dataset.act === 'open') {
        const r = await api('/api/library/open', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id})});
        toast('Folder: ' + r.folder);
      } else if (b.dataset.act === 'load') {
        state = await postJSON('/api/library/load', {id});
        go('edit');
      } else if (b.dataset.act === 'restore') {
        state = await postJSON('/api/library/restore', {id});
        go('send');
      }
    } catch (e) {}
  });
}

/* ---------------------------------------------------------------- safety */
function renderSafety() {
  const leaves = state.whatLeaves || [];
  let html = `<div class="panel"><table><thead><tr><th>Destination</th><th>What is sent</th></tr></thead><tbody>` +
    leaves.map(x => `<tr><td>${esc(x.dest)}</td><td>${esc(x.what)}</td></tr>`).join('') + `</tbody></table></div>`;
  html += `<div class="panel"><div class="callout danger">${esc(T.riskNotice)}</div>
    <p><b>Data folder:</b> <code>${esc(state.dataDir)}</code></p>
    <p><b>Credential storage:</b> OS keychain when available; fallback private file (mode 600). Development override: GARLICSAVES_WORKER_KEY / GARLICSAVES_INSTALLATION_ID.</p>
    <button id="btn-remove-cred">${esc(t('safety.credentials'))}</button></div>`;
  html += `<div class="panel"><p>${esc(state.credits || '')}</p>
    <p class="muted">${esc(T.modifiedNotice)}</p>
    <p class="muted">Version ${esc(state.version || '')}</p></div>`;
  $('#safety-body').innerHTML = html;
  $('#btn-remove-cred').onclick = async () => { try { state = await postJSON('/api/signout', {}); toast('Credential removed'); renderSafety(); } catch (e) {} };
}

/* ---------------------------------------------------------------- PC file open */
async function openPcFile(file) {
  if (!file) return;
  try {
    const buf = await file.arrayBuffer();
    const res = await fetch('/api/pc/open?name=' + encodeURIComponent(file.name), {
      method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: buf
    });
    const data = await res.json();
    if (!res.ok) { showGlobalError(data.error, data.message || 'Open failed'); toast(data.message || 'Open failed'); return; }
    state = await api('/api/state');
    await loadSaveState();
    go('edit');
    toast('Opened ' + file.name);
  } catch (e) { toast('Open failed: ' + e.message); }
}

/* ---------------------------------------------------------------- boot */
function applyI18n(root = document) {
  $$('[data-i18n]', root).forEach(el => { el.textContent = t(el.dataset.i18n); });
}
function bindGlobal() {
  applyI18n();
  $('#tagline').textContent = T.tagline;
  const tc = $('#btn-top-connect'), tl = $('#btn-top-library');
  if (tc) tc.onclick = () => go('connect');
  if (tl) tl.onclick = () => go('library');
  $('#modified').textContent = T.modifiedNotice;
  $('#risk').textContent = T.riskNotice;
  $('#btn-discover').onclick = async (e) => {
    const b = e.target; b.disabled = true; b.textContent = t('common.working');
    try { state = await postJSON('/api/discover', {}); renderCurrent(); }
    catch (err) {} finally { b.disabled = false; b.textContent = t('common.search'); }
  };
  $('#btn-pick-pc').onclick = () => $('#file-pc').click();
  $('#file-pc').onchange = (e) => openPcFile(e.target.files[0]);
  const ps4Btn = $('#btn-ps4-start');
  if (ps4Btn) ps4Btn.onclick = async () => {
    const img = $('#file-ps4-image').files[0];
    const bin = $('#file-ps4-bin').files[0];
    if (!img || !bin) { toast('Choose the PS4 save file and its .bin companion'); return; }
    const token = (Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
    ps4Btn.disabled = true;
    try {
      const up = async (role, f) => {
        const r = await fetch(`/api/ps4/upload?token=${encodeURIComponent(token)}&role=${role}&name=${encodeURIComponent(f.name)}`,
          {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: f});
        const j = await r.json();
        if (!r.ok) throw new Error(j.message || j.error || 'upload failed');
        return j;
      };
      await up('image', img);
      await up('bin', bin);
      const acct = ($('#ps4-account') || {}).value || '';
      state = await postJSON('/api/ps4/start', {token, accountId: acct.trim()});
      renderCurrent();
    } catch (e) {
      showGlobalError('ps4_upload', e.message || 'Upload failed');
    } finally { ps4Btn.disabled = false; }
  };
  const dz = $('#dropzone');
  ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('over'); }));
  dz.addEventListener('drop', e => openPcFile(e.dataTransfer.files[0]));
  window.addEventListener('dragover', e => e.preventDefault());
  window.addEventListener('drop', e => { e.preventDefault(); if (e.dataTransfer && e.dataTransfer.files[0]) openPcFile(e.dataTransfer.files[0]); });
  const apply = $('#btn-save-apply');
  apply.onclick = async () => {
    try {
      if (saveState && saveState.save) {
        // Apply pending skill inputs (value differs from saved state)
        const skills = [
          ...saveState.save.baseSkills.map(sk => ({kind: 'base', name: sk.name, value: sk.value})),
          ...saveState.save.legendSkills.map(sk => ({kind: 'legend', name: sk.name, value: sk.value}))
        ];
        for (const sk of skills) {
          const inp = $(`#edit-body input[data-name="${CSS.escape(sk.name)}"][data-kind="${sk.kind}"]`);
          if (!inp) continue;
          const v = parseInt(inp.value, 10);
          if (!Number.isNaN(v) && v !== sk.value) {
            saveState = await postJSON('/api/save/skill', {kind: sk.kind, name: sk.name, value: v});
          }
        }
        // Apply pending generic fields (The Beast / Dying Light 1)
        for (const tr of $$('#edit-body tr[data-path]')) {
          const fp = tr.dataset.path;
          const cur = (saveState.save.fields || []).find(x => x.path === fp);
          if (!cur) continue;
          const val = Number((tr.querySelector('.f-value') || {}).value);
          if (!Number.isNaN(val) && val !== cur.value) {
            saveState = await postJSON('/api/save/field', {path: fp, value: val});
          }
        }
        // Apply pending Traversal/Combat progression inputs
        for (const card of $$('#edit-body [data-bucket]')) {
          const name = card.dataset.bucket;
          const cur = (saveState.save.buckets || []).find(x => String(x.name).toLowerCase() === String(name).toLowerCase());
          if (!cur) continue;
          const pts = parseInt(card.querySelector('.b-points').value, 10);
          const lvEl = card.querySelector('.b-level');
          const lv = lvEl ? parseInt(lvEl.value, 10)
            : (name.toLowerCase() === 'inhibitors' ? pts + 1 : NaN);
          if (!Number.isNaN(lv) && !Number.isNaN(pts) && (lv !== cur.level || pts !== cur.points)) {
            saveState = await postJSON('/api/save/progression', {name, level: lv, points: pts});
          }
        }
        // Apply pending item field inputs on visible inventory rows
        for (const tr of $$('#edit-body tr[data-r][data-s]')) {
          const r = parseInt(tr.dataset.r, 10), sl = parseInt(tr.dataset.s, 10);
          const itemNow = saveState.save.rows[r] && saveState.save.rows[r].items[sl];
          if (!itemNow) continue;
          const ch = itemNow.chunk;
          const fields = [
            ['level', parseInt(tr.querySelector('.f-level').value, 10), ch.level],
            ['seed', parseInt(tr.querySelector('.f-seed').value, 10), ch.seed],
            ['amount', parseInt(tr.querySelector('.f-amount').value, 10), ch.amount],
            ['durability', parseFloat(tr.querySelector('.f-dur').value), Math.round((ch.durability || 0) * 10) / 10]
          ];
          for (const [field, val, cur] of fields) {
            if (Number.isNaN(val)) continue;
            const same = field === 'durability' ? Math.abs(val - cur) < 0.05 : val === cur;
            if (!same) {
              saveState = await postJSON('/api/save/item', {ref: [r, sl], field, value: val});
            }
          }
        }
      }
      saveState = await postJSON('/api/save/apply', {});
      state = await api('/api/state');
      renderEdit();
      toast('Edits saved (' + ((saveState.open && saveState.open.changes) || 0) + ' change(s))');
      if (state.open && ['ps5', 'ps4'].includes(state.open.source)) go('send');
    } catch (e) {}
  };
  $('#btn-undo').onclick = async () => {
    try { saveState = await postJSON('/api/save/undo', {}); state.open = saveState.open; renderEdit(); toast('Undone'); } catch (e) {}
  };
  $('#btn-export').onclick = async () => {
    try {
      const res = await fetch('/api/save/download');
      if (!res.ok) { const d = await res.json(); showGlobalError(d.error, d.message || 'Export failed'); return; }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      const m = /filename="([^"]+)"/.exec(cd);
      const name = m ? m[1] : 'save.edited.sav';
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      toast('Exported ' + name);
    } catch (e) { toast('Export failed: ' + e.message); }
  };
  $('#btn-reset').onclick = async () => {
    try {
      saveState = await postJSON('/api/save/reset', {});
      state = await api('/api/state');
      renderEdit(); toast('Changes discarded');
    } catch (e) {}
  };
}

async function poll() {
  try {
    const next = await api('/api/state');
    const prevStage = state && state.stage;
    state = next;
    if (screen !== 'edit') { homeSig = ''; renderCurrent(); }
    else renderEditMetaOnly();
    // auto-advance on key stage transitions
    if (prevStage !== undefined && prevStage !== state.stage) {
      if (state.stage === 'signed_in' && (screen === 'signin')) { /* stay; user clicks Pair */ }
      if (state.stage === 'paired' && screen === 'pair') renderCurrent();
    }
    if (state.ps4 && state.ps4.stage === 'done' && screen === 'connect' && state.open && state.open.source === 'ps4') {
      go('edit');
    }
  } catch (e) {}
  setTimeout(poll, 1100);
}

(async function boot() {
  bindGlobal();
  renderNav();
  try {
    state = await api('/api/state');
    const initial = (location.hash || '').replace(/^#/, '');
    if (initial && SCREENS.some(([id]) => id === initial)) go(initial);
    else { screen = 'home'; $$('.screen').forEach(s => s.classList.add('hidden')); const hs = $('#screen-home'); if (hs) hs.classList.remove('hidden'); updateTopbar(); renderNav(); renderCurrent(); }
  } catch (e) { showGlobalError('error', e.message); }
  poll();
})();
