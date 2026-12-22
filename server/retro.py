"""Armillary retro (2.6, 22 Dec 2026; replaces RomM phase 5).

Console games in the browser. ROMs live in ARMILLARY_ROMS (default /roms, one folder per system, RomM's layout:
nes, snes, gba, genesis-slash-megadrive and so on), read only. EmulatorJS (self-hosted, no outside requests) plays
them on its own page, /play/<system>/<file>, which alone gets the looser content policy EmulatorJS needs (WebAssembly
and blob workers); the rest of Armillary keeps its strict one. Save states are kept per person on the server
(data/retro/states/<person>/<system>/<file>.state, the newest three kept), loaded when the game starts, and written
whenever the player saves. Systems without a browser emulator here (PSP, PS2, PS3, Switch, Wii, 3DS and others) are listed but
not playable here. A scan at start and every 6 hours lists the ROMs (not in quiet hours).
"""
import hashlib, json, os, re, threading, time, urllib.parse

S = None
ST = None
ROMS = os.environ.get('ARMILLARY_ROMS', '/roms')
EJS = os.environ.get('ARMILLARY_EJS', '/data/emulatorjs')        # EmulatorJS's data folder (loader.js, cores/...)
STATES = None
# RomM folder -> (EmulatorJS system, display name); None: no browser emulator
SYSTEMS = {
    'nes': ('nes', 'NES'), 'snes': ('snes', 'Super Nintendo'), 'n64': ('n64', 'Nintendo 64'), 'gb': ('gb', 'Game Boy'),
    'gbc': ('gb', 'Game Boy Color'), 'gba': ('gba', 'Game Boy Advance'), 'nds': ('nds', 'Nintendo DS'),
    'genesis-slash-megadrive': ('segaMD', 'Mega Drive'), 'sms': ('segaMS', 'Master System'), 'gamegear': ('segaGG', 'Game Gear'),
    'segacd': ('segaCD', 'Mega-CD'), 'psx': ('psx', 'PlayStation'), 'atari2600': ('atari2600', 'Atari 2600'),
    'arcade': ('arcade', 'Arcade'), 'saturn': ('segaSaturn', 'Saturn'), 'psp': (None, 'PSP'),   # PPSSPP only comes as a threaded build
    'dc': (None, 'Dreamcast'), 'ngc': (None, 'GameCube'), 'wii': (None, 'Wii'), 'wiiu': (None, 'Wii U'), 'ps2': (None, 'PlayStation 2'),
    'ps3': (None, 'PlayStation 3'), 'psvita': (None, 'PS Vita'), 'switch': (None, 'Switch'), '3ds': (None, 'Nintendo 3DS'),
}
ROM_EXT = re.compile(r'(?i)\.(nes|fds|unf|smc|sfc|fig|swc|z64|n64|v64|gb|gbc|gba|nds|md|gen|smd|bin|sms|gg|cue|chd|iso|pbp|img|m3u|a26|zip|7z|cso)$')
TYPES = {'.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.wasm': 'application/wasm', '.data': 'application/octet-stream',
         '.zip': 'application/zip', '.png': 'image/png', '.svg': 'image/svg+xml', '.html': 'text/html', '.txt': 'text/plain'}
PLAY_CSP = ("default-src 'self'; script-src 'self' 'wasm-unsafe-eval' blob:; worker-src 'self' blob:; connect-src 'self' blob: data:; "
            "img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; frame-ancestors 'self'")
_scan_lock = threading.Lock()


def init(server, store):
    global S, ST, STATES
    S, ST = server, store
    STATES = os.path.join(S.DATA, 'retro', 'states')
    os.makedirs(STATES, exist_ok=True)
    with S._db_lock, S.db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS roms (system TEXT, file TEXT, name TEXT, bytes INTEGER, seen REAL, PRIMARY KEY (system, file))')
    store.NAME_SOURCES.append(lambda: [r['name'] for r in S.q('SELECT name FROM roms')])
    threading.Thread(target=worker, daemon=True).start()


def rom_name(f):
    n = os.path.splitext(f)[0]
    n = re.sub(r'\s*[\(\[][^\)\]]*[\)\]]', '', n)          # (Europe) (Rev 1) [!]
    return re.sub(r'[._]+', ' ', n).strip() or f


