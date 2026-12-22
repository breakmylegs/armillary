"""Armillary get games (2.4, 21 Dec 2026; replaces Questarr phase 3).

A wanted list (games picked from IGDB), searched on Prowlarr's indexers, scored by plain rules, grabbed to qBittorrent
(with a tag per game) or SABnzbd, watched until the download finishes, then imported by copy into the games folder
(a hardlink across two bind mounts of one NFS share fails, so it copies, as Questarr did).

Rules first, never AI: a release must carry every word of the game's name, must not be a patch, update, DLC alone,
soundtrack, demo, trainer, console or Mac build, and must not be a different numbered game of the series. Good repack
and scene groups, seeders and Usenet score up; tiny releases score down. The best release is grabbed by itself only
when it scores at least AUTO_SCORE (a known group with seeders, or Usenet); anything less waits for an admin to choose. A download that has not moved for a day is dropped, that
release is never chosen again, and the search runs again (three tries).

Settings come from the environment (empty turns the part off): ARMILLARY_PROWLARR_URL, ARMILLARY_QBT_URL (qBittorrent
with no login for this address, or ARMILLARY_QBT_USER and data/secrets/qbt.pass), ARMILLARY_SAB_URL, ARMILLARY_CATEGORY
(default games), ARMILLARY_DOWNLOADS (the clients' finished folder as mounted here, default /downloads) and
ARMILLARY_GAMES (where imports go, default /games). Keys: data/secrets/prowlarr.key, data/secrets/sabnzbd.key, and
data/secrets/automation.key for other services (header X-Armillary-Key on /api/auto/...).
"""
import hmac, json, os, re, shutil, threading, time, urllib.parse, urllib.request

S = None            # the server module
ST = None           # the store module
PROWLARR = os.environ.get('ARMILLARY_PROWLARR_URL', '').rstrip('/')
QBT = os.environ.get('ARMILLARY_QBT_URL', '').rstrip('/')
SAB = os.environ.get('ARMILLARY_SAB_URL', '').rstrip('/')
CATEGORY = os.environ.get('ARMILLARY_CATEGORY', 'games')
DL = os.environ.get('ARMILLARY_DOWNLOADS', '/downloads')
GAMES = os.environ.get('ARMILLARY_GAMES', '/games')
PC_CATS = (4000, 4050)
AUTO_SCORE = 75          # a release at or over this, clear of the next, is grabbed without asking
STALL = 86400            # a download with no progress for a day is given up
TRIES = 3
_lock = threading.Lock()
_copying = set()

REJECT = re.compile(r'(?i)(?<![a-z])(update|patch|hotfix|dlc|soundtrack|ost|demo|trainer|crack[ ._-]?(?:fix|only)|language[ ._-]?pack|'
                    r'artbook|wallpapers?|keygen|beta|alpha|preview|benchmark|editor only|server only|dedicated server)(?![a-z])')
# platforms are judged on the whole title, brackets included ("[FitGirl PS5 Repack]")
PLATFORM = re.compile(r'(?i)(?<![a-z0-9])(ps[2345]|ps vita|xbox|xbla|switch|nsw|nsp|xci|wii ?u?|3ds|macos|mac[ ._-]os|osx|linux|android|apk|ios)(?![a-z0-9])')
EDITION = {'deluxe', 'ultimate', 'goty', 'complete', 'definitive', 'gold', 'premium', 'enhanced', 'remastered', 'directors', 'cut', 'edition',
           'anniversary', 'collectors', 'digital', 'standard', 'special', 'repack', 'multi', 'build', 'proper', 'retail', 'game', 'year'}
GOOD = {'fitgirl': 30, 'dodi': 28, 'elamigos': 22, 'kaoskrew': 18, 'gog': 26, 'tenoke': 20, 'rune': 20, 'flt': 18, 'codex': 18,
        'skidrow': 16, 'plaza': 16, 'empress': 18, 'razor1911': 18, 'tinyiso': 14, 'darksiders': 14, 'i_know': 10}
