"""Armillary catalogue (2.5, 21 Dec 2026; replaces Gameyfin phase 4).

The games folder (ARMILLARY_GAMES, default /games: what get games imports into, and what Gameyfin used to show) as a
browsable shelf: one entry per top-level folder, with the same IGDB details, cover and ratings as the store, its size,
and what it is: an installer (a repack or setup to run on a PC) or a ready-to-run folder (an .exe at the top or one
level down). Anyone signed in can download a folder as a ZIP (streamed, nothing stored). An admin can add a
ready-to-run folder to the library: it is packed into the library's tar.zst format with the chosen start file, after
which it installs to devices like any other game. Folders named in SKIP (the ROM library) and hidden or part-copied
folders are left out. A scan runs at start and every 30 minutes, and reads only folders whose time stamp changed.
"""
import hashlib, json, os, re, subprocess, tarfile, threading, time

S = None
ST = None
GAMES = os.environ.get('ARMILLARY_GAMES', '/games')
SKIP = {'roms', 'bios', 'saves'}
INSTALLER = re.compile(r'(?i)^(setup[^/]*\.exe|install[^/]*\.exe|[^/]*\.iso|setup-[^/]*\.bin|[^/]*\.msi|fg-\d+\.bin)$')
ARCHIVE = re.compile(r'(?i)\.(rar|zip|7z)$|\.part0*1\.rar$')
NOT_START = re.compile(r'(?i)(unins|setup|install|redist|vcredist|vc_redist|dxsetup|directx|dotnet|crash|report|launcherpatcher|ue4prereq|easyanticheat|be_service|7z|unitycrashhandler)')
_scan_lock = threading.Lock()
_packing = set()


