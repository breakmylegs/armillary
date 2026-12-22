#!/usr/bin/env python3
"""Armillary server, formerly Home Games (19 Dec 2026, renamed 21 Dec. A self-hosted game library for the Legion Gos and PCs.

Library at rest: /library/<id>.tar.zst with /library/<id>.json beside it (name, exe, args, proton, sizes, sha256).
On request a game is unpacked into /cache/<id>/ (a job with progress) and kept for 24 hours after its last use.
Devices register with a one-time pairing code, check in (long-poll for jobs) and sync files over HTTPS (file list
plus per-file GET with Range). The web page (behind Authelia) lists games, unpacked copies, devices and jobs, pushes
installs to devices that are online, and offers downloads (the archive as it is, or a ZIP of the unpacked copy).
Standard library only. Logs counts and names, never tokens.
"""
import gzip, hashlib, html, json, os, re, secrets, shutil, sqlite3, subprocess, sys, tarfile, threading, time, urllib.parse, zipfile
import store   # Armillary 2.0: roles, game details, reviews, device-to-device installs, the store API (store.py)
import getgames   # Armillary 2.4: wanted list, Prowlarr search, grab, watch and import (getgames.py)
import catalogue  # Armillary 2.5: the games folder as a shelf, ZIP downloads, add to the library (catalogue.py)
import quiet      # Armillary 2.5.2: Guest Mode quiet hours, the library rests (quiet.py)
import retro      # Armillary 2.6: console games in the browser with EmulatorJS, saves on the server (retro.py)
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web')
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'self'"
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIB = os.environ.get('HG_LIBRARY', '/library')
CACHE = os.environ.get('HG_CACHE', '/cache')
DATA = os.environ.get('HG_DATA', '/data')
PORT = int(os.environ.get('HG_PORT', '8080'))
KEEP = int(os.environ.get('HG_KEEP_HOURS', '24')) * 3600
ONLINE = 90                 # seconds since the last check-in that still counts as online
PAIR_TTL = 1800             # a pairing code is valid for 30 minutes
VERSION = '2.7.0'
# The Armillary logo (apps/brand/icons/armillary.svg) as a data URI for the favicon of the server-drawn page.
FAVICON = '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E%3Cdefs%3E%3ClinearGradient id=%22g%22 x1=%220%22 y1=%220%22 x2=%221%22 y2=%221%22%3E%3Cstop offset=%220%22 stop-color=%22%234f46e5%22/%3E%3Cstop offset=%221%22 stop-color=%22%2306b6d4%22/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width=%2264%22 height=%2264%22 rx=%2215%22 fill=%22url(%23g)%22/%3E%3Cg fill=%22none%22 stroke=%22%23fff%22 stroke-width=%223.2%22 stroke-linecap=%22round%22 stroke-linejoin=%22round%22%3E%3Ccircle cx=%2232%22 cy=%2232%22 r=%2217%22/%3E%3Cellipse cx=%2232%22 cy=%2232%22 rx=%2217%22 ry=%226.5%22/%3E%3Cellipse cx=%2232%22 cy=%2232%22 rx=%226.5%22 ry=%2217%22 transform=%22rotate(35 32 32)%22/%3E%3Ccircle cx=%2232%22 cy=%2232%22 r=%223.2%22 fill=%22%23fff%22 stroke=%22none%22/%3E%3Cpath d=%22M32 49v6M24 55h16%22/%3E%3C/g%3E%3C/svg%3E">'
ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$')

def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, file=sys.stderr, flush=True)