STOP = {'the', 'a', 'an', 'of', 'and', 'to', 'in', 'on', 'for', 'edition'}
ROMAN = {'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9}
WORDS = {'wanted': 'Waiting for a search', 'requested': 'Asked for, waiting for an admin', 'searching': 'Searching',
         'choose': 'Found releases, choose one', 'none': 'Nothing found yet, searching again later', 'grabbed': 'Sent to the downloader',
         'downloading': 'Downloading', 'importing': 'Copying into the games folder', 'done': 'In the games folder', 'failed': 'Failed'}


def init(server, store):
    global S, ST
    S, ST = server, store
    with S._db_lock, S.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS wanted (id INTEGER PRIMARY KEY AUTOINCREMENT, igdb_id INTEGER, name TEXT, year INTEGER, cover TEXT,
            status TEXT, note TEXT DEFAULT '', releases TEXT DEFAULT '[]', chosen TEXT DEFAULT '', blocked TEXT DEFAULT '[]',
            protocol TEXT DEFAULT '', ref TEXT DEFAULT '', progress REAL DEFAULT 0, size INTEGER DEFAULT 0, moved REAL DEFAULT 0,
            path TEXT DEFAULT '', tries INTEGER DEFAULT 0, searched REAL DEFAULT 0, added_by TEXT DEFAULT '', created REAL, updated REAL);
        ''')
        # a copy cut short by a restart starts again
        c.execute("UPDATE wanted SET status='downloading', note='copy restarted after a server restart' WHERE status='importing'")
    if PROWLARR:
        threading.Thread(target=worker, daemon=True).start()


def secret(name):
    return (ST._secret(name) or [''])[0]


def enabled():
    return {'search': bool(PROWLARR and secret('prowlarr.key')), 'torrent': bool(QBT), 'usenet': bool(SAB and secret('sabnzbd.key'))}


def _http(url, data=None, headers=None, timeout=30, method=None):
    r = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.read()


def upd(wid, **kv):
    kv['updated'] = time.time()
    S.x('UPDATE wanted SET %s WHERE id=?' % ', '.join('%s=?' % k for k in kv), *kv.values(), wid)


def item(wid):
    r = S.q('SELECT * FROM wanted WHERE id=?', wid)
    return r[0] if r else None


# ---------- search and scoring ----------

def words(s):
    s = re.sub(r"[’']", '', (s or '').lower())
    return [w for w in re.split(r'[^a-z0-9]+', s) if w]


def score(name, year, r, blocked=()):
    """(score, reason) for one Prowlarr result; score None means rejected, the reason says why."""
    title = r.get('title') or ''
    if r.get('guid') in blocked:
        return None, 'failed before'
    # bundled extras ("v1.2 + 5 DLCs + Bonus") are fine: judge the title without its brackets and anything after a plus
    core = re.split(r'\s\+', re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', title))[0]
    want = [w for w in words(name) if w not in STOP]
    for rx, part in ((REJECT, core), (PLATFORM, title)):
        for m in rx.finditer(part):
            if not set(words(m.group(1))) <= set(want):      # "Alpha Protocol" may say alpha; its patch may not say patch
                return None, 'looks like %s, not the PC game' % m.group(1).lower()
    have = words(core)
    if not want or not all(w in have for w in want):
        return None, 'name does not match'
    # a different numbered game of the series: the word after the name is a number the name does not have
    last = want[-1]
    i = len(have) - 1 - have[::-1].index(last) if last in have else -1
    nxt = have[i + 1] if 0 <= i < len(have) - 1 else ''
    if (nxt.isdigit() and 0 < int(nxt) < 30 or nxt in ROMAN) and nxt not in want:
        return None, 'a different game of the series (%s)' % nxt
    size = r.get('size') or 0
    if size > 400 << 30:
        return None, 'too big to be one game'
    s, why = 50, []
    # more words straight after the name ("Doom" against "DOOM Eternal") may be another game: an admin chooses
    if nxt and nxt not in EDITION and nxt not in GOOD and not re.match(r'^(v\d|\d{4}$|x64|win)', nxt) and nxt not in want:
        s -= 30; why.append('more words after the name (%s)' % nxt)
    low = title.lower().replace(' ', '').replace('-', '').replace('.', '')
    for g, v in GOOD.items():
        if g in low:
            s += v; why.append(g)
            break
    if r.get('protocol') == 'usenet':
        s += 12; why.append('usenet')
    else:
        seeds = r.get('seeders') or 0
        if seeds < 1:
            return None, 'no seeders'
        s += min(20, seeds); why.append('%d seeders' % seeds)
    if size and size < 200 << 20:
        s -= 40; why.append('very small')
    if year and str(year) in title:
        s += 5
    return s, ', '.join(why)


def search(w):
    """Search Prowlarr for one wanted game; returns the scored list (best first), rejected ones after."""
    key = secret('prowlarr.key')
    qs = [('query', ST.clean_name(w['name'])), ('type', 'search'), ('limit', '100')] + [('categories', c) for c in PC_CATS]
    raw = json.loads(_http(PROWLARR + '/api/v1/search?' + urllib.parse.urlencode(qs), headers={'X-Api-Key': key}, timeout=90))
    blocked = set(json.loads(w.get('blocked') or '[]'))
    out = []
    for r in raw:
        sc, why = score(w['name'], w.get('year'), r, blocked)
        out.append({'title': r.get('title'), 'indexer': r.get('indexer'), 'indexer_id': r.get('indexerId'), 'guid': r.get('guid'),
                    'protocol': r.get('protocol'), 'size': r.get('size') or 0, 'seeders': r.get('seeders'), 'age_days': r.get('age'),
                    'url': r.get('magnetUrl') or r.get('downloadUrl') or '', 'score': sc, 'why': why})
    out.sort(key=lambda o: (o['score'] is None, -(o['score'] or 0), -(o['seeders'] or 0)))
    return out[:40]


def run_search(wid, auto=True):
    w = item(wid)
    if not w:
        return None
    upd(wid, status='searching', searched=time.time())
    try:
        rel = search(w)
    except Exception as e:
        upd(wid, status='none', note='search failed: %s' % type(e).__name__)
        return None
    ok = [r for r in rel if r['score'] is not None]
    if not ok:
        upd(wid, status='none', releases=json.dumps(rel), note='%d results, none suitable' % len(rel))
        return rel
    best = ok[0]
    if auto and best['score'] >= AUTO_SCORE and w['status'] != 'requested':
        upd(wid, releases=json.dumps(rel))
        grab(wid, best)
    else:
        upd(wid, status='choose', releases=json.dumps(rel), note='best score %d, under %d: choose one' % (best['score'], AUTO_SCORE)
            if best['score'] < AUTO_SCORE else 'choose one')
    return rel


# ---------- grab and watch ----------

def grab(wid, r):
    w = item(wid)
    if r['protocol'] == 'usenet':
        if not enabled()['usenet']:
            raise RuntimeError('Usenet downloads are not set up')
        qs = urllib.parse.urlencode({'mode': 'addurl', 'name': r['url'], 'cat': CATEGORY, 'nzbname': w['name'], 'output': 'json', 'apikey': secret('sabnzbd.key')})
        d = json.loads(_http(SAB + '/api?' + qs, timeout=60))
        ids = d.get('nzo_ids') or []
        if not d.get('status') or not ids:
            raise RuntimeError('SABnzbd refused the release')
        ref = ids[0]
    else:
        if not QBT:
            raise RuntimeError('torrent downloads are not set up')
        ref = 'armillary-%d' % wid
        body = urllib.parse.urlencode({'urls': r['url'], 'category': CATEGORY, 'tags': ref}).encode()
        txt = _http(QBT + '/api/v2/torrents/add', data=body, headers={'Content-Type': 'application/x-www-form-urlencoded'}, timeout=60).decode()
        if 'ok' not in txt.lower():
            raise RuntimeError('qBittorrent refused the release')
    upd(wid, status='grabbed', chosen=json.dumps(r), protocol=r['protocol'], ref=ref, progress=0, size=r.get('size') or 0,
        moved=time.time(), note='sent to %s' % ('SABnzbd' if r['protocol'] == 'usenet' else 'qBittorrent'))
    S.log('get games: grabbed', w['name'], r['protocol'])


def finished_path(name):
    for p in (os.path.join(DL, CATEGORY, name), os.path.join(DL, name)):
        if name and os.path.exists(p):
            return p
    return ''


def poll_torrent(w):
    d = json.loads(_http(QBT + '/api/v2/torrents/info?' + urllib.parse.urlencode({'tag': w['ref']}), timeout=30))
    if not d:
        return 'gone', 0, ''
    t = d[0]
    done = t.get('progress', 0) >= 1 and t.get('state') in ('uploading', 'stalledUP', 'pausedUP', 'stoppedUP', 'queuedUP', 'forcedUP', 'checkingUP')
    return ('done' if done else 'downloading'), t.get('progress', 0), t.get('name') or ''


def poll_usenet(w):
    key = secret('sabnzbd.key')
    q = json.loads(_http(SAB + '/api?' + urllib.parse.urlencode({'mode': 'queue', 'nzo_ids': w['ref'], 'output': 'json', 'apikey': key}), timeout=30))
    slots = (q.get('queue') or {}).get('slots') or []
    if slots:
        return 'downloading', float(slots[0].get('percentage') or 0) / 100, ''
    hst = json.loads(_http(SAB + '/api?' + urllib.parse.urlencode({'mode': 'history', 'nzo_ids': w['ref'], 'output': 'json', 'apikey': key}), timeout=30))
    hs = (hst.get('history') or {}).get('slots') or []
    if not hs:
        return 'gone', 0, ''
    h = hs[0]
    if h.get('status') == 'Completed':
        return 'done', 1, os.path.basename((h.get('storage') or '').rstrip('/'))
    if h.get('status') == 'Failed':
        return 'failed', 0, h.get('fail_message') or ''
    return 'downloading', 0.99, ''


def give_up(w, why):
    blocked = json.loads(w.get('blocked') or '[]')
    ch = json.loads(w.get('chosen') or '{}')
    if ch.get('guid'):
        blocked.append(ch['guid'])
    tries = (w.get('tries') or 0) + 1
    if tries >= TRIES:
        upd(w['id'], status='failed', blocked=json.dumps(blocked), tries=tries, note='%s; gave up after %d tries' % (why, tries))
    else:
        upd(w['id'], status='wanted', blocked=json.dumps(blocked), tries=tries, ref='', note='%s; trying another release' % why)
    S.log('get games: release dropped', w['name'], why)


def watch(w):
    try:
        st, prog, extra = poll_usenet(w) if w['protocol'] == 'usenet' else poll_torrent(w)
    except Exception as e:
        upd(w['id'], note='downloader did not answer: %s' % type(e).__name__)
        return
    if st == 'gone':
        return give_up(w, 'the download disappeared from the downloader')
    if st == 'failed':
        return give_up(w, 'the downloader reported a failure (%s)' % extra[:80])
    if st == 'downloading':
        moved = w['moved'] if prog <= (w['progress'] or 0) else time.time()
        if time.time() - moved > STALL:
            return give_up(w, 'no progress for a day')
        upd(w['id'], status='downloading', progress=prog, moved=moved, note='%d%% downloaded' % int(prog * 100))
        return
    src = finished_path(extra)
    if not src:
        upd(w['id'], note='finished, but the files are not visible here yet')
        return
    upd(w['id'], status='importing', progress=1, note='copying into the games folder')
    threading.Thread(target=import_copy, args=(w['id'], src), daemon=True).start()


def folder_name(w):
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', w['name']).strip(' .') or 'Game'
    return '%s (%s)' % (n, w['year']) if w.get('year') else n


def import_copy(wid, src):
    with _lock:
        if wid in _copying:
            return
        _copying.add(wid)
    try:
        w = item(wid)
        dst = os.path.join(GAMES, folder_name(w))
        tmp = dst + '.armillary-part'
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.isdir(src):
            shutil.copytree(src, tmp, copy_function=S.quiet.copy_file)     # pauses in the quiet hours
        else:
            os.makedirs(tmp, exist_ok=True)
            S.quiet.copy_file(src, os.path.join(tmp, os.path.basename(src)))
        if os.path.exists(dst):
            dst = '%s %s' % (dst, time.strftime('%Y%m%d-%H%M'))
        os.rename(tmp, dst)
        upd(wid, status='done', path=dst, note='in the games folder as %s' % os.path.basename(dst))
        S.log('get games: imported', w['name'])
    except Exception as e:
        upd(wid, status='failed', note='copy failed: %s' % type(e).__name__)
        S.log('get games: copy failed', type(e).__name__)
    finally:
        with _lock:
            _copying.discard(wid)


def worker():
    time.sleep(20)
    while True:
        if S.quiet.on():               # Guest Mode quiet hours: no imports onto the NAS (downloads are held anyway)
            time.sleep(60); continue
        try:
            for w in S.q("SELECT * FROM wanted WHERE status IN ('grabbed','downloading')"):
                watch(w)
            # one search at a time, oldest first; nothing found is retried every six hours
            due = S.q("SELECT id FROM wanted WHERE status='wanted' OR (status='none' AND searched<?) ORDER BY searched LIMIT 1", time.time() - 6 * 3600)
            if due and enabled()['search']:
                run_search(due[0]['id'])
        except Exception as e:
            S.log('get games worker', type(e).__name__)
        time.sleep(60)


# ---------- views and API ----------

def view(w, full=False):
    out = {'id': w['id'], 'igdb_id': w['igdb_id'], 'name': w['name'], 'year': w['year'], 'cover_url': w['cover'] or None,
           'status': w['status'], 'status_text': WORDS.get(w['status'], w['status']), 'note': w['note'], 'progress': w['progress'],
           'size': w['size'], 'protocol': w['protocol'], 'added_by': w['added_by'], 'created': w['created'], 'updated': w['updated'],
           'path': os.path.basename(w['path']) if w['path'] else '', 'chosen': (json.loads(w['chosen'] or '{}') or {}).get('title')}
    if full:
        out['releases'] = [{k: v for k, v in r.items() if k != 'url'} for r in json.loads(w['releases'] or '[]')]
    return out


def lookup(q):
    q = (q or '').replace('"', '').strip()
    if not q:
        return []
    rs = ST.igdb('search "%s"; fields name,first_release_date,cover.image_id,platforms.abbreviation,category; where category = (0,8,9,10,11); limit 10;' % q)
    out = []
    for c in rs:
        plats = [p.get('abbreviation') or '' for p in c.get('platforms') or []]
        out.append({'igdb_id': c['id'], 'name': c.get('name'),
                    'year': int(time.strftime('%Y', time.gmtime(c['first_release_date']))) if c.get('first_release_date') else None,
                    'cover_url': ('https://images.igdb.com/igdb/image/upload/t_cover_small/%s.jpg' % c['cover']['image_id']) if c.get('cover') else None,
                    'pc': 'PC' in plats or not plats, 'platforms': [p for p in plats if p][:6]})
    return out


def add(name, year=None, igdb_id=None, cover=None, by='', request=False):
    name = re.sub(r'\s+', ' ', str(name or '')).strip()[:120]
    if not name:
        return 400, {'error': 'say which game'}
    if igdb_id and S.q("SELECT id FROM wanted WHERE igdb_id=? AND status<>'failed'", int(igdb_id)):
        return 200, {'ok': True, 'message': '%s is already on the list.' % name, 'duplicate': True}
    if cover and not str(cover).startswith('https://images.igdb.com/'):
        cover = None
    now = time.time()
    wid = S.x('INSERT INTO wanted (igdb_id, name, year, cover, status, added_by, created, updated) VALUES (?,?,?,?,?,?,?,?)',
              int(igdb_id) if igdb_id else None, name, int(year) if year else None, cover, 'requested' if request else 'wanted', by, now, now)
    return 200, {'ok': True, 'id': wid, 'message': ('%s asked for: an admin will approve it.' if request else '%s added: searching shortly.') % name}


def api_get(me, path, qs):
    if path == '/ui/api/get/list':
        rows = S.q('SELECT * FROM wanted ORDER BY created DESC LIMIT 200')
        return 200, {'items': [view(w) for w in rows], 'enabled': enabled(), 'admin': me['role'] == 'admin'}
    if path == '/ui/api/get/lookup':
        try:
            return 200, {'results': lookup((qs.get('q') or [''])[0])}
        except Exception:
            return 502, {'error': 'the game database did not answer'}
    m = re.match(r'^/ui/api/get/item/(\d+)$', path)
    if m:
        w = item(int(m.group(1)))
        return (200, view(w, full=me['role'] == 'admin')) if w else (404, {'error': 'not on the list'})
    return 404, {'error': 'not found'}


def api_post(me, path, f):
    admin = me['role'] == 'admin'
    if path == '/ui/api/get/add':
        return add(f.get('name'), f.get('year'), f.get('igdb_id'), f.get('cover_url'), me['user'], request=not admin)
    if not admin:
        return 403, {'error': 'only an admin can do that'}
    w = item(int(f.get('id') or 0))
    if not w:
        return 404, {'error': 'that game is no longer on the list'}
    if path == '/ui/api/get/approve':
        upd(w['id'], status='wanted', note='approved')
        return 200, {'ok': True, 'message': '%s approved: searching shortly.' % w['name']}
    if path == '/ui/api/get/search':
        if not enabled()['search']:
            return 503, {'error': 'searching is not set up (Prowlarr)'}
        threading.Thread(target=run_search, args=(w['id'], False), daemon=True).start()
        return 200, {'ok': True, 'message': 'Searching for %s. The releases appear in a moment.' % w['name']}
    if path == '/ui/api/get/grab':
        rel = json.loads(w['releases'] or '[]')
        g = next((r for r in rel if r.get('guid') == f.get('guid')), None)
        if not g:
            return 400, {'error': 'that release is no longer in the list: search again'}
        try:
            grab(w['id'], g)
        except Exception as e:
            return 502, {'error': str(e) if isinstance(e, RuntimeError) else 'the downloader did not answer'}
        return 200, {'ok': True, 'message': '%s sent to the downloader.' % w['name']}
    if path == '/ui/api/get/retry':
        upd(w['id'], status='wanted', tries=0, note='tried again by an admin')
        return 200, {'ok': True, 'message': 'Trying %s again.' % w['name']}
    if path == '/ui/api/get/remove':
        S.x('DELETE FROM wanted WHERE id=?', w['id'])
        return 200, {'ok': True, 'message': '%s taken off the list. A download already started keeps going in the downloader.' % w['name']}
    return 404, {'error': 'not found'}


def auto_ok(h):
    k = secret('automation.key')
    given = h.headers.get('X-Armillary-Key') or ''
    return bool(k) and hmac.compare_digest(k, given)


def auto(h, method, path, f=None):
    """For other house services (Slack and voice requests): list, look up and add, with the automation key."""
    if not auto_ok(h):
        return 401, {'error': 'automation key needed'}
    if method == 'GET' and path == '/api/auto/wanted':
        return 200, {'items': [view(w) for w in S.q('SELECT * FROM wanted ORDER BY created DESC LIMIT 100')]}
    if method == 'GET' and path.startswith('/api/auto/lookup'):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(h.path).query).get('q') or ['']
        try:
            return 200, {'results': lookup(q[0])}
        except Exception:
            return 502, {'error': 'the game database did not answer'}
    if method == 'POST' and path == '/api/auto/wanted':
        f = f or {}
        return add(f.get('name'), f.get('year'), f.get('igdb_id'), f.get('cover_url'), 'auto:' + str(f.get('by') or 'service')[:40])
    return 404, {'error': 'not found'}