def init(server, store):
    global S, ST
    S, ST = server, store
    with S._db_lock, S.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS catalogue (folder TEXT PRIMARY KEY, name TEXT, bytes INTEGER DEFAULT 0, files INTEGER DEFAULT 0,
            kind TEXT DEFAULT '', exes TEXT DEFAULT '[]', mtime REAL DEFAULT 0, scanned REAL DEFAULT 0, game_id TEXT DEFAULT '',
            pack_state TEXT DEFAULT '', pack_progress REAL DEFAULT 0, pack_note TEXT DEFAULT '');
        ''')
        c.execute("UPDATE catalogue SET pack_state='failed', pack_note='stopped by a server restart; add it again' WHERE pack_state='packing'")
        c.execute("UPDATE catalogue SET mtime=0 WHERE kind IN ('other', '')")     # the survey learns; unclear folders are read again
    store.NAME_SOURCES.append(lambda: [r['name'] for r in S.q('SELECT name FROM catalogue')])
    if os.path.isdir(GAMES):
        threading.Thread(target=worker, daemon=True).start()


def display_name(folder):
    n = re.sub(r'-[A-Za-z0-9]{2,12}$', '', folder) if '.' in folder and ' ' not in folder else folder   # Scene.Name-GROUP
    n = re.sub(r'\((?:19|20)\d\d\)', ' ', n)
    return ST.clean_name(n) or folder


def year_of(folder):
    m = re.search(r'\(((?:19|20)\d\d)\)', folder)
    return int(m.group(1)) if m else None


def entries():
    try:
        names = os.listdir(GAMES)
    except OSError:
        return []
    return sorted(n for n in names if not n.startswith(('.', '_')) and n.lower() not in SKIP and not n.endswith('.armillary-part')
                  and os.path.isdir(os.path.join(GAMES, n)))


def survey(path):
    """size, file count, kind and start-file candidates of one folder"""
    total = files = 0
    exes, installer, archive = [], False, False
    for root, dirs, fs in os.walk(path):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        rel_root = os.path.relpath(root, path)
        depth = 0 if rel_root == '.' else rel_root.count(os.sep) + 1
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                continue
            files += 1
            rel = f if rel_root == '.' else os.path.join(rel_root, f).replace(os.sep, '/')
            if depth <= 1 and INSTALLER.match(f):       # a repack's setup, or an ISO one folder down
                installer = True
            if depth <= 1 and ARCHIVE.search(f):
                archive = True
            if depth <= 2 and f.lower().endswith('.exe') and not NOT_START.search(f):
                exes.append(rel)
    kind = 'installer' if installer else 'ready' if exes else 'archive' if archive else 'other'
    exes.sort(key=lambda e: (e.count('/'), len(e)))
    return total, files, kind, exes[:12]


def scan():
    if not _scan_lock.acquire(blocking=False):
        return
    try:
        have = {r['folder']: r for r in S.q('SELECT folder, mtime FROM catalogue')}
        now = entries()
        for f in now:
            p = os.path.join(GAMES, f)
            try:
                mt = os.stat(p).st_mtime
            except OSError:
                continue
            if f in have and abs((have[f]['mtime'] or 0) - mt) < 1:
                continue
            total, files, kind, exes = survey(p)
            S.x('INSERT INTO catalogue (folder, name, bytes, files, kind, exes, mtime, scanned) VALUES (?,?,?,?,?,?,?,?) '
                'ON CONFLICT(folder) DO UPDATE SET name=excluded.name, bytes=excluded.bytes, files=excluded.files, kind=excluded.kind, '
                'exes=excluded.exes, mtime=excluded.mtime, scanned=excluded.scanned',
                f, display_name(f), total, files, kind, json.dumps(exes), mt, time.time())
        gone = set(have) - set(now)
        for f in gone:
            S.x('DELETE FROM catalogue WHERE folder=?', f)
        S.log('catalogue scanned', len(now), 'folders', len(gone), 'gone')
    finally:
        _scan_lock.release()


def worker():
    time.sleep(30)
    while True:
        if S.quiet.on():
            time.sleep(600); continue
        try:
            scan()
        except Exception as e:
            S.log('catalogue scan', type(e).__name__)
        time.sleep(1800)


def row(folder):
    r = S.q('SELECT * FROM catalogue WHERE folder=?', folder)
    return r[0] if r else None


def view(r, admin):
    m = ST.meta_for(r['name'])
    in_lib = bool(r['game_id'] and S.game(r['game_id']))
    out = {'folder': r['folder'], 'name': m.get('title') or r['name'], 'year': m.get('release_year') or year_of(r['folder']),
           'cover_url': m.get('cover_url'), 'genres': m.get('genres', [])[:3], 'rating': m.get('rating'), 'summary': (m.get('summary') or '')[:300],
           'bytes': r['bytes'], 'files': r['files'], 'kind': r['kind'], 'in_library': r['game_id'] if in_lib else '',
           'pack_state': r['pack_state'], 'pack_progress': r['pack_progress'], 'pack_note': r['pack_note']}
    if admin:
        out['exes'] = json.loads(r['exes'] or '[]')
    return out


def api_get(me, path, qs):
    if path == '/ui/api/catalogue':
        rows = S.q('SELECT * FROM catalogue ORDER BY name COLLATE NOCASE')
        return 200, {'items': [view(r, me['role'] == 'admin') for r in rows], 'admin': me['role'] == 'admin'}
    return 404, {'error': 'not found'}


def api_post(me, path, f):
    if me['role'] != 'admin':
        return 403, {'error': 'only an admin can do that'}
    if S.quiet.on():
        return 503, {'error': S.quiet.MESSAGE}
    if path == '/ui/api/catalogue/rescan':
        S.x('UPDATE catalogue SET mtime=0')
        threading.Thread(target=scan, daemon=True).start()
        return 200, {'ok': True, 'message': 'Looking through the games folder again. New folders appear in a minute or two.'}
    if path == '/ui/api/catalogue/add':
        r = row(str(f.get('folder') or ''))
        if not r:
            return 404, {'error': 'that folder is no longer in the games folder'}
        if r['folder'] in _packing:
            return 409, {'error': 'already being added'}
        exes = json.loads(r['exes'] or '[]')
        exe = str(f.get('exe') or '')
        if exe not in exes:
            return 400, {'error': 'choose the start file from the list'}
        name = re.sub(r'\s+', ' ', str(f.get('name') or r['name'])).strip()[:100] or r['name']
        gid = S.slug(name)
        base, i = gid, 2
        while S.game(gid) or os.path.exists(os.path.join(S.LIB, gid + '.tar.zst')):
            gid = '%s-%d' % (base, i); i += 1
        if not S.ID_RE.match(gid):
            return 400, {'error': 'that name cannot be used as a library id'}
        need, free = r['bytes'], S.free_space(S.LIB)
        if free and need > free:
            return 507, {'error': 'not enough space in the library for %s' % name}
        S.x("UPDATE catalogue SET pack_state='packing', pack_progress=0, pack_note='starting' WHERE folder=?", r['folder'])
        threading.Thread(target=pack, args=(r['folder'], gid, name, exe, bool(f.get('proton', exe.lower().endswith('.exe')))), daemon=True).start()
        return 200, {'ok': True, 'message': 'Adding %s to the library. Large games take a while; the progress shows here.' % name}
    return 404, {'error': 'not found'}


def pack(folder, gid, name, exe, proton):
    """folder -> LIB/<gid>.tar.zst plus <gid>.json, like a game brought from a device"""
    _packing.add(folder)
    src = os.path.join(GAMES, folder)
    tmp = os.path.join(S.LIB, '.%s.tar.zst.tmp' % gid)
    note = lambda st, p, n: S.x('UPDATE catalogue SET pack_state=?, pack_progress=?, pack_note=? WHERE folder=?', st, p, n, folder)
    try:
        total = (row(folder) or {}).get('bytes') or 1
        z = subprocess.Popen(['nice', '-n', '15', 'zstd', '-q', '-T1', '-6', '-c'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        zh = hashlib.sha256()

        def drain():
            with open(tmp, 'wb') as out:
                for b in iter(lambda: z.stdout.read(4 << 20), b''):
                    out.write(b); zh.update(b)
        dt = threading.Thread(target=drain, daemon=True); dt.start()
        members, done, last = [], 0, 0
        with tarfile.open(fileobj=z.stdin, mode='w|') as tf:
            for root, dirs, fs in os.walk(src):
                dirs.sort(); dirs[:] = [d for d in dirs if not d.startswith('.')]
                for fn in sorted(fs):
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, src).replace(os.sep, '/')
                    ti = tf.gettarinfo(full, arcname=rel)
                    ti.uid = ti.gid = 1000; ti.uname = ti.gname = ''
                    with open(full, 'rb') as fh:
                        tf.addfile(ti, S.quiet.Reader(fh))        # pauses in the quiet hours
                    members.append(rel); done += ti.size
                    if done - last > 256 << 20:
                        note('packing', min(0.99, done / total), 'compressing (%d%%)' % int(100 * done / total)); last = done
        z.stdin.close()
        rc = z.wait(); dt.join()
        if rc != 0:
            raise RuntimeError('compressing failed')
        if exe not in members:
            raise RuntimeError('the start file is no longer in the folder')
        meta = {'schema': 1, 'name': name, 'exe': exe, 'args': '', 'proton': proton, 'version': '', 'unpacked_bytes': done,
                'files': len(members), 'sha256': zh.hexdigest(), 'save_dirs': ST.save_dirs_of(members),
                'proton_tool': 'proton_experimental' if proton else '', 'source': 'added from the games folder (%s) on %s' % (folder, time.strftime('%d %b %Y'))}
        mt = os.path.join(S.LIB, '.%s.json.tmp' % gid)
        with open(mt, 'w') as fh:
            json.dump(meta, fh, indent=2)
        os.rename(tmp, os.path.join(S.LIB, gid + '.tar.zst')); os.rename(mt, os.path.join(S.LIB, gid + '.json'))
        S.x("UPDATE catalogue SET game_id=?, pack_state='done', pack_progress=1, pack_note=? WHERE folder=?", gid,
            'in the library as %s' % name, folder)
        S.log('catalogue: added to the library', gid)
    except Exception as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        note('failed', 0, str(e)[:160] if isinstance(e, RuntimeError) else 'adding failed (%s)' % type(e).__name__)
        S.log('catalogue: add failed', type(e).__name__)
    finally:
        _packing.discard(folder)


def zip_root(folder):
    """the folder to stream as a ZIP, only if it is a listed catalogue entry"""
    r = row(folder)
    return os.path.join(GAMES, r['folder']) if r and os.path.isdir(os.path.join(GAMES, r['folder'])) else None