# ---------- database ----------
_db_lock = threading.Lock()
def db():
    c = sqlite3.connect(os.path.join(DATA, 'homegames.db'), timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    os.makedirs(DATA, exist_ok=True)
    with _db_lock, db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, name TEXT, platform TEXT, token_hash TEXT UNIQUE,
            created REAL, last_seen REAL, last_ip TEXT, agent TEXT, install_root TEXT);
        CREATE TABLE IF NOT EXISTS pairing (code TEXT PRIMARY KEY, created REAL, used REAL);
        CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, game_id TEXT,
            action TEXT, state TEXT, progress REAL DEFAULT 0, message TEXT DEFAULT '', created REAL, updated REAL,
            origin TEXT DEFAULT 'web');
        CREATE TABLE IF NOT EXISTS installs (device_id TEXT, game_id TEXT, path TEXT, updated REAL,
            PRIMARY KEY (device_id, game_id));
        CREATE TABLE IF NOT EXISTS cache (game_id TEXT PRIMARY KEY, prepared REAL, last_used REAL);
        CREATE TABLE IF NOT EXISTS inventory (device_id TEXT, key TEXT, name TEXT, folder TEXT, exe TEXT, args TEXT,
            proton INTEGER, bytes INTEGER, files INTEGER, source TEXT, seen REAL, PRIMARY KEY (device_id, key));
        ''')
        # 1.1.0: upload jobs carry what to send (payload); a device can be asked to look for games again (rescan)
        for sql in ("ALTER TABLE jobs ADD COLUMN payload TEXT DEFAULT ''", "ALTER TABLE devices ADD COLUMN rescan INTEGER DEFAULT 0",
                    "ALTER TABLE devices ADD COLUMN free_bytes INTEGER DEFAULT 0", "ALTER TABLE pairing ADD COLUMN device_name TEXT DEFAULT ''",
                    "ALTER TABLE devices ADD COLUMN inventory_at REAL DEFAULT 0"):
            try:
                c.execute(sql)
            except sqlite3.OperationalError:
                pass

def q(sql, *args):
    with _db_lock, db() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]

def x(sql, *args):
    with _db_lock, db() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid

# ---------- library ----------
_games_cache = {'key': None, 'list': []}

def drop_cache(fd, off=0, length=0, write=False):
    """Push written bytes to the NAS and drop them (or bytes just read) from the page cache: big files pass through once,
    and their pages count against the container's memory cap."""
    try:
        if write:
            os.fdatasync(fd)
        os.posix_fadvise(fd, off, length, os.POSIX_FADV_DONTNEED)
    except (OSError, AttributeError):
        pass


def read_once(path, size=4 << 20):
    """Yields a big file's blocks, dropping each from the page cache after it is read."""
    with open(path, 'rb') as f:
        fd, off = f.fileno(), 0
        for b in iter(lambda: quiet.hold() or f.read(size), b''):   # 22 Dec: a running check or compress pauses in the quiet hours
            yield b
            drop_cache(fd, off, len(b)); off += len(b)


def games():
    """The library, re-read only when the folder changes (B9: a page used to re-read every JSON file many times)."""
    try:
        key = os.stat(LIB).st_mtime_ns
    except OSError:
        key = None
    if key is not None and _games_cache['key'] == key:
        return [dict(g) for g in _games_cache['list']]
    out = _read_games()
    _games_cache['key'], _games_cache['list'] = key, out
    return [dict(g) for g in out]

def _read_games():
    out = []
    for f in sorted(os.listdir(LIB)):
        if not f.endswith('.json') or f.startswith('.'):
            continue
        gid = f[:-5]
        arc = os.path.join(LIB, gid + '.tar.zst')
        if not ID_RE.match(gid) or not os.path.isfile(arc):
            continue
        try:
            meta = json.load(open(os.path.join(LIB, f)))
        except Exception as e:
            log('bad metadata', f, type(e).__name__); continue
        meta['id'] = gid
        meta['archive_bytes'] = os.path.getsize(arc)
        cp = os.path.join(LIB, gid + '.cover')
        meta['has_cover'] = os.path.isfile(cp)
        meta['cover_rev'] = int(os.path.getmtime(cp)) if meta['has_cover'] else 0
        out.append(meta)
    return out

def game(gid):
    if not ID_RE.match(gid or ''):
        return None
    return next((g for g in games() if g['id'] == gid), None)

def free_space(path):
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0

# ---------- cache and unpacking ----------
_jobs_lock = threading.Lock()
_preparing = {}             # game id -> {'progress': 0..1, 'error': str|None}

def cache_state(gid):
    with _jobs_lock:
        p = _preparing.get(gid)
    if p and p.get('error') is None and p['progress'] < 1:
        return {'state': 'preparing', 'progress': round(p['progress'], 3)}
    if p and p.get('error'):
        return {'state': 'failed', 'message': p['error']}
    if os.path.isdir(os.path.join(CACHE, gid)):
        r = q('SELECT last_used FROM cache WHERE game_id=?', gid)
        lu = r[0]['last_used'] if r else time.time()
        return {'state': 'ready', 'expires': lu + KEEP}
    return {'state': 'absent'}

_touched = {}

def touch(gid):
    now = time.time()
    x('INSERT INTO cache(game_id, prepared, last_used) VALUES(?,?,?) ON CONFLICT(game_id) DO UPDATE SET last_used=?',
      gid, now, now, now)

def prepare(gid):
    """Start unpacking a game into the cache unless it is ready or already being unpacked. Returns its state."""
    g = game(gid)
    if not g:
        return {'state': 'unknown'}
    st = cache_state(gid)
    if quiet.on() and st['state'] != 'ready':
        return dict(st, quiet=True, message=quiet.MESSAGE)     # nothing is unpacked in the quiet hours
    if st['state'] in ('ready', 'preparing'):
        if st['state'] == 'ready':
            touch(gid)
        return cache_state(gid)
    need = int(g.get('unpacked_bytes') or 0) + (2 << 30)
    if free_space(CACHE) and free_space(CACHE) < need:
        with _jobs_lock:
            _preparing[gid] = {'progress': 0.0, 'error': 'not enough space on the NAS to unpack %s: needs %s, %s free' % (
                g.get('name', gid), mb(need), mb(free_space(CACHE)))}
        return cache_state(gid)
    with _jobs_lock:
        if gid in _preparing and _preparing[gid].get('error') is None and _preparing[gid]['progress'] < 1:
            return cache_state(gid)
        _preparing[gid] = {'progress': 0.0, 'error': None}
    threading.Thread(target=_unpack, args=(g,), daemon=True).start()
    return cache_state(gid)

def _unpack(g):
    gid = g['id']; arc = os.path.join(LIB, gid + '.tar.zst')
    part = os.path.join(CACHE, '.' + gid + '.partial'); final = os.path.join(CACHE, gid)
    total = os.path.getsize(arc); done = 0
    try:
        shutil.rmtree(part, ignore_errors=True); os.makedirs(part)
        z = subprocess.Popen(['zstd', '-dc', '-T0', '-q'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        t = subprocess.Popen(['tar', '-x', '-C', part, '--no-same-owner'], stdin=z.stdout)
        z.stdout.close()
        with open(arc, 'rb') as f:
            while True:
                quiet.hold()                 # an unpack that was running when the quiet hours began pauses here
                b = f.read(4 << 20)
                if not b:
                    break
                z.stdin.write(b); done += len(b)
                with _jobs_lock:
                    _preparing[gid]['progress'] = min(0.99, done / max(total, 1))
        z.stdin.close()
        if z.wait() != 0 or t.wait() != 0:
            raise RuntimeError('unpacking failed (zstd %s, tar %s)' % (z.returncode, t.returncode))
        shutil.rmtree(final, ignore_errors=True); os.rename(part, final)
        touch(gid)
        with _jobs_lock:
            _preparing[gid]['progress'] = 1.0
        log('unpacked', gid, '%d MB' % (total >> 20))
    except Exception as e:
        shutil.rmtree(part, ignore_errors=True)
        with _jobs_lock:
            _preparing[gid]['error'] = str(e)[:200]
        log('unpack failed', gid, type(e).__name__)

def sweep():
    """Every 10 minutes: delete unpacked copies unused for 24 hours, and partial unpacks left from a restart."""
    while True:
        if quiet.on():                 # the quiet hours: no deletions on the NAS either
            time.sleep(600); continue
        try:
            now = time.time()
            for d in os.listdir(CACHE):
                p = os.path.join(CACHE, d)
                if d.startswith('.') and d.endswith('.partial'):
                    gid = d[1:-8]
                    with _jobs_lock:
                        busy = gid in _preparing and _preparing[gid].get('error') is None and _preparing[gid]['progress'] < 1
                    if not busy and now - os.path.getmtime(p) > 3600:
                        shutil.rmtree(p, ignore_errors=True); log('removed partial', gid)
                    continue
                if not os.path.isdir(p) or not ID_RE.match(d):
                    continue
                r = q('SELECT last_used FROM cache WHERE game_id=?', d)
                lu = r[0]['last_used'] if r else os.path.getmtime(p)
                if now - lu > KEEP:
                    shutil.rmtree(p, ignore_errors=True); x('DELETE FROM cache WHERE game_id=?', d)
                    with _jobs_lock:
                        _preparing.pop(d, None)
                    log('expired unpacked copy', d)
            for f in os.listdir(INCOMING):
                m = re.match(r'^(\d+)\.tar$', f)
                if not m:
                    continue
                j = job(int(m.group(1)))
                old = now - os.path.getmtime(os.path.join(INCOMING, f))
                if not j or (j['state'] in ('done', 'cancelled') and old > 3600) or (j['state'] == 'failed' and old > 7 * 86400):
                    os.remove(os.path.join(INCOMING, f)); log('removed unused upload', f)
        except Exception as e:
            log('sweep', type(e).__name__)
        time.sleep(600)

def file_list(gid):
    root = os.path.join(CACHE, gid); out = []; total = 0
    for dp, dn, fn in os.walk(root):
        dn.sort()
        for n in sorted(fn):
            p = os.path.join(dp, n); st = os.lstat(p)
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            rel = os.path.relpath(p, root).replace(os.sep, '/')
            out.append({'path': rel, 'size': st.st_size, 'mode': st.st_mode & 0o777})
            total += st.st_size
    return out, total

def safe_path(gid, rel):
    root = os.path.realpath(os.path.join(CACHE, gid))
    p = os.path.realpath(os.path.join(root, rel))
    if not p.startswith(root + os.sep) or not os.path.isfile(p):
        return None
    return p

# ---------- devices ----------
def hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()

def device_by_token(t):
    if not t:
        return None
    r = q('SELECT * FROM devices WHERE token_hash=?', hash_token(t))
    return r[0] if r else None

def online(d):
    return bool(d.get('last_seen')) and time.time() - d['last_seen'] < ONLINE

# ---------- bringing games to the server (1.1.0) ----------
# The web page queues an "upload" job for a game a device reported in its inventory, whether the device is online or
# not. The device's agent sends the game folder as one deterministic tar stream in chunks; the server keeps the bytes in
# /library/.incoming/<job>.tar and tells the device its offset, so an upload resumes after any break (offline, restart,
# network). On "finish" the server checks size, SHA-256 and file count, compresses with zstd, writes the metadata and the
# game appears in the library for every device.
INCOMING = os.path.join(LIB, '.incoming')
CHUNK_MAX = 64 << 20
_ingesting = set()
_ingest_slot = threading.Semaphore(1)   # one check and compress at a time (20 Dec: a dozen at once took the host to load 35)
_upload_locks = {}
_upload_locks_guard = threading.Lock()

def upload_lock(jid):
    with _upload_locks_guard:
        return _upload_locks.setdefault(jid, threading.Lock())

def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:60].strip('-')
    return s if re.match(r'^[a-z0-9][a-z0-9._-]{0,60}$', s or '') else ''

def job(jid):
    r = q('SELECT * FROM jobs WHERE id=?', jid)
    if not r:
        return None
    j = r[0]
    try:
        j['p'] = json.loads(j.get('payload') or '{}')
    except ValueError:
        j['p'] = {}
    return j

def upload_path(jid):
    return os.path.join(INCOMING, '%d.tar' % int(jid))

def upload_offset(jid):
    try:
        return os.path.getsize(upload_path(jid))
    except OSError:
        return 0

def active_uploads():
    """(device id, inventory key) -> the active upload job, from one query."""
    out = {}
    for j in q("SELECT * FROM jobs WHERE action='upload' AND state IN ('queued','sent','running','processing') ORDER BY id"):
        try:
            j['p'] = json.loads(j.get('payload') or '{}')
        except ValueError:
            j['p'] = {}
        out[(j['device_id'], j['p'].get('key'))] = j
    return out

def active_upload(device_id, key):
    r = q("SELECT id FROM jobs WHERE action='upload' AND device_id=? AND state IN ('queued','sent','running','processing') "
          "AND payload LIKE ? ORDER BY id DESC", device_id, '%' + json.dumps(key)[1:-1] + '%')
    for row in r:
        j = job(row['id'])
        if j and j['p'].get('key') == key:
            return j
    return None

def queue_upload(device_id, key, name, exe):
    """Queue bringing one inventory item to the server. Returns (job id, None) or (None, reason)."""
    inv = q('SELECT * FROM inventory WHERE device_id=? AND key=?', device_id, key)
    if not inv:
        return None, 'that game is no longer in the device\'s list'
    it = inv[0]
    name = (name or it['name']).strip()[:80]
    exe = (exe or it['exe']).strip().replace('\\', '/')[:300]
    gid = slug(name)
    if not gid:
        return None, 'the name needs at least one letter or digit'
    if not exe or exe.startswith('/') or '..' in exe.split('/'):
        return None, 'the start file must be a path inside the game folder'
    if game(gid) or os.path.exists(os.path.join(LIB, gid + '.tar.zst')):
        return None, '"%s" is already on the server' % name
    for j in q("SELECT id FROM jobs WHERE action='upload' AND game_id=? AND state IN ('queued','sent','running','processing')", gid):
        return None, '"%s" is already on its way to the server' % name
    rom = (it.get('kind') or '') == 'rom'
    proton = not rom and (exe.lower().endswith(('.exe', '.bat')) or bool(it['proton']))
    p = {'key': key, 'name': name, 'folder': it['folder'], 'exe': exe, 'args': it['args'] or '', 'proton': proton,
         'bytes': it['bytes'], 'files': it['files']}
    if rom:   # an emulated game: only its ROM files travel, and the game records its EmuDeck system and launcher
        p.update({'kind': 'rom', 'system': it.get('system') or '', 'emulator': it.get('emulator') or '', 'only': store.only_of(it)})
    jid = x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
            device_id, gid, 'upload', 'queued', time.time(), time.time(), 'web', json.dumps(p))
    log('queued upload', gid, 'from', device_id, 'job', jid)
    return jid, None

def retry_job(j):
    """Put a failed or cancelled job back in the queue. An upload keeps what the server already has."""
    if j['action'] == 'upload':
        if game(j['game_id']):
            return '"%s" is already on the server' % j['p'].get('name', j['game_id'])
        if q("SELECT id FROM jobs WHERE action='upload' AND game_id=? AND id<>? AND state IN ('queued','sent','running','processing')", j['game_id'], j['id']):
            return '"%s" is already on its way to the server' % j['p'].get('name', j['game_id'])
        x("UPDATE jobs SET state='queued', progress=0, message='', updated=? WHERE id=?", time.time(), j['id'])
        return None
    if j['action'] in ('install', 'uninstall'):
        x("UPDATE jobs SET state='queued', progress=0, message='', updated=? WHERE id=?", time.time(), j['id'])
        return None
    return 'that job cannot be retried'

def cancel_job(jid):
    j = job(jid)
    if not j or j['state'] in ('done', 'failed', 'cancelled'):
        return False
    x("UPDATE jobs SET state='cancelled', message='cancelled on the web page', updated=? WHERE id=?", time.time(), jid)
    if j['action'] == 'upload' and j['state'] != 'processing':
        try:
            os.remove(upload_path(jid))
        except OSError:
            pass
    return True

def finish_upload(jid, size, sha, files):
    j = job(jid)
    if not j or j['state'] not in ('running', 'sent'):
        return 409, {'error': 'job is %s' % (j['state'] if j else 'unknown')}
    have = upload_offset(jid)
    if have != size:
        return 409, {'error': 'server has %d bytes, device says %d' % (have, size), 'offset': have}
    x("UPDATE jobs SET state='processing', progress=0, message='checking', updated=? WHERE id=?", time.time(), jid)
    j['p'].update({'size': size, 'sha256': sha, 'files_sent': files})
    x('UPDATE jobs SET payload=? WHERE id=?', json.dumps(j['p']), jid)
    threading.Thread(target=_ingest, args=(jid,), daemon=True).start()
    return 200, {'ok': True, 'state': 'processing'}

def _ingest(jid):
    if jid in _ingesting:
        return
    _ingesting.add(jid)
    if not _ingest_slot.acquire(blocking=False):
        x("UPDATE jobs SET message='waiting to be checked (one game at a time)', updated=? WHERE id=?", time.time(), jid)
        _ingest_slot.acquire()
    try:
        _ingest_one(jid)
    finally:
        _ingest_slot.release()
        _ingesting.discard(jid)


def _ingest_one(jid):
    quiet.wait_while(lambda: x('UPDATE jobs SET message=?, updated=? WHERE id=?', quiet.MESSAGE, time.time(), jid))
    j = job(jid); tarp = upload_path(jid); gid = j['game_id']; p = j['p']
    tmp = os.path.join(LIB, '.%s.tar.zst.tmp' % gid)
    def st(msg, prog=None):
        stage = 'compress' if msg == 'compressing' else 'check'
        stages = [{'id': 'pack', 'label': 'Reading the game folder', 'state': 'done', 'detail': '', 'progress': 1},
                  {'id': 'upload', 'label': 'Sending to the server', 'state': 'done', 'detail': '', 'progress': 1},
                  {'id': 'check', 'label': 'Checking on the server', 'state': 'active' if stage == 'check' else 'done', 'detail': '', 'progress': None},
                  {'id': 'compress', 'label': 'Compressing into the library', 'state': 'active' if stage == 'compress' else 'pending', 'detail': '', 'progress': prog}]
        x('UPDATE jobs SET message=?, progress=COALESCE(?, progress), updated=?, stages=? WHERE id=?', msg, prog, time.time(), json.dumps(stages), jid)
    try:
        h = hashlib.sha256()
        for b in read_once(tarp):
            h.update(b)
        if h.hexdigest() != p.get('sha256'):
            raise RuntimeError('the upload does not match what the device sent (checksum); the game files may have changed, retry')
        members, unpacked = [], 0
        with tarfile.open(tarp, 'r:') as tf:
            for m in tf:
                if m.isfile():
                    members.append(m.name); unpacked += m.size
        if len(members) != int(p.get('files_sent', -1)):
            raise RuntimeError('the archive lists %d files, the device sent %s' % (len(members), p.get('files_sent')))
        p['bytes'] = unpacked
        p['save_dirs'] = store.save_dirs_of(members)
        if not any(m.lstrip('./') == p['exe'].lstrip('./') for m in members):
            raise RuntimeError('the start file %s is not in the upload' % p['exe'])
        st('compressing', 0.0)
        total = os.path.getsize(tarp); done = 0
        # level 6: about three times faster than 9 on this 4-thread host for a few per cent more space
        z = subprocess.Popen(['nice', '-n', '15', 'zstd', '-q', '-T1', '-6', '-c'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        zh = hashlib.sha256()

        def drain():   # zstd's output goes to the NAS through here, flushed and dropped from the cache as it goes
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
            try:
                off = last = 0
                for b in iter(lambda: z.stdout.read(4 << 20), b''):
                    os.write(fd, b); zh.update(b); off += len(b)
                    if off - last >= 32 << 20:
                        drop_cache(fd, last, off - last, write=True); last = off
                drop_cache(fd, last, off - last, write=True)
            finally:
                os.close(fd)
        dt = threading.Thread(target=drain, daemon=True); dt.start()
        for b in read_once(tarp):
            z.stdin.write(b); done += len(b)
            if done % (256 << 20) < (4 << 20):
                st('compressing', min(0.99, done / max(total, 1)))
        z.stdin.close()
        rc = z.wait(); dt.join()
        if rc != 0:
            raise RuntimeError('compressing failed')
        dev = q('SELECT name FROM devices WHERE id=?', j['device_id'])
        meta = {'schema': 1, 'name': p['name'], 'exe': p['exe'], 'args': p.get('args', ''), 'proton': bool(p.get('proton')),
                'version': '', 'unpacked_bytes': int(p.get('bytes') or 0), 'files': len(members), 'sha256': zh.hexdigest(),
                'save_dirs': p.get('save_dirs') or [], 'proton_tool': 'proton_experimental' if p.get('proton') else '',
                'source': 'brought from %s:%s on %s' % (dev[0]['name'] if dev else j['device_id'], p.get('folder', ''), time.strftime('%d %b %Y'))}
        if p.get('kind') == 'rom':
            meta.update({'kind': 'rom', 'system': p.get('system') or '', 'emulator': p.get('emulator') or '', 'proton': False, 'proton_tool': ''})
        if os.path.exists(os.path.join(LIB, gid + '.tar.zst')):
            raise RuntimeError('a game with id %s appeared in the library meanwhile' % gid)
        mt = os.path.join(LIB, '.%s.json.tmp' % gid)
        with open(mt, 'w') as f:
            json.dump(meta, f, indent=2)
        os.rename(tmp, os.path.join(LIB, gid + '.tar.zst')); os.rename(mt, os.path.join(LIB, gid + '.json'))
        os.remove(tarp)
        done_stages = [dict(s, state='done', progress=1) for s in json.loads((job(jid) or {}).get('stages') or '[]')]
        x("UPDATE jobs SET state='done', progress=1, message=?, updated=?, stages=? WHERE id=?",
          'in the library (%s stored)' % mb(os.path.getsize(os.path.join(LIB, gid + '.tar.zst'))), time.time(), json.dumps(done_stages), jid)
        log('ingested', gid, 'job', jid)
    except Exception as e:
        for f in (tmp,):
            try:
                os.remove(f)
            except OSError:
                pass
        msg = str(e)[:200]
        if 'checksum' in msg or 'lists' in msg:
            try:
                os.remove(tarp)          # a bad upload is not resumable: the retry starts from the beginning
            except OSError:
                pass
        x("UPDATE jobs SET state='failed', message=?, updated=? WHERE id=?", msg, time.time(), jid)
        log('ingest failed', gid, 'job', jid, type(e).__name__)
    finally:
        _ingesting.discard(jid)

def resume_ingests():
    """After a restart: finish uploads that were being checked or compressed."""
    for r in q("SELECT id FROM jobs WHERE action='upload' AND state='processing'"):
        if os.path.isfile(upload_path(r['id'])):
            threading.Thread(target=_ingest, args=(r['id'],), daemon=True).start()
        else:
            x("UPDATE jobs SET state='failed', message='the upload was lost in a restart; retry', updated=? WHERE id=?", time.time(), r['id'])

# ---------- web page ----------
CSS = '''body{font-family:system-ui,sans-serif;margin:0;background:#f6f6f4;color:#1f2328}header{background:#1f2a37;color:#fff;
padding:12px 22px;display:flex;flex-wrap:wrap;align-items:center;gap:6px 18px}header h1{margin:0;font-size:20px}nav a{color:#dbe4ef;margin-right:14px;font-size:15px}
main{padding:18px 22px;max-width:1150px}section{background:#fff;border-radius:10px;padding:14px 18px;margin-bottom:16px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
h2{margin:0 0 10px;font-size:17px}h3{font-size:15px;margin:14px 0 6px}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:7px 8px;
border-bottom:1px solid #eee;font-size:15px;vertical-align:top}th{color:#4b4a46;font-weight:600}.on,.ok,.st-done{color:#137333;font-weight:600}.off{color:#6b7280}
.st-failed{color:#b42318}button,.btn{background:#1f5fd6;color:#fff;border:0;border-radius:6px;padding:6px 12px;font-size:14px;cursor:pointer;text-decoration:none;
display:inline-block;margin:2px 4px 2px 0}button.grey,.btn.grey{background:#4b5563}button.red{background:#b42318}button.small{padding:4px 9px}
form{display:inline}select,input{padding:5px;border:1px solid #9ca3af;border-radius:6px;font-size:14px}.muted{color:#5f5e59;font-size:14px}
.code{font:600 30px monospace;letter-spacing:4px;margin:6px 0}.summary{font-size:16px;margin:0 0 12px}.tools{margin:0 0 10px}.tools label{margin-right:12px}
details{display:inline-block;margin-left:6px}summary{cursor:pointer;color:#1f5fd6;font-size:14px}details[open]{display:block;margin-top:6px}
details label,.edit label{display:block;margin:5px 0;font-size:14px}progress{width:130px;vertical-align:middle}.scroll{overflow-x:auto}
.sr{position:absolute;left:-9999px}img.cover{float:left;margin:0 10px 4px 0;border-radius:4px;object-fit:cover}.flash{border-left:5px solid #1f5fd6}.flash.bad{border-color:#b42318}a{color:#1f5fd6}
button:focus,.btn:focus,select:focus,input:focus,summary:focus,a:focus{outline:3px solid #f59e0b;outline-offset:1px}
@media(max-width:700px){main{padding:10px}table.cards tr{display:block;border-bottom:1px solid #ddd;padding:6px 0}table.cards td{display:block;border:0;padding:3px 4px}
table.cards th{display:none}nav a{margin-right:9px}}
@media(prefers-color-scheme:dark){body{background:#111827;color:#e5e7eb}section{background:#1f2937;box-shadow:none}td,th{border-color:#374151}th{color:#cbd5e1}
.muted{color:#b0b7c3}.on,.ok,.st-done{color:#4ade80}.st-failed{color:#f87171}.off{color:#9ca3af}a,summary{color:#93c5fd}
input,select{background:#111827;color:#e5e7eb;border-color:#6b7280}.flash{border-color:#60a5fa}}'''

def mb(n):
    return '%.0f MB' % (n / 1048576) if n < 10 * 1073741824 else '%.1f GB' % (n / 1073741824)

def ago(t):
    if not t:
        return 'never'
    s = int(time.time() - t)
    return '%d s ago' % s if s < 90 else ('%d min ago' % (s // 60) if s < 5400 else time.strftime('%d %b %H:%M', time.localtime(t)))

STATE_WORDS = {'queued': 'waiting', 'sent': 'starting', 'running': 'in progress', 'processing': 'being checked on the server',
               'done': 'done', 'failed': 'failed', 'cancelled': 'cancelled'}
ACTION_WORDS = {'install': 'Install', 'uninstall': 'Uninstall', 'upload': 'Bring to server'}

def flash_ok(msg):
    return '<section class="flash" role="status">%s</section>' % html.escape(msg)

def flash_bad(msg):
    return '<section class="flash bad" role="alert"><b>Problem:</b> %s</section>' % html.escape(msg)

def size_text(n):
    return 'size not counted yet' if (n or 0) < 0 else mb(n or 0)

def confirm_form(action, label, msg, cls='red', aria=''):
    """A button that asks first. The question travels in a data attribute, so a name with an apostrophe cannot break it."""
    e = html.escape
    return ('<form method="post" action="%s" data-confirm="%s"><button class="%s" aria-label="%s">%s</button></form>'
            % (e(action), e(msg), cls, e(aria or label), e(label)))

def job_name(j, gmap):
    try:
        n = json.loads(j.get('payload') or '{}').get('name')
    except ValueError:
        n = None
    return n or (gmap.get(j['game_id']) or {}).get('name') or j['game_id']

def job_line(j, devs, gmap):
    e = html.escape
    dn = next((d['name'] for d in devs if d['id'] == j['device_id']), 'a removed device')
    d = next((d for d in devs if d['id'] == j['device_id']), None)
    state = STATE_WORDS.get(j['state'], j['state'])
    pct = int((j['progress'] or 0) * 100)
    if j['state'] in ('running', 'processing'):
        state += ' %d%%' % pct
    if j['state'] == 'queued' and d and not online(d):
        state = 'waiting for %s to come online' % dn
    name = job_name(j, gmap)
    acts = ''
    if j['state'] in ('queued', 'sent', 'running'):
        acts = '<form method="post" action="/ui/job/%d/cancel"><button class="grey" aria-label="Cancel %s">Cancel</button></form>' % (j['id'], e(name))
    elif j['state'] in ('failed', 'cancelled') and j['action'] in ('upload', 'install', 'uninstall') and d:
        acts = '<form method="post" action="/ui/job/%d/retry"><button class="grey" aria-label="Try %s again">Try again</button></form>' % (j['id'], e(name))
    bar = ('<progress max="100" value="%d" aria-label="%s progress"></progress> ' % (pct, e(name))) if j['state'] in ('running', 'processing') else ''
    return ('<tr id="job-%d"><td>%s</td><td><b>%s</b> %s</td><td>%s</td><td class="st-%s">%s%s<br><span class="muted">%s</span></td><td>%s</td></tr>' % (
        j['id'], time.strftime('%d %b %H:%M', time.localtime(j['created'])), e(ACTION_WORDS.get(j['action'], j['action'])), e(name), e(dn),
        e(j['state']), bar, e(state), e(j['message'] or ''), acts))

def bring_cell(d, i, gmap, lib_names, amap):
    """The cell beside a game a device reported: on the server, on its way, or the Bring form."""
    e = html.escape
    gid = slug(i['name'])
    if gid in gmap or i['name'].lower() in lib_names:
        return '<span class="ok">on the server</span>'
    aj = amap.get((d['id'], i['key']))
    if aj:
        if aj['state'] == 'queued' and not online(d):
            return 'waiting for %s to come online <span class="muted">(starts by itself)</span>' % e(d['name'])
        pct = int((aj['progress'] or 0) * 100)
        txt = e(STATE_WORDS.get(aj['state'], aj['state'])) + (' %d%%' % pct if aj['state'] in ('running', 'processing') else '')
        return '%s<br><span class="muted">%s</span>' % (txt, e(aj['message'] or ''))
    return ('<form method="post" action="/ui/bring"><input type="hidden" name="device" value="%s"><input type="hidden" name="key" value="%s">'
            '<button aria-label="Bring %s to the server">Bring to server</button><details><summary>Change name or start file</summary>'
            '<label>Name <input name="name" value="%s" maxlength="80"></label><br><label>Start file <input name="exe" value="%s" size="40"></label>'
            '</details></form>' % (e(d['id']), e(i['key']), e(i['name']), e(i['name']), e(i['exe'])))

def installed_cell(g, devs, inst, pend):
    """Where a game is installed, with Uninstall per device, and installs or uninstalls still waiting."""
    e = html.escape; gn = g.get('name', g['id']); out = []
    on_ids = [i['device_id'] for i in inst if i['game_id'] == g['id']]
    for d in devs:
        pj = pend.get((d['id'], g['id']))
        if d['id'] in on_ids:
            if pj and pj['action'] == 'uninstall':
                out.append('<div>%s <span class="muted">(uninstall %s)</span></div>' % (e(d['name']), 'waiting' if pj['state'] == 'queued' else 'in progress'))
                continue
            out.append('<div>%s <form method="post" action="/ui/uninstall" data-confirm="%s"><input type="hidden" name="game" value="%s"><input type="hidden" name="device" value="%s">'
                       '<button class="grey small" aria-label="Uninstall %s from %s">Uninstall</button></form></div>' % (
                           e(d['name']), e('Uninstall %s from %s? Its files there are deleted, including saves kept in the game folder.%s' % (
                               gn, d['name'], '' if online(d) else ' It happens when the device is next on.')), e(g['id']), e(d['id']), e(gn), e(d['name'])))
        elif pj and pj['action'] == 'install':
            out.append('<div>%s <span class="muted">(install %s)</span></div>' % (e(d['name']), 'waiting for it to come online' if pj['state'] == 'queued' and not online(d)
                                                                            else 'in progress %d%%' % int((pj['progress'] or 0) * 100) if pj['state'] == 'running' else 'waiting'))
    return ''.join(out) or '<span class="muted">not installed</span>'

def install_cell(g, devs, inst, pend):
    e = html.escape; gn = g.get('name', g['id'])
    on_ids = {i['device_id'] for i in inst if i['game_id'] == g['id']}
    targets = [d for d in devs if d['id'] not in on_ids and not (pend.get((d['id'], g['id'])) or {}).get('action') == 'install']
    if not devs:
        return '<span class="muted">add a device first</span>'
    if not targets:
        return '<span class="muted">on every device</span>'
    opts = []
    for d in targets:
        fb = d.get('free_bytes') or 0
        full = fb and (g.get('unpacked_bytes') or 0) > fb
        note = (' (%s free)' % mb(fb) if fb else '') + ('' if online(d) else ', offline: installs when it is on')
        opts.append('<option value="%s"%s>%s%s%s</option>' % (e(d['id']), ' disabled' if full else '', e(d['name']), e(note), ' (not enough space)' if full else ''))
    return ('<form method="post" action="/ui/push"><input type="hidden" name="game" value="%s"><select name="device" aria-label="Device to install %s on">%s</select> '
            '<button aria-label="Install %s">Install</button></form>' % (e(g['id']), e(gn), ''.join(opts), e(gn)))

def pending_jobs():
    """(device id, game id) -> the newest install or uninstall job still waiting or running."""
    out = {}
    for j in q("SELECT * FROM jobs WHERE action IN ('install','uninstall') AND state IN ('queued','sent','running') ORDER BY id"):
        out[(j['device_id'], j['game_id'])] = j
    return out

def summary_html(gs, devs, active):
    n_on = sum(1 for d in devs if online(d))
    return '%d game%s on the server &middot; %d device%s (%d online)%s' % (
        len(gs), '' if len(gs) == 1 else 's', len(devs), '' if len(devs) == 1 else 's', n_on,
        (' &middot; <a href="#jobs">%d job%s in progress</a>' % (len(active), '' if len(active) == 1 else 's')) if active else '')

def recent_jobs():
    return q("SELECT * FROM jobs ORDER BY CASE WHEN state IN ('queued','sent','running','processing') THEN 0 ELSE 1 END, id DESC LIMIT 25")

def live(pair_code=''):
    """What the page refreshes in place every few seconds (U2): summary, jobs, the installed and install cells of
    every game, and the bring cells, all from a handful of queries (N7)."""
    gs = games(); gmap = {g['id']: g for g in gs}; devs = q('SELECT * FROM devices ORDER BY name')
    jobs = recent_jobs(); active = [j for j in jobs if j['state'] in ('queued', 'sent', 'running', 'processing')]
    inst = q('SELECT * FROM installs'); pend = pending_jobs(); amap = active_uploads()
    lib_names = {(g.get('name') or '').lower() for g in gs}
    cells = {}
    for g in gs:
        cells['on-' + g['id']] = installed_cell(g, devs, inst, pend)
        cells['in-' + g['id']] = install_cell(g, devs, inst, pend)
    dmap = {d['id']: d for d in devs}
    for i in q('SELECT * FROM inventory'):
        if i['device_id'] in dmap:
            cells['bs-%s-%s' % (i['device_id'], i['key'])] = bring_cell(dmap[i['device_id']], i, gmap, lib_names, amap)
    out = {'summary': summary_html(gs, devs, active), 'jobs': {str(j['id']): job_line(j, devs, gmap) for j in jobs},
           'order': [str(j['id']) for j in jobs], 'cells': cells, 'active': len(active), 'games': len(gs)}
    if pair_code:
        r = q('SELECT used, device_name FROM pairing WHERE code=?', pair_code.upper()[:12])
        if r and r[0]['used']:
            out['paired_as'] = r[0]['device_name'] or 'the device'
    return out

LIVE_JS = '''<script>
document.addEventListener('submit',function(e){var m=e.target.getAttribute('data-confirm');if(m&&!confirm(m))e.preventDefault()});
document.addEventListener('change',function(e){if(e.target.tagName==='SELECT')e.target.setAttribute('data-touched','1')});
document.addEventListener('change',function(e){var i=e.target;if(!i.dataset||!i.dataset.cover||!i.files||!i.files[0])return;var f=i.files[0],out=document.getElementById('cmsg-'+i.dataset.cover);
 if(f.size>5242880){out.textContent='That picture is over 5 MB.';return}out.textContent='Uploading...';
 fetch('/ui/game/'+encodeURIComponent(i.dataset.cover)+'/cover',{method:'POST',credentials:'same-origin',headers:{'Content-Type':f.type||'application/octet-stream'},body:f})
 .then(function(r){return r.json()}).then(function(d){out.textContent=d.error||'Saved. Devices show it at their next check.';if(!d.error)setTimeout(function(){location.reload()},800)}).catch(function(){out.textContent='Upload failed.'})});
(function(){var f=document.getElementById('find'),s=document.getElementById('sort'),o=document.getElementById('ondev'),t=document.getElementById('gamerows');
 function apply(){if(!t)return;var rows=[].slice.call(t.querySelectorAll('tr[data-name]')),q=(f.value||'').toLowerCase(),dv=o?o.value:'';
  rows.forEach(function(r){var ok=(!q||r.dataset.name.indexOf(q)>=0)&&(!dv||(dv==='none'?r.dataset.on==='':(' '+r.dataset.on+' ').indexOf(' '+dv+' ')>=0));r.hidden=!ok});
  var k=s.value;rows.sort(function(a,b){return k==='size'?b.dataset.size-a.dataset.size:k==='new'?b.dataset.added-a.dataset.added:a.dataset.name.localeCompare(b.dataset.name)});
  rows.forEach(function(r){t.appendChild(r)});var n=rows.filter(function(r){return !r.hidden}).length;document.getElementById('gcount').textContent=n+' of '+rows.length+' shown'}
 if(f){f.oninput=apply;s.onchange=apply;if(o)o.onchange=apply;apply()}})();
(function(){var pause=document.getElementById('pause'),busy=false;
 function tick(){if(busy||document.hidden||(pause&&pause.checked))return;busy=true;
  fetch('/ui/live.json'+(location.search.indexOf('pair=')>=0?location.search:''),{credentials:'same-origin'}).then(function(r){if(r.redirected||!r.ok)throw 0;return r.json()}).then(function(d){
   document.getElementById('summary').innerHTML=d.summary;var j=document.getElementById('jobrows'),ae=document.activeElement;
   var have=[].map.call(j.querySelectorAll('tr[id^=job-]'),function(r){return r.id.slice(4)}).join(',');
   if(have!==d.order.join(',')&&!j.contains(ae)){j.innerHTML=d.order.map(function(k){return d.jobs[k]}).join('')||'<tr><td colspan="5">None yet.</td></tr>'}
   else d.order.forEach(function(k){var r=document.getElementById('job-'+k);if(r&&!r.contains(ae)&&r.outerHTML!==d.jobs[k])r.outerHTML=d.jobs[k]});
   for(var id in d.cells){var c=document.getElementById(id);if(c&&c.innerHTML!==d.cells[id]&&!c.contains(ae)&&!c.querySelector('details[open],select[data-touched]'))c.innerHTML=d.cells[id]}
   if(d.paired_as){var ps=document.getElementById('pair');if(ps)ps.innerHTML='<h2>Paired</h2><p class="ok">'+d.paired_as.replace(/[&<>]/g,'')+' is paired. It is listed under Devices.</p>'}
   if(d.games!==window.__games&&window.__games!==undefined){document.getElementById('newgames').hidden=false}window.__games=d.games;
  }).catch(function(){}).then(function(){busy=false})}
 setInterval(tick,5000)})();
</script>'''

def page(flash='', pair_code=''):
    gs = games(); gmap = {g['id']: g for g in gs}; devs = q('SELECT * FROM devices ORDER BY name')
    jobs = recent_jobs(); active = [j for j in jobs if j['state'] in ('queued', 'sent', 'running', 'processing')]
    inst = q('SELECT * FROM installs'); inv = q('SELECT * FROM inventory ORDER BY name COLLATE NOCASE')
    pend = pending_jobs(); amap = active_uploads()
    e = html.escape
    lib_names = {(g.get('name') or '').lower() for g in gs}
    # a pairing code just made (B4: shown after a redirect, so a reload keeps it and the page never 404s)
    if pair_code:
        r = q('SELECT * FROM pairing WHERE code=? AND used IS NULL', pair_code.upper())
        if r and time.time() - r[0]['created'] < PAIR_TTL:
            left = int((PAIR_TTL - (time.time() - r[0]['created'])) // 60)
            flash += ('<section id="pair" class="flash"><h2>Pairing code</h2><p class="code">%s</p><p>Type it into the Armillary app (Pair this device) '
                      'or the Decky plugin on the device you are adding. It works once, for the next %d minutes.</p></section>' % (e(pair_code.upper()), left))
        else:
            flash += flash_bad('That pairing code was used or has expired. Press "Add a device" for a new one.')
    # games
    rows = []
    for g in gs:
        st = cache_state(g['id'])
        cs = {'ready': 'ready to install now', 'preparing': 'getting ready %d%%' % int(st.get('progress', 0) * 100),
              'failed': 'could not unpack: ' + e(st.get('message', '')), 'absent': 'stored compressed'}.get(st['state'], st['state'])
        on_ids = [i['device_id'] for i in inst if i['game_id'] == g['id']]
        gn = g.get('name', g['id'])
        edit = ('<details><summary>Edit</summary><form method="post" action="/ui/game/%s/edit" class="edit"><label>Name <input name="name" value="%s" maxlength="80"></label>'
                '<label>Start file <input name="exe" value="%s" size="34"></label><label>Launch options <input name="args" value="%s" size="24"></label>'
                '<label><input type="checkbox" name="proton" value="1"%s> Windows game (run with Proton on SteamOS and Linux)</label><button>Save</button></form>'
                '<p><label>Cover picture (JPEG or PNG, up to 5 MB; portrait works best in Steam) <input type="file" accept="image/jpeg,image/png" data-cover="%s"></label> <span id="cmsg-%s" class="muted" role="status"></span></p>%s</details>' % (
                    e(g['id']), e(gn), e(g.get('exe', '')), e(g.get('args', '')), ' checked' if g.get('proton') else '', e(g['id']), e(g['id']),
                    confirm_form('/ui/game/%s/delete' % g['id'], 'Delete from library', 'Delete %s from the library? Copies already installed on devices stay there.' % gn,
                                 'red small', 'Delete %s from the library' % gn)))
        added = os.path.getmtime(os.path.join(LIB, g['id'] + '.tar.zst')) if os.path.exists(os.path.join(LIB, g['id'] + '.tar.zst')) else 0
        cover = ('<img class="cover" src="/ui/cover/%s" alt="" width="46" height="62" loading="lazy">' % e(g['id'])) if g.get('has_cover') else ''
        rows.append('<tr data-name="%s" data-size="%d" data-added="%d" data-on="%s"><td>%s<b>%s</b><br><span class="muted">%s &middot; starts %s</span>%s</td>'
                    '<td>%s<br><span class="muted">%s files, %s stored, %s</span></td><td id="on-%s">%s</td><td><div id="in-%s">%s</div><details><summary>Download</summary>'
                    '<a class="btn grey" href="/ui/download/%s.zip" aria-label="Download %s as a ZIP">ZIP (unpacked files)</a> '
                    '<a class="btn grey" href="/ui/download/%s.tar.zst" aria-label="Download %s as an archive">Archive (.tar.zst)</a></details></td></tr>' % (
                        e(gn.lower()), g.get('unpacked_bytes') or 0, added, e(' '.join(on_ids)), cover, e(gn),
                        'Windows game, runs with Proton' if g.get('proton') else 'native game', e(g.get('exe', '')), edit,
                        mb(g.get('unpacked_bytes', 0)), g.get('files', '?'), mb(g['archive_bytes']), cs,
                        e(g['id']), installed_cell(g, devs, inst, pend), e(g['id']), install_cell(g, devs, inst, pend), e(g['id']), e(gn), e(g['id']), e(gn)))
    find = ''
    if gs:
        dopts = ''.join('<option value="%s">installed on %s</option>' % (e(d['id']), e(d['name'])) for d in devs)
        find = ('<div class="tools"><label>Find a game <input id="find" type="search" size="22"></label> <label>Sort <select id="sort"><option value="name">by name</option>'
                '<option value="size">largest first</option><option value="new">newest first</option></select></label> <label>Show <select id="ondev"><option value="">all games</option>'
                '<option value="none">not installed anywhere</option>%s</select></label> <span id="gcount" class="muted" aria-live="polite"></span></div>' % dopts)
    # bring games to the server
    brings = []
    for d in devs:
        items = [i for i in inv if i['device_id'] == d['id']]
        head = ('<h3>%s <span class="muted">%s, list from %s</span> <form method="post" action="/ui/device/%s/rescan"><button class="grey small" aria-label="Look for games on %s again">Look again</button></form></h3>' % (
            e(d['name']), 'online' if online(d) else 'offline', ago(d.get('inventory_at')), e(d['id']), e(d['name'])))
        if not items:
            brings.append(head + '<p class="muted">%s</p>' % ('No games reported yet. The device sends its list when the Armillary app 1.1 or later runs on it.'
                                                              if not d.get('inventory_at') else 'No games found outside Steam. Add a game folder in the Armillary app (Settings) to offer it here.'))
            continue
        trs = []
        for i in items:
            s = bring_cell(d, i, gmap, lib_names, amap)
            trs.append('<tr><td><b>%s</b><br><span class="muted" title="%s">%s</span></td><td>%s<br><span class="muted">%s</span></td><td id="bs-%s-%s">%s</td></tr>' % (
                e(i['name']), e(i['folder']), e(i['folder'] if len(i['folder']) < 60 else '...' + i['folder'][-57:]), size_text(i['bytes']),
                '%s files' % i['files'] if (i['files'] or 0) > 0 else '', e(d['id']), e(i['key']), s))
        brings.append(head + '<div class="scroll"><table class="cards"><caption class="sr">Games on %s</caption><tr><th>Game on the device</th><th>Size</th><th>To the server</th></tr>%s</table></div>' % (
            e(d['name']), ''.join(trs)))
    bring = ('<section id="bring"><h2>Bring games to the server</h2><p class="muted">Games each device found outside Steam. Choose one and the device sends it here, '
             'even if it is off now: the copy starts when it is next online and carries on after any break. The server then checks it, compresses it and offers it to every device.</p>%s</section>'
             % ''.join(brings)) if devs else ''
    # devices
    drows = ''.join('<tr><td><b>%s</b><br><span class="muted">%s &middot; installs to %s%s</span></td><td class="%s">%s<br><span class="muted">%s</span></td><td>%s</td><td>%s</td></tr>' % (
        e(d['name']), e({'linux': 'Linux', 'windows': 'Windows'}.get(d['platform'] or '', d['platform'] or '?')), e(d['install_root'] or '?'),
        (' &middot; %s free' % mb(d['free_bytes'])) if d.get('free_bytes') else '', 'on' if online(d) else 'off', 'online' if online(d) else 'offline',
        'checked in ' + ago(d['last_seen']), e(', '.join(gmap.get(i['game_id'], {}).get('name', i['game_id']) for i in inst if i['device_id'] == d['id'])) or '<span class="muted">none</span>',
        confirm_form('/ui/device/%s/delete' % d['id'], 'Remove', 'Remove %s from Armillary? Its games stay installed on it. It needs a new pairing code to come back.' % d['name'],
                     'red', 'Remove %s' % d['name'])) for d in devs)
    jrows = ''.join(job_line(j, devs, gmap) for j in jobs)
    app = clients_section(first=not devs)
    return '''<!doctype html><html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Armillary</title>%s<style>%s</style></head><body><header><h1>Armillary</h1><nav aria-label="Sections"><a href="#games">Games</a><a href="#bring">Bring games</a><a href="#devices">Devices</a><a href="#jobs">Jobs</a><a href="#app">Get the app</a></nav></header><main>
%s<p class="summary" id="summary">%s</p><p id="newgames" class="flash" hidden>New games arrived. <a href="/">Show them</a></p>
%s
<section id="games"><h2>Games on the server</h2>%s<div class="scroll"><table class="cards"><caption class="sr">Games on the server</caption><thead><tr><th>Game</th><th>Size</th><th>Installed on</th><th>Install</th></tr></thead><tbody id="gamerows">%s</tbody></table></div>
<p class="muted">Install sends a game to a device; an offline device gets it when it is next on. Games are stored compressed and unpacked on the server when installed (kept 24 hours after last use).</p></section>
%s
<section id="devices"><h2>Devices</h2><div class="scroll"><table class="cards"><caption class="sr">Devices</caption><tr><th>Device</th><th>State</th><th>Games</th><th></th></tr>%s</table></div>
<form method="post" action="/ui/pair"><button>Add a device</button></form> <span class="muted">Shows a pairing code to type into the Armillary app or the Decky plugin.</span></section>
<section id="jobs"><h2>Jobs</h2><p><label><input type="checkbox" id="pause"> Pause live updates</label> <span class="muted">This list updates by itself every 5 seconds.</span></p>
<div class="scroll"><table class="cards"><caption class="sr">Jobs</caption><thead><tr><th>When</th><th>What</th><th>Device</th><th>State</th><th></th></tr></thead><tbody id="jobrows">%s</tbody></table></div></section>
%s
<p class="muted">Armillary %s</p></main>%s</body></html>''' % (
        FAVICON, CSS, flash, summary_html(gs, devs, active), app if not devs else '', find,
        ''.join(rows) or '<tr><td colspan="4">No games yet. Bring one from a device below, or ask the admin to import one.</td></tr>',
        bring, drows or '<tr><td colspan="4">No devices yet. Get the app, then press "Add a device".</td></tr>',
        jrows or '<tr><td colspan="5">None yet.</td></tr>', app if devs else '', VERSION, LIVE_JS)

CLIENTS = [('homegames-windows-amd64.exe', 'Windows app', 'Download and double-click it. Windows may warn that it is not signed: choose More info, then Run anyway. Tick "Start Armillary when I sign in" when you pair.'),
           ('homegames-cli-windows-amd64.exe', 'Windows command line', 'For scripts: homegames list, install, status.'),
           ('homegames-linux-amd64', 'Linux app (also SteamOS Desktop Mode)', 'In a terminal: chmod +x homegames-linux-amd64, then ./homegames-linux-amd64 to open it.'),
           ('homegames-mac-arm64', 'Mac app (Apple Silicon)', 'In Terminal: chmod +x homegames-mac-arm64, then xattr -d com.apple.quarantine homegames-mac-arm64, then ./homegames-mac-arm64. It installs itself into Applications, in the folder Home Games. Plays Mac games; Windows games need CrossOver.'),
           ('homegames-mac-intel', 'Mac app (Intel)', 'As for Apple Silicon, with the file homegames-mac-intel.'),
           ('home-games-decky-2.2.0.zip', 'Decky plugin for SteamOS Gaming Mode', 'Download it in Desktop Mode. In Gaming Mode open Decky, Settings, Developer, Install plugin from ZIP file, and choose it. The plugin brings the app with it.')]

def clients_section(first=False):
    d = os.path.join(DATA, 'clients'); e = html.escape
    rows = ''.join('<tr><td><a class="btn" href="/ui/clients/%s">%s</a></td><td class="muted">%s. %s</td></tr>' % (e(f), e(label), mb(os.path.getsize(os.path.join(d, f))), e(note))
                   for f, label, note in CLIENTS if os.path.isfile(os.path.join(d, f)))
    if not rows:
        return ''
    steps = ('<ol><li>Download the app for the device below.</li><li>Press "Add a device" (in Devices) to get a pairing code.</li>'
             '<li>Type the code into the app or the plugin. Installs sent from this page then arrive by themselves.</li></ol>') if first else ''
    return '<section id="app"><h2>Get the app</h2>%s<table class="cards">%s</table></section>' % (steps, rows)

# ---------- HTTP ----------
class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'HomeGames'

    def log_message(self, fmt, *a):      # path only up to the game id; never query strings or tokens
        path = self.path.split('?')[0]
        if '/files/' in path:
            path = path.split('/files/')[0] + '/files/...'
        log(self.client(), self.command, path, a[1] if len(a) > 1 else '')

    def client(self):
        return (self.headers.get('X-Forwarded-For') or self.client_address[0]).split(',')[0].strip()

    def send(self, code, body, ctype='application/json', extra=None):
        b = body if isinstance(body, bytes) else (json.dumps(body) if ctype == 'application/json' else body).encode()
        extra = dict(extra or {})
        # 2.5.4 (persona pass, 21 Dec: the first page took 40 s on a slow phone line): text answers are gzipped
        if len(b) > 1400 and 'gzip' in (self.headers.get('Accept-Encoding') or '') and                 (ctype in ('application/json', 'text/javascript', 'text/css', 'text/html')):
            b = gzip.compress(b, 6); extra['Content-Encoding'] = 'gzip'; extra['Vary'] = 'Accept-Encoding'
        self.send_response(code); self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text') else ''))
        self.send_header('Content-Length', str(len(b))); self.send_header('Cache-Control', extra.pop('Cache-Control', 'no-store'))
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            try:
                self.wfile.write(b)
            except (BrokenPipeError, ConnectionResetError):
                pass        # the client went away before the answer (a device switched off mid-poll): nothing to tell it

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b''
        if self.headers.get('Content-Type', '').startswith('application/json'):
            return json.loads(raw or b'{}')
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}

    def redirect(self, to='/'):
        self.send_response(303); self.send_header('Location', to); self.send_header('Content-Length', '0'); self.end_headers()

    def send_file(self, path, name=None, ctype='application/octet-stream'):
        size = os.path.getsize(path); start, end = 0, size - 1
        rng = self.headers.get('Range')
        m = re.match(r'bytes=(\d*)-(\d*)$', rng or '')
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416); self.send_header('Content-Range', 'bytes */%d' % size); self.send_header('Content-Length', '0'); self.end_headers(); return
            self.send_response(206); self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        else:
            self.send_response(200)
        self.send_header('Content-Type', ctype); self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(end - start + 1))
        if name:
            self.send_header('Content-Disposition', 'attachment; filename="%s"' % name.replace('"', ''))
        self.end_headers()
        if self.command == 'HEAD':
            return
        with open(path, 'rb') as f:
            f.seek(start); left = end - start + 1
            while left > 0:
                b = f.read(min(1 << 20, left))
                if not b:
                    break
                self.wfile.write(b); left -= len(b)

    def send_zip(self, gid):
        root = os.path.join(CACHE, gid)
        self.send_response(200); self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', 'attachment; filename="%s.zip"' % gid); self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

        class W:                         # an unseekable writer: zipfile then writes data descriptors (no Content-Length)
            def __init__(s, w): s.w, s.n = w, 0
            def write(s, b): s.w.write(b); s.n += len(b); return len(b)
            def tell(s): return s.n
            def flush(s): s.w.flush()
        with zipfile.ZipFile(W(self.wfile), 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
            files, _ = file_list(gid)
            for f in files:
                z.write(os.path.join(root, f['path']), f['path'])
        touch(gid)

    def send_dir_zip(self, root, name):
        """2.5: a catalogue folder as a ZIP, streamed (stored, no compression, nothing kept on the server)"""
        safe = re.sub(r'[^A-Za-z0-9 ._()-]', '_', name)[:120] or 'game'
        self.send_response(200); self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', 'attachment; filename="%s.zip"' % safe); self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True

        class W:
            def __init__(s, w): s.w, s.n = w, 0
            def write(s, b): s.w.write(b); s.n += len(b); return len(b)
            def tell(s): return s.n
            def flush(s): s.w.flush()
        try:
            with zipfile.ZipFile(W(self.wfile), 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
                for r, dirs, fs in os.walk(root):
                    dirs.sort()
                    for fn in sorted(fs):
                        full = os.path.join(r, fn)
                        z.write(full, os.path.join(safe, os.path.relpath(full, root)))
        except (BrokenPipeError, ConnectionResetError):
            log('catalogue zip: the browser stopped the download')

    # --- routing ---
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = u.path; qs = urllib.parse.parse_qs(u.query)
        if p == '/healthz':
            return self.send(200, {'ok': True, 'version': VERSION, 'games': len(games())})
        if p.startswith('/api/agent/'):
            return self.agent_get(p, qs)
        if p.startswith('/api/auto/'):
            return self.send(*getgames.auto(self, 'GET', p))
        if p == '/' and os.path.isfile(os.path.join(WEB, 'index.html')):
            return self.send(200, open(os.path.join(WEB, 'index.html'), 'rb').read(), 'text/html', {'Content-Security-Policy': CSP})
        if p in ('/', '/classic'):   # the 1.x page, kept as a fallback
            return self.send(200, page(pair_code=(qs.get('pair') or [''])[0]), 'text/html')
        m = re.match(r'^/ui/web/(app\.js|app\.css|player\.js|player\.css)$', p)
        if m and os.path.isfile(os.path.join(WEB, m.group(1))):
            return self.send(200, open(os.path.join(WEB, m.group(1)), 'rb').read(),
                             'text/javascript' if m.group(1).endswith('.js') else 'text/css', {'Content-Security-Policy': CSP, 'Cache-Control': 'no-cache'})
        # 2.6 retro: EmulatorJS's own files, the player page (its own content policy), ROMs and save states
        m = re.match(r'^/ui/ejs/data/(.+)$', p)
        if m:
            ep = retro.ejs_path(urllib.parse.unquote(m.group(1)))
            return self.send_file(ep, None, retro.ejs_type(ep)) if ep else self.send(404, {'error': 'no such file'})
        m = re.match(r'^/(play|ui/retro/rom|ui/api/retro/state)/([^/]+)/(.+)$', p)
        if m:
            me = store.identity(self)
            if not me:
                return self.send(401, {'error': 'sign in through Authelia first'})
            kind, system, file = m.group(1), urllib.parse.unquote(m.group(2)), urllib.parse.unquote(m.group(3))
            if kind == 'play':
                pg = retro.play_page(system, file)
                return self.send(200, pg, 'text/html', {'Content-Security-Policy': retro.PLAY_CSP}) if pg else self.send(404, {'error': 'that game cannot be played here'})
            if kind == 'ui/retro/rom':
                if quiet.on():
                    return self.send(503, quiet.page(), 'text/html', {'Retry-After': '3600'})
                rp = retro.rom_path(system, file)
                return self.send_file(rp, None) if rp else self.send(404, {'error': 'no such game'})
            sf = retro.state_file(me, system, file)
            return self.send_file(sf, None) if os.path.isfile(sf) else self.send(404, {'error': 'no save yet'})
        if p.startswith('/ui/api/'):
            me = store.identity(self)
            if not me:
                return self.send(401, {'error': 'sign in through Authelia first'})
            code, body = (getgames.api_get(me, p, qs) if p.startswith('/ui/api/get/') else
                          retro.api_get(me, p, qs) if p == '/ui/api/retro' else
                          catalogue.api_get(me, p, qs) if p.startswith('/ui/api/catalogue') else store.api_get(self, me, p, qs))
            return self.send(code, body)
        if quiet.on() and (p.startswith('/ui/download/') or p.startswith('/ui/catalogue/zip/')):
            return self.send(503, quiet.page(), 'text/html', {'Retry-After': '3600'})
        m = re.match(r'^/ui/catalogue/zip/([^/]+)$', p)
        if m:
            if not store.identity(self):
                return self.send(401, {'error': 'sign in through Authelia first'})
            root = catalogue.zip_root(urllib.parse.unquote(m.group(1)))
            if not root:
                return self.send(404, {'error': 'that folder is no longer in the games folder'})
            return self.send_dir_zip(root, os.path.basename(root))
        m = re.match(r'^/ui/media/([^/]+)/([^/]+)$', p)
        if m:
            mp = store.media_path(urllib.parse.unquote(m.group(1)), m.group(2))
            if mp:
                return self.send_file(mp, None, 'image/jpeg')
            return self.send(404, {'error': 'no such picture'})
        if p == '/ui/live.json':
            return self.send(200, live((qs.get('pair') or [''])[0]))
        m = re.match(r'^/ui/cover/([^/]+)$', p)
        if m and game(m.group(1)) and game(m.group(1)).get('has_cover'):
            return self.send_file(os.path.join(LIB, m.group(1) + '.cover'), None, game(m.group(1)).get('cover_type', 'image/jpeg'))
        m = re.match(r'^/ui/clients/([A-Za-z0-9._-]+)$', p)
        if m and os.path.isfile(os.path.join(DATA, 'clients', m.group(1))):
            return self.send_file(os.path.join(DATA, 'clients', m.group(1)), m.group(1))
        m = re.match(r'^/ui/download/([^/]+)\.tar\.zst$', p)
        if m and game(m.group(1)):
            return self.send_file(os.path.join(LIB, m.group(1) + '.tar.zst'), m.group(1) + '.tar.zst', 'application/zstd')
        m = re.match(r'^/ui/download/([^/]+)\.zip$', p)
        if m and game(m.group(1)) and self.command == 'HEAD':
            return self.send(200, b'', 'application/zip')
        if m and game(m.group(1)):
            st = prepare(m.group(1))
            if st['state'] == 'ready':
                return self.send_zip(m.group(1))
            return self.send(200, '<!doctype html><meta http-equiv="refresh" content="5"><p style="font-family:sans-serif">Unpacking %s on the server (%d%%). '
                             'The ZIP download starts when it is ready; this page checks every 5 seconds.</p>' % (html.escape(m.group(1)), int(st.get('progress', 0) * 100)), 'text/html')
        return self.send(404, {'error': 'not found'})

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        if p.startswith('/api/agent/'):
            return self.agent_post(p)
        if p.startswith('/api/auto/'):
            try:
                f = self.body()
            except ValueError:
                return self.send(400, {'error': 'that request was not valid JSON'})
            return self.send(*getgames.auto(self, 'POST', p, f))
        # Web page actions: only from this site (browsers send Origin on POST; Authelia guards the site itself).
        host = self.headers.get('X-Forwarded-Host') or self.headers.get('Host') or ''
        origin = self.headers.get('Origin') or ''
        if origin and urllib.parse.urlparse(origin).netloc != host:
            return self.send(403, {'error': 'cross-site request refused'})
        if p.startswith('/ui/api/'):
            me = store.identity(self)
            if not me:
                return self.send(401, {'error': 'sign in through Authelia first'})
            if self.headers.get('X-Requested-With') != 'hg':
                return self.send(403, {'error': 'refused: not from the Armillary page'})
            m = re.match(r'^/ui/api/game/([^/]+)/cover$', p)
            if m:
                n = int(self.headers.get('Content-Length') or 0)
                if n <= 0 or n > 5 << 20:
                    self.close_connection = True
                    return self.send(413, {'error': 'choose a picture up to 5 MB'})
                code, body = store.cover_upload(self, me, m.group(1), self.rfile.read(n), self.headers.get('Content-Type', ''))
                return self.send(code, body)
            try:
                f = self.body()
            except ValueError:
                return self.send(400, {'error': 'that request was not valid JSON'})
            code, body = (getgames.api_post(me, p, f) if p.startswith('/ui/api/get/') else
                          catalogue.api_post(me, p, f) if p.startswith('/ui/api/catalogue') else store.api_post(self, me, p, f))
            return self.send(code, body)
        m = re.match(r'^/ui/game/([^/]+)/cover$', p)
        if m and game(m.group(1)):
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0 or n > 5 << 20:
                self.close_connection = True
                return self.send(413, {'error': 'Choose a picture up to 5 MB.'})
            raw = self.rfile.read(n)
            kind = 'image/jpeg' if raw[:3] == b'\xff\xd8\xff' else 'image/png' if raw[:8] == b'\x89PNG\r\n\x1a\n' else ''
            if not kind:
                return self.send(400, {'error': 'Choose a JPEG or PNG picture (Steam shows those).'})
            gid = m.group(1); cp = os.path.join(LIB, gid + '.cover'); mp = os.path.join(LIB, gid + '.json')
            with open(cp + '.tmp', 'wb') as fh:
                fh.write(raw)
            os.replace(cp + '.tmp', cp)
            meta = json.load(open(mp)); meta['cover_type'] = kind
            with open(mp + '.tmp', 'w') as fh:
                json.dump(meta, fh, indent=2)
            os.replace(mp + '.tmp', mp)
            return self.send(200, {'ok': True})
        f = self.body()
        if p in ('/ui/push', '/ui/uninstall'):
            g, d = game(f.get('game')), q('SELECT * FROM devices WHERE id=?', f.get('device', ''))
            if not g or not d:
                return self.send(200, page(flash_bad('That game or device is no longer there.')), 'text/html')
            act = 'install' if p == '/ui/push' else 'uninstall'
            if q("SELECT id FROM jobs WHERE device_id=? AND game_id=? AND action=? AND state IN ('queued','sent','running')", d[0]['id'], g['id'], act):
                return self.redirect('/#jobs')      # already queued (a double click)
            jid = x("INSERT INTO jobs(device_id, game_id, action, state, created, updated) VALUES(?,?,?,?,?,?)",
                    d[0]['id'], g['id'], act, 'queued', time.time(), time.time())
            if act == 'install' and online(d[0]):
                prepare(g['id'])                  # unpack now only if the device will copy soon; an offline one unpacks when it asks
            log(act, g['id'], 'on', d[0]['name'], 'job', jid)
            return self.redirect('/#jobs')
        m = re.match(r'^/ui/game/([^/]+)/(edit|delete)$', p)
        if m and game(m.group(1)):
            gid = m.group(1); mp = os.path.join(LIB, gid + '.json')
            if m.group(2) == 'delete':
                if q("SELECT id FROM jobs WHERE game_id=? AND action='install' AND state IN ('queued','sent','running')", gid):
                    return self.send(200, page(flash_bad('An install of this game is still running. Cancel it first.')), 'text/html')
                for fn in (gid + '.tar.zst', gid + '.json', gid + '.cover'):
                    try:
                        os.remove(os.path.join(LIB, fn))
                    except OSError:
                        pass
                shutil.rmtree(os.path.join(CACHE, gid), ignore_errors=True); x('DELETE FROM cache WHERE game_id=?', gid)
                log('deleted from library', gid)
                return self.send(200, page(flash_ok('Deleted from the library. Copies already installed on devices stay there.')), 'text/html')
            meta = json.load(open(mp))
            name = (f.get('name') or '').strip()[:80]; exe = (f.get('exe') or '').strip().replace('\\', '/')[:300]
            if not name or not exe or exe.startswith('/') or '..' in exe.split('/'):
                return self.send(200, page(flash_bad('Give a name and a start file inside the game folder.')), 'text/html')
            meta.update({'name': name, 'exe': exe, 'args': (f.get('args') or '').strip()[:300], 'proton': f.get('proton') == '1'})
            with open(mp + '.tmp', 'w') as fh:
                json.dump(meta, fh, indent=2)
            os.replace(mp + '.tmp', mp)
            return self.send(200, page(flash_ok('Saved. Devices use the new details at their next install or Check files.')), 'text/html')
        if p == '/ui/pair':
            code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(8))
            x('INSERT INTO pairing(code, created) VALUES(?,?)', code, time.time())
            return self.redirect('/?pair=' + code + '#pair')
        if p == '/ui/bring':
            jid, err = queue_upload(f.get('device', ''), f.get('key', ''), f.get('name', ''), f.get('exe', ''))
            if err:
                return self.send(200, page(flash_bad('Not queued: ' + err)), 'text/html')
            return self.redirect('/#jobs')
        m = re.match(r'^/ui/job/(\d+)/(cancel|retry)$', p)
        if m:
            j = job(int(m.group(1)))
            if j and m.group(2) == 'cancel':
                cancel_job(j['id'])
            elif j and m.group(2) == 'retry' and j['state'] in ('failed', 'cancelled'):
                err = retry_job(j)
                if err:
                    return self.send(200, page(flash_bad('Not queued: ' + err)), 'text/html')
            return self.redirect('/#jobs')
        m = re.match(r'^/ui/device/([^/]+)/rescan$', p)
        if m:
            x('UPDATE devices SET rescan=1 WHERE id=?', m.group(1))
            return self.redirect('/#bring')
        m = re.match(r'^/ui/device/([^/]+)/delete$', p)
        if m:
            x('DELETE FROM devices WHERE id=?', m.group(1)); x('DELETE FROM installs WHERE device_id=?', m.group(1)); x('DELETE FROM inventory WHERE device_id=?', m.group(1))
            for r in q("SELECT id FROM jobs WHERE device_id=? AND state IN ('queued','sent','running')", m.group(1)):
                cancel_job(r['id'])
            return self.redirect('/')
        return self.send(404, {'error': 'not found'})

    def do_PUT(self):
        u = urllib.parse.urlparse(self.path); qs = urllib.parse.parse_qs(u.query)
        m = re.match(r'^/ui/api/retro/state/([^/]+)/(.+)$', u.path)
        if m:                         # 2.6: a save state from the retro player, for the signed-in person
            me = store.identity(self)
            if not me or self.headers.get('X-Requested-With') != 'hg':
                self.close_connection = True
                return self.send(401 if not me else 403, {'error': 'sign in through Authelia first' if not me else 'refused'})
            n = int(self.headers.get('Content-Length') or 0)
            if n <= 0 or n > 64 << 20:
                self.close_connection = True
                return self.send(413, {'error': 'save too big'})
            return self.send(*retro.save_state(me, urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2)), self.rfile.read(n)))
        m = re.match(r'^/api/agent/uploads/(\d+)$', u.path)
        d = self.agent_device() if m else None
        if not m or not d:
            self.close_connection = True
            return self.send(401 if m else 404, {'error': 'unknown device token' if m else 'not found'})
        j = job(int(m.group(1))); n = int(self.headers.get('Content-Length') or 0)
        if not j or j['device_id'] != d['id'] or j['action'] != 'upload':
            self.close_connection = True
            return self.send(404, {'error': 'no such upload'})
        if j['state'] not in ('sent', 'running', 'queued'):
            self.close_connection = True
            return self.send(409, {'error': 'job is %s' % j['state'], 'state': j['state']})
        lk = upload_lock(j['id'])
        if not lk.acquire(timeout=30):
            self.close_connection = True
            return self.send(409, {'error': 'another write to this upload is still running', 'offset': upload_offset(j['id'])})
        try:
            have = upload_offset(j['id']); want = int((qs.get('offset') or ['-1'])[0])
            if want != have or n <= 0 or n > CHUNK_MAX:
                self.close_connection = True
                return self.send(409, {'error': 'offset or size not accepted', 'offset': have})
            size = int(j['p'].get('bytes') or 0)
            need = (max(0, size - have) * 1.6 + (2 << 30)) if size > 0 else (10 << 30)
            if free_space(LIB) and free_space(LIB) < need:
                self.close_connection = True
                return self.send(507, {'error': 'not enough space on the NAS for this game (%s free)' % mb(free_space(LIB))})
            os.makedirs(INCOMING, exist_ok=True)
            got = 0
            fd = os.open(upload_path(j['id']), os.O_WRONLY | os.O_CREAT, 0o644)
            try:
                flushed = have
                while got < n:
                    b = self.rfile.read(min(1 << 20, n - got))
                    if not b:
                        break
                    os.pwrite(fd, b, have + got); got += len(b)
                    if have + got - flushed >= 8 << 20:
                        drop_cache(fd, flushed, have + got - flushed, write=True); flushed = have + got
                os.ftruncate(fd, have + got)
                drop_cache(fd, flushed, have + got - flushed, write=True)
            finally:
                os.close(fd)
            if (job(j['id']) or {}).get('state') == 'cancelled':
                try:
                    os.remove(upload_path(j['id']))
                except OSError:
                    pass
                return self.send(409, {'error': 'job is cancelled', 'state': 'cancelled'})
        finally:
            lk.release()
        if j['state'] != 'running':
            x("UPDATE jobs SET state='running', updated=? WHERE id=? AND state NOT IN ('cancelled','processing','done')", time.time(), j['id'])
        return self.send(200, {'offset': upload_offset(j['id'])})

    # --- agent API (device token; Authelia bypass on /api) ---
    def agent_device(self):
        a = self.headers.get('Authorization') or ''
        d = device_by_token(a[7:] if a.startswith('Bearer ') else '')
        if d:
            x('UPDATE devices SET last_seen=?, last_ip=?, agent=? WHERE id=?', time.time(), self.client(),
              (self.headers.get('User-Agent') or '')[:60], d['id'])
        return d

    def agent_get(self, p, qs):
        d = self.agent_device()
        if not d:
            return self.send(401, {'error': 'unknown device token'})
        if p == '/api/agent/games':
            return self.send(200, {'games': [dict(g, cache=cache_state(g['id']), art_rev=store.art_rev(g)) for g in games()]})
        if p == '/api/agent/jobs':
            if (qs.get('resume') or [''])[0] == '1':       # the agent just started: nothing of this device is running any more
                x("UPDATE jobs SET state='queued', updated=? WHERE device_id=? AND state IN ('sent','running')", time.time(), d['id'])
            wait = min(int((qs.get('wait') or ['0'])[0] or 0), 30); t0 = time.time()
            while True:
                j = q("SELECT * FROM jobs WHERE device_id=? AND state='queued' ORDER BY id", d['id'])
                rs = q('SELECT rescan FROM devices WHERE id=?', d['id'])
                if j or (rs and rs[0]['rescan']) or time.time() - t0 >= wait:
                    break
                time.sleep(2)
            for jj in j:
                x("UPDATE jobs SET state='sent', updated=? WHERE id=?", time.time(), jj['id'])
            if rs and rs[0]['rescan']:
                x('UPDATE devices SET rescan=0 WHERE id=?', d['id'])
            out = []
            for jj in j:
                o = {'id': jj['id'], 'action': jj['action'], 'game': jj['game_id']}
                if jj['action'] == 'upload':
                    o['upload'] = json.loads(jj.get('payload') or '{}'); o['offset'] = upload_offset(jj['id'])
                if jj['action'] in ('p2p', 'serve'):
                    o[jj['action']] = json.loads(jj.get('payload') or '{}')
                if jj['action'] == 'install' and jj.get('payload'):
                    o['options'] = json.loads(jj['payload']).get('options') or {}
                out.append(o)
            return self.send(200, {'jobs': out, 'rescan': bool(rs and rs[0]['rescan'])})
        m = re.match(r'^/api/agent/uploads/(\d+)$', p)
        if m:
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id'] or j['action'] != 'upload':
                return self.send(404, {'error': 'no such upload'})
            return self.send(200, {'offset': upload_offset(j['id']), 'state': j['state']})
        m = re.match(r'^/api/agent/p2p/(\d+)$', p)
        if m:
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id'] or j['action'] != 'p2p':
                return self.send(404, {'error': 'no such copy'})
            return self.send(200, dict(store.p2p_source(j['id']) or {'ready': False}, state=j['state']))
        m = re.match(r'^/api/agent/job/(\d+)$', p)
        if m:
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id']:
                return self.send(404, {'error': 'no such job'})
            return self.send(200, {'state': j['state']})
        m = re.match(r'^/api/agent/games/([^/]+)/art/(capsule|wide|hero|logo|icon)$', p)
        if m:   # 2.2: Steam artwork for the Decky plugin (SteamGridDB when a key is set, else the IGDB pictures)
            ap, ct = store.art_path(m.group(1), m.group(2))
            if not ap:
                return self.send(404, {'error': 'no %s artwork for this game' % m.group(2)})
            return self.send_file(ap, None, ct)
        m = re.match(r'^/api/agent/games/([^/]+)/cover$', p)
        if m and game(m.group(1)) and game(m.group(1)).get('has_cover'):
            return self.send_file(os.path.join(LIB, m.group(1) + '.cover'), None, game(m.group(1)).get('cover_type', 'image/jpeg'))
        m = re.match(r'^/api/agent/games/([^/]+)/status$', p)
        if m:
            return self.send(200, cache_state(m.group(1)) if game(m.group(1)) else {'state': 'unknown'})
        m = re.match(r'^/api/agent/games/([^/]+)/files$', p)
        if m and game(m.group(1)):
            if cache_state(m.group(1))['state'] != 'ready':
                return self.send(409, {'error': 'not unpacked yet', 'cache': cache_state(m.group(1))})
            touch(m.group(1)); files, total = file_list(m.group(1))
            return self.send(200, {'game': game(m.group(1)), 'files': files, 'total': total})
        m = re.match(r'^/api/agent/games/([^/]+)/files/(.+)$', p)
        if m and game(m.group(1)):
            path = safe_path(m.group(1), urllib.parse.unquote(m.group(2)))
            if not path:
                return self.send(404, {'error': 'no such file'})
            if time.time() - _touched.get(m.group(1), 0) > 60:
                _touched[m.group(1)] = time.time(); touch(m.group(1))
            return self.send_file(path)
        return self.send(404, {'error': 'not found'})

    def agent_post(self, p):
        if p == '/api/agent/register':
            f = self.body(); code = (f.get('code') or '').strip().upper()
            r = q('SELECT * FROM pairing WHERE code=? AND used IS NULL', code)
            if not r or time.time() - r[0]['created'] > PAIR_TTL:
                return self.send(403, {'error': 'pairing code unknown, used or expired'})
            x('UPDATE pairing SET used=?, device_name=? WHERE code=?', time.time(), (f.get('name') or 'device')[:40], code)
            tok = secrets.token_urlsafe(32); did = secrets.token_hex(6)
            name = (f.get('name') or 'device')[:40]; plat = (f.get('platform') or '?')[:20]
            x('INSERT INTO devices(id, name, platform, token_hash, created, last_seen, last_ip, install_root) VALUES(?,?,?,?,?,?,?,?)',
              did, name, plat, hash_token(tok), time.time(), time.time(), self.client(), (f.get('install_root') or '')[:200])
            x('UPDATE devices SET owner=? WHERE id=?', r[0].get('owner') or '', did)
            log('registered device', name, plat)
            return self.send(200, {'device_id': did, 'token': tok, 'name': name})
        d = self.agent_device()
        if not d:
            return self.send(401, {'error': 'unknown device token'})
        f = self.body()
        m = re.match(r'^/api/agent/games/([^/]+)/prepare$', p)
        if m:
            return self.send(200, prepare(m.group(1)))
        m = re.match(r'^/api/agent/jobs/(\d+)$', p)
        if m:
            st = (f.get('state') or 'running')[:20]
            # byte counts only move forward within a job: a resumed or finishing client may post 0 before it has counted again
            bd, bt = int(f.get('bytes_done') or 0), int(f.get('bytes_total') or 0)
            x("UPDATE jobs SET state=?, progress=?, message=?, updated=?, "
              "bytes_done=CASE WHEN ?='done' THEN MAX(COALESCE(bytes_total,0), ?) WHEN ?>0 THEN ? ELSE COALESCE(bytes_done,0) END, "
              "bytes_total=CASE WHEN ?>0 THEN ? ELSE COALESCE(bytes_total,0) END, speed=?, eta=?, "
              "stages=CASE WHEN ?='' THEN stages ELSE ? END "
              "WHERE id=? AND device_id=? AND state NOT IN ('cancelled','processing','done','paused')",
              st, float(f.get('progress') or 0), (f.get('message') or '')[:200], time.time(), st, bt, bd, bd,
              bt, bt, float(f.get('speed') or 0), f.get('eta'),
              json.dumps(f['stages'])[:4000] if f.get('stages') else '', json.dumps(f['stages'])[:4000] if f.get('stages') else '', int(m.group(1)), d['id'])
            jj = job(int(m.group(1)))
            if jj and jj['action'] == 'p2p' and jj['state'] in ('done', 'failed', 'cancelled'):
                store.p2p_finish(jj['id'])
            return self.send(200, {'ok': True, 'state': jj['state'] if jj else 'unknown'})
        m = re.match(r'^/api/agent/jobs/(\d+)/(pause|resume)$', p)
        if m:   # paused or resumed on the device itself (the app window or the Decky panel)
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id']:
                return self.send(404, {'error': 'no such job'})
            code, body = store.set_paused(j, m.group(2) == 'pause')
            return self.send(code, body)
        m = re.match(r'^/api/agent/serve/(\d+)$', p)
        if m:   # the source of a device-to-device copy is ready on this port
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id'] or j['action'] != 'serve':
                return self.send(404, {'error': 'no such job'})
            pl = j['p']; pl['port'] = int(f.get('port') or 47631)
            x("UPDATE jobs SET state=?, payload=?, updated=? WHERE id=? AND state NOT IN ('done','cancelled')",
              (f.get('state') or 'running')[:20], json.dumps(pl), time.time(), j['id'])
            jj = job(j['id'])
            return self.send(200, {'ok': True, 'state': jj['state'] if jj else 'unknown'})
        if p == '/api/agent/jobs':          # a job started on the device itself (recorded for the web page)
            jid = x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin) VALUES(?,?,?,?,?,?,?)",
                    d['id'], (f.get('game') or '')[:80], (f.get('action') or 'install')[:20], 'running', time.time(), time.time(), 'device')
            return self.send(200, {'id': jid})
        if p == '/api/agent/inventory':
            items = f.get('games') or []
            x('DELETE FROM inventory WHERE device_id=?', d['id'])
            now = time.time()
            for i in items[:500]:
                key = str(i.get('key') or '')[:300]; name = str(i.get('name') or '').strip()[:80]
                if not key or not name:
                    continue
                only = [str(o)[:300] for o in (i.get('only') or []) if isinstance(o, str)][:50]
                x('INSERT OR REPLACE INTO inventory(device_id, key, name, folder, exe, args, proton, bytes, files, source, seen, kind, system, emulator, only_files) '
                  'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  d['id'], key, name, str(i.get('folder') or '')[:300], str(i.get('exe') or '')[:300], str(i.get('args') or '')[:300],
                  1 if i.get('proton') else 0, int(i.get('bytes') or 0), int(i.get('files') or 0), str(i.get('source') or '')[:20], now,
                  'rom' if i.get('kind') == 'rom' else '', re.sub(r'[^a-z0-9_-]', '', str(i.get('system') or '').lower())[:30],
                  re.sub(r'[^A-Za-z0-9._-]', '', str(i.get('emulator') or ''))[:60], json.dumps(only) if only else '')
            x('UPDATE devices SET inventory_at=? WHERE id=?', now, d['id'])
            log('inventory from', d['name'], len(items), 'games')
            return self.send(200, {'ok': True})
        m = re.match(r'^/api/agent/uploads/(\d+)/finish$', p)
        if m:
            j = job(int(m.group(1)))
            if not j or j['device_id'] != d['id'] or j['action'] != 'upload':
                return self.send(404, {'error': 'no such upload'})
            code, body = finish_upload(j['id'], int(f.get('size') or -1), str(f.get('sha256') or ''), int(f.get('files') or -1))
            return self.send(code, body)
        if p == '/api/agent/installed':
            x('DELETE FROM installs WHERE device_id=?', d['id'])
            for i in f.get('games') or []:
                if game(i.get('id')):
                    x('INSERT INTO installs(device_id, game_id, path, updated) VALUES(?,?,?,?)', d['id'], i['id'], (i.get('path') or '')[:300], time.time())
            if f.get('install_root'):
                x('UPDATE devices SET install_root=? WHERE id=?', f['install_root'][:200], d['id'])
            if f.get('free_bytes') is not None:
                x('UPDATE devices SET free_bytes=? WHERE id=?', int(f.get('free_bytes') or 0), d['id'])
            if isinstance(f.get('caps'), dict):
                x('UPDATE devices SET caps=? WHERE id=?', json.dumps(f['caps'])[:1000], d['id'])
            if isinstance(f.get('locations'), list):
                x('UPDATE devices SET locations=? WHERE id=?', json.dumps(f['locations'][:8])[:3000], d['id'])
            if f.get('platform'):
                x('UPDATE devices SET platform=? WHERE id=?', str(f['platform'])[:20], d['id'])
            return self.send(200, {'ok': True})
        return self.send(404, {'error': 'not found'})

if __name__ == '__main__':
    os.makedirs(CACHE, exist_ok=True)
    init_db()
    store.init(sys.modules[__name__])
    getgames.init(sys.modules[__name__], store)
    catalogue.init(sys.modules[__name__], store)
    quiet.init(sys.modules[__name__])
    retro.init(sys.modules[__name__], store)
    os.makedirs(INCOMING, exist_ok=True)
    resume_ingests()
    threading.Thread(target=sweep, daemon=True).start()
    log('Armillary', VERSION, 'library', LIB, 'cache', CACHE, 'keep', KEEP // 3600, 'h')
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