def scan():
    if not _scan_lock.acquire(blocking=False):
        return
    try:
        now, seen = time.time(), 0
        for sysdir in (os.listdir(ROMS) if os.path.isdir(ROMS) else []):
            p = os.path.join(ROMS, sysdir)
            if sysdir not in SYSTEMS or not os.path.isdir(p):
                continue
            for root, dirs, fs in os.walk(p):
                dirs[:] = [d for d in dirs if not d.startswith('.')]
                for f in fs:
                    if not ROM_EXT.search(f) or f.startswith('.'):
                        continue
                    rel = os.path.relpath(os.path.join(root, f), p).replace(os.sep, '/')
                    try:
                        size = os.path.getsize(os.path.join(root, f))
                    except OSError:
                        continue
                    S.x('INSERT OR REPLACE INTO roms (system, file, name, bytes, seen) VALUES (?,?,?,?,?)', sysdir, rel, rom_name(f), size, now)
                    seen += 1
        S.x('DELETE FROM roms WHERE seen<?', now)
        S.log('retro: scanned', seen, 'ROMs')
    finally:
        _scan_lock.release()


def worker():
    time.sleep(40)
    while True:
        if not S.quiet.on():
            try:
                scan()
            except Exception as e:
                S.log('retro scan', type(e).__name__)
        time.sleep(6 * 3600)


def rom_path(system, file):
    """the ROM's real path, only for a listed ROM"""
    if not S.q('SELECT 1 FROM roms WHERE system=? AND file=?', system, file):
        return None
    p = os.path.realpath(os.path.join(ROMS, system, file))
    return p if p.startswith(os.path.realpath(ROMS) + os.sep) and os.path.isfile(p) else None


def ejs_path(rel):
    p = os.path.realpath(os.path.join(EJS, rel))
    return p if p.startswith(os.path.realpath(EJS) + os.sep) and os.path.isfile(p) else None


def ejs_type(p):
    return TYPES.get(os.path.splitext(p)[1].lower(), 'application/octet-stream')


def person(me):
    return hashlib.sha256(me['user'].encode()).hexdigest()[:16]


def state_file(me, system, file, make=False):
    d = os.path.join(STATES, person(me), re.sub(r'[^A-Za-z0-9_-]', '_', system))
    if make:
        os.makedirs(d, exist_ok=True)
    return os.path.join(d, hashlib.sha256(file.encode()).hexdigest()[:24] + '.state')


def save_state(me, system, file, data):
    if not rom_path(system, file) or not data or len(data) > 64 << 20:
        return 400, {'error': 'no such game, or the save is empty or too big'}
    f = state_file(me, system, file, make=True)
    if os.path.exists(f + '.1'):                                # keep the newest three
        os.replace(f + '.1', f + '.2')
    if os.path.exists(f):
        os.replace(f, f + '.1')
    with open(f + '.tmp', 'wb') as out:
        out.write(data)
    os.replace(f + '.tmp', f)
    return 200, {'ok': True, 'message': 'Saved on the server.'}


def api_get(me, path, qs):
    if path == '/ui/api/retro':
        rows = S.q('SELECT * FROM roms ORDER BY system, name COLLATE NOCASE')
        systems = []
        present = sorted(d for d in (os.listdir(ROMS) if os.path.isdir(ROMS) else []) if d in SYSTEMS)
        for d in present:
            core, label = SYSTEMS[d]
            games = []
            for r in rows:
                if r['system'] != d:
                    continue
                m = ST.meta_for(r['name'])
                games.append({'file': r['file'], 'name': m.get('title') or r['name'], 'bytes': r['bytes'], 'cover_url': m.get('cover_url'),
                              'year': m.get('release_year'), 'has_state': os.path.exists(state_file(me, d, r['file']))})
            systems.append({'id': d, 'name': label, 'playable': bool(core), 'games': games})
        return 200, {'systems': systems, 'player': os.path.isfile(os.path.join(EJS, 'loader.js'))}
    return 404, {'error': 'not found'}


def play_page(system, file):
    core, label = SYSTEMS.get(system, (None, ''))
    if not core or not rom_path(system, file):
        return None
    esc = lambda s: s.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')
    q = urllib.parse.quote
    return ('<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>%s - Armillary</title><link rel="stylesheet" href="/ui/web/player.css"></head><body>'
            '<header class="pbar"><a href="/#/retro">Back to Retro</a><span>%s</span></header>'
            '<div id="game" data-core="%s" data-rom="/ui/retro/rom/%s/%s" data-state="/ui/api/retro/state/%s/%s" data-name="%s"></div>'
            '<script src="/ui/web/player.js"></script></body></html>') % (
        esc(rom_name(file)), esc(rom_name(file)) + ' (' + esc(label) + ')', core, q(system), q(file, safe='/'), q(system), q(file, safe='/'), esc(rom_name(file)))
