/* Armillary (formerly Home Games) web front end, 2.3. Vanilla ES2020, no build step, no external resources.
   Every element is built with the DOM API (textContent only), so no user text is parsed as HTML.
   The Armillary logo is inline SVG in index.html (apps/brand/icons/armillary.svg), so it needs no script. */
'use strict';
(() => {
  /* ================= DOM helpers ================= */
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const SVG_NS = 'http://www.w3.org/2000/svg';

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k === 'text') el.textContent = v;
        else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
        else if (v === true) el.setAttribute(k, '');
        else el.setAttribute(k, String(v));
      }
    }
    add(el, kids);
    return el;
  }
  function add(el, kids) {
    for (const k of kids.flat(Infinity)) {
      if (k === null || k === undefined || k === false) continue;
      el.append(k instanceof Node ? k : document.createTextNode(String(k)));
    }
    return el;
  }

  const ICONS = {
    store: 'M3 9l1.5-5h15L21 9M3 9h18M4 9v11h16V9M9 20v-6h6v6',
    library: 'M4 4h4v16H4zM10 4h4v16h-4zM15.5 5.2l3.9-1 3.6 15-3.9 1z',
    downloads: 'M12 3v12M7 10l5 5 5-5M4 20h16',
    devices: 'M7 6h10a5 5 0 0 1 0 10H7A5 5 0 0 1 7 6zM8 9v4M6 11h4M15.5 10h.01M17.5 12h.01',
    admin: 'M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z',
    search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5',
    up: 'M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.3a2 2 0 0 0 2-1.7l1.4-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3',
    down: 'M10 15v4a3 3 0 0 0 3 3l4-9V2H5.7a2 2 0 0 0-2 1.7l-1.4 9a2 2 0 0 0 2 2.3zM17 2h2.7A2.3 2.3 0 0 1 22 4v7a2.3 2.3 0 0 1-2.3 2H17',
    prev: 'M15 5l-7 7 7 7',
    next: 'M9 5l7 7-7 7',
    pause: 'M8 5v14M16 5v14',
    play: 'M7 5l12 7-12 7z',
    cloud: 'M7 18h10a4 4 0 0 0 .6-7.96A6 6 0 0 0 6.2 9.1 4.5 4.5 0 0 0 7 18z',
    upload: 'M12 20V8M7 13l5-5 5 5M4 4h16',
    tick: 'M5 12.5l4.5 4.5L19 7.5',
    get: 'M12 5v14M5 12h14',
  };
  function icon(name) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('class', 'icon');
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', ICONS[name] || '');
    p.setAttribute('fill', 'none');
    p.setAttribute('stroke', 'currentColor');
    p.setAttribute('stroke-width', '2');
    p.setAttribute('stroke-linecap', 'round');
    p.setAttribute('stroke-linejoin', 'round');
    svg.append(p);
    return svg;
  }

  /* ================= Formatting ================= */
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
  function fmtBytes(n) {
    if (typeof n !== 'number' || n < 0) return 'size not counted yet';
    const units = ['bytes', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return i === 0 ? `${n} bytes` : `${n.toFixed(n >= 100 ? 0 : 1)} ${units[i]}`;
  }
  const fmtSpeed = (bps) => `${fmtBytes(Math.max(0, bps || 0))}/s`;
  function fmtEta(s) {
    if (typeof s !== 'number' || s < 0) return '';
    if (s < 60) return 'less than a minute';
    const m = Math.round(s / 60);
    if (m < 60) return `about ${plural(m, 'minute')}`;
    const hrs = Math.floor(m / 60), rest = m % 60;
    return `about ${plural(hrs, 'hour')}${rest ? ' ' + plural(rest, 'minute') : ''}`;
  }
  function fmtDate(ts) {
    if (!ts) return 'never';
    return new Date(ts * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  }
  function fmtAgo(ts) {
    if (!ts) return 'never';
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return 'just now';
    if (s < 3600) return `${plural(Math.floor(s / 60), 'minute')} ago`;
    if (s < 86400) return `${plural(Math.floor(s / 3600), 'hour')} ago`;
    if (s < 86400 * 14) return `${plural(Math.floor(s / 86400), 'day')} ago`;
    return fmtDate(ts);
  }
  function initials(name) {
    return String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase() || '?';
  }
  function labelClass(label) {
    const l = String(label || '').toLowerCase();
    if (l.includes('negative')) return 'rv-neg';
    if (l.includes('positive')) return 'rv-pos';
    if (l.includes('mixed')) return 'rv-mixed';
    return 'rv-none';
  }
  function ratingScore(g) {
    const r = g.rating || {};
    const v = [r.critics, r.users].filter((x) => typeof x === 'number');
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  }
  const gameHref = (id) => `#/game/${encodeURIComponent(id)}`;
  const devGameHref = (d, k) => `#/device-game/${encodeURIComponent(d)}/${encodeURIComponent(k)}`;
  const genreHref = (g) => `#/genre/${encodeURIComponent(g)}`;
  const truncate = (t, n) => (t && t.length > n ? t.slice(0, n - 1).replace(/\s+\S*$/, '') + '...' : (t || ''));

  /* ================= Images ================= */
  function coverEl(g, cls, decorative) {
    const wrap = h('div', { class: 'cover ' + (cls || '') });
    const placeholder = () => {
      wrap.replaceChildren(h('span', { 'aria-hidden': 'true', text: initials(g.name) }));
      wrap.classList.add('placeholder');
      if (!decorative) { wrap.setAttribute('role', 'img'); wrap.setAttribute('aria-label', `${g.name} cover`); }
    };
    if (g.cover_url) {
      const img = h('img', { src: g.cover_url, alt: decorative ? '' : `${g.name} cover`, loading: 'lazy', decoding: 'async' });
      img.addEventListener('error', placeholder, { once: true });
      wrap.append(img);
    } else placeholder();
    return wrap;
  }
  function heroEl(url) {
    const wrap = h('div', { class: 'hero' });
    if (url) {
      const img = h('img', { src: url, alt: '', loading: 'lazy', decoding: 'async' });
      img.addEventListener('error', () => { img.remove(); wrap.classList.add('placeholder'); }, { once: true });
      wrap.append(img);
    } else wrap.classList.add('placeholder');
    return wrap;
  }

  /* ================= Status messages (live region) ================= */
  let statusTimer = null;
  function say(msg, isError) {
    const el = $('#status');
    el.textContent = '';
    el.className = 'status';
    clearTimeout(statusTimer);
    // A short delay makes screen readers announce a repeated message again.
    setTimeout(() => {
      el.textContent = msg;
      el.className = 'status show' + (isError ? ' error' : '');
      statusTimer = setTimeout(() => { el.className = 'status'; el.textContent = ''; }, isError ? 12000 : 7000);
    }, 60);
  }

  /* ================= API ================= */
  class ApiError extends Error {}
  async function api(path, opts) {
    let res;
    try { res = await fetch(path, Object.assign({ credentials: 'same-origin' }, opts || {})); }
    catch (e) { throw new ApiError('Cannot reach the Armillary server'); }
    const type = res.headers.get('Content-Type') || '';
    let data = null;
    if (type.includes('json')) { try { data = await res.json(); } catch (e) { data = null; } }
    if (!res.ok) throw new ApiError((data && data.error) || `The server answered with an error (${res.status}).`);
    if (data === null) throw new ApiError('Your sign-in may have expired. Reload the page to sign in again.');
    return data;
  }
  const post = (path, body) => api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'hg' },
    body: JSON.stringify(body || {}),
  });

  // Runs an action from a button. Uses aria-disabled rather than disabled so focus stays put.
  async function act(btn, fn) {
    if (btn) {
      if (btn.dataset.busy) return null;
      btn.dataset.busy = '1';
      btn.setAttribute('aria-disabled', 'true');
    }
    try {
      const r = await fn();
      if (r && r.message) say(r.message);
      return r || { ok: true };
    } catch (e) {
      say(e.message, true);
      return null;
    } finally {
      if (btn) { delete btn.dataset.busy; btn.removeAttribute('aria-disabled'); }
    }
  }

  /* ================= State ================= */
  const S = {
    me: null,
    store: null,
    storeAt: 0,
    jobs: [],
    online: {},
    livePaused: sessionStorage.getItem('hg-live-paused') === '1',
    liveFailed: false,
    jobStates: new Map(),
    spark: { id: null, samples: [] },
    devices: null,
    devicesAt: 0,
    mine: new Set(),
    cleanup: [],
    renderToken: 0,
    firstRender: true,
  };
  const isAdmin = () => S.me && S.me.role === 'admin';
  const RUNNING = new Set(['sent', 'running', 'processing']);
  const WAITING = new Set(['queued', 'paused']);
  const FINISHED = new Set(['done', 'failed', 'cancelled']);
  const STATE_WORDS = {
    queued: 'Waiting', sent: 'Sent to the device', running: 'In progress', processing: 'Being prepared',
    paused: 'Paused', done: 'Done', failed: 'Failed', cancelled: 'Cancelled',
  };
  const INV_WORDS = {
    available: 'Only on this device', on_server: 'On the server', queued: 'Waiting to go to the server',
    uploading: 'Coming to the server', processing: 'Being prepared on the server',
  };

  async function loadStore(force) {
    if (!force && S.store && Date.now() - S.storeAt < 30000) return S.store;
    S.store = await api('/ui/api/store');
    S.storeAt = Date.now();
    return S.store;
  }

  /* ================= Dialogs ================= */
  // Accessible modal confirm built on <dialog>. Resolves true when the main button is chosen.
  function confirmBox({ text, detail = '', ok = 'Remove', cancel = 'Cancel', tone = 'danger' }) {
    return new Promise((resolve) => {
      const d = $('#confirm');
      const opener = document.activeElement;
      $('#confirm-text').textContent = text;
      $('#confirm-detail').textContent = detail;
      const okBtn = $('#confirm-ok');
      okBtn.hidden = !ok;
      okBtn.textContent = ok || '';
      okBtn.className = 'btn ' + (tone === 'primary' ? 'btn-primary' : 'btn-danger');
      $('#confirm-cancel').textContent = cancel;
      d.returnValue = '';
      d.addEventListener('close', () => {
        resolve(d.returnValue === 'ok');
        if (opener && opener.isConnected) opener.focus();
      }, { once: true });
      d.showModal();
      $('#confirm-cancel').focus();
    });
  }

  // Screenshot lightbox: Esc closes (native dialog), arrows move, focus returns to the opener.
  const LB = { shots: [], i: 0, name: '', opener: null };
  function openLightbox(shots, i, name, opener) {
    Object.assign(LB, { shots, i, name, opener });
    showLightbox();
    $('#lightbox').showModal();
    $('#lightbox-close').focus();
  }
  function showLightbox() {
    const n = LB.shots.length;
    LB.i = (LB.i + n) % n;
    const img = $('#lightbox-img');
    img.src = LB.shots[LB.i];
    img.alt = `${LB.name} screenshot ${LB.i + 1} of ${n}`;
    $('#lightbox-caption').textContent = `${LB.name}: screenshot ${LB.i + 1} of ${n}`;
    $('#lightbox-prev').hidden = $('#lightbox-next').hidden = n < 2;
  }
  function wireLightbox() {
    const d = $('#lightbox');
    $('#lightbox-prev').addEventListener('click', () => { LB.i--; showLightbox(); });
    $('#lightbox-next').addEventListener('click', () => { LB.i++; showLightbox(); });
    $('#lightbox-close').addEventListener('click', () => d.close());
    d.addEventListener('click', (e) => { if (e.target === d) d.close(); });
    d.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft') { LB.i--; showLightbox(); e.preventDefault(); }
      if (e.key === 'ArrowRight') { LB.i++; showLightbox(); e.preventDefault(); }
    });
    d.addEventListener('close', () => { if (LB.opener && LB.opener.isConnected) LB.opener.focus(); });
  }

  /* ---------- Install options dialog (like Steam's install dialog) ---------- */
  const PLATFORM_NOUN = { windows: 'PC', darwin: 'Mac', linux: 'device' };
  const toolName = (t) => String(t || 'Proton').split('_').map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
  function loadChoices(devId) {
    try { return JSON.parse(localStorage.getItem('hg-install-' + devId) || '{}') || {}; } catch (e) { return {}; }
  }
  function saveChoices(devId, opts) {
    try { localStorage.setItem('hg-install-' + devId, JSON.stringify(opts)); } catch (e) { /* storage full or off */ }
  }
  // spec: {title, gameName, size, devices, saveDirs, windowsGame, protonTool, launchOptions, submit(deviceId, options)}
  function installDialog(spec) {
    const d = $('#install-dialog');
    const opener = document.activeElement;
    const devs = spec.devices || [];
    const able = devs.filter((x) => x.can_install);
    if (!able.length) {
      // nothing can take it: say why per device instead of drawing an empty list and fields that do nothing
      const close = h('button', { type: 'button', class: 'btn', text: 'Close', onclick: () => d.close() });
      d.replaceChildren(h('div', { class: 'inst-none' },
        h('h2', { id: 'install-title', text: spec.title }),
        h('p', { class: 'inst-warning', text: devs.length ? 'None of your devices can take this game right now.' : 'You have no devices yet.' }),
        devs.length ? h('ul', { class: 'inst-reasons' }, devs.map((x) => h('li', {}, h('strong', { text: x.name }), `: ${x.reason || 'not available'}`)))
          : h('p', {}, h('a', { href: '#/devices', text: 'Add a device' }, ), ' first, then come back.'),
        h('div', { class: 'confirm-actions' }, close)));
      d.addEventListener('close', () => { d.replaceChildren(); if (opener && opener.isConnected) opener.focus(); }, { once: true });
      d.showModal();
      close.focus();
      return;
    }
    const devSel = h('select', { id: 'inst-device' }, devs.map((x) => h('option', {
      value: x.id, disabled: !x.can_install, text: x.can_install ? x.name : `${x.name}: ${x.reason || 'not available'}`,
    })));
    const locSel = h('select', { id: 'inst-location' });
    const summary = h('p', { class: 'inst-summary', 'aria-live': 'polite' });
    const runNote = h('p', { class: 'inst-warning', hidden: true });
    const err = h('p', { class: 'inst-error', role: 'alert' });
    const boxes = {};
    const mkBox = (key, label, note) => {
      const input = h('input', { type: 'checkbox', id: 'inst-' + key });
      const wrap = h('div', { class: 'inst-option' }, h('label', { class: 'check', for: 'inst-' + key }, input, h('span', { class: 'inst-label', text: label })),
        note ? h('span', { class: 'muted inst-note', text: note }) : null);
      boxes[key] = { input, wrap };
      return wrap;
    };
    const saveNames = (spec.saveDirs || []).join(', ');
    const optionsSet = h('fieldset', {}, h('legend', { text: 'Options' }),
      mkBox('steam', 'Add to the Steam library'),
      mkBox('proton', `Use the recommended Proton settings (${toolName(spec.protonTool)})`, spec.launchOptions ? `Launch options: ${spec.launchOptions}` : ''),
      mkBox('desktop', 'Desktop shortcut'),
      mkBox('menu', 'App menu entry'),
      mkBox('saves', `Include the save games that come with it (${saveNames})`, 'Your own saves on this device are never touched.'));
    const goBtn = h('button', { type: 'submit', class: 'btn btn-install', text: 'Install' });
    const cancelBtn = h('button', { type: 'button', class: 'btn', text: 'Cancel', onclick: () => d.close() });
    let fits = true;

    const current = () => devs.find((x) => String(x.id) === devSel.value);
    const locations = (dev) => (dev && dev.locations && dev.locations.length ? dev.locations
      : [{ path: '', label: 'Default folder', free_bytes: dev ? dev.free_bytes : -1, default: true }]);
    function fillDevice() {
      const dev = current();
      const caps = (dev && dev.caps) || {};
      const saved = dev ? loadChoices(dev.id) : {};
      const locs = locations(dev);
      locSel.replaceChildren(...locs.map((l) => h('option', {
        value: l.path, text: `${l.label}${l.path ? ': ' + l.path : ''}, ${fmtBytes(l.free_bytes)} free`,
      })));
      const pick = locs.find((l) => l.path === saved.location) || locs.find((l) => l.default) || locs[0];
      locSel.value = pick.path;
      const platform = (dev && dev.platform) || 'linux';
      const show = {
        steam: !!caps.steam, proton: !!caps.proton && spec.windowsGame !== false,
        desktop: !!caps.desktop, menu: !!caps.menu, saves: !!(spec.saveDirs || []).length,
      };
      const defaults = { steam: true, proton: true, desktop: platform !== 'linux', menu: true, saves: false };
      $('.inst-label', boxes.menu.wrap).textContent = platform === 'windows' ? 'Start menu entry' : 'App menu entry';
      for (const k of Object.keys(boxes)) {
        boxes[k].wrap.hidden = !show[k];
        boxes[k].input.checked = typeof saved[k] === 'boolean' ? saved[k] : defaults[k];
      }
      optionsSet.hidden = !Object.values(show).some(Boolean);
      const canRun = caps.can_run !== false;
      runNote.hidden = canRun;
      runNote.textContent = canRun ? '' : (caps.run_note || 'This device cannot run this game. You can still download the files.');
      goBtn.textContent = canRun ? 'Install' : `Download to this ${PLATFORM_NOUN[platform] || 'device'}`;
      fillSummary();
    }
    function fillSummary() {
      const dev = current();
      const loc = locations(dev).find((l) => l.path === locSel.value) || {};
      const need = spec.size, free = loc.free_bytes;
      if (typeof need !== 'number' || need < 0 || typeof free !== 'number' || free < 0) {
        fits = true;
        summary.textContent = typeof need === 'number' && need >= 0 ? `Needs ${fmtBytes(need)}.` : 'The size is not counted yet, so free space cannot be checked.';
      } else {
        fits = free >= need;
        summary.textContent = fits ? `Needs ${fmtBytes(need)}. ${fmtBytes(free)} free there, after install: ${fmtBytes(free - need)}.`
          : `Needs ${fmtBytes(need)}, but only ${fmtBytes(free)} is free there. Choose another location or free some space.`;
      }
      summary.classList.toggle('bad', !fits);
      if (fits) goBtn.removeAttribute('aria-disabled'); else goBtn.setAttribute('aria-disabled', 'true');
    }
    devSel.addEventListener('change', fillDevice);
    locSel.addEventListener('change', fillSummary);

    const form = h('form', {
      onsubmit: async (e) => {
        e.preventDefault();
        err.textContent = '';
        const dev = current();
        if (!dev || !dev.can_install) { err.textContent = 'Choose a device that can take this game.'; return; }
        if (!fits) { err.textContent = 'It does not fit in that location.'; return; }
        const options = { location: locSel.value };
        for (const k of Object.keys(boxes)) options[k] = !boxes[k].wrap.hidden && boxes[k].input.checked;
        goBtn.setAttribute('aria-disabled', 'true');
        try {
          const r = await spec.submit(dev.id, options);
          saveChoices(dev.id, options);
          d.close();
          if (r && r.message) say(r.message);
          poll(true);
        } catch (ex) {
          err.textContent = ex.message;
          goBtn.removeAttribute('aria-disabled');
        }
      },
    },
    h('h2', { id: 'install-title', text: spec.title }),
    h('div', { class: 'field' }, h('label', { for: 'inst-device', text: 'Device' }), devSel),
    h('div', { class: 'field' }, h('label', { for: 'inst-location', text: 'Install location' }), locSel),
    summary, runNote, optionsSet, err,
    h('div', { class: 'confirm-actions' }, cancelBtn, goBtn));

    devSel.value = String(able[0].id);
    fillDevice();
    d.replaceChildren(form);
    d.addEventListener('close', () => { d.replaceChildren(); if (opener && opener.isConnected) opener.focus(); }, { once: true });
    d.showModal();
    devSel.focus();
  }

  /* ================= Shared pieces ================= */
  // Emulated games (2.1) name their console and emulator; PC games say Windows (Proton) or native.
  const runsAs = (g) => (g.kind === 'rom' ? `${g.system_name || 'Console'} game, plays with ${g.emulator || 'an emulator'} (EmuDeck)`
    : g.proton ? 'Windows game, runs with Proton' : 'Native');
  const emptyEl = (text, ...more) => h('p', { class: 'empty' }, text, ...more);
  const onlinePill = (id, online) =>
    h('span', { class: 'pill ' + (online ? 'on' : 'off'), 'data-online-for': id, text: online ? 'Online' : 'Offline' });
  function pageHead(title, ...extra) {
    return h('div', { class: 'page-head' }, h('h1', { tabindex: '-1', text: title }), ...extra);
  }
  function setTitle(t) {
    document.title = t ? `${t} - Armillary` : 'Armillary';
    $('#topbar-title').textContent = t || 'Armillary';
  }
  function householdText(hh) {
    hh = hh || {};
    const total = (hh.up || 0) + (hh.down || 0);
    return total ? `${hh.label} (${hh.up} of ${total} recommend)` : (hh.label || 'No reviews yet');
  }
  function shelf(id, title, items, make, emptyText) {
    if (!items.length && !emptyText) return null;
    return h('section', { class: 'shelf', 'aria-labelledby': 'h-' + id },
      h('h2', { id: 'h-' + id, class: 'shelf-title', text: title }),
      items.length ? h('ul', { class: 'capsules' }, items.map(make)) : emptyEl(emptyText));
  }
  /* ---------- Game cards: cover art with corner badges ---------- */
  const TRANSIT = new Set(['queued', 'uploading', 'processing']);
  const isMine = (devId) => S.mine.has(String(devId));
  const installedForMe = (g) => (g.installed_on || []).some(isMine);
  // The newest bring job for a device-only game (jobs carry the device and the name, not the key).
  function uploadJob(devId, name) {
    return S.jobs.filter((j) => j.action === 'upload' && String(j.device_id) === String(devId) && j.name === name)
      .sort((a, b) => (b.created || 0) - (a.created || 0))[0] || null;
  }
  function badge(label, content, cls) {
    return h('span', { class: 'badge-ico ' + (cls || ''), role: 'img', 'aria-label': label, title: label }, content);
  }
  // Progress ring; an unknown progress draws a fixed quarter arc.
  function ringEl(p) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'ring');
    svg.setAttribute('aria-hidden', 'true');
    for (const cls of ['ring-bg', 'ring-fg']) {
      const c = document.createElementNS(SVG_NS, 'circle');
      for (const [k, v] of [['cx', 12], ['cy', 12], ['r', 9], ['class', cls]]) c.setAttribute(k, v);
      svg.append(c);
    }
    setRing(svg, p);
    return svg;
  }
  function setRing(svg, p) {
    const c = 2 * Math.PI * 9;
    const fg = svg.querySelector('.ring-fg');
    fg.setAttribute('stroke-dasharray', c.toFixed(2));
    fg.setAttribute('stroke-dashoffset', (c * (1 - (typeof p === 'number' ? Math.min(1, Math.max(0, p)) : 0.25))).toFixed(2));
  }
  function badgesFor(e, kind) {
    const out = [];
    if (kind === 'server') {
      out.push(badge('On the server', icon('cloud'), 'b-cloud'));
    } else {
      out.push(badge(`On ${e.device_name} only`, [icon('devices'), h('span', { class: 'badge-text', text: e.device_name })], 'b-device'));
      if (isAdmin() && e.state === 'available') out.push(badge('Can be brought to the server', icon('upload'), 'b-bring'));
      if (TRANSIT.has(e.state)) {
        const j = uploadJob(e.device_id, e.name);
        const b = badge('On its way to the server', ringEl(j ? j.progress : null), 'b-ring');
        b.setAttribute('data-ring-dev', e.device_id);
        b.setAttribute('data-ring-name', e.name);
        out.push(b);
      }
    }
    if (kind === 'server' ? installedForMe(e) : isMine(e.device_id)) out.push(badge('Installed on one of your devices', icon('tick'), 'b-tick'));
    return h('span', { class: 'badges' }, out);
  }
  const cardArt = (e, kind) => h('span', { class: 'card-art' }, coverEl(e), badgesFor(e, kind));
  function capsule(g) {
    return h('li', {},
      h('a', { href: gameHref(g.id), class: 'capsule-link' }, cardArt(g, 'server'),
        h('span', { class: 'capsule-body' },
          h('span', { class: 'capsule-name', text: g.name }),
          h('span', { class: 'capsule-meta ' + labelClass(g.household && g.household.label), text: (g.household && g.household.label) || 'No reviews yet' }),
          g.genres && g.genres.length ? h('span', { class: 'capsule-meta muted', text: g.genres.slice(0, 2).join(', ') }) : null,
          miniJobSlot(g.id))));
  }
  function deviceCapsule(d) {
    return h('li', {},
      h('a', { href: devGameHref(d.device_id, d.key), class: 'capsule-link' }, cardArt(d, 'device'),
        h('span', { class: 'capsule-body' },
          h('span', { class: 'capsule-name', text: d.name }),
          h('span', { class: 'tag-device', text: `On ${d.device_name}` }),
          d.state !== 'available' ? h('span', { class: 'capsule-meta muted', text: INV_WORDS[d.state] || d.state }) : null)));
  }
  // Library grid card: just the art with badges and the name under it, like Steam's library.
  function libCard(e, kind) {
    const href = kind === 'server' ? gameHref(e.id) : devGameHref(e.device_id, e.key);
    return h('li', {}, h('a', { href, class: 'lib-card' }, cardArt(e, kind), h('span', { class: 'lib-name', text: e.name }),
      kind === 'server' ? miniJobSlot(e.id) : null));
  }
  async function loadMine(force) {
    if (!force && S.devices && Date.now() - S.devicesAt < 30000) return S.devices;
    try {
      const d = await api('/ui/api/devices');
      S.devices = d.devices || [];
      S.devicesAt = Date.now();
      S.mine = new Set(S.devices.filter((x) => x.mine).map((x) => String(x.id)));
    } catch (e) { S.devices = S.devices || []; }
    return S.devices;
  }
  function genreChips(genres) {
    return h('ul', { class: 'chips' }, genres.map((g) => h('li', {}, h('a', { class: 'chip', href: genreHref(g), text: g }))));
  }
  function matchItems(st, q) {
    const n = q.toLowerCase();
    const hit = (x) => [x.name, x.developer, ...(x.genres || [])].some((v) => v && String(v).toLowerCase().includes(n));
    return [
      ...(st.games || []).filter(hit).map((g) => ({ item: g, href: gameHref(g.id) })),
      ...(st.device_only || []).filter(hit).map((d) => ({ item: d, href: devGameHref(d.device_id, d.key), device: d.device_name })),
    ];
  }

  /* ---------- Compact job progress for store capsules and game pages ---------- */
  function miniJobSlot(gameId) {
    const slot = h('span', { class: 'mini-job', 'data-active-game': gameId, hidden: true });
    fillMiniJob(slot);
    return slot;
  }
  function fillMiniJob(slot) {
    const id = slot.getAttribute('data-active-game');
    const j = S.jobs.find((x) => String(x.game_id) === id && !FINISHED.has(x.state));
    if (!j) { slot.hidden = true; return; }
    slot.hidden = false;
    let bar = $('progress', slot), txt = $('.mini-text', slot);
    if (!bar) {
      bar = h('progress', { max: '1', 'aria-label': `${j.name} progress` });
      txt = h('span', { class: 'mini-text' });
      slot.replaceChildren(bar, txt);
    }
    bar.value = j.progress || 0;
    const verb = { install: 'Installing on', uninstall: 'Removing from', upload: 'Coming to the server from', p2p: 'Copying to' }[j.action] || '';
    const speed = j.state === 'running' && j.speed_bps > 0 ? `, ${fmtSpeed(j.speed_bps)}` : '';
    const stage = (j.stages || []).find((s) => s.state === 'active');
    txt.textContent = WAITING.has(j.state) ? `${STATE_WORDS[j.state]}: ${verb} ${j.device_name}`
      : `${verb} ${j.device_name}, ${Math.round((j.progress || 0) * 100)}%${speed}${stage ? '. ' + (stage.label || stage.id) : ''}`;
  }

  /* ================= Store front ================= */
  function featuredGames(games) {
    const rated = games.filter((g) => ratingScore(g) !== null).sort((a, b) => ratingScore(b) - ratingScore(a)).slice(0, 3);
    const out = [...rated];
    for (const g of [...games].sort((a, b) => (b.added || 0) - (a.added || 0))) {
      if (out.length >= 6) break;
      if (!out.includes(g)) out.push(g);
    }
    return out;
  }

  // Featured carousel: pause button, arrow keys, no auto-advance with reduced motion.
  function carousel(items) {
    const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
    let i = 0, playing = !reduced && items.length > 1, timer = null, held = false;
    const slides = items.map((g, n) => h('div', {
      class: 'slide', role: 'group', 'aria-roledescription': 'slide', 'aria-label': `${n + 1} of ${items.length}: ${g.name}`, hidden: n !== 0,
    }, heroEl(g.hero_url), h('div', { class: 'slide-info' },
      h('div', { class: 'slide-head' }, coverEl(g),
        h('div', {}, h('h3', { class: 'slide-title' }, h('a', { href: gameHref(g.id), text: g.name })),
          h('p', { class: labelClass(g.household && g.household.label), text: householdText(g.household) }))),
      h('p', { class: 'slide-summary', text: truncate(g.summary, 220) }),
      h('div', { class: 'actions' },
        h('a', { class: 'btn btn-install', href: gameHref(g.id), 'aria-label': `Install ${g.name}, choose a device on its page`, text: 'Install' }),
        g.genres && g.genres[0] ? h('span', { class: 'muted', text: g.genres.slice(0, 3).join(', ') }) : null))));
    const track = h('div', { class: 'slides', 'aria-live': playing ? 'off' : 'polite' }, slides);
    const dots = items.map((g, n) => h('button', {
      type: 'button', class: 'dot', 'aria-label': `Show ${g.name}`, 'aria-current': n === 0 ? 'true' : 'false', onclick: () => show(n),
    }));
    const pauseBtn = h('button', { type: 'button', class: 'btn btn-small', onclick: () => setPlaying(!playing) });
    const region = h('section', { class: 'carousel', 'aria-roledescription': 'carousel', 'aria-label': 'Featured games' },
      track,
      items.length > 1 ? h('div', { class: 'carousel-controls' },
        h('button', { type: 'button', class: 'btn btn-small', 'aria-label': 'Previous featured game', onclick: () => show(i - 1) }, icon('prev')),
        dots,
        h('button', { type: 'button', class: 'btn btn-small', 'aria-label': 'Next featured game', onclick: () => show(i + 1) }, icon('next')),
        reduced ? null : pauseBtn) : null);
    function show(n) {
      i = (n + items.length) % items.length;
      slides.forEach((s, k) => { s.hidden = k !== i; });
      dots.forEach((d, k) => d.setAttribute('aria-current', k === i ? 'true' : 'false'));
    }
    function tick() { if (!held) show(i + 1); }
    function setPlaying(p) {
      playing = p;
      clearInterval(timer);
      if (playing) timer = setInterval(tick, 7000);
      track.setAttribute('aria-live', playing ? 'off' : 'polite');
      pauseBtn.replaceChildren(icon(playing ? 'pause' : 'play'), playing ? 'Pause' : 'Play');
      pauseBtn.setAttribute('aria-label', playing ? 'Pause featured games' : 'Play featured games');
    }
    region.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft') { show(i - 1); e.preventDefault(); }
      if (e.key === 'ArrowRight') { show(i + 1); e.preventDefault(); }
    });
    // Hold rotation while the pointer or keyboard focus is inside.
    region.addEventListener('focusin', () => { held = true; });
    region.addEventListener('focusout', () => { held = false; });
    region.addEventListener('mouseenter', () => { held = true; });
    region.addEventListener('mouseleave', () => { held = false; });
    setPlaying(playing);
    S.cleanup.push(() => clearInterval(timer));
    return region;
  }

  async function pageStore() {
    const [st] = await Promise.all([loadStore(true), loadMine()]);
    setTitle('Store');
    const games = st.games || [], devOnly = st.device_only || [];
    const root = h('div', { class: 'wrap' }, h('h1', { class: 'visually-hidden', tabindex: '-1', text: 'Store' }));
    if (!games.length && !devOnly.length) {
      root.append(emptyEl(isAdmin() ? 'No games yet. Bring one from a device on the ' : 'No games yet. An admin can bring one from a device.',
        isAdmin() ? h('a', { href: '#/admin', text: 'Admin page' }) : null));
      return root;
    }
    if (games.length) root.append(carousel(featuredGames(games)));
    const byAdded = [...games].sort((a, b) => (b.added || 0) - (a.added || 0)).slice(0, 12);
    const byRating = games.filter((g) => ratingScore(g) !== null).sort((a, b) => ratingScore(b) - ratingScore(a)).slice(0, 12);
    add(root, [
      shelf('recent', 'Recently added', byAdded, capsule),
      shelf('top', 'Top rated', byRating, capsule),
      shelf('none', 'Not installed anywhere', games.filter((g) => !(g.installed_on || []).length), capsule),
      shelf('devonly', 'On your devices only', devOnly, deviceCapsule),
      (st.genres || []).length ? h('section', { class: 'shelf', 'aria-labelledby': 'h-genres' },
        h('h2', { id: 'h-genres', class: 'shelf-title', text: 'Browse by genre' }), genreChips(st.genres)) : null,
    ]);
    return root;
  }

  async function pageSearch(r) {
    const [st] = await Promise.all([loadStore(), loadMine()]);
    let q = r.params.get('q') || '';
    setTitle(q ? `Search: ${q}` : 'Search');
    const results = h('div', { 'aria-live': 'polite' });
    const input = h('input', { id: 'page-search', type: 'search', autocomplete: 'off', value: q });
    const draw = () => {
      const found = q.trim() ? matchItems(st, q.trim()) : [];
      results.replaceChildren(!q.trim() ? h('p', { class: 'muted', text: 'Type part of a name, a developer or a genre.' })
        : found.length ? h('div', {}, h('p', { class: 'muted', text: plural(found.length, 'game') + ' found' }),
          h('ul', { class: 'capsules' }, found.map((f) => f.device ? deviceCapsule(f.item) : capsule(f.item))))
          : emptyEl(`No games match "${q}". Try a shorter word or browse by genre.`));
    };
    input.addEventListener('input', () => {
      q = input.value;
      history.replaceState(null, '', '#/search' + (q ? '?q=' + encodeURIComponent(q) : ''));
      setTitle(q ? `Search: ${q}` : 'Search');
      draw();
    });
    draw();
    return h('div', { class: 'wrap' }, pageHead('Search'),
      h('form', { class: 'field', role: 'search', onsubmit: (e) => e.preventDefault() },
        h('label', { for: 'page-search', text: 'Search games' }), input),
      results,
      (st.genres || []).length ? h('section', { class: 'shelf' }, h('h2', { class: 'shelf-title', text: 'Browse by genre' }), genreChips(st.genres)) : null);
  }

  async function pageGenre(r) {
    const [st] = await Promise.all([loadStore(), loadMine()]);
    const name = r.parts[1] || '';
    setTitle(name);
    const has = (x) => (x.genres || []).includes(name);
    const games = (st.games || []).filter(has), dev = (st.device_only || []).filter(has);
    return h('div', { class: 'wrap' }, pageHead(name),
      games.length || dev.length ? h('ul', { class: 'capsules' }, games.map(capsule), dev.map(deviceCapsule))
        : emptyEl('No games in this genre yet.'),
      h('section', { class: 'shelf' }, h('h2', { class: 'shelf-title', text: 'Other genres' }), genreChips(st.genres || [])));
  }

  /* ================= Game page ================= */
  function gallery(shots, name) {
    if (!shots.length) return null;
    let cur = 0;
    const n = shots.length;
    const img = h('img', { src: shots[0], alt: `${name} screenshot 1 of ${n}`, loading: 'lazy' });
    const main = h('button', { type: 'button', class: 'shot-main', 'aria-label': `Open screenshot 1 of ${n} full size` },
      h('div', { class: 'shot' }, img));
    main.addEventListener('click', () => openLightbox(shots, cur, name, main));
    const thumbs = shots.map((src, k) => h('button', {
      type: 'button', 'aria-label': `Show screenshot ${k + 1} of ${n}`, 'aria-current': k === 0 ? 'true' : 'false', onclick: () => pick(k),
    }, h('div', { class: 'shot' }, h('img', { src, alt: '', loading: 'lazy' }))));
    function pick(k) {
      cur = k;
      img.src = shots[k];
      img.alt = `${name} screenshot ${k + 1} of ${n}`;
      main.setAttribute('aria-label', `Open screenshot ${k + 1} of ${n} full size`);
      thumbs.forEach((t, x) => t.setAttribute('aria-current', x === k ? 'true' : 'false'));
    }
    const list = h('ul', { class: 'thumbs', 'aria-label': 'Screenshots' }, thumbs.map((t) => h('li', {}, t)));
    list.addEventListener('keydown', (e) => {
      const k = thumbs.indexOf(document.activeElement);
      if (k < 0) return;
      if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
        const nk = (k + (e.key === 'ArrowRight' ? 1 : -1) + n) % n;
        thumbs[nk].focus();
        pick(nk);
        e.preventDefault();
      }
    });
    return h('section', { class: 'gallery', 'aria-label': `${name} screenshots` }, main, n > 1 ? list : null);
  }

  function reviewSummary(g) {
    const r = g.rating || {};
    return h('dl', { class: 'facts' },
      h('dt', { text: 'Household' }),
      h('dd', { class: labelClass(g.household && g.household.label), text: householdText(g.household) }),
      h('dt', { text: 'Critics' }),
      h('dd', { text: typeof r.critics === 'number' ? `${Math.round(r.critics)} out of 100 from ${plural(r.critics_count || 0, 'critic')}` : 'No score yet' }),
      h('dt', { text: 'Players' }),
      h('dd', { text: typeof r.users === 'number' ? `${Math.round(r.users)} out of 100 from ${plural(r.users_count || 0, 'player rating')} on IGDB` : 'No score yet' }));
  }
  function facts(g) {
    const rows = [['Released', g.release_year], ['Developer', g.developer], ['Publisher', g.publisher],
      ['Modes', (g.modes || []).join(', ')]].filter(([, v]) => v);
    return rows.length ? h('dl', { class: 'facts' }, rows.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: String(v) })])) : null;
  }
  function tagList(g) {
    const genres = g.genres || [], themes = g.themes || [];
    if (!genres.length && !themes.length) return null;
    return h('ul', { class: 'chips', 'aria-label': 'Tags' },
      genres.map((x) => h('li', {}, h('a', { class: 'chip', href: genreHref(x), text: x }))),
      themes.map((x) => h('li', {}, h('span', { class: 'chip chip-plain', text: x }))));
  }

  function installBox(g) {
    const box = h('section', { class: 'buy', 'aria-labelledby': 'buy-h' }, h('h2', { id: 'buy-h', text: `Install ${g.name}` }));
    const devs = g.devices || [];
    if (!devs.length) {
      box.append(h('p', {}, 'You have no devices yet. ', h('a', { href: '#/devices', text: 'Add a device' }), ' to install games.'));
    } else {
      const able = devs.filter((d) => d.can_install);
      const btn = h('button', { type: 'button', class: 'btn btn-install', 'aria-label': `Install ${g.name}`, 'aria-haspopup': 'dialog' }, icon('downloads'), 'Install');
      btn.addEventListener('click', () => installDialog({
        title: `Install ${g.name}`, size: g.size_bytes, devices: devs, saveDirs: g.save_dirs || [],
        windowsGame: !!g.proton, protonTool: g.proton_tool, launchOptions: g.launch_options,
        submit: (device, options) => post('/ui/api/install', { game: g.id, device, options }),
      }));
      box.append(h('div', { class: 'inline-form' }, btn, downloadMenu(g)),
        h('p', { class: 'muted', text: able.length ? `Can go on: ${able.map((d) => d.name).join(', ')}.`
          : 'None of your devices can take this game right now. Choose Install to see why.' }));
      const installed = devs.filter((d) => d.installed);
      if (installed.length) {
        box.append(h('ul', { class: 'installed-list', 'aria-label': 'Installed on' }, installed.map((d) => {
          const li = h('li', {}, h('span', { text: `Installed on ${d.name}` }), onlinePill(d.id, d.online));
          li.append(h('button', {
            type: 'button', class: 'btn btn-small', 'aria-label': `Uninstall ${g.name} from ${d.name}`, text: 'Uninstall',
            onclick: (e) => uninstall(g.id, g.name, d.id, d.name, e.currentTarget),
          }));
          return li;
        })));
      }
    }
    box.append(miniJobSlot(g.id));
    return box;
  }
  function downloadMenu(g) {
    const dl = g.downloads || {};
    if (!dl.zip && !dl.archive) return null;
    return h('details', { class: 'menu' }, h('summary', { class: 'btn', 'aria-label': `Download ${g.name}` }, 'Download'),
      h('ul', { class: 'menu-list' },
        dl.zip ? h('li', {}, h('a', { href: dl.zip, download: true, text: `ZIP file (${fmtBytes(g.size_bytes)} unpacked)` })) : null,
        dl.archive ? h('li', {}, h('a', { href: dl.archive, download: true, text: `Archive, tar.zst (${fmtBytes(g.archive_bytes)})` })) : null));
  }
  async function uninstall(gameId, gameName, devId, devName, btn) {
    const yes = await confirmBox({ text: `Uninstall ${gameName} from ${devName}?`, detail: 'You can install it again from the store.', ok: 'Uninstall' });
    if (!yes) return;
    const r = await act(btn, () => post('/ui/api/uninstall', { game: gameId, device: devId }));
    if (r) { poll(true); }
  }

  function trailers(g) {
    const ids = (g.videos || []).filter((v) => /^[A-Za-z0-9_-]{6,20}$/.test(v));
    if (!ids.length) return null;
    return h('section', { 'aria-labelledby': 'h-trailers' }, h('h2', { id: 'h-trailers', text: 'Trailers' }),
      h('ul', { class: 'trailers' }, ids.map((id, k) => h('li', {}, h('a', {
        class: 'btn', href: `https://www.youtube.com/watch?v=${id}`, target: '_blank', rel: 'noopener noreferrer',
        'aria-label': `Watch trailer${ids.length > 1 ? ' ' + (k + 1) : ''} for ${g.name} on YouTube (opens a new tab)`,
      }, icon('play'), 'Watch trailer')))));
  }

  /* ---------- Ratings and reviews from outside the house (2.3): IGDB, Metacritic via RAWG, Steam ---------- */
  const fmtNum = (n) => Number(n || 0).toLocaleString('en-GB');
  const band = (v) => (typeof v !== 'number' ? 'band-none' : v >= 75 ? 'band-high' : v >= 50 ? 'band-mid' : 'band-low');
  const newTab = (text) => [text, h('span', { class: 'visually-hidden', text: ' (opens a new tab)' })];
  function scoreChip({ value, unit, label, sub, href, score }) {
    const kids = [h('span', { class: 'score-val' }, String(value), unit ? h('span', { class: 'score-unit', text: unit }) : null),
      h('span', { class: 'score-label', text: label }), sub ? h('span', { class: 'score-sub', text: sub }) : null];
    const cls = 'score-chip ' + band(score);
    return h('li', {}, href
      ? h('a', { class: cls, href, target: '_blank', rel: 'noopener noreferrer' }, kids, newTab(''))
      : h('div', { class: cls }, kids));
  }
  function ratingsSection(g) {
    const x = g.external_reviews || {};
    const sec = h('section', { class: 'ratings', 'aria-labelledby': 'h-ratings' }, h('h2', { id: 'h-ratings', text: 'Ratings and reviews' }));
    const chips = [];
    if (x.critic) {
      chips.push(scoreChip({ value: x.critic.score, unit: '/100', label: 'Critics (IGDB)', score: x.critic.score,
        sub: x.critic.count ? `from ${plural(x.critic.count, 'critic review')}` : '' }));
    }
    if (x.metacritic) {
      chips.push(scoreChip({ value: x.metacritic.score, unit: '/100', label: 'Metacritic (via RAWG)', score: x.metacritic.score,
        sub: 'Score as listed on RAWG', href: x.metacritic.url }));
    }
    const st = x.steam;
    if (st && (st.total || st.summary)) {
      chips.push(scoreChip({ value: typeof st.positive_pct === 'number' ? st.positive_pct : '-', unit: typeof st.positive_pct === 'number' ? '%' : '',
        label: 'Steam users', score: st.positive_pct,
        sub: [st.summary, st.total ? `${fmtNum(st.total)} reviews` : ''].filter(Boolean).join(', '), href: st.url }));
    }
    if (x.users) {
      chips.push(scoreChip({ value: x.users.score, unit: '/100', label: 'IGDB users', score: x.users.score,
        sub: x.users.count ? `from ${plural(x.users.count, 'player rating')}` : '' }));
    }
    if (chips.length) sec.append(h('ul', { class: 'score-chips', 'aria-label': 'Scores' }, chips));
    const ex = (st && st.excerpts) || [];
    if (ex.length) {
      sec.append(h('h3', { id: 'h-steam-reviews', text: 'What Steam players say' }),
        h('div', { class: 'ext-reviews' }, ex.slice(0, 5).map((rv, k) => h('article', { class: 'review', 'aria-labelledby': `steam-rv-${k}` },
          h('p', { id: `steam-rv-${k}`, class: 'review-verdict ' + (rv.recommended ? 'up' : 'down') },
            icon(rv.recommended ? 'up' : 'down'), rv.recommended ? 'Recommended' : 'Not recommended',
            h('span', { class: 'visually-hidden', text: ` by a Steam player, review ${k + 1} of ${Math.min(ex.length, 5)}` })),
          h('p', { class: 'review-meta', text: [rv.playtime_hours ? `${fmtNum(rv.playtime_hours)} hours on record` : '',
            rv.date ? fmtDate(rv.date) : ''].filter(Boolean).join(', ') }),
          h('p', { class: 'review-text', text: rv.text }),
          rv.url ? h('p', { class: 'review-link' }, h('a', { href: rv.url, target: '_blank', rel: 'noopener noreferrer' }, newTab('Read on Steam'))) : null))));
    }
    if (!chips.length && !ex.length) {
      sec.append(emptyEl(x.pending ? 'Ratings are being fetched. They show the next time you open this page.' : 'No ratings from outside the house yet.'));
    }
    const credits = [x.critic || x.users ? 'IGDB' : null, st ? 'Steam' : null, x.metacritic ? 'RAWG' : null].filter(Boolean);
    if (credits.length) {
      sec.append(h('p', { class: 'muted credit', text: `Scores from ${credits.join(', ').replace(/, ([^,]*)$/, ' and $1')}${x.updated ? `, checked ${fmtDate(x.updated)}` : ''}.` }));
    }
    return sec;
  }

  function reviewsSection(g) {
    const sec = h('section', { class: 'reviews', 'aria-labelledby': 'h-reviews' },
      h('h2', { id: 'h-reviews', tabindex: '-1', text: 'Household reviews' }),
      h('p', { class: labelClass(g.household && g.household.label), text: householdText(g.household) }));
    const mine = g.my_review;
    const form = reviewForm(g, mine, sec);
    form.hidden = true;
    const toggle = h('button', { type: 'button', class: 'btn', 'aria-expanded': 'false', text: mine ? 'Edit your review' : 'Write a review' });
    toggle.addEventListener('click', () => {
      form.hidden = !form.hidden;
      toggle.setAttribute('aria-expanded', String(!form.hidden));
      if (!form.hidden) $('input', form).focus();
    });
    const tools = h('div', { class: 'actions' }, toggle);
    if (mine) {
      tools.append(h('button', {
        type: 'button', class: 'btn btn-danger', text: 'Delete your review',
        onclick: async (e) => {
          const btn = e.currentTarget;
          if (!await confirmBox({ text: `Delete your review of ${g.name}?`, ok: 'Delete' })) return;
          if (await act(btn, () => post('/ui/api/review-delete', { game: g.id }))) reloadReviews(g.id, sec);
        },
      }));
    }
    sec.append(tools, form);
    const list = g.reviews || [];
    sec.append(list.length ? h('div', {}, list.map((rv) => h('article', { class: 'review', 'aria-label': `Review by ${rv.name || rv.user}` },
      h('p', { class: 'review-verdict ' + (rv.recommend ? 'up' : 'down') }, icon(rv.recommend ? 'up' : 'down'), rv.recommend ? 'Recommended' : 'Not recommended'),
      h('p', { class: 'review-meta', text: `${rv.name || rv.user}${rv.mine ? ' (your review)' : ''}, ${fmtDate(rv.created)}` }),
      rv.text ? h('p', { class: 'review-text', text: rv.text }) : null)))
      : emptyEl('No reviews yet. Be the first in the house to say what you think.'));
    return sec;
  }
  function reviewForm(g, mine, sec) {
    const uid = 'rv-' + Math.random().toString(36).slice(2, 8);
    const yes = h('input', { type: 'radio', name: uid, value: 'yes', checked: !mine || mine.recommend });
    const no = h('input', { type: 'radio', name: uid, value: 'no', checked: !!mine && !mine.recommend });
    const text = h('textarea', { id: uid + '-text', maxlength: '4000' });
    text.value = mine ? mine.text || '' : '';
    const btn = h('button', { type: 'submit', class: 'btn btn-primary', text: mine ? 'Update review' : 'Post review' });
    return h('form', {
      class: 'panel',
      onsubmit: async (e) => {
        e.preventDefault();
        const r = await act(btn, () => post('/ui/api/review', { game: g.id, recommend: yes.checked, text: text.value.trim() }));
        if (r) reloadReviews(g.id, sec);
      },
    },
    h('fieldset', {}, h('legend', { text: `Do you recommend ${g.name}?` }),
      h('label', { class: 'radio' }, yes, icon('up'), 'Yes, recommended'),
      h('label', { class: 'radio' }, no, icon('down'), 'No, not recommended')),
    h('div', { class: 'field' }, h('label', { for: uid + '-text', text: 'Your review (optional)' }), text),
    btn);
  }
  async function reloadReviews(id, sec) {
    try {
      const fresh = await api('/ui/api/game/' + encodeURIComponent(id));
      const next = reviewsSection(fresh);
      sec.replaceWith(next);
      $('#h-reviews').focus();
    } catch (e) { say(e.message, true); }
  }

  async function pageGame(r) {
    const [g] = await Promise.all([api('/ui/api/game/' + encodeURIComponent(r.parts[1] || '')), loadMine()]);
    setTitle(g.name);
    const cacheWords = {
      ready: 'Ready to install', preparing: 'Being prepared on the server',
      absent: 'Packed. The first install unpacks it, so it takes a little longer.', failed: 'Unpacking failed last time. An admin may need to look at it.',
    };
    const sys = [['Size', fmtBytes(g.size_bytes)], ['Files', typeof g.files === 'number' ? String(g.files) : ''],
      ['Download', g.archive_bytes ? `${fmtBytes(g.archive_bytes)} packed` : ''],
      ['Runs as', runsAs(g)], ['Server copy', cacheWords[g.cache_state] || '']].filter(([, v]) => v);
    return h('article', { class: 'game' },
      h('div', { class: 'game-banner' }, heroEl(g.hero_url)),
      h('div', { class: 'wrap' },
        h('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, h('a', { href: '#/', text: 'Store' }), ' / ',
          g.genres && g.genres[0] ? [h('a', { href: genreHref(g.genres[0]), text: g.genres[0] }), ' / '] : null,
          h('span', { 'aria-current': 'page', text: g.name })),
        h('h1', { class: 'game-title', tabindex: '-1', text: g.name }),
        h('div', { class: 'game-top' },
          gallery(g.screenshots || [], g.name) || heroEl(g.hero_url),
          h('div', { class: 'game-side panel' }, cardArt(g, 'server'), h('p', { text: g.summary || 'No summary yet.' }), reviewSummary(g), facts(g), tagList(g))),
        installBox(g),
        h('div', { class: 'game-cols' },
          h('div', {},
            h('section', { 'aria-labelledby': 'h-about' }, h('h2', { id: 'h-about', text: `About ${g.name}` }),
              h('p', { class: 'prose', text: g.summary || 'No summary yet.' }),
              g.storyline ? [h('h3', { text: 'Storyline' }), h('p', { class: 'prose', text: g.storyline })] : null),
            trailers(g),
            ratingsSection(g),
            reviewsSection(g)),
          h('aside', { class: 'panel', 'aria-labelledby': 'h-system' },
            h('h2', { id: 'h-system', text: 'System' }),
            h('dl', { class: 'facts' }, sys.map(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
            g.exe ? h('p', { class: 'muted' }, 'Start file ', h('code', { text: g.exe })) : null,
            g.igdb_url ? h('p', {}, h('a', { href: g.igdb_url, target: '_blank', rel: 'noopener noreferrer', text: 'More on IGDB (opens a new tab)' })) : null)),
        g.can_admin && isAdmin() ? adminSection(g) : null));
  }

  /* ---------- Admin section at the bottom of a server game page ---------- */
  function adminSection(g) {
    const id = g.id;
    const uid = 'adm';

    // Edit name, start file, launch options and Proton.
    const nameIn = h('input', { id: uid + '-name', value: g.name });
    const exeIn = h('input', { id: uid + '-exe', value: g.exe || '' });
    const argsIn = h('input', { id: uid + '-args', value: g.args || '' });
    const protonIn = h('input', { type: 'checkbox', id: uid + '-proton', checked: !!g.proton });
    const saveBtn = h('button', { type: 'submit', class: 'btn btn-primary', text: 'Save', 'aria-label': `Save changes to ${g.name}` });
    const edit = h('details', {}, h('summary', { text: 'Edit' }),
      h('form', {
        class: 'inline-form',
        onsubmit: async (e) => {
          e.preventDefault();
          const r = await act(saveBtn, () => post('/ui/api/game-edit', { game: id, name: nameIn.value.trim(), exe: exeIn.value.trim(), args: argsIn.value, proton: protonIn.checked }));
          if (r) S.store = null;
        },
      }, h('label', { for: uid + '-name' }, 'Name', nameIn), h('label', { for: uid + '-exe' }, 'Start file', exeIn),
      h('label', { for: uid + '-args' }, 'Launch options', argsIn), h('label', { class: 'check', for: uid + '-proton' }, protonIn, 'Run with Proton'), saveBtn));

    // Refresh details from IGDB, optionally with a search text.
    const qIn = h('input', { id: uid + '-q', placeholder: g.name });
    const refBtn = h('button', { type: 'submit', class: 'btn', text: 'Refresh details', 'aria-label': `Refresh details for ${g.name}` });
    const refresh = h('details', {}, h('summary', { text: 'Refresh details' }),
      h('form', { class: 'inline-form', onsubmit: (e) => { e.preventDefault(); act(refBtn, () => post('/ui/api/meta-refresh', { game: id, q: qIn.value.trim() })).then((r) => { if (r) S.store = null; }); } },
        h('label', { for: uid + '-q' }, 'Search text (optional)', qIn), refBtn));

    // Pick the right match from candidates.
    const pqIn = h('input', { id: uid + '-pq', placeholder: g.name });
    const findBtn = h('button', { type: 'submit', class: 'btn', text: 'Find matches', 'aria-label': `Find matches for ${g.name}` });
    const cands = h('ul', { class: 'candidates', 'aria-live': 'polite' });
    const pickPanel = h('details', {}, h('summary', { text: 'Pick the right match' }),
      h('form', {
        class: 'inline-form',
        onsubmit: async (e) => {
          e.preventDefault();
          const r = await act(findBtn, () => api(`/ui/api/meta-candidates/${encodeURIComponent(id)}?q=${encodeURIComponent(pqIn.value.trim())}`));
          if (!r) return;
          const list = r.candidates || [];
          cands.replaceChildren(...(list.length ? list.map((c) => h('li', {}, coverEl(c, 'cover-xs'),
            h('div', { class: 'row-main' }, h('strong', { text: `${c.name}${c.year ? ' (' + c.year + ')' : ''}` }), h('span', { class: 'muted', text: truncate(c.summary, 160) })),
            h('button', {
              type: 'button', class: 'btn btn-small', text: 'Use this match', 'aria-label': `Use ${c.name}${c.year ? ' (' + c.year + ')' : ''} for ${g.name}`,
              onclick: (ev) => act(ev.currentTarget, () => post('/ui/api/meta-pick', { game: id, igdb_id: c.igdb_id })).then((x) => { if (x) S.store = null; }),
            }))) : [h('li', { class: 'muted', text: 'No matches. Try other words.' })]));
        },
      }, h('label', { for: uid + '-pq' }, 'Search text', pqIn), findBtn), cands);

    // Cover upload: raw body with the file's own Content-Type.
    const file = h('input', { type: 'file', id: uid + '-cover', accept: 'image/jpeg,image/png' });
    const upBtn = h('button', { type: 'submit', class: 'btn', text: 'Upload cover', 'aria-label': `Upload cover for ${g.name}` });
    const coverPanel = h('details', {}, h('summary', { text: 'Cover' }),
      h('form', {
        class: 'inline-form',
        onsubmit: async (e) => {
          e.preventDefault();
          const f = file.files[0];
          if (!f) { say('Choose a JPEG or PNG file first.', true); return; }
          if (!['image/jpeg', 'image/png'].includes(f.type)) { say('The cover must be a JPEG or PNG image.', true); return; }
          if (f.size > 5 * 1024 * 1024) { say('The cover is over 5 MB. Choose a smaller image.', true); return; }
          const r = await act(upBtn, () => api(`/ui/api/game/${encodeURIComponent(id)}/cover`, { method: 'POST', headers: { 'Content-Type': f.type, 'X-Requested-With': 'hg' }, body: f }));
          if (!r) return;
          S.store = null;
          try {
            const full = await api('/ui/api/game/' + encodeURIComponent(id));
            const old = $('.game-side .card-art .cover');
            if (old && full.cover_url) old.replaceWith(coverEl({ name: full.name, cover_url: full.cover_url + (full.cover_url.includes('?') ? '&' : '?') + 't=' + Date.now() }));
          } catch (err) { /* the upload worked; the picture refreshes next visit */ }
        },
      }, h('label', { for: uid + '-cover' }, 'JPEG or PNG, up to 5 MB', file), upBtn));

    const delBtn = h('button', { type: 'button', class: 'btn btn-danger', text: 'Delete from library', 'aria-label': `Delete ${g.name} from the library` });
    delBtn.addEventListener('click', async () => {
      const yes = await confirmBox({ text: `Delete ${g.name} from the library?`, detail: 'The server copy is removed. Copies already installed on devices stay there.', ok: 'Delete' });
      if (!yes) return;
      if (await act(delBtn, () => post('/ui/api/game-delete', { game: id }))) { S.store = null; location.hash = '#/'; }
    });
    return h('section', { class: 'panel admin-section', 'aria-labelledby': 'h-admin' },
      h('h2', { id: 'h-admin', text: 'Admin' }),
      h('div', { class: 'admin-tools' }, edit, refresh, pickPanel, coverPanel),
      h('div', { class: 'actions' }, delBtn));
  }

  /* ================= Device-only game page ================= */
  async function pageDeviceGame(r) {
    const devId = r.parts[1] || '', key = r.parts[2] || '';
    const [g] = await Promise.all([api(`/ui/api/device-game/${encodeURIComponent(devId)}/${encodeURIComponent(key)}`), loadMine()]);
    setTitle(g.name);
    const box = h('section', { class: 'buy', 'aria-labelledby': 'buy-h' }, h('h2', { id: 'buy-h', text: `Get ${g.name}` }));
    if (g.on_server_as) box.append(h('p', {}, 'This game is also on the server. ', h('a', { href: gameHref(g.on_server_as), text: 'Open its store page' }), ' to install it from there.'));
    const targets = g.targets || [];
    if (!g.source_online) {
      box.append(h('p', { text: `Available when ${g.device_name} is on.` }));
    } else if (!targets.length) {
      box.append(h('p', {}, isMine(g.device_id) && S.mine.size <= 1
        ? `It is already on ${g.device_name}. To copy it to another device, `
        : `You have no device it can be copied to from ${g.device_name}. To get it, `,
      h('a', { href: '#/devices', text: 'add a device' }), isAdmin() ? ' or bring it to the server.' : ' or ask an admin to bring it to the server.'));
    } else {
      const btn = h('button', { type: 'button', class: 'btn btn-install', 'aria-label': `Install ${g.name} from ${g.device_name}`, 'aria-haspopup': 'dialog' },
        icon('downloads'), `Install from ${g.device_name}`);
      btn.addEventListener('click', () => installDialog({
        title: `Install ${g.name} from ${g.device_name}`, size: g.size_bytes, devices: targets, saveDirs: g.save_dirs || [],
        windowsGame: typeof g.proton === 'boolean' ? g.proton : undefined, protonTool: g.proton_tool, launchOptions: g.launch_options,
        submit: (device, options) => post('/ui/api/p2p-install', { source_device: g.device_id, key: g.key, device, options }),
      }));
      box.append(h('div', { class: 'inline-form' }, btn));
    }
    // Admins: a prominent Bring to the server button (accent colour, upload icon), and the transfer stepper while it travels.
    let bringArea = null;
    if (isAdmin() && g.can_admin && !g.on_server_as) {
      const follow = h('div', { class: 'upload-follow', 'data-upload-dev': g.device_id, 'data-upload-name': g.name });
      bringArea = h('section', { class: 'bring-box', 'aria-labelledby': 'bring-h' }, h('h2', { id: 'bring-h', text: 'Bring to the server' }));
      if (g.state === 'available') {
        const b = h('button', { type: 'button', class: 'btn btn-bring', 'aria-haspopup': 'dialog', 'aria-label': `Bring ${g.name} to the server` }, icon('upload'), 'Bring to the server');
        b.addEventListener('click', async () => {
          const r = await bringFlow(g.device_id, g.device_name, g.key, g.name, g.exe || '', b);
          if (r) { b.hidden = true; $('.bring-note', bringArea).textContent = 'Asked for. The progress shows below.'; $('h2', bringArea).focus(); }
        });
        $('h2', bringArea).setAttribute('tabindex', '-1');
        add(bringArea, [h('p', { class: 'bring-note', text: `Copies it from ${g.device_name} into the library so everyone can install it, even when ${g.device_name} is off.` }), b]);
      } else if (TRANSIT.has(g.state)) {
        bringArea.append(h('p', { class: 'bring-note', text: `On its way to the server: ${INV_WORDS[g.state]}.` }));
      }
      bringArea.append(follow);
      fillUploadFollow(follow);
    }
    // 2.7: hide it from the Library's device lists (for you only), or show it again
    const hideBtn = h('button', { type: 'button', class: 'btn btn-small', text: g.hidden ? 'Show in the Library again' : 'Hide from the Library',
      'aria-label': `${g.hidden ? 'Show' : 'Hide'} ${g.name} ${g.hidden ? 'in' : 'from'} the Library` });
    hideBtn.addEventListener('click', async () => {
      if (await act(hideBtn, () => post('/ui/api/hide', { name: g.name, hidden: !g.hidden }))) {
        g.hidden = !g.hidden; S.store = null;
        hideBtn.textContent = g.hidden ? 'Show in the Library again' : 'Hide from the Library';
      }
    });
    box.append(h('p', { class: 'muted small' }, g.hidden ? 'Hidden from your Library lists. ' : 'Not a game you want to see here? ', hideBtn));
    return h('article', { class: 'game' },
      h('div', { class: 'game-banner' }, heroEl(g.hero_url)),
      h('div', { class: 'wrap' },
        h('nav', { class: 'crumbs', 'aria-label': 'Breadcrumb' }, h('a', { href: '#/', text: 'Store' }), ' / ',
          g.genres && g.genres[0] ? [h('a', { href: genreHref(g.genres[0]), text: g.genres[0] }), ' / '] : null,
          h('span', { 'aria-current': 'page', text: g.name })),
        h('h1', { class: 'game-title', tabindex: '-1', text: g.name }),
        h('div', { class: 'game-top' },
          gallery(g.screenshots || [], g.name) || heroEl(g.hero_url),
          h('div', { class: 'game-side panel' }, cardArt(g, 'device'),
            h('p', { class: 'actions' }, h('span', { class: 'tag-device', text: `On ${g.device_name} only` }), onlinePill(g.device_id, g.source_online)),
            h('p', { text: g.summary || 'No summary yet.' }), reviewSummary(g), facts(g), tagList(g))),
        box,
        bringArea,
        h('div', { class: 'game-cols' },
          h('div', {},
            h('section', { 'aria-labelledby': 'h-about' }, h('h2', { id: 'h-about', text: `About ${g.name}` }),
              h('p', { class: 'prose', text: g.summary || 'No summary yet.' }),
              g.storyline ? [h('h3', { text: 'Storyline' }), h('p', { class: 'prose', text: g.storyline })] : null),
            trailers(g),
            ratingsSection(g),
            h('section', { 'aria-labelledby': 'h-reviews' }, h('h2', { id: 'h-reviews', text: 'Household reviews' }),
              emptyEl('Reviews open once the game is on the server.'))),
          h('aside', { class: 'panel', 'aria-labelledby': 'h-system' }, h('h2', { id: 'h-system', text: 'System' }),
            h('dl', { class: 'facts' },
              h('dt', { text: 'Size' }), h('dd', { text: fmtBytes(g.size_bytes) }),
              h('dt', { text: 'Where' }), h('dd', { text: `${INV_WORDS[g.state] || g.state} (${g.device_name})` }),
              typeof g.proton === 'boolean' || g.kind ? [h('dt', { text: 'Runs as' }), h('dd', { text: runsAs(g) })] : null,
              g.folder ? [h('dt', { text: 'Folder' }), h('dd', {}, h('code', { text: g.folder }))] : null),
            g.exe ? h('p', { class: 'muted' }, 'Start file ', h('code', { text: g.exe })) : null))));
  }
  // Shows the bring job (stepper, progress, Pause, Resume, Cancel) on a device-only page; patched by the poll.
  function fillUploadFollow(slot) {
    const j = uploadJob(slot.getAttribute('data-upload-dev'), slot.getAttribute('data-upload-name'));
    const shown = slot.firstElementChild;
    if (!j) return;
    if (shown && shown.dataset.jobId === String(j.id)) { patchJobEl(shown, j); return; }
    if (FINISHED.has(j.state) && !shown) return;
    if (!slot.contains(document.activeElement)) slot.replaceChildren(jobEl(j, 'follow'));
  }

  /* ================= Library: one grid for everyone ================= */
  async function pageLibrary(r) {
    const [st] = await Promise.all([loadStore(true), loadMine(true)]);
    setTitle('Library');
    const items = [
      ...(st.games || []).map((e) => ({ e, kind: 'server' })),
      ...(st.device_only || []).map((e) => ({ e, kind: 'device' })),
    ].sort((a, b) => a.e.name.localeCompare(b.e.name));
    // 2.7: things hidden from device lists (installers such as Vortex, or anything a person hides) show only under Hidden
    const seen = (x) => !(x.kind === 'device' && x.e.hidden);
    const FILTERS = [
      ['all', 'All', seen],
      ['server', 'On the server', (x) => x.kind === 'server'],
      ['device', 'On devices only', (x) => x.kind === 'device' && seen(x)],
      ['installed', 'Installed', (x) => seen(x) && (x.kind === 'server' ? installedForMe(x.e) : isMine(x.e.device_id))],
    ];
    if (isAdmin()) FILTERS.push(['bring', 'Can be brought to the server', (x) => x.kind === 'device' && seen(x) && x.e.state === 'available']);
    if (items.some((x) => !seen(x))) FILTERS.push(['hidden', 'Hidden', (x) => !seen(x)]);
    let current = FILTERS.some((f) => f[0] === r.params.get('show')) ? r.params.get('show') : 'all';
    const grid = h('ul', { class: 'lib-grid' });
    // 2.2: admins can tick several device games and bring them all to the server in one go.
    let selecting = false;
    const picked = new Set();
    const pickId = (e) => e.device_id + '|' + e.key;
    const bringable = () => items.filter((x) => x.kind === 'device' && !x.e.hidden && x.e.state === 'available');
    const pickList = h('ul', { class: 'pick-list', hidden: true, 'aria-label': 'Games that can be brought to the server' });
    const pickInfo = h('p', { class: 'pick-info', 'aria-live': 'polite' });
    const goBtn = h('button', { type: 'button', class: 'btn btn-bring', onclick: () => bringMany() });
    const bar = h('div', { class: 'pick-bar', hidden: true, role: 'region', 'aria-label': 'Bring the selected games' },
      pickInfo,
      h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'btn btn-small', text: 'Select all', onclick: () => { bringable().forEach((x) => picked.add(pickId(x.e))); draw(); } }),
        h('button', { type: 'button', class: 'btn btn-small', text: 'Clear', onclick: () => { picked.clear(); draw(); } }),
        goBtn,
        h('button', { type: 'button', class: 'btn btn-small', text: 'Done', onclick: () => { selecting = false; picked.clear(); draw(); } })));
    const selBtn = isAdmin() ? h('button', { type: 'button', class: 'btn btn-small', 'aria-pressed': 'false', text: 'Select several to bring',
      onclick: () => { selecting = !selecting; picked.clear(); draw(); } }) : null;
    function pickSummary() {
      const chosen = bringable().filter((x) => picked.has(pickId(x.e)));
      const known = chosen.filter((x) => x.e.size_bytes >= 0);
      const total = known.reduce((s, x) => s + x.e.size_bytes, 0);
      return { chosen, total, unknown: chosen.length - known.length };
    }
    async function bringMany() {
      const { chosen, total, unknown } = pickSummary();
      if (!chosen.length) return;
      let free = -1;
      try {
        free = (await api(`/ui/api/bring-check?device=${encodeURIComponent(chosen[0].e.device_id)}&key=${encodeURIComponent(chosen[0].e.key)}`)).server_free_bytes;
      } catch (e) { /* the server's own check refuses a game that does not fit */ }
      const fits = free < 0 || total <= free;
      const sizeText = `Together about ${fmtBytes(total)}${unknown ? ` (${plural(unknown, 'game')} not counted yet)` : ''}.`;
      const yes = await confirmBox({
        text: `Bring ${plural(chosen.length, 'game')} to the server?`,
        detail: `${sizeText} ${free >= 0 ? `The server has ${fmtBytes(free)} free. ` : ''}${fits
          ? 'They are sent one at a time; games on a device that is off start when it is on.'
          : 'That is more than the server has free: choose fewer games.'}`,
        ok: fits ? `Bring ${chosen.length}` : null, cancel: fits ? 'Cancel' : 'Close', tone: 'primary',
      });
      if (!yes) return;
      goBtn.setAttribute('aria-disabled', 'true');
      const failed = [];
      let queued = 0;
      for (const x of chosen) {
        try { await post('/ui/api/bring', { device: x.e.device_id, key: x.e.key }); queued += 1; } catch (e) { failed.push(`${x.e.name}: ${e.message}`); }
      }
      goBtn.removeAttribute('aria-disabled');
      say(`${plural(queued, 'game')} on the way to the server.${failed.length ? ' Not queued: ' + failed.join('; ') : ''}`, failed.length > 0);
      selecting = false; picked.clear();
      poll(true);
      try { const fresh = await loadStore(true); items.splice(0, items.length, ...[...(fresh.games || []).map((e) => ({ e, kind: 'server' })), ...(fresh.device_only || []).map((e) => ({ e, kind: 'device' }))].sort((a, b) => a.e.name.localeCompare(b.e.name))); } catch (e) { /* the next visit refreshes */ }
      draw();
    }
    const count = h('p', { class: 'muted', 'aria-live': 'polite' });
    const buttons = FILTERS.map(([id, label, test]) => h('button', {
      type: 'button', class: 'btn btn-small filter', 'aria-pressed': String(id === current),
      text: `${label} (${items.filter(test).length})`,
      onclick: () => {
        current = id;
        history.replaceState(null, '', '#/library' + (id === 'all' ? '' : '?show=' + id));
        draw();
      },
    }));
    function draw() {
      if (selBtn) { selBtn.setAttribute('aria-pressed', String(selecting)); selBtn.textContent = selecting ? 'Stop selecting' : 'Select several to bring'; }
      bar.hidden = !selecting; pickList.hidden = !selecting;
      buttons.forEach((b) => { b.hidden = selecting; });
      if (selecting) {
        const list = bringable();
        grid.hidden = true; emptyNote.hidden = list.length > 0;
        emptyNote.textContent = 'No games can be brought to the server just now.';
        count.textContent = `Tick the games to bring: ${plural(list.length, 'game')} can be brought.`;
        pickList.replaceChildren(...list.map((x) => {
          const id = 'pick-' + x.e.device_id + '-' + x.e.key;
          const box = h('input', { type: 'checkbox', id, checked: picked.has(pickId(x.e)) });
          box.addEventListener('change', () => { if (box.checked) picked.add(pickId(x.e)); else picked.delete(pickId(x.e)); draw(); });
          return h('li', { class: 'pick-row' + (picked.has(pickId(x.e)) ? ' picked' : '') },
            box,
            h('label', { for: id },
              x.e.cover_url ? h('img', { src: x.e.cover_url, alt: '', loading: 'lazy' }) : h('span', { class: 'pick-noart', 'aria-hidden': 'true', text: (x.e.name || '?').slice(0, 2).toUpperCase() }),
              h('span', { class: 'pick-name', text: x.e.name }),
              h('span', { class: 'pick-meta', text: `${x.e.device_name}${x.e.device_online ? '' : ' (off)'} · ${x.e.size_bytes >= 0 ? fmtBytes(x.e.size_bytes) : 'size not counted yet'}` })));
        }));
        const { chosen, total, unknown } = pickSummary();
        pickInfo.textContent = chosen.length ? `${plural(chosen.length, 'game')} selected, about ${fmtBytes(total)}${unknown ? ` plus ${unknown} not counted yet` : ''}.` : 'Nothing selected yet.';
        goBtn.textContent = chosen.length ? `Bring ${chosen.length} to the server` : 'Bring to the server';
        if (chosen.length) goBtn.removeAttribute('aria-disabled'); else goBtn.setAttribute('aria-disabled', 'true');
        return;
      }
      const f = FILTERS.find((x) => x[0] === current);
      // counts follow the items (21 Dec: the button said 16 while 14 were already on their way to the server)
      buttons.forEach((b, k) => { b.setAttribute('aria-pressed', String(FILTERS[k][0] === current)); b.textContent = `${FILTERS[k][1]} (${items.filter(FILTERS[k][2]).length})`; });
      const shown = items.filter(f[2]);
      count.textContent = `${f[1]}: ${plural(shown.length, 'game')}`;
      grid.replaceChildren(...shown.map((x) => libCard(x.e, x.kind)));
      grid.hidden = !shown.length;
      emptyNote.hidden = shown.length > 0;
      emptyNote.textContent = !items.length
        ? (isAdmin() ? 'No games yet. Open a game that is on a device and choose Bring to the server.' : 'No games yet. An admin can bring one from a device.')
        : 'No games match this filter.';
    }
    const emptyNote = h('p', { class: 'empty', hidden: true });
    draw();
    return h('div', { class: 'wrap' }, pageHead('Library'),
      h('div', { class: 'actions filters', role: 'group', 'aria-label': 'Show' }, buttons, selBtn),
      count, bar, pickList, grid, emptyNote,
      h('p', { class: 'muted' }, 'Badges: a cloud means on the server, a device means only on that device, a tick means installed on one of your devices. Uninstall games from their page or on the ',
        h('a', { href: '#/devices', text: 'Devices page' }), '.'));
  }

  /* ================= Downloads (Steam style manager) ================= */
  function jobTitle(j) {
    switch (j.action) {
      case 'install': return `Install on ${j.device_name}`;
      case 'uninstall': return `Uninstall from ${j.device_name}`;
      case 'upload': return `Bring to the server from ${j.device_name}`;
      case 'p2p': return `Copy from ${j.source_name || 'another device'} to ${j.device_name}`;
      default: return j.action;
    }
  }
  const stateText = (j) => j.state_text || STATE_WORDS[j.state] || j.state;
  function sortJobs(jobs) {
    const rank = (j) => (RUNNING.has(j.state) ? 0 : WAITING.has(j.state) ? 1 : 2);
    return [...jobs].sort((a, b) => rank(a) - rank(b) || (rank(a) === 1 ? a.created - b.created : b.created - a.created));
  }
  function pickCurrent(jobs) {
    const run = jobs.filter((j) => RUNNING.has(j.state));
    run.sort((a, b) => (a.state === 'running' ? 0 : 1) - (b.state === 'running' ? 0 : 1) || a.created - b.created);
    return run[0] || null;
  }
  function jobGroup(j, cur) {
    if (cur && j.id === cur.id) return 'current';
    return FINISHED.has(j.state) ? 'done' : 'next';
  }

  function jobButtons(j) {
    const out = [];
    const mk = (text, label, fn, cls) => h('button', { type: 'button', class: 'btn btn-small ' + (cls || ''), text, 'aria-label': `${label} ${j.name}`, onclick: (e) => fn(e.currentTarget) });
    if (j.can_pause) out.push(mk('Pause', 'Pause', (b) => jobPost('/ui/api/job-pause', j, b)));
    if (j.can_resume) out.push(mk('Resume', 'Resume', (b) => jobPost('/ui/api/job-resume', j, b), 'btn-primary'));
    if (j.can_retry) out.push(mk('Try again', 'Try again', (b) => jobPost('/ui/api/job-retry', j, b), 'btn-primary'));
    if (j.can_cancel) {
      out.push(mk('Cancel', 'Cancel', async (b) => {
        const yes = await confirmBox({ text: `Cancel ${j.name}?`, detail: 'What has been copied so far is deleted.', ok: 'Cancel it', cancel: 'Keep going' });
        if (yes) jobPost('/ui/api/job-cancel', j, b);
      }));
    }
    return out;
  }
  async function jobPost(path, j, btn) {
    if (await act(btn, () => post(path, { id: j.id }))) poll(true);
  }
  function figures(j) {
    const parts = [];
    if (j.bytes_total > 0) parts.push(h('span', { text: `${fmtBytes(j.bytes_done || 0)} of ${fmtBytes(j.bytes_total)}` }));
    else if (j.progress > 0) parts.push(h('span', { text: `${Math.round(j.progress * 100)}%` }));
    if (j.state === 'running' && j.speed_bps > 0) parts.push(h('span', { class: 'speed', text: fmtSpeed(j.speed_bps) }));
    if (j.state === 'running' && typeof j.eta_s === 'number') parts.push(h('span', { text: `${fmtEta(j.eta_s)} left` }));
    return parts;
  }

  // One builder and one patcher for both the big current panel and list rows; both share class names.
  // mode: falsy = list row, 'follow' = panel on a device-only page, anything else = the Downloads current transfer.
  function jobEl(j, mode) {
    const big = !!mode, follow = mode === 'follow';
    const cover = coverEl({ name: j.name, cover_url: j.cover_url || null }, '', true);
    const nameEl = j.game_id ? h('a', { href: gameHref(j.game_id), text: j.name }) : h('span', { text: j.name });
    const body = h('div', { class: 'job-body' },
      follow ? h('h3', {}, nameEl) : big ? h('h2', {}, nameEl) : h('div', { class: 'job-name' }, nameEl),
      h('div', { class: 'muted', text: jobTitle(j) }),
      h('div', { class: 'job-state' }),
      h('progress', { max: '1', 'aria-label': `${j.name}: ${jobTitle(j)}` }),
      h('div', { class: 'job-figures' }),
      h('p', { class: 'job-msg' }));
    const actions = h('div', { class: 'actions job-actions' });
    const stages = h('ol', { class: 'stages', 'aria-label': `Stages of ${j.name}` });
    let el;
    if (follow) {
      body.append(h('div', { class: 'job-details' }, stages), actions);
      el = h('div', { class: 'current' }, cover, body);
    } else if (big) {
      const spark = sparkEl();
      body.append(spark, h('div', { class: 'job-details' }, stages), actions);
      el = h('section', { class: 'current', id: 'current-transfer', 'aria-label': 'Current transfer' }, cover, body);
    } else {
      body.append(h('details', { class: 'job-details' }, h('summary', { 'aria-label': `Details for ${j.name}`, text: 'Details' }), stages));
      el = h('li', { class: 'job' }, cover, body, actions);
    }
    el.dataset.jobId = j.id;
    patchJobEl(el, j);
    return el;
  }
  function patchJobEl(el, j) {
    el.classList.remove(...Array.from(el.classList).filter((c) => c.startsWith('state-')));
    el.classList.add('state-' + j.state);
    $('.job-state', el).textContent = stateText(j);
    const bar = $('progress', el);
    bar.hidden = FINISHED.has(j.state) || (j.state === 'queued' && !j.progress);
    bar.value = Math.min(1, Math.max(0, j.progress || 0));
    $('.job-figures', el).replaceChildren(...(FINISHED.has(j.state) ? [] : figures(j)));
    const msg = $('.job-msg', el);
    msg.textContent = j.message || '';
    msg.classList.toggle('bad', j.state === 'failed');
    const actions = $('.job-actions', el);
    const sig = [j.can_pause, j.can_resume, j.can_cancel, j.can_retry].join('|');
    if (actions.dataset.sig !== sig && !actions.contains(document.activeElement)) {
      actions.replaceChildren(...jobButtons(j));
      actions.dataset.sig = sig;
    }
    const spark = $('.spark', el);
    if (spark) drawSpark(spark);
    const list = Array.isArray(j.stages) ? j.stages : [];
    $('.job-details', el).hidden = list.length === 0;
    if (list.length) patchStages($('.stages', el), list);
  }

  // Stage stepper: tick for done, spinner or bar for active, dash for skipped, cross for failed.
  const STAGE_WORDS = { pending: 'waiting', active: 'in progress', done: 'done', skipped: 'skipped', failed: 'failed', cancelled: 'cancelled', paused: 'paused' };
  const STAGE_MARKS = { pending: '', active: '', done: '✓', skipped: '', failed: '✕', cancelled: '✕', paused: '❚❚' };
  function patchStages(ol, stages) {
    const sig = stages.map((s) => `${s.id}:${s.state}:${s.detail || ''}:${s.progress === null || s.progress === undefined ? 'n' : 'p'}`).join('|');
    if (ol.dataset.sig !== sig) {
      ol.dataset.sig = sig;
      ol.replaceChildren(...stages.map((s) => {
        const hasBar = s.state === 'active' && typeof s.progress === 'number';
        return h('li', { class: 'stage stage-' + s.state, 'data-stage': s.id },
          h('span', { class: 'stage-mark', 'aria-hidden': 'true', text: STAGE_MARKS[s.state] || '' }),
          h('span', { class: 'stage-body' },
            h('span', { class: 'stage-label' }, s.label || s.id, h('span', { class: 'visually-hidden', text: `: ${STAGE_WORDS[s.state] || s.state}` })),
            hasBar ? h('progress', { max: '1', 'aria-label': `${s.label || s.id} progress` }) : null,
            s.detail ? h('span', { class: 'stage-detail', text: s.detail }) : null));
      }));
    }
    for (const s of stages) {
      const bar = $(`[data-stage="${CSS.escape(String(s.id))}"] progress`, ol);
      if (bar && typeof s.progress === 'number') bar.value = Math.min(1, Math.max(0, s.progress));
    }
  }

  // Speed sparkline from the last 60 live samples of the current transfer.
  function sparkEl() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'spark');
    svg.setAttribute('viewBox', '0 0 120 32');
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('role', 'img');
    const base = document.createElementNS(SVG_NS, 'line');
    base.setAttribute('class', 'spark-base');
    for (const [k, v] of [['x1', 0], ['y1', 31], ['x2', 120], ['y2', 31]]) base.setAttribute(k, v);
    svg.append(base, document.createElementNS(SVG_NS, 'polyline'));
    drawSpark(svg);
    return svg;
  }
  function drawSpark(svg) {
    const s = S.spark.samples;
    const max = Math.max(1, ...s);
    const step = 120 / 59;
    const pts = s.map((v, k) => `${(k * step).toFixed(1)},${(31 - (v / max) * 29).toFixed(1)}`).join(' ');
    $('polyline', svg).setAttribute('points', pts);
    svg.setAttribute('aria-label', s.length ? `Speed over the last ${plural(s.length, 'reading')}, highest ${fmtSpeed(max)}` : 'No speed readings yet');
  }

  async function pageDownloads() {
    const d = await api('/ui/api/jobs');
    applyJobs(d.jobs || [], d.online || {}, false);
    setTitle('Downloads');
    const pauseBtn = h('button', { type: 'button', class: 'btn btn-small', 'aria-pressed': String(S.livePaused), text: 'Pause live updates' });
    pauseBtn.addEventListener('click', () => {
      S.livePaused = !S.livePaused;
      sessionStorage.setItem('hg-live-paused', S.livePaused ? '1' : '0');
      pauseBtn.setAttribute('aria-pressed', String(S.livePaused));
      say(S.livePaused ? 'Live updates paused. The page will not change until you switch them back on.' : 'Live updates on.');
      if (!S.livePaused) poll(true);
    });
    const root = h('div', { class: 'wrap downloads' }, pageHead('Downloads', h('div', { class: 'actions' }, pauseBtn)),
      h('div', { id: 'current-slot' }),
      h('section', { 'aria-labelledby': 'h-next' }, h('h2', { id: 'h-next', text: 'Up next' }),
        h('ul', { class: 'job-list', id: 'jobs-next' }), h('p', { class: 'empty', id: 'jobs-next-empty', text: 'Nothing waiting.' })),
      h('section', { 'aria-labelledby': 'h-done' }, h('h2', { id: 'h-done', text: 'Completed' }),
        h('ul', { class: 'job-list', id: 'jobs-done' }), h('p', { class: 'empty', id: 'jobs-done-empty', text: 'Nothing finished yet. Install a game from the Store and it shows here.' })));
    // Build rows once in sorted order; later polls only patch them.
    updateJobList(true, root);
    return root;
  }

  // Patches the Downloads page in place. Rows are matched by job id, and a row holding focus is never moved.
  function updateJobList(initial, root = document) {
    const nextList = $('#jobs-next', root), doneList = $('#jobs-done', root), slot = $('#current-slot', root);
    if (!nextList || !doneList || !slot) return;
    const cur = pickCurrent(S.jobs);
    let panel = $('#current-transfer', root);
    if (cur) {
      if (panel && panel.dataset.jobId === String(cur.id)) patchJobEl(panel, cur);
      else if (!panel || !panel.contains(document.activeElement)) slot.replaceChildren(jobEl(cur, true));
    } else if (panel && !panel.contains(document.activeElement)) {
      slot.replaceChildren();
    } else if (panel) {
      const j = S.jobs.find((x) => String(x.id) === panel.dataset.jobId);
      if (j) patchJobEl(panel, j);
    }
    panel = $('#current-transfer', root);
    const ordered = initial ? sortJobs(S.jobs) : S.jobs;
    for (const j of ordered) {
      const group = jobGroup(j, cur);
      let row = $(`li[data-job-id="${CSS.escape(String(j.id))}"]`, root);
      if (group === 'current') {
        if (row && !row.contains(document.activeElement)) row.remove();
        else if (row) patchJobEl(row, j);
        continue;
      }
      if (panel && panel.dataset.jobId === String(j.id)) continue; // still shown in the panel while focused
      const list = group === 'done' ? doneList : nextList;
      if (!row) {
        row = jobEl(j, false);
        if (initial || group === 'next') list.append(row); else list.prepend(row);
      } else {
        patchJobEl(row, j);
        if (row.parentNode !== list && !row.contains(document.activeElement)) {
          if (group === 'next') list.append(row); else list.prepend(row);
        }
      }
    }
    $('#jobs-next-empty', root).hidden = nextList.children.length > 0;
    $('#jobs-done-empty', root).hidden = doneList.children.length > 0;
  }

  /* ================= Devices ================= */
  async function pageDevices() {
    const [d, c] = await Promise.all([api('/ui/api/devices'), api('/ui/api/clients').catch(() => ({ clients: [] }))]);
    setTitle('Devices');
    const pairOut = h('div', {});
    const pairBtn = h('button', { type: 'button', class: 'btn btn-primary', text: 'Add a device' });
    pairBtn.addEventListener('click', async () => {
      const r = await act(pairBtn, () => post('/ui/api/pair', {}));
      if (!r || !r.code) return;
      const exp = r.expires ? new Date(r.expires * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : '';
      pairOut.replaceChildren(h('div', { class: 'code-box', role: 'group', 'aria-labelledby': 'pair-h' },
        h('h2', { id: 'pair-h', tabindex: '-1', text: 'Your pairing code' }),
        h('p', { class: 'pair-code', text: r.code, 'aria-label': `Pairing code ${String(r.code).split('').join(' ')}` }),
        h('p', { text: 'Type it into the Armillary app or the Decky plugin within 30 minutes. It works once.' }),
        exp ? h('p', { class: 'muted', text: `It stops working at ${exp}.` }) : null));
      $('#pair-h').focus();
    });
    const devs = d.devices || [];
    const cards = devs.map((dev) => {
      const li = h('li', { class: 'panel' },
        h('div', { class: 'device-head' }, h('h2', { text: dev.name }), onlinePill(dev.id, dev.online)),
        h('dl', { class: 'facts' },
          h('dt', { text: 'Last check-in' }), h('dd', { text: fmtAgo(dev.last_seen) }),
          h('dt', { text: 'Owner' }), h('dd', { text: dev.owner || 'unknown' }),
          h('dt', { text: 'System' }), h('dd', { text: dev.platform === 'windows' ? 'Windows' : 'Linux (SteamOS)' }),
          h('dt', { text: 'Install folder' }), h('dd', {}, h('code', { text: dev.install_root || 'not set' })),
          h('dt', { text: 'Free space' }), h('dd', { text: fmtBytes(dev.free_bytes) }),
          h('dt', { text: 'Games' }), h('dd', { text: String((dev.games || []).length) })));
      // Installed games with Uninstall (this used to be the Library page).
      if ((dev.mine || isAdmin()) && (dev.games || []).length) {
        li.append(h('details', { class: 'job-details' }, h('summary', { text: `Installed games (${dev.games.length})` }),
          h('ul', { class: 'row-list' }, dev.games.map((g) => {
            const row = h('li', {}, coverEl(g, 'cover-xs'), h('div', { class: 'row-main' }, h('a', { href: gameHref(g.id), text: g.name })));
            row.append(h('button', {
              type: 'button', class: 'btn btn-small', text: 'Uninstall', 'aria-label': `Uninstall ${g.name} from ${dev.name}`,
              onclick: (e) => uninstall(g.id, g.name, dev.id, dev.name, e.currentTarget),
            }));
            return row;
          }))));
      }
      if (dev.mine || isAdmin()) {
        li.append(h('div', { class: 'actions' }, h('button', {
          type: 'button', class: 'btn btn-danger', text: 'Remove', 'aria-label': `Remove ${dev.name}`,
          onclick: async (e) => {
            const btn = e.currentTarget;
            const yes = await confirmBox({ text: `Remove ${dev.name} from Armillary?`, detail: 'It needs a new pairing code to connect again. Games already on it stay there.', ok: 'Remove' });
            if (!yes) return;
            if (await act(btn, () => post('/ui/api/device-delete', { device: dev.id }))) {
              li.remove();
              const h1 = $('#main h1');
              if (h1) h1.focus();
            }
          },
        })));
      }
      return li;
    });
    const clients = c.clients || [];
    return h('div', { class: 'wrap' }, pageHead('Devices', h('div', { class: 'actions' }, pairBtn)), pairOut,
      h('section', { class: 'shelf', 'aria-label': 'Your devices' },
        cards.length ? h('ul', { class: 'cards' }, cards) : emptyEl('No devices yet. Choose Add a device, then type the code into the Armillary app on the device.')),
      h('section', { class: 'shelf', 'aria-labelledby': 'h-clients' }, h('h2', { id: 'h-clients', text: 'Get the app' }),
        clients.length ? h('ul', { class: 'row-list' }, clients.map((x) => h('li', {},
          h('div', { class: 'row-main' }, h('a', { href: x.url, download: true, text: x.label || x.file }),
            x.note ? h('span', { class: 'muted', text: x.note }) : null),
          x.size ? h('span', { class: 'muted', text: fmtBytes(x.size) }) : null)))
          : emptyEl('No app downloads are published yet.')));
  }

  /* ================= Admin ================= */
  // Bring flow: check first, then an accessible confirm, then POST /bring.
  async function bringFlow(devId, devName, key, name, exe, btn) {
    let chk;
    try {
      chk = await api(`/ui/api/bring-check?device=${encodeURIComponent(devId)}&key=${encodeURIComponent(key)}`);
    } catch (e) { say(e.message, true); return null; }
    const label = name || chk.name;
    const size = chk.size_bytes >= 0 ? `It is ${fmtBytes(chk.size_bytes)}.` : 'Its size is not counted yet.';
    const when = chk.device_online ? 'It starts now.' : `It starts when ${devName} is on.`;
    const yes = await confirmBox({
      text: `Bring ${label} to the server?`,
      detail: `${size} The server has ${fmtBytes(chk.server_free_bytes)} free. ${chk.fits ? when : (chk.reason || 'It does not fit on the server.')}`,
      ok: chk.fits ? 'Bring to server' : null, cancel: chk.fits ? 'Cancel' : 'Close', tone: 'primary',
    });
    if (!yes) return null;
    const r = await act(btn, () => post('/ui/api/bring', { device: devId, key, name, exe }));
    if (r) poll(true);
    return r;
  }

  function invFigures(it) {
    const parts = [];
    if (it.bytes_total > 0) parts.push(`${fmtBytes(it.bytes_done || 0)} of ${fmtBytes(it.bytes_total)}`);
    else if (it.progress > 0) parts.push(`${Math.round(it.progress * 100)}%`);
    if (it.speed_bps > 0) parts.push(fmtSpeed(it.speed_bps));
    if (typeof it.eta_s === 'number') parts.push(`${fmtEta(it.eta_s)} left`);
    return parts.join(', ');
  }
  function fillInvState(cell, dev, it) {
    cell.dataset.state = it.state;
    if (it.state === 'on_server') { cell.replaceChildren(h('span', { class: 'pill on', text: 'On the server' })); return; }
    if (it.state !== 'available') {
      cell.replaceChildren(h('div', { class: 'job-state', text: `On its way: ${INV_WORDS[it.state] || it.state}` }),
        h('progress', { max: '1', value: String(it.progress || 0), 'aria-label': `${it.name} progress` }),
        h('div', { class: 'job-figures', text: invFigures(it) }),
        h('p', { class: 'job-msg', text: it.message || '' }));
      return;
    }
    cell.replaceChildren(h('span', { class: 'muted', text: 'Can be brought. Open the game to bring it.' }));
  }
  // Admin tools list: each row links to the device-only game page, where Bring to the server lives.
  function invRow(dev, it) {
    const cell = h('div', { class: 'inv-state' });
    fillInvState(cell, dev, it);
    return h('li', { 'data-inv': `${dev.id}|${it.key}` },
      h('div', { class: 'row-main' }, h('a', { href: devGameHref(dev.id, it.key), class: 'row-title', text: it.name }),
        h('span', { class: 'muted' }, 'Folder ', h('code', { text: it.folder || '' })),
        h('span', { class: 'muted', text: `${fmtBytes(it.size_bytes)}${typeof it.files === 'number' ? ', ' + plural(it.files, 'file') : ''}` })),
      cell);
  }
  function invDevice(dev) {
    const hid = 'inv-' + dev.id;
    const look = h('button', { type: 'button', class: 'btn btn-small', text: 'Look again', 'aria-label': `Look again for games on ${dev.name}` });
    look.addEventListener('click', () => act(look, () => post('/ui/api/rescan', { device: dev.id })));
    const all = dev.items || [];
    const items = all.filter((it) => it.state !== 'on_server');
    const onServer = all.length - items.length;
    return h('section', { class: 'panel shelf', 'aria-labelledby': hid, 'data-inv-dev': dev.id },
      h('div', { class: 'device-head' }, h('h3', { id: hid, text: dev.name }), onlinePill(dev.id, dev.online),
        h('span', { class: 'muted', text: `Checked ${fmtAgo(dev.inventory_at)}` }), look),
      h('ul', { class: 'row-list' }, items.map((it) => invRow(dev, it))),
      items.length ? null : emptyEl(all.length ? 'Everything found on this device is already on the server.' : 'No games found on this device yet. Choose Look again if you added some.'),
      onServer ? h('p', { class: 'muted', text: `${plural(onServer, 'game')} from this device already on the server.` }) : null);
  }
  // Called by the poll: patch inventory rows in place, never touching a focused cell.
  function patchInventory(inv) {
    for (const dev of inv.devices || []) {
      const sec = $(`[data-inv-dev="${CSS.escape(String(dev.id))}"]`);
      if (!sec) continue;
      const list = $('.row-list', sec);
      for (const it of dev.items || []) {
        const row = $(`[data-inv="${CSS.escape(`${dev.id}|${it.key}`)}"]`, sec);
        if (!row) { if (it.state !== 'on_server') list.append(invRow(dev, it)); continue; }
        const cell = $('.inv-state', row);
        if (cell.contains(document.activeElement)) continue;
        if (cell.dataset.state !== it.state) fillInvState(cell, dev, it);
        else if (it.state !== 'available' && it.state !== 'on_server') {
          $('progress', cell).value = it.progress || 0;
          $('.job-figures', cell).textContent = invFigures(it);
          $('.job-msg', cell).textContent = it.message || '';
        }
      }
    }
  }

  // Slim admin tools page: per device, what can be brought (rows link to each game page), and Look again.
  async function pageAdmin() {
    setTitle('Admin');
    if (!isAdmin()) return h('div', { class: 'wrap' }, pageHead('Admin'), emptyEl('This page is for admins.'));
    const inv = await api('/ui/api/inventory');
    const devs = inv.devices || [];
    return h('div', { class: 'wrap' }, pageHead('Admin'),
      h('p', { class: 'muted' }, 'To bring a game to the server, open it from the Library (filter: Can be brought to the server) or from the list below, then choose Bring to the server. Edit, details, cover and delete are in the Admin section at the bottom of each game page.'),
      h('section', { class: 'shelf', 'aria-labelledby': 'h-bring' }, h('h2', { id: 'h-bring', text: 'Games on devices' }),
        devs.length ? devs.map(invDevice) : emptyEl('No devices yet. Pair one on the Devices page.')));
  }

  /* ================= Get games (2.4, replaces Questarr) ================= */
  // Anyone signed in can look a game up and ask for it; an admin's add searches at once. Admins approve requests,
  // see the releases found with their scores, choose one, try again or remove.
  const GET_RUNNING = new Set(['searching', 'grabbed', 'downloading', 'importing']);
  async function pageGet() {
    setTitle('Get games');
    const admin = isAdmin();
    const results = h('div', { class: 'get-results', 'aria-live': 'polite' });
    const list = h('div', { class: 'get-list' });
    const input = h('input', { type: 'search', id: 'get-q', autocomplete: 'off', placeholder: 'Game name', 'aria-describedby': 'get-help' });
    const form = h('form', { class: 'get-search', role: 'search' },
      h('label', { for: 'get-q', text: 'Find a game to get' }), h('div', { class: 'get-row' }, input,
        h('button', { type: 'submit', class: 'btn btn-primary', text: 'Look up' })),
      h('p', { id: 'get-help', class: 'muted', text: admin
        ? 'Pick the right game from the list. Armillary then searches the indexers, takes the best release when it is a clear choice, and copies the finished download into the games folder.'
        : 'Pick the right game from the list and ask for it. An admin approves it, then Armillary fetches it.' }));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      results.replaceChildren(h('p', { class: 'muted', text: 'Looking it up...' }));
      try {
        const d = await api('/ui/api/get/lookup?q=' + encodeURIComponent(q));
        const rs = d.results || [];
        results.replaceChildren(rs.length ? h('ul', { class: 'get-cands' }, rs.map((r) => {
          const b = h('button', { type: 'button', class: 'btn btn-small btn-install', text: admin ? 'Get it' : 'Ask for it',
            'aria-label': `${admin ? 'Get' : 'Ask for'} ${r.name}${r.year ? ' (' + r.year + ')' : ''}` });
          b.addEventListener('click', async () => {
            if (await act(b, () => post('/ui/api/get/add', { name: r.name, year: r.year, igdb_id: r.igdb_id, cover_url: r.cover_url }))) {
              results.replaceChildren(); input.value = ''; await fill();
            }
          });
          return h('li', { class: 'get-cand' }, coverEl({ name: r.name, cover_url: r.cover_url }, 'cover-sm', true),
            h('div', { class: 'get-cand-text' }, h('span', { class: 'row-title', text: r.name + (r.year ? ` (${r.year})` : '') }),
              h('span', { class: 'muted', text: (r.platforms || []).join(', ') + (r.pc ? '' : ' (no PC version listed)') })), b);
        })) : emptyEl('Nothing by that name in the game database. Try fewer words.'));
      } catch (err) { results.replaceChildren(emptyEl(err.message)); }
    });

    function releasesBox(w, box) {
      const rel = w.releases || [];
      if (!rel.length) return box.replaceChildren(emptyEl('No releases found yet.'));
      const rows = rel.map((r) => {
        const cells = [h('td', {}, h('span', { class: 'row-title', text: r.title }), h('br'), h('span', { class: 'muted', text: `${r.indexer || ''} · ${r.protocol === 'usenet' ? 'Usenet' : (r.seeders ?? 0) + ' seeders'} · ${fmtBytes(r.size)}` })),
          h('td', { text: r.score === null ? 'No' : String(r.score) }), h('td', { class: 'muted', text: r.why || '' })];
        const td = h('td');
        if (r.score !== null) {
          const b = h('button', { type: 'button', class: 'btn btn-small', text: 'Take this one', 'aria-label': `Take ${r.title}` });
          b.addEventListener('click', async () => { if (await act(b, () => post('/ui/api/get/grab', { id: w.id, guid: r.guid }))) fill(); });
          td.append(b);
        }
        cells.push(td);
        return h('tr', {}, cells);
      });
      box.replaceChildren(h('table', { class: 'get-rel' }, h('caption', { class: 'visually-hidden', text: `Releases found for ${w.name}` }),
        h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: 'Release' }), h('th', { scope: 'col', text: 'Score' }),
          h('th', { scope: 'col', text: 'Why' }), h('th', { scope: 'col', text: 'Action' }))), h('tbody', {}, rows)));
    }

    function itemRow(w) {
      const tools = h('div', { class: 'get-tools' });
      const btn = (text, path, label, cls) => {
        const b = h('button', { type: 'button', class: 'btn btn-small ' + (cls || ''), text, 'aria-label': `${label} ${w.name}` });
        b.addEventListener('click', async () => { if (await act(b, () => post(path, { id: w.id }))) fill(); });
        return b;
      };
      const relBox = h('div', { class: 'get-rel-box' });
      if (admin) {
        if (w.status === 'requested') tools.append(btn('Approve', '/ui/api/get/approve', 'Approve'));
        if (!GET_RUNNING.has(w.status) && w.status !== 'done') tools.append(btn('Search now', '/ui/api/get/search', 'Search now for'));
        if (['failed', 'none'].includes(w.status)) tools.append(btn('Try again', '/ui/api/get/retry', 'Try again for'));
        const show = h('button', { type: 'button', class: 'btn btn-small', 'aria-expanded': 'false', text: 'Releases', 'aria-label': `Releases found for ${w.name}` });
        show.addEventListener('click', async () => {
          const open = show.getAttribute('aria-expanded') === 'true';
          show.setAttribute('aria-expanded', String(!open));
          if (open) return relBox.replaceChildren();
          try { releasesBox(await api('/ui/api/get/item/' + w.id), relBox); } catch (err) { relBox.replaceChildren(emptyEl(err.message)); }
        });
        tools.append(show);
        const rm = h('button', { type: 'button', class: 'btn btn-small btn-danger', text: 'Remove', 'aria-label': `Remove ${w.name} from the list` });
        rm.addEventListener('click', async () => {
          if (await confirmBox({ text: `Take ${w.name} off the list?`, detail: 'A download already started keeps going in the downloader.' })
              && await act(rm, () => post('/ui/api/get/remove', { id: w.id }))) fill();
        });
        tools.append(rm);
      }
      const prog = ['downloading', 'grabbed'].includes(w.status)
        ? h('progress', { max: '100', value: String(Math.round((w.progress || 0) * 100)), 'aria-label': `${w.name} download progress` }) : null;
      return h('li', { class: 'get-item' }, coverEl({ name: w.name, cover_url: w.cover_url }, 'cover-sm', true),
        h('div', { class: 'get-item-text' },
          h('span', { class: 'row-title', text: w.name + (w.year ? ` (${w.year})` : '') }),
          h('span', { class: 'get-state st-' + w.status, text: w.status_text }),
          w.note ? h('span', { class: 'muted', text: w.note }) : null,
          w.chosen ? h('span', { class: 'muted', text: 'Release: ' + w.chosen }) : null,
          prog, tools, relBox));
    }

    async function fill() {
      try {
        const d = await api('/ui/api/get/list');
        const items = d.items || [];
        const off = !d.enabled || !d.enabled.search;
        list.replaceChildren();          // replaceChildren(null) would print "null" (persona pass, 21 Dec)
        add(list, [off ? h('p', { class: 'muted', text: 'Searching is not set up on this server yet, so games are only listed.' }) : null,
          items.length ? h('ul', { class: 'get-items' }, items.map(itemRow)) : emptyEl('Nothing asked for yet. Look a game up above.')]);
      } catch (err) { list.replaceChildren(emptyEl(err.message)); }
    }
    await fill();
    const t = setInterval(() => { if (!document.hidden && !$('.get-rel-box table')) fill(); }, 15000);
    S.cleanup.push(() => clearInterval(t));
    return h('div', { class: 'wrap' }, pageHead('Get games', h('a', { class: 'btn btn-small', href: '#/catalogue', text: 'Catalogue: the games folder' })), form, results,
      h('section', { class: 'shelf', 'aria-labelledby': 'h-wanted' }, h('h2', { id: 'h-wanted', text: 'Asked for' }), list));
  }

  /* ================= Catalogue (2.5, replaces Gameyfin) ================= */
  // The games folder: what get games brings in and what Gameyfin showed. Download any folder as a ZIP; an admin can
  // add a ready-to-run folder to the library (it then installs to devices like any other game).
  const KIND_WORDS = { installer: 'Installer: download it and run its setup on a PC', ready: 'Ready to run', archive: 'Archive: download it and unpack it on a PC', other: 'Files' };
  async function pageCatalogue() {
    setTitle('Catalogue');
    const admin = isAdmin();
    const grid = h('ul', { class: 'cat-grid' });
    const filter = h('input', { type: 'search', id: 'cat-q', autocomplete: 'off', placeholder: 'Filter by name' });
    let items = [];

    function addForm(it, box) {
      const sel = h('select', { id: 'cat-exe-' + it.folder.replace(/\W/g, '') },
        (it.exes || []).map((e) => h('option', { value: e, text: e })));
      const nm = h('input', { type: 'text', value: it.name, maxlength: '100', id: 'cat-name-' + it.folder.replace(/\W/g, '') });
      const go = h('button', { type: 'button', class: 'btn btn-small btn-install', text: 'Add to the library' });
      go.addEventListener('click', async () => {
        if (await act(go, () => post('/ui/api/catalogue/add', { folder: it.folder, exe: sel.value, name: nm.value }))) { box.replaceChildren(); fill(); }
      });
      box.replaceChildren(h('div', { class: 'cat-add' },
        h('label', { class: 'field' }, 'Name in the library', nm),
        h('label', { class: 'field' }, 'Start file', sel), go));
    }

    function card(it) {
      const box = h('div');
      const tools = h('div', { class: 'get-tools' },
        h('a', { class: 'btn btn-small', href: '/ui/catalogue/zip/' + encodeURIComponent(it.folder), download: '',
          'aria-label': `Download ${it.name} as a ZIP (${fmtBytes(it.bytes)})`, text: 'Download ZIP' }));
      if (it.in_library) tools.append(h('a', { class: 'btn btn-small', href: gameHref(it.in_library), text: 'In the library' }));
      else if (admin && it.kind === 'ready' && it.pack_state !== 'packing') {
        const b = h('button', { type: 'button', class: 'btn btn-small', 'aria-expanded': 'false', text: 'Add to the library…', 'aria-label': `Add ${it.name} to the library` });
        b.addEventListener('click', () => {
          const open = b.getAttribute('aria-expanded') === 'true';
          b.setAttribute('aria-expanded', String(!open));
          if (open) box.replaceChildren(); else addForm(it, box);
        });
        tools.append(b);
      }
      const r = it.rating || {};
      const score = [r.critics, r.users].filter((x) => typeof x === 'number');
      return h('li', { class: 'cat-card', 'data-name': (it.name + ' ' + it.folder).toLowerCase() },
        coverEl({ name: it.name, cover_url: it.cover_url }, 'cover-sm', true),
        h('div', { class: 'get-item-text' },
          h('span', { class: 'row-title', text: it.name + (it.year ? ` (${it.year})` : '') }),
          h('span', { class: 'muted', text: `${fmtBytes(it.bytes)} · ${KIND_WORDS[it.kind] || 'Files'}` + (score.length ? ` · rated ${Math.round(score.reduce((a, b) => a + b, 0) / score.length)}` : '') }),
          it.genres && it.genres.length ? h('span', { class: 'muted', text: it.genres.join(', ') }) : null,
          it.folder !== it.name ? h('span', { class: 'muted small', text: 'Folder: ' + it.folder }) : null,
          it.pack_state === 'packing' ? h('progress', { max: '100', value: String(Math.round((it.pack_progress || 0) * 100)), 'aria-label': `Adding ${it.name} to the library` }) : null,
          it.pack_state && it.pack_state !== 'done' ? h('span', { class: it.pack_state === 'failed' ? 'get-state st-failed' : 'muted', text: it.pack_note }) : null,
          tools, box));
    }
    function apply() {
      const q = filter.value.trim().toLowerCase();
      for (const li of $$('.cat-card', grid)) li.hidden = !!q && !li.getAttribute('data-name').includes(q);
    }
    async function fill() {
      try {
        const d = await api('/ui/api/catalogue');
        items = d.items || [];
        grid.replaceChildren(...items.map(card));
        if (!items.length) grid.replaceChildren(h('li', {}, emptyEl('The games folder is empty, or it has not been looked through yet.')));
        apply();
      } catch (err) { grid.replaceChildren(h('li', {}, emptyEl(err.message))); }
    }
    filter.addEventListener('input', apply);
    await fill();
    const t = setInterval(() => { if (!document.hidden && items.some((i) => i.pack_state === 'packing') && !$('.cat-add')) fill(); }, 10000);
    S.cleanup.push(() => clearInterval(t));
    const rescan = admin ? h('button', { type: 'button', class: 'btn btn-small', text: 'Look through the folder again' }) : null;
    const retroLink = h('a', { class: 'btn btn-small', href: '#/retro', text: 'Retro: console games' });
    if (rescan) rescan.addEventListener('click', () => act(rescan, () => post('/ui/api/catalogue/rescan')));
    return h('div', { class: 'wrap' }, pageHead('Catalogue', retroLink, rescan),
      h('p', { class: 'muted', text: 'Everything in the games folder, including what Get games brings in. Installers are downloaded and set up on a PC; ready-to-run games can be added to the library and installed to devices.' }),
      h('label', { for: 'cat-q', class: 'visually-hidden', text: 'Filter the catalogue by name' }), filter, grid);
  }

  /* ================= Retro (2.6, replaces RomM) ================= */
  // Console games from the ROM folders, played in the browser on their own page (/play/...), saves kept on the server.
  async function pageRetro() {
    setTitle('Retro');
    const d = await api('/ui/api/retro');
    const systems = (d.systems || []).filter((s) => s.games.length || s.playable);
    const total = systems.reduce((n, s) => n + s.games.length, 0);
    const playHref = (s, g) => `/play/${encodeURIComponent(s.id)}/${g.file.split('/').map(encodeURIComponent).join('/')}`;
    const shelves = systems.filter((s) => s.games.length).map((s) => h('section', { class: 'shelf', 'aria-labelledby': 'h-r-' + s.id },
      h('h2', { id: 'h-r-' + s.id, text: `${s.name} (${s.games.length})` }),
      s.playable ? null : h('p', { class: 'muted', text: 'No browser emulator for this system: download the game and play it on a device.' }),
      h('ul', { class: 'cat-grid' }, s.games.map((g) => h('li', { class: 'cat-card' },
        coverEl({ name: g.name, cover_url: g.cover_url }, 'cover-sm', true),
        h('div', { class: 'get-item-text' },
          h('span', { class: 'row-title', text: g.name + (g.year ? ` (${g.year})` : '') }),
          h('span', { class: 'muted', text: fmtBytes(g.bytes) + (g.has_state ? ' · you have a save' : '') }),
          h('div', { class: 'get-tools' },
            s.playable && d.player ? h('a', { class: 'btn btn-small btn-install', href: playHref(s, g), 'aria-label': `Play ${g.name}`, text: g.has_state ? 'Carry on' : 'Play' }) : null,
            h('a', { class: 'btn btn-small', href: `/ui/retro/rom/${encodeURIComponent(s.id)}/${g.file.split('/').map(encodeURIComponent).join('/')}`, download: '',
              'aria-label': `Download ${g.name}`, text: 'Download' }))))))));
    const playable = systems.filter((s) => s.playable).map((s) => s.name).join(', ');
    return h('div', { class: 'wrap' }, pageHead('Retro'),
      h('p', { class: 'muted', text: total
        ? 'Console games from the ROM folders on the NAS. Play opens the game in this browser; saves are kept on the server for you, so you can carry on from any device.'
        : 'No console games yet. Put ROMs in the games folder under roms/<system> (for example roms/snes) and they appear here within six hours.' }),
      d.player ? null : h('p', { class: 'muted', text: 'The in-browser player is not installed on this server, so games can only be downloaded.' }),
      shelves.length ? shelves : null,
      h('p', { class: 'muted small', text: 'Plays in the browser: ' + playable + '.' }));
  }

  /* ================= Live updates ================= */
  // Records job changes, announces finished or failed jobs, keeps the speed samples.
  function applyJobs(jobs, online, announce) {
    for (const j of jobs) {
      const before = S.jobStates.get(j.id);
      if (announce && before && before !== j.state && (j.state === 'done' || j.state === 'failed')) {
        say(`${j.name}: ${jobTitle(j)} ${j.state === 'done' ? 'finished' : 'failed'}.`, j.state === 'failed');
      }
      S.jobStates.set(j.id, j.state);
    }
    S.jobs = jobs;
    S.online = online || {};
    const cur = pickCurrent(jobs);
    if (cur) {
      if (S.spark.id !== cur.id) S.spark = { id: cur.id, samples: [] };
      S.spark.samples.push(Math.max(0, cur.speed_bps || 0));
      if (S.spark.samples.length > 60) S.spark.samples.shift();
    }
  }
  function updateIndicators() {
    const n = S.jobs.filter((j) => !FINISHED.has(j.state)).length;
    for (const b of $$('[data-jobs-badge]')) {
      b.hidden = n === 0;
      b.textContent = String(n);
      b.setAttribute('aria-hidden', 'true');
      const link = b.closest('a');
      if (n) link.setAttribute('aria-label', `Downloads, ${plural(n, 'active job')}`); else link.removeAttribute('aria-label');
    }
    for (const p of $$('[data-online-for]')) {
      const id = p.getAttribute('data-online-for');
      if (!(id in S.online)) continue;
      const on = !!S.online[id];
      p.className = 'pill ' + (on ? 'on' : 'off');
      p.textContent = on ? 'Online' : 'Offline';
    }
    $$('[data-active-game]').forEach(fillMiniJob);
    $$('[data-upload-dev]').forEach(fillUploadFollow);
    for (const b of $$('[data-ring-dev]')) {
      const j = uploadJob(b.getAttribute('data-ring-dev'), b.getAttribute('data-ring-name'));
      if (j && !FINISHED.has(j.state)) setRing($('svg', b), j.progress);
    }
  }
  async function poll(force) {
    if (document.hidden || !S.me) return;
    if (S.livePaused && !force) return;
    try {
      const d = await api('/ui/api/live');
      applyJobs(d.jobs || [], d.online || {}, true);
      if (S.liveFailed) { S.liveFailed = false; say('Connected to the Armillary server again.'); }
      updateIndicators();
      updateJobList(false);
      if ($('[data-inv-dev]') && isAdmin()) patchInventory(await api('/ui/api/inventory'));
    } catch (e) {
      if (!S.liveFailed) { S.liveFailed = true; say(e.message, true); }
    }
  }

  /* ================= Router ================= */
  const ROUTES = {
    '': pageStore, game: pageGame, 'device-game': pageDeviceGame, library: pageLibrary, downloads: pageDownloads,
    devices: pageDevices, admin: pageAdmin, search: pageSearch, genre: pageGenre, get: pageGet, catalogue: pageCatalogue, retro: pageRetro,
  };
  const NAV_FOR = { '': 'store', game: 'store', 'device-game': 'store', search: 'store', genre: 'store' };
  function parseRoute() {
    const raw = location.hash || '#/';
    if (!raw.startsWith('#/')) return null;
    const [path, query] = raw.slice(1).split('?');
    let parts;
    try { parts = path.split('/').filter(Boolean).map(decodeURIComponent); } catch (e) { parts = ['?']; }
    return { parts, params: new URLSearchParams(query || '') };
  }
  async function render() {
    const r = parseRoute();
    if (!r) return;
    S.cleanup.forEach((f) => f());
    S.cleanup = [];
    closeSuggest();
    const name = r.parts[0] || '';
    const page = ROUTES[name];
    const navKey = NAV_FOR[name] || name;
    for (const a of $$('[data-nav]')) {
      if (a.getAttribute('data-nav') === navKey) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    }
    const main = $('#main');
    const token = ++S.renderToken;
    main.setAttribute('aria-busy', 'true');
    let view;
    try {
      if (!page) { setTitle('Page not found'); view = h('div', { class: 'wrap' }, pageHead('Page not found'), emptyEl('That page does not exist. ', h('a', { href: '#/', text: 'Go to the Store.' }))); }
      else view = await page(r);
    } catch (e) {
      setTitle('Problem');
      view = h('div', { class: 'wrap' }, pageHead('Something went wrong'), emptyEl(e.message || 'The page could not load.'));
      say(e.message || 'The page could not load.', true);
    }
    if (token !== S.renderToken) return;
    main.replaceChildren(view);
    main.removeAttribute('aria-busy');
    updateIndicators();
    if (!S.firstRender) {
      window.scrollTo(0, 0);
      const h1 = $('h1', main);
      if (h1) h1.focus({ preventScroll: true });
    }
    S.firstRender = false;
  }

  /* ================= Header search with live suggestions ================= */
  let suggestItems = [], suggestActive = -1;
  function closeSuggest() {
    const list = $('#search-suggest'), input = $('#search-input');
    if (!list) return;
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    suggestActive = -1;
  }
  function wireSearch() {
    const input = $('#search-input'), list = $('#search-suggest'), form = $('#search-form');
    const go = (href) => { closeSuggest(); input.value = ''; location.hash = href; };
    const mark = (k) => {
      suggestActive = k;
      $$('li', list).forEach((li, x) => li.setAttribute('aria-selected', x === k ? 'true' : 'false'));
      if (k >= 0) input.setAttribute('aria-activedescendant', 'sugg-' + k); else input.removeAttribute('aria-activedescendant');
    };
    input.addEventListener('input', async () => {
      const q = input.value.trim();
      if (!q) { closeSuggest(); return; }
      let st;
      try { st = await loadStore(); } catch (e) { closeSuggest(); return; }
      if (input.value.trim() !== q) return;
      suggestItems = matchItems(st, q).slice(0, 6);
      list.replaceChildren(...(suggestItems.length ? suggestItems.map((f, k) => h('li', {
        role: 'option', id: 'sugg-' + k, 'aria-selected': 'false', onmousedown: (e) => e.preventDefault(), onclick: () => go(f.href),
      }, coverEl(f.item, 'cover-xs', true), h('span', { text: f.item.name }), f.device ? h('span', { class: 'muted', text: `On ${f.device}` }) : null))
        : [h('li', { role: 'option', 'aria-disabled': 'true', 'aria-selected': 'false', text: 'No matching games' })]));
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      mark(-1);
    });
    input.addEventListener('keydown', (e) => {
      if (list.hidden || !suggestItems.length) { if (e.key === 'Escape') closeSuggest(); return; }
      if (e.key === 'ArrowDown') { mark((suggestActive + 1) % suggestItems.length); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { mark(suggestActive <= 0 ? suggestItems.length - 1 : suggestActive - 1); e.preventDefault(); }
      else if (e.key === 'Escape') { closeSuggest(); e.preventDefault(); }
      else if (e.key === 'Enter' && suggestActive >= 0) { go(suggestItems[suggestActive].href); e.preventDefault(); }
    });
    input.addEventListener('blur', () => setTimeout(closeSuggest, 150));
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const q = input.value.trim();
      go('#/search' + (q ? '?q=' + encodeURIComponent(q) : ''));
    });
  }

  /* ================= Start ================= */
  async function init() {
    for (const el of $$('[data-icon]')) el.append(icon(el.getAttribute('data-icon')));
    $('#skip-link').addEventListener('click', (e) => { e.preventDefault(); const m = $('#main'); m.focus(); m.scrollIntoView(); });
    wireLightbox();
    wireSearch();
    try {
      S.me = await api('/ui/api/me');
    } catch (e) {
      $('#main').replaceChildren(h('div', { class: 'wrap' }, h('h1', { text: 'Armillary' }), emptyEl(e.message)));
      say(e.message, true);
      return;
    }
    $('#user-name').textContent = S.me.name || S.me.user || '';
    if (S.me.quiet) {   // Guest Mode quiet hours: say why installs and downloads are waiting
      $('#main').before(h('p', { class: 'quiet-banner', role: 'status',
        text: 'Quiet hours: the game library rests overnight to keep the NAS quiet. Installs, uploads and downloads carry on by themselves in the morning.' }));
    }
    $$('[data-admin-only]').forEach((el) => { el.hidden = !isAdmin(); });
    window.addEventListener('hashchange', render);
    await render();
    poll(true);
    setInterval(() => poll(false), 5000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(false); });
  }
  init();
})();
