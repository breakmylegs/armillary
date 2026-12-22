/* Armillary retro player (2.6): sets up self-hosted EmulatorJS for one game and keeps its save states on the server.
   Saving in the emulator's menu stores the state for the signed-in person; loading (and the start of a game, when a
   save exists) takes it back from the server instead of asking for a file. */
'use strict';
(() => {
  const g = document.getElementById('game');
  const stateUrl = g.dataset.state;
  const note = (msg) => {
    let t = document.getElementById('pnote');
    if (!t) { t = document.createElement('p'); t.id = 'pnote'; t.setAttribute('role', 'status'); document.body.append(t); }
    t.textContent = msg; t.className = 'show';
    clearTimeout(note.timer); note.timer = setTimeout(() => { t.className = ''; }, 4000);
  };
  async function loadFromServer(quietIfNone) {
    const r = await fetch(stateUrl, { credentials: 'same-origin' }).catch(() => null);
    if (!r || !r.ok) { if (!quietIfNone) note('No save on the server for this game yet.'); return; }
    const data = new Uint8Array(await r.arrayBuffer());
    try { window.EJS_emulator.gameManager.loadState(data); note('Carried on from your last save.'); }
    catch (e) { note('That save could not be loaded.'); }
  }
  Object.assign(window, {
    EJS_player: '#game',
    EJS_core: g.dataset.core,
    EJS_gameUrl: g.dataset.rom,
    EJS_gameName: g.dataset.name,
    EJS_pathtodata: '/ui/ejs/data/',
    EJS_startOnLoaded: true,
    EJS_threads: false,
    EJS_color: '#4f46e5',
    EJS_onSaveState: async (e) => {
      const r = await fetch(stateUrl, { method: 'PUT', credentials: 'same-origin', body: e.state,
        headers: { 'X-Requested-With': 'hg', 'Content-Type': 'application/octet-stream' } }).catch(() => null);
      note(r && r.ok ? 'Saved on the server.' : 'Saving failed. Try again in a moment.');
    },
    EJS_onLoadState: () => loadFromServer(false),
    EJS_onGameStart: () => loadFromServer(true),
  });
  const s = document.createElement('script');
  s.src = '/ui/ejs/data/loader.js';
  document.body.append(s);
})();
