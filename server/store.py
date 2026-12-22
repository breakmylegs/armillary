"""Armillary store, formerly Home Games (2.0 on 20 Dec 2026, 2.3 on 21 Dec: roles, game details, household reviews, device-to-device installs
and the JSON API behind the store web app (web/). Imported by server.py, which owns the database helpers.

Roles come from Authelia's forward-auth headers (Remote-User, Remote-Groups, Remote-Name): the group "admins" is an
admin, anyone else signed in is a user. Users browse, review, download, pair their own devices and install to them;
admins manage everything. A device belongs to the person who made its pairing code (devices paired before 2.0 belong
to the first admin).

Game details: a worker looks up each game (in the library or on a device) on IGDB by name; when the name does not
match a result exactly, LiteLLM's fast model picks the right one from the top five (or none). Cover, banner and up to
eight screenshots are saved in /library/.media/<key>/. Credentials: /data/secrets/igdb.cred (client id, secret) and
/data/secrets/litellm.key; without them the store works with names only.

Ratings and reviews (2.3): critics and IGDB users from IGDB (already in meta), Steam's user review summary and a few
excerpts from Steam's public appreviews endpoint (the app id from IGDB's external_games), and the Metacritic score
through RAWG when /data/secrets/rawg.key exists (RAWG's terms ask for a link back, which the page shows). Metacritic
itself is never fetched (its terms forbid scraping). Cached in the table ext_reviews, refreshed at most once a day per
game, in the background, so a game page never waits on another site.
"""
import hashlib, html, json, os, re, secrets, threading, time, urllib.parse, urllib.request

S = None            # the server module, set by init()
MEDIA = None
SECRETS = None
LLM_URL = os.environ.get('ARMILLARY_LLM_URL', '')   # an OpenAI-compatible chat completions URL; empty turns the AI match picker off
_meta_lock = threading.Lock()
NAME_SOURCES = []    # other parts (the catalogue) add functions that return more game names to look up
_token = {'v': None, 'exp': 0}


def init(server):
    global S, MEDIA, SECRETS
    S = server
    MEDIA = os.path.join(S.LIB, '.media')
    SECRETS = os.path.join(S.DATA, 'secrets')
    os.makedirs(MEDIA, exist_ok=True)
    with S._db_lock, S.db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, igdb_id INTEGER, title TEXT, summary TEXT, storyline TEXT,
            genres TEXT, themes TEXT, modes TEXT, year INTEGER, developer TEXT, publisher TEXT, critics REAL, critics_count INTEGER,
            users REAL, users_count INTEGER, shots INTEGER DEFAULT 0, videos TEXT, url TEXT, fetched REAL, status TEXT, source TEXT);
        CREATE TABLE IF NOT EXISTS reviews (game TEXT, user TEXT, name TEXT, recommend INTEGER, text TEXT, created REAL, updated REAL,
            PRIMARY KEY (game, user));
        CREATE TABLE IF NOT EXISTS ext_reviews (key TEXT PRIMARY KEY, igdb_id INTEGER, steam_appid INTEGER, data TEXT, fetched REAL, status TEXT);
        CREATE TABLE IF NOT EXISTS hidden (user TEXT, name TEXT, hidden INTEGER, PRIMARY KEY (user, name));
        ''')
        for sql in ("ALTER TABLE devices ADD COLUMN owner TEXT DEFAULT ''", "ALTER TABLE pairing ADD COLUMN owner TEXT DEFAULT ''",
                    "ALTER TABLE jobs ADD COLUMN bytes_done INTEGER DEFAULT 0", "ALTER TABLE jobs ADD COLUMN bytes_total INTEGER DEFAULT 0",
                    "ALTER TABLE jobs ADD COLUMN speed REAL DEFAULT 0", "ALTER TABLE jobs ADD COLUMN eta REAL", "ALTER TABLE jobs ADD COLUMN stages TEXT DEFAULT ''",
                    "ALTER TABLE devices ADD COLUMN caps TEXT DEFAULT ''", "ALTER TABLE devices ADD COLUMN locations TEXT DEFAULT ''",
                    # 2.1 emulated games: kind 'rom', EmuDeck system and launcher, and the files when the ROM sits loose
                    "ALTER TABLE inventory ADD COLUMN kind TEXT DEFAULT ''", "ALTER TABLE inventory ADD COLUMN system TEXT DEFAULT ''",
                    "ALTER TABLE inventory ADD COLUMN emulator TEXT DEFAULT ''", "ALTER TABLE inventory ADD COLUMN only_files TEXT DEFAULT ''"):
            try:
                c.execute(sql)
            except Exception:
                pass
    threading.Thread(target=meta_worker, daemon=True).start()
    threading.Thread(target=save_dir_worker, daemon=True).start()


SAVE_RE = re.compile(r'(?i)(^|/)(saves?|savegames?|save ?data|saved/savegames|userdata/saves?)(/|$)')


def save_dirs_of(names):
    out = []
    for n in names:
        m = SAVE_RE.search(n.lstrip('./'))
        if m:
            d = n.lstrip('./')[:m.end(2)]
            if d not in out:
                out.append(d)
    return out[:5]


def save_dir_worker():
    """Once per game: note folders inside it that look like bundled save games (written into its JSON)."""
    import tarfile, subprocess
    time.sleep(60)
    for g in S.games():
        if 'save_dirs' in g:
            continue
        try:
            z = subprocess.Popen(['zstd', '-dc', '-q', os.path.join(S.LIB, g['id'] + '.tar.zst')], stdout=subprocess.PIPE)
            names = []
            with tarfile.open(fileobj=z.stdout, mode='r|') as tf:
                for m in tf:
                    names.append(m.name)
            z.wait()
            mp = os.path.join(S.LIB, g['id'] + '.json'); meta = json.load(open(mp))
            meta['save_dirs'] = save_dirs_of(names)
            with open(mp + '.tmp', 'w') as fh:
                json.dump(meta, fh, indent=2)
            os.replace(mp + '.tmp', mp)
        except Exception as e:
            S.log('save dirs', g['id'], type(e).__name__)
        time.sleep(5)


def only_of(i):
    """The files of an inventory item when it is an emulated game's ROM loose in its system folder, else []."""
    try:
        v = json.loads((i or {}).get('only_files') or '[]')
        return [str(x) for x in v if isinstance(x, str) and '..' not in x and not x.startswith('/')][:50]
    except ValueError:
        return []


SYSTEM_NAMES = {'switch': 'Nintendo Switch', 'snes': 'Super Nintendo', 'nes': 'NES', 'n64': 'Nintendo 64', 'gc': 'GameCube',
                'wii': 'Wii', 'wiiu': 'Wii U', 'n3ds': 'Nintendo 3DS', 'nds': 'Nintendo DS', 'gba': 'Game Boy Advance',
                'gb': 'Game Boy', 'gbc': 'Game Boy Color', 'psx': 'PlayStation', 'ps2': 'PlayStation 2', 'ps3': 'PlayStation 3',
                'ps4': 'PlayStation 4', 'psp': 'PSP', 'psvita': 'PS Vita', 'xbox': 'Xbox', 'xbox360': 'Xbox 360',
                'genesis': 'Mega Drive', 'megadrive': 'Mega Drive', 'dreamcast': 'Dreamcast', 'saturn': 'Saturn', 'model2': 'Sega Model 2'}


def caps_of(d, g=None, size=0):
    """What a device can do for a game: Steam, Decky, shortcuts, Proton, whether it can run it at all."""
    try:
        c = json.loads(d.get('caps') or '{}')
    except ValueError:
        c = {}
    plat = d.get('platform') or 'linux'
    win_game = bool((g or {}).get('proton')) if g is not None else True
    steam = bool(c.get('steam')) and plat == 'linux' and bool(c.get('decky'))
    can_run, note = True, ''
    if plat == 'darwin' and win_game:
        can_run, note = False, 'This Mac cannot run Windows games without CrossOver or a similar tool. You can still download the files.'
    elif plat == 'linux' and win_game and not (c.get('steam') or c.get('umu')):
        can_run, note = False, 'Windows games need Steam (with Proton) or umu-launcher on this device.'
    rom = (g or {}).get('kind') == 'rom'
    if rom:
        win_game = False
        can_run, note = (True, '') if c.get('emudeck') else (False, 'Emulated games need EmuDeck on this device.')
    return {'steam': steam, 'decky': bool(c.get('decky')), 'desktop': bool(c.get('desktop', True)) and not rom,
            'menu': bool(c.get('menu', True)) and not rom, 'proton': steam and win_game and not rom, 'can_run': can_run,
            'run_note': note, 'emudeck': bool(c.get('emudeck'))}


def locations_of(d):
    try:
        locs = json.loads(d.get('locations') or '[]')
    except ValueError:
        locs = []
    if not locs and d.get('install_root'):
        locs = [{'path': d['install_root'], 'label': 'Default', 'free_bytes': d.get('free_bytes') or 0, 'default': True}]
    return locs


# ---------- identity ----------

def identity(h):
    """(user, name, role) from Authelia's headers, or None when the request did not come through Authelia."""
    user = (h.headers.get('Remote-User') or '').strip()
    if not user:
        return None
    groups = [g.strip() for g in (h.headers.get('Remote-Groups') or '').split(',')]
    name = (h.headers.get('Remote-Name') or user.split('@')[0]).strip()
    return {'user': user, 'name': name, 'role': 'admin' if 'admins' in groups else 'user'}


def first_admin():
    r = S.q("SELECT owner FROM devices WHERE owner<>'' ORDER BY created LIMIT 1")
    return r[0]['owner'] if r else os.environ.get('ARMILLARY_OWNER', 'admin')


def owner_of(d):
    return d.get('owner') or first_admin()


def can_use_device(me, d):
    return me['role'] == 'admin' or owner_of(d) == me['user']


# ---------- metadata ----------

def mkey(name):
    return S.slug(name) or 'x'


def media_url(key, f):
    return '/ui/media/%s/%s' % (urllib.parse.quote(key), f) if os.path.exists(os.path.join(MEDIA, key, f)) else None


def meta_for(name, override=None):
    k = override or mkey(name)
    r = S.q('SELECT * FROM meta WHERE key=?', k)
    m = r[0] if r else {}
    out = {'key': k, 'title': m.get('title'), 'summary': m.get('summary') or '', 'storyline': m.get('storyline') or '',
           'genres': json.loads(m.get('genres') or '[]'), 'themes': json.loads(m.get('themes') or '[]'), 'modes': json.loads(m.get('modes') or '[]'),
           'release_year': m.get('year'), 'developer': m.get('developer'), 'publisher': m.get('publisher'),
           'rating': {'critics': round(m['critics']) if m.get('critics') else None, 'critics_count': m.get('critics_count') or 0,
                      'users': round(m['users']) if m.get('users') else None, 'users_count': m.get('users_count') or 0},
           'videos': json.loads(m.get('videos') or '[]'), 'igdb_url': m.get('url'),
           'cover_url': media_url(k, 'cover.jpg'), 'hero_url': media_url(k, 'hero.jpg'),
           'screenshots': [u for u in (media_url(k, 's%d.jpg' % i) for i in range(1, (m.get('shots') or 0) + 1)) if u],
           'meta_status': m.get('status') or 'pending'}
    return out


def _secret(name):
    try:
        return [l.strip() for l in open(os.path.join(SECRETS, name)).read().splitlines() if l.strip()]
    except OSError:
        return []


def igdb_token():
    cred = _secret('igdb.cred')
    if len(cred) < 2:
        return None, None
    if _token['v'] and time.time() < _token['exp'] - 300:
        return cred[0], _token['v']
    r = urllib.request.urlopen(urllib.request.Request('https://id.twitch.tv/oauth2/token?' + urllib.parse.urlencode(
        {'client_id': cred[0], 'client_secret': cred[1], 'grant_type': 'client_credentials'}), method='POST'), timeout=20)
    d = json.load(r)
    _token.update(v=d['access_token'], exp=time.time() + int(d.get('expires_in', 3600)))
    return cred[0], _token['v']


FIELDS = ('name,first_release_date,rating,rating_count,aggregated_rating,aggregated_rating_count,cover.image_id,screenshots.image_id,'
          'artworks.image_id,genres.name,themes.name,game_modes.name,involved_companies.company.name,involved_companies.developer,'
          'involved_companies.publisher,summary,storyline,videos.video_id,url,category')


def igdb(query, endpoint='games'):
    cid, tok = igdb_token()
    if not tok:
        return []
    r = urllib.request.Request('https://api.igdb.com/v4/' + endpoint, data=query.encode(), headers={'Client-ID': cid, 'Authorization': 'Bearer ' + tok})
    return json.load(urllib.request.urlopen(r, timeout=20))


def clean_name(n):
    n = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', n)
    n = re.sub(r'(?i)\b(v\d+[\w.]*|build[\s.]*\d+|repack|fitgirl|dodi|gog|complete edition|goty|digital deluxe|deluxe edition)\b', ' ', n)
    n = re.sub(r'[._]+', ' ', n)
    return re.sub(r'\s+', ' ', n).strip()


def candidates(name, limit=6):
    q = clean_name(name).replace('"', '')
    if not q:
        return []
    return igdb('search "%s"; fields %s; limit %d;' % (q, FIELDS, limit))


def llm_pick(name, cands):
    """Ask the fast model which candidate is this game (index), or None. Never in the critical path."""
    key = _secret('litellm.key')
    if not key or not cands:
        return None
    lines = ['%d. %s (%s) %s' % (i, c.get('name'), time.strftime('%Y', time.gmtime(c['first_release_date'])) if c.get('first_release_date') else '?',
                                  (c.get('summary') or '')[:140].replace('\n', ' ')) for i, c in enumerate(cands)]
    prompt = ('A PC game is installed in a folder called "%s". Which of these database entries is that game? '
              'Answer with the number only, or "none" if none is clearly the same game (not a mod, demo or different edition when a base game is listed).\n%s') % (name, '\n'.join(lines))
    body = json.dumps({'model': 'fast', 'messages': [{'role': 'user', 'content': prompt}], 'max_tokens': 2500, 'temperature': 0}).encode()
    try:
        r = urllib.request.urlopen(urllib.request.Request(LLM_URL, data=body, headers={'Authorization': 'Bearer ' + key[0], 'Content-Type': 'application/json'}), timeout=60)
        txt = (json.load(r)['choices'][0]['message'].get('content') or '').strip().lower()
        m = re.search(r'\d+', txt)
        if m and int(m.group()) < len(cands):
            return int(m.group())
    except Exception as e:
        S.log('llm pick failed', type(e).__name__)
    return None


def norm(s):
    return re.sub(r'[^a-z0-9]', '', (s or '').lower())


def choose(name, cands):
    if not cands:
        return None, 'none'
    n = norm(clean_name(name))
    for c in cands:
        if norm(c.get('name')) == n:
            return c, 'exact'
    i = llm_pick(name, cands)
    if i is not None:
        return cands[i], 'llm'
    return None, 'unsure'


def fetch_img(url, path):
    tmp = path + '.tmp'
    with urllib.request.urlopen(url, timeout=30) as r, open(tmp, 'wb') as f:
        f.write(r.read(8 << 20))
    os.replace(tmp, path)


def store_meta(key, g, source):
    d = os.path.join(MEDIA, key)
    os.makedirs(d, exist_ok=True)
    base = 'https://images.igdb.com/igdb/image/upload/'
    shots = [s['image_id'] for s in g.get('screenshots') or []][:8]
    arts = [a['image_id'] for a in g.get('artworks') or []]
    try:
        if g.get('cover'):
            fetch_img(base + 't_cover_big_2x/%s.jpg' % g['cover']['image_id'], os.path.join(d, 'cover.jpg'))
        hero = (arts or shots or [None])[0]
        if hero:
            fetch_img(base + 't_1080p/%s.jpg' % hero, os.path.join(d, 'hero.jpg'))
        for i, s in enumerate(shots, 1):
            fetch_img(base + 't_screenshot_big/%s.jpg' % s, os.path.join(d, 's%d.jpg' % i))
    except Exception as e:
        S.log('image fetch', key, type(e).__name__)
    comp = g.get('involved_companies') or []
    S.x('''INSERT OR REPLACE INTO meta(key, igdb_id, title, summary, storyline, genres, themes, modes, year, developer, publisher, critics,
           critics_count, users, users_count, shots, videos, url, fetched, status, source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        key, g.get('id'), g.get('name'), g.get('summary'), g.get('storyline'), json.dumps([x['name'] for x in g.get('genres') or []]),
        json.dumps([x['name'] for x in g.get('themes') or []]), json.dumps([x['name'] for x in g.get('game_modes') or []]),
        int(time.strftime('%Y', time.gmtime(g['first_release_date']))) if g.get('first_release_date') else None,
        next((c['company']['name'] for c in comp if c.get('developer')), None), next((c['company']['name'] for c in comp if c.get('publisher')), None),
        g.get('aggregated_rating'), g.get('aggregated_rating_count'), g.get('rating'), g.get('rating_count'), len(shots),
        json.dumps([v['video_id'] for v in g.get('videos') or []][:3]), g.get('url'), time.time(), 'ok', source)


def lookup(key, name, query=None):
    try:
        cands = candidates(query or name)
        g, how = choose(query or name, cands)
        if g:
            store_meta(key, g, how)
            S.log('details for', key, 'from IGDB (%s)' % how)
            return True
        S.x('INSERT OR REPLACE INTO meta(key, title, fetched, status, source) VALUES(?,?,?,?,?)', key, None, time.time(), 'not found', how)
    except Exception as e:
        S.log('lookup failed', key, type(e).__name__)
        S.x('INSERT OR IGNORE INTO meta(key, fetched, status) VALUES(?,?,?)', key, time.time(), 'error')
    return False


def meta_worker():
    """Looks up details for every game name it has not seen (library and device lists), one every few seconds."""
    time.sleep(20)
    while True:
        if S.quiet.on():               # pictures are saved on the NAS: wait for the morning
            time.sleep(300); continue
        try:
            names = {}
            for g in S.games():
                names[g.get('meta_key') or mkey(g.get('name', g['id']))] = g.get('name', g['id'])
            for i in S.q('SELECT name FROM inventory'):
                names.setdefault(mkey(i['name']), i['name'])
            for src in NAME_SOURCES:          # 2.5: the catalogue's folders
                for n in src():
                    names.setdefault(mkey(n), n)
            done = {r['key']: r for r in S.q('SELECT key, status, fetched FROM meta')}
            for k, n in names.items():
                r = done.get(k)
                if r and (r['status'] == 'ok' or time.time() - (r['fetched'] or 0) < 7 * 86400):
                    continue
                with _meta_lock:
                    lookup(k, n)
                time.sleep(3)
        except Exception as e:
            S.log('meta worker', type(e).__name__)
        time.sleep(300)


# ---------- ratings and reviews from outside the house (2.3) ----------
EXT_TTL = 86400               # each game's outside ratings are fetched at most once a day
STEAM_SOURCE = 1              # IGDB's external game source (and the older category) for Steam
_ext_busy = set()
_ext_lock = threading.Lock()


def _ua():
    return 'Armillary/%s (self-hosted household game library; a few requests a day)' % S.VERSION


def _get_json(url, timeout=20):
    """GET a JSON answer with a polite User-Agent. Callers log only the exception type, never the URL (RAWG's has the key)."""
    r = urllib.request.Request(url, headers={'User-Agent': _ua(), 'Accept': 'application/json'})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read(4 << 20).decode('utf-8', 'replace'))


def _src_id(v):
    """IGDB answers a reference as a number, or as an object when expanded."""
    if isinstance(v, dict):
        v = v.get('id')
    return v if isinstance(v, int) else None


def steam_appid_for(igdb_id):
    """Steam's app id for an IGDB game, from IGDB's external_games (source or category 1 is Steam), or None."""
    if not igdb_id:
        return None
    rows = igdb('fields uid, external_game_source, category; where game = %d; limit 50;' % int(igdb_id), 'external_games')
    for x in rows or []:
        if STEAM_SOURCE in (_src_id(x.get('external_game_source')), _src_id(x.get('category'))):
            uid = str(x.get('uid') or '').strip()
            if uid.isdigit():
                return int(uid)
    return None


BBCODE_RE = re.compile(r'\[/?[a-z0-9*]+(?:=[^\]]*)?\]', re.I)


def _excerpt(text, n=300):
    t = re.sub(r'\s+', ' ', BBCODE_RE.sub(' ', html.unescape(text or ''))).strip()
    if len(t) <= n:
        return t
    return re.sub(r'\s+\S*$', '', t[:n - 1]).rstrip(' ,.;:') + '...'


def steam_reviews(appid):
    """Steam's user review summary and up to five excerpts for an app, or None when Steam has none."""
    appid = int(appid)
    try:
        d = _get_json('https://store.steampowered.com/appreviews/%d?json=1&language=english&filter=all&num_per_page=5&purchase_type=all' % appid)
        if d.get('success') != 1:
            raise ValueError('steam did not answer success')
    except Exception as e:
        S.log('steam reviews', appid, type(e).__name__, '(trying the Web API)')
        d = _get_json('https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?appid=%d&language=english&num_per_page=5' % appid)
        d = d.get('response', d)
    qs = d.get('query_summary') or {}
    total = int(qs.get('total_reviews') or 0)
    pos = int(qs.get('total_positive') or 0)
    out = []
    for r in (d.get('reviews') or [])[:5]:
        a = r.get('author') or {}
        sid = str(a.get('steamid') or '')
        text = _excerpt(r.get('review'))
        if not text or not sid.isdigit():
            continue
        out.append({'text': text, 'recommended': bool(r.get('voted_up')),
                    'playtime_hours': round((a.get('playtime_forever') or 0) / 60, 1),
                    'playtime_at_review_hours': round((a.get('playtime_at_review') or 0) / 60, 1),
                    'date': int(r.get('timestamp_created') or 0),
                    'url': 'https://steamcommunity.com/profiles/%s/recommended/%d/' % (sid, appid)})
    if not total and not out:
        return None
    return {'summary': qs.get('review_score_desc') or '', 'positive_pct': round(100 * pos / total) if total else None,
            'positive': pos, 'total': total, 'url': 'https://store.steampowered.com/app/%d/' % appid, 'excerpts': out}


def rawg_metacritic(title, year):
    """The Metacritic score as RAWG reports it, with the RAWG page RAWG's terms ask us to link, or None.
    Needs secrets/rawg.key. RAWG takes the key in the query string, so this URL is never logged."""
    key = (_secret('rawg.key') or [''])[0]
    if not key or not title:
        return None
    d = _get_json('https://api.rawg.io/api/games?' + urllib.parse.urlencode({'key': key, 'search': title, 'page_size': 3}))
    want = norm(clean_name(title))
    for g in d.get('results') or []:
        if norm(g.get('name')) != want:
            continue
        ry = (g.get('released') or '')[:4]
        if year and ry.isdigit() and abs(int(ry) - int(year)) > 1:
            continue
        if not isinstance(g.get('metacritic'), int) or not re.match(r'^[a-z0-9-]{1,120}$', g.get('slug') or ''):
            return None
        return {'score': g['metacritic'], 'url': 'https://rawg.io/games/%s' % g['slug'], 'source': 'Metacritic (via RAWG)'}
    return None


def refresh_ext(key, name):
    """Fetch one game's outside ratings and store them. Each source on its own: one failing keeps its last good value."""
    try:
        m = (S.q('SELECT igdb_id, title, year FROM meta WHERE key=?', key) or [{}])[0]
        old = (S.q('SELECT * FROM ext_reviews WHERE key=?', key) or [{}])[0]
        try:
            prev = json.loads(old.get('data') or '{}')
        except ValueError:
            prev = {}
        igdb_id = m.get('igdb_id')
        data, errors = {}, []
        appid = old.get('steam_appid') if old.get('igdb_id') == igdb_id else None
        try:
            if igdb_id and not appid:
                appid = steam_appid_for(igdb_id)
        except Exception as e:
            errors.append('steam id')
            S.log('ext reviews', key, 'steam id', type(e).__name__)
        try:
            data['steam'] = steam_reviews(appid) if appid else None
        except Exception as e:
            errors.append('steam')
            data['steam'] = prev.get('steam')
            S.log('ext reviews', key, 'steam', type(e).__name__)
        try:
            data['metacritic'] = rawg_metacritic(m.get('title') or name, m.get('year'))
        except Exception as e:   # never log the RAWG URL or the exception text: both can carry the key
            errors.append('rawg')
            data['metacritic'] = prev.get('metacritic')
            S.log('ext reviews', key, 'rawg', type(e).__name__)
        S.x('INSERT OR REPLACE INTO ext_reviews(key, igdb_id, steam_appid, data, fetched, status) VALUES(?,?,?,?,?,?)',
            key, igdb_id, appid, json.dumps(data), time.time(), ('partial: ' + ', '.join(errors)) if errors else 'ok')
        S.log('ext reviews for', key, 'steam' if data.get('steam') else 'no steam', 'metacritic' if data.get('metacritic') else 'no metacritic',
              ('(%s failed)' % ', '.join(errors)) if errors else '')
    except Exception as e:
        S.log('ext reviews', key, type(e).__name__)
    finally:
        with _ext_lock:
            _ext_busy.discard(key)


def ext_reviews(name, override=None):
    """The game page's ratings: IGDB critics and users (from meta) plus the cached Steam and RAWG parts. Starts a
    background refresh when the cache is missing or a day old; the page shows what is there now."""
    k = override or mkey(name)
    m = (S.q('SELECT critics, critics_count, users, users_count, status FROM meta WHERE key=?', k) or [{}])[0]
    row = (S.q('SELECT data, fetched FROM ext_reviews WHERE key=?', k) or [{}])[0]
    try:
        data = json.loads(row.get('data') or '{}')
    except ValueError:
        data = {}
    fetched = row.get('fetched') or 0
    pending = False
    if m.get('status') in ('ok', 'not found') and time.time() - fetched > EXT_TTL:
        with _ext_lock:
            start = k not in _ext_busy
            _ext_busy.add(k)
        if start:
            threading.Thread(target=refresh_ext, args=(k, name), daemon=True).start()
        pending = not fetched
    return {'critic': {'score': round(m['critics']), 'count': m.get('critics_count') or 0, 'source': 'IGDB'} if m.get('critics') else None,
            'users': {'score': round(m['users']), 'count': m.get('users_count') or 0, 'source': 'IGDB'} if m.get('users') else None,
            'steam': data.get('steam'), 'metacritic': data.get('metacritic'), 'updated': int(fetched) or None, 'pending': pending}


# ---------- reviews ----------

def household(game):
    rs = S.q('SELECT recommend FROM reviews WHERE game=?', game)
    up = sum(1 for r in rs if r['recommend']); n = len(rs); down = n - up
    if not n:
        label = 'No reviews yet'
    else:
        p = up / n
        label = ('Overwhelmingly Positive' if p >= 0.95 and n >= 10 else 'Very Positive' if p >= 0.8 and n >= 5 else 'Positive' if p >= 0.8 else
                 'Mostly Positive' if p >= 0.7 else 'Mixed' if p >= 0.4 else 'Mostly Negative' if p >= 0.2 else 'Negative')
    return {'up': up, 'down': down, 'label': label}


# ---------- views ----------

def size_of(g):
    return int(g.get('unpacked_bytes') or 0)


def game_entry(g, inst):
    m = meta_for(g.get('name', g['id']), g.get('meta_key'))
    added = os.path.getmtime(os.path.join(S.LIB, g['id'] + '.tar.zst')) if os.path.exists(os.path.join(S.LIB, g['id'] + '.tar.zst')) else 0
    return {'id': g['id'], 'name': g.get('name', g['id']), 'cover_url': m['cover_url'], 'hero_url': m['hero_url'], 'summary': m['summary'],
            'genres': m['genres'], 'release_year': m['release_year'], 'developer': m['developer'], 'size_bytes': size_of(g),
            'proton': bool(g.get('proton')), 'rating': m['rating'], 'household': household(g['id']), 'added': int(added),
            'installed_on': [i['device_id'] for i in inst if i['game_id'] == g['id']], 'kind': g.get('kind') or '', 'system': g.get('system') or '', 'system_name': SYSTEM_NAMES.get(g.get('system') or '', (g.get('system') or '').upper()), 'emulator': (g.get('emulator') or '').replace('.sh', '')}


# 2.7: each person can hide things found on devices (by name, so on
# every device at once); stray installers and redistributables are hidden until someone shows them.
HIDE_RE = re.compile(r'(?i)(\.(exe|msi)$|^setup|installer|redist|vc_?redist|directx|dotnet|unins)')


def hidden_of(me, name):
    r = S.q('SELECT hidden FROM hidden WHERE user=? AND name=?', me['user'], norm(name))
    return bool(r[0]['hidden']) if r else bool(HIDE_RE.search(name or ''))


def set_hidden(me, name, hide):
    if not name:
        return 400, {'error': 'say which game'}
    S.x('INSERT OR REPLACE INTO hidden (user, name, hidden) VALUES (?,?,?)', me['user'], norm(name), 1 if hide else 0)
    return 200, {'ok': True, 'message': ('%s hidden. Find it again under the Hidden filter in the Library.' if hide else '%s shown in the Library again.') % name}


def device_only(me):
    gs = S.games(); ids = {g['id'] for g in gs}; names = {norm(g.get('name')) for g in gs}
    devs = {d['id']: d for d in S.q('SELECT * FROM devices')}
    amap = S.active_uploads(); out = []
    seen = set()
    mine = {t['id'] for t in my_devices(me)}
    for i in S.q('SELECT * FROM inventory ORDER BY name COLLATE NOCASE'):
        d = devs.get(i['device_id'])
        if not d or S.slug(i['name']) in ids or norm(i['name']) in names:
            continue
        # a user sees only what they can install: a game on someone's device counts once they have another device to copy it to
        if me['role'] != 'admin' and not (mine - {d['id']}):
            continue
        k = norm(i['name'])
        if k in seen:
            continue
        seen.add(k)
        m = meta_for(i['name'])
        aj = amap.get((d['id'], i['key']))
        state = 'available' if not aj else {'queued': 'queued', 'sent': 'queued', 'running': 'uploading', 'processing': 'processing'}.get(aj['state'], 'queued')
        out.append({'device_id': d['id'], 'device_name': d['name'], 'device_online': S.online(d), 'key': i['key'], 'name': i['name'],
                    'cover_url': m['cover_url'], 'hero_url': m['hero_url'], 'summary': m['summary'], 'genres': m['genres'],
                    'size_bytes': i['bytes'] if (i['bytes'] or 0) >= 0 else -1, 'rating': m['rating'], 'state': state, 'release_year': m['release_year'],
                    'kind': i.get('kind') or '', 'system': i.get('system') or '', 'system_name': SYSTEM_NAMES.get(i.get('system') or '', (i.get('system') or '').upper()), 'emulator': (i.get('emulator') or '').replace('.sh', ''),
                    'hidden': hidden_of(me, i['name'])})
    return out


def store(me):
    gs = S.games(); inst = S.q('SELECT * FROM installs')
    entries = [game_entry(g, inst) for g in gs]
    dev = device_only(me)
    genres = sorted({x for e in entries + dev for x in e['genres']})
    return {'games': entries, 'device_only': dev, 'genres': genres}


def my_devices(me):
    return [d for d in S.q('SELECT * FROM devices ORDER BY name') if can_use_device(me, d)]


def game_detail(me, gid):
    g = S.game(gid)
    if not g:
        return None
    inst = S.q('SELECT * FROM installs WHERE game_id=?', gid)
    e = game_entry(g, inst)
    m = meta_for(g.get('name', gid), g.get('meta_key'))
    on = {i['device_id'] for i in inst}
    pend = S.pending_jobs()
    devs = []
    for d in my_devices(me):
        fb = d.get('free_bytes') or 0
        reason = ''
        if d['id'] in on:
            reason = 'installed'
        elif (pend.get((d['id'], gid)) or {}).get('action') == 'install':
            reason = 'install already waiting'
        elif fb and size_of(g) > fb:
            reason = 'not enough space (%s free)' % S.mb(fb)
        elif g.get('kind') == 'rom' and not caps_of(d, g).get('emudeck'):
            reason = 'needs EmuDeck'
        devs.append({'id': d['id'], 'name': d['name'], 'online': S.online(d), 'installed': d['id'] in on, 'free_bytes': fb,
                     'can_install': not reason, 'reason': reason or ('' if S.online(d) else 'offline: installs when it is on'),
                     'platform': d.get('platform') or 'linux', 'locations': locations_of(d), 'caps': caps_of(d, g)})
    revs = S.q('SELECT * FROM reviews WHERE game=? ORDER BY updated DESC', gid)
    e.update({'screenshots': m['screenshots'], 'videos': m['videos'], 'storyline': m['storyline'], 'publisher': m['publisher'],
              'modes': m['modes'], 'themes': m['themes'], 'igdb_url': m['igdb_url'], 'exe': g.get('exe', ''), 'args': g.get('args', ''),
              'files': g.get('files'), 'archive_bytes': g.get('archive_bytes'), 'cache_state': S.cache_state(gid)['state'],
              'downloads': {'zip': '/ui/download/%s.zip' % gid, 'archive': '/ui/download/%s.tar.zst' % gid},
              'reviews': [{'id': '%s|%s' % (r['game'], r['user']), 'user': r['user'], 'name': r['name'], 'recommend': bool(r['recommend']),
                           'text': r['text'], 'created': int(r['updated'] or r['created']), 'mine': r['user'] == me['user']} for r in revs],
              'my_review': next(({'recommend': bool(r['recommend']), 'text': r['text']} for r in revs if r['user'] == me['user']), None),
              'devices': devs, 'can_admin': me['role'] == 'admin', 'meta_status': m['meta_status'],
              'save_dirs': g.get('save_dirs') or [], 'proton_tool': g.get('proton_tool') or ('proton_experimental' if g.get('proton') else ''),
              'launch_options': g.get('args', ''), 'external_reviews': ext_reviews(g.get('name', gid), g.get('meta_key'))})
    return e


def device_game(me, device_id, key):
    d = (S.q('SELECT * FROM devices WHERE id=?', device_id) or [None])[0]
    i = (S.q('SELECT * FROM inventory WHERE device_id=? AND key=?', device_id, key) or [None])[0]
    if not d or not i:
        return None
    m = meta_for(i['name'])
    on_server = next((g['id'] for g in S.games() if norm(g.get('name')) == norm(i['name']) or g['id'] == S.slug(i['name'])), None)
    aj = S.active_uploads().get((d['id'], key))
    state = 'on_server' if on_server else         ({'queued': 'queued', 'sent': 'queued', 'running': 'uploading', 'processing': 'processing'}.get(aj['state'], 'queued') if aj else 'available')
    targets = []
    for t in my_devices(me):
        if t['id'] == device_id:
            continue
        rom = (i.get('kind') or '') == 'rom'
        reason = '' if S.online(d) else 'available when %s is on' % d['name']
        fb = t.get('free_bytes') or 0
        if not reason and fb and (i['bytes'] or 0) > fb:
            reason = 'not enough space (%s free)' % S.mb(fb)
        if rom and not caps_of(t, {'kind': 'rom'}).get('emudeck'):
            reason = 'needs EmuDeck'
        targets.append({'id': t['id'], 'name': t['name'], 'online': S.online(t), 'can_install': not reason, 'reason': reason,
                        'platform': t.get('platform') or 'linux', 'locations': locations_of(t),
                        'caps': caps_of(t, {'proton': not rom and i['exe'].lower().endswith(('.exe', '.bat')), 'kind': i.get('kind') or ''})})
    return {'device_id': d['id'], 'device_name': d['name'], 'device_online': S.online(d), 'key': key, 'name': i['name'],
            'cover_url': m['cover_url'], 'hero_url': m['hero_url'], 'summary': m['summary'], 'genres': m['genres'],
            'size_bytes': i['bytes'] if (i['bytes'] or 0) >= 0 else -1, 'rating': m['rating'], 'release_year': m['release_year'],
            'screenshots': m['screenshots'], 'videos': m['videos'], 'storyline': m['storyline'], 'publisher': m['publisher'],
            'developer': m['developer'], 'folder': i['folder'] if me['role'] == 'admin' else '', 'exe': i['exe'], 'targets': targets,
            'source_online': S.online(d), 'can_admin': me['role'] == 'admin', 'on_server_as': on_server, 'state': state, 'kind': i.get('kind') or '', 'system': i.get('system') or '', 'system_name': SYSTEM_NAMES.get(i.get('system') or '', (i.get('system') or '').upper()), 'emulator': (i.get('emulator') or '').replace('.sh', ''),
            'proton': bool(i['proton']) if i['proton'] is not None else (i['exe'] or '').lower().endswith(('.exe', '.bat')),
            'external_reviews': ext_reviews(i['name']), 'hidden': hidden_of(me, i['name'])}


STATE_TEXT = {'queued': 'waiting', 'sent': 'starting', 'running': 'in progress', 'processing': 'being checked on the server',
              'done': 'done', 'failed': 'failed', 'cancelled': 'cancelled'}


def jobs(me):
    devs = {d['id']: d for d in S.q('SELECT * FROM devices')}
    gmap = {g['id']: g for g in S.games()}
    out = []
    for j in S.recent_jobs():
        if j['action'] == 'serve':
            continue
        d = devs.get(j['device_id'])
        if me['role'] != 'admin' and (not d or not can_use_device(me, d)):
            continue
        try:
            p = json.loads(j.get('payload') or '{}')
        except ValueError:
            p = {}
        st = STATE_TEXT.get(j['state'], j['state'])
        if j['state'] == 'queued' and d and not S.online(d):
            st = 'waiting for %s to come online' % d['name']
        src = devs.get(p.get('source_device')) if j['action'] == 'p2p' else None
        if j['action'] == 'p2p' and j['state'] in ('queued', 'sent') and src and not S.online(src):
            st = 'waiting for %s (the source) to come online' % src['name']
        name = p.get('name') or (gmap.get(j['game_id']) or {}).get('name') or j['game_id']
        g = gmap.get(j['game_id'])
        try:
            stages = json.loads(j.get('stages') or '[]')
        except ValueError:
            stages = []
        active = j['state'] in ('running', 'sent')
        if j['state'] in ('failed', 'cancelled', 'paused'):   # the stage that was running stopped with the job
            stages = [dict(s, state=j['state']) if s.get('state') == 'active' else s for s in stages]
        out.append({'id': j['id'], 'action': j['action'], 'game_id': j['game_id'], 'name': name,
                    'cover_url': meta_for(g.get('name', g['id']) if g else name, (g or {}).get('meta_key'))['cover_url'],
                    'device_id': j['device_id'], 'device_name': d['name'] if d else 'a removed device', 'source_name': src['name'] if src else None,
                    'state': j['state'], 'state_text': st, 'progress': j['progress'] or 0, 'message': j['message'] or '', 'created': int(j['created']),
                    'bytes_done': j.get('bytes_done') or 0, 'bytes_total': j.get('bytes_total') or 0,
                    'speed_bps': (j.get('speed') or 0) if active else 0, 'eta_s': j.get('eta') if active else None,
                    'stage': next((s.get('id') for s in stages if s.get('state') == 'active'), None) if active or j['state'] == 'processing' else None, 'stages': stages,
                    'can_cancel': j['state'] in ('queued', 'sent', 'running', 'paused'), 'can_pause': j['state'] in ('queued', 'sent', 'running'),
                    'can_resume': j['state'] == 'paused', 'can_retry': j['state'] in ('failed', 'cancelled') and bool(d)})
    return out


def devices_view(me):
    inst = S.q('SELECT * FROM installs'); gmap = {g['id']: g for g in S.games()}
    out = []
    for d in my_devices(me):
        gl = []
        for i in inst:
            if i['device_id'] == d['id'] and i['game_id'] in gmap:
                g = gmap[i['game_id']]
                gl.append({'id': g['id'], 'name': g.get('name', g['id']), 'cover_url': meta_for(g.get('name', g['id']), g.get('meta_key'))['cover_url']})
        out.append({'id': d['id'], 'name': d['name'], 'platform': d['platform'], 'online': S.online(d), 'last_seen': int(d['last_seen'] or 0),
                    'owner': owner_of(d), 'install_root': d['install_root'] or '', 'free_bytes': d.get('free_bytes') or 0, 'games': gl,
                    'inventory_at': int(d.get('inventory_at') or 0), 'mine': owner_of(d) == me['user']})
    return {'devices': out}


def inventory_view(me):
    gmap = {g['id']: g for g in S.games()}; names = {norm(g.get('name')) for g in gmap.values()}
    amap = S.active_uploads(); out = []
    for d in S.q('SELECT * FROM devices ORDER BY name'):
        items = []
        for i in S.q('SELECT * FROM inventory WHERE device_id=? ORDER BY name COLLATE NOCASE', d['id']):
            aj = amap.get((d['id'], i['key']))
            st = 'on_server' if (S.slug(i['name']) in gmap or norm(i['name']) in names) else \
                ({'queued': 'queued', 'sent': 'queued', 'running': 'uploading', 'processing': 'processing'}.get(aj['state']) if aj else 'available')
            items.append({'key': i['key'], 'name': i['name'], 'folder': i['folder'], 'exe': i['exe'], 'size_bytes': i['bytes'] if (i['bytes'] or 0) >= 0 else -1,
                          'files': i['files'], 'state': st, 'progress': (aj or {}).get('progress') or 0, 'message': (aj or {}).get('message') or '',
                          'bytes_done': (aj or {}).get('bytes_done') or 0, 'bytes_total': (aj or {}).get('bytes_total') or 0,
                          'speed_bps': (aj or {}).get('speed') or 0, 'eta_s': (aj or {}).get('eta'), 'job_id': (aj or {}).get('id')})
        out.append({'id': d['id'], 'name': d['name'], 'online': S.online(d), 'inventory_at': int(d.get('inventory_at') or 0), 'items': items})
    return {'devices': out}


def clients_view():
    d = os.path.join(S.DATA, 'clients')
    return {'clients': [{'file': f, 'url': '/ui/clients/' + f, 'label': label, 'note': note, 'size': os.path.getsize(os.path.join(d, f))}
                        for f, label, note in S.CLIENTS if os.path.isfile(os.path.join(d, f))]}


# ---------- device to device ----------

def clean_options(o, d, g):
    """The install choices the device will apply, limited to what it can do."""
    o = o if isinstance(o, dict) else {}
    caps = caps_of(d, g)
    locs = [l['path'] for l in locations_of(d)]
    loc = o.get('location') if o.get('location') in locs else ''
    return {'location': loc, 'steam': bool(o.get('steam', True)) and caps['steam'], 'proton': bool(o.get('proton', True)) and caps['proton'],
            'desktop': bool(o.get('desktop', (d.get('platform') or 'linux') != 'linux')) and caps['desktop'],
            'menu': bool(o.get('menu', True)) and caps['menu'], 'saves': bool(o.get('saves', False)),
            'save_dirs': (g or {}).get('save_dirs') or [], 'proton_tool': (g or {}).get('proton_tool') or 'proton_experimental'}


def p2p_install(me, source_id, key, target_id, options=None):
    """Queue a copy of a game that only a device has, straight from that device to another one. The server brokers:
    it gives the source a 'serve' job with a one-time token and the target a 'p2p' job that fetches from the source."""
    src = (S.q('SELECT * FROM devices WHERE id=?', source_id) or [None])[0]
    tgt = (S.q('SELECT * FROM devices WHERE id=?', target_id) or [None])[0]
    i = (S.q('SELECT * FROM inventory WHERE device_id=? AND key=?', source_id, key) or [None])[0]
    if not src or not tgt or not i:
        return 'that game or device is no longer there'
    if not can_use_device(me, tgt):
        return 'you can only install to your own devices'
    if source_id == target_id:
        return 'that device already has it'
    if any(norm(g.get('name')) == norm(i['name']) or g['id'] == S.slug(i['name']) for g in S.games()):
        return 'this game is on the server: install it from the server'
    gid = S.slug(i['name'])
    if S.q("SELECT id FROM jobs WHERE action='p2p' AND device_id=? AND game_id=? AND state IN ('queued','sent','running')", target_id, gid):
        return 'that copy is already on its way'
    tok = secrets.token_urlsafe(24)
    rom = (i.get('kind') or '') == 'rom'
    if rom and not caps_of(tgt).get('emudeck'):
        return '%s has no EmuDeck, which emulated games need' % tgt['name']
    win = not rom and i['exe'].lower().endswith(('.exe', '.bat'))
    p = {'source_device': source_id, 'key': key, 'name': i['name'], 'exe': i['exe'], 'args': i['args'] or '',
         'proton': win, 'bytes': i['bytes'], 'files': i['files'], 'token': tok,
         'kind': i.get('kind') or '', 'system': i.get('system') or '', 'emulator': i.get('emulator') or '',
         'options': clean_options(options, tgt, {'proton': win})}
    jid = S.x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
              target_id, gid, 'p2p', 'queued', time.time(), time.time(), me['user'], json.dumps(p))
    S.x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
        source_id, gid, 'serve', 'queued', time.time(), time.time(), me['user'],
        json.dumps({'key': key, 'folder': i['folder'], 'token': tok, 'for_job': jid, 'name': i['name'], 'only': only_of(i)}))
    S.log('p2p queued', gid, 'from', src['name'], 'to', tgt['name'], 'job', jid)
    return None


def p2p_source(jid):
    """For the target's agent: where to fetch from, once the source is online and serving."""
    j = S.job(jid)
    if not j or j['action'] != 'p2p':
        return None
    src = (S.q('SELECT * FROM devices WHERE id=?', j['p'].get('source_device')) or [None])[0]
    serve = [s for s in S.q("SELECT * FROM jobs WHERE action='serve' AND device_id=? ORDER BY id DESC", (src or {}).get('id', ''))
             if json.loads(s.get('payload') or '{}').get('for_job') == jid]
    if not src or not serve:
        return {'ready': False, 'reason': 'source gone'}
    s = serve[0]
    if s['state'] != 'running' or not S.online(src):
        return {'ready': False, 'reason': 'waiting for %s' % src['name']}
    port = json.loads(s.get('payload') or '{}').get('port') or 47631
    return {'ready': True, 'url': 'http://%s:%d' % (src['last_ip'], int(port)), 'token': j['p']['token']}


def p2p_finish(jid):
    """The target finished (or gave up): the source stops serving."""
    for s in S.q("SELECT * FROM jobs WHERE action='serve' AND state IN ('queued','sent','running')"):
        if json.loads(s.get('payload') or '{}').get('for_job') == jid:
            S.x("UPDATE jobs SET state='done', updated=? WHERE id=?", time.time(), s['id'])


def set_paused(j, pause):
    """Pause keeps everything copied so far (installs resume file by file, uploads from the server's offset, after any
    restart or power cut); resume puts the job back in the queue. A device-to-device copy also stops or restarts its source."""
    if pause:
        if j['state'] not in ('queued', 'sent', 'running'):
            return 400, {'error': 'only a waiting or running job can be paused'}
        S.x("UPDATE jobs SET state='paused', speed=0, eta=NULL, updated=? WHERE id=?", time.time(), j['id'])
        if j['action'] == 'p2p':
            p2p_finish(j['id'])
        return 200, {'ok': True, 'message': 'Paused. It carries on from where it stopped when you resume it.'}
    if j['state'] != 'paused':
        return 400, {'error': 'that job is not paused'}
    S.x("UPDATE jobs SET state='queued', updated=? WHERE id=?", time.time(), j['id'])
    if j['action'] == 'p2p':
        restart_serve(j)
    return 200, {'ok': True, 'message': 'Resumed.'}


def restart_serve(j):
    folder = (S.q('SELECT folder FROM inventory WHERE device_id=? AND key=?', j['p']['source_device'], j['p']['key']) or [{'folder': ''}])[0]['folder']
    S.x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
        j['p']['source_device'], j['game_id'], 'serve', 'queued', time.time(), time.time(), 'resume',
        json.dumps({'key': j['p']['key'], 'folder': folder, 'token': j['p']['token'], 'for_job': j['id'], 'name': j['p'].get('name')}))


def bring_check(me, device_id, key):
    d = (S.q('SELECT * FROM devices WHERE id=?', device_id or '') or [None])[0]
    i = (S.q('SELECT * FROM inventory WHERE device_id=? AND key=?', device_id or '', key or '') or [None])[0]
    if not d or not i:
        return 404, {'error': 'that game is no longer in the device\'s list'}
    free = S.free_space(S.LIB)
    size = i['bytes'] if (i['bytes'] or 0) >= 0 else -1
    need = (size * 1.6 + (2 << 30)) if size > 0 else (10 << 30)   # the upload plus its compressed copy, with room to spare
    fits = not free or free >= need
    return 200, {'name': i['name'], 'size_bytes': size, 'server_free_bytes': free, 'fits': fits, 'device_online': S.online(d),
                 'reason': '' if fits else 'Not enough space on the server: %s needs about %s, %s free.' % (i['name'], S.mb(need), S.mb(free))}


# ---------- the JSON API ----------

def api_get(h, me, path, qs):
    if path == '/ui/api/me':
        return 200, {'user': me['user'], 'name': me['name'], 'role': me['role'], 'version': S.VERSION, 'quiet': S.quiet.on()}
    if path == '/ui/api/store':
        return 200, store(me)
    m = re.match(r'^/ui/api/game/([^/]+)$', path)
    if m:
        d = game_detail(me, m.group(1))
        return (200, d) if d else (404, {'error': 'no such game'})
    m = re.match(r'^/ui/api/device-game/([^/]+)/([^/]+)$', path)
    if m:
        d = device_game(me, m.group(1), urllib.parse.unquote(m.group(2)))
        return (200, d) if d else (404, {'error': 'that game is no longer on that device'})
    if path == '/ui/api/devices':
        return 200, devices_view(me)
    if path in ('/ui/api/jobs', '/ui/api/live'):
        return 200, {'jobs': jobs(me), 'online': {d['id']: S.online(d) for d in my_devices(me)}}
    if path == '/ui/api/clients':
        return 200, clients_view()
    if path == '/ui/api/bring-check':
        if me['role'] != 'admin':
            return 403, {'error': 'only an admin can do that'}
        return bring_check(me, (qs.get('device') or [''])[0], (qs.get('key') or [''])[0])
    if me['role'] != 'admin':
        return 403, {'error': 'only an admin can do that'}
    if path == '/ui/api/inventory':
        return 200, inventory_view(me)
    m = re.match(r'^/ui/api/meta-candidates/([^/]+)$', path)
    if m:
        g = S.game(m.group(1))
        if not g:
            return 404, {'error': 'no such game'}
        try:
            cs = candidates((qs.get('q') or [''])[0] or g.get('name', g['id']), 8)
        except Exception:
            return 502, {'error': 'the game database did not answer'}
        return 200, {'candidates': [{'igdb_id': c['id'], 'name': c.get('name'), 'year': int(time.strftime('%Y', time.gmtime(c['first_release_date']))) if c.get('first_release_date') else None,
                                     'cover_url': ('https://images.igdb.com/igdb/image/upload/t_cover_small/%s.jpg' % c['cover']['image_id']) if c.get('cover') else None,
                                     'summary': (c.get('summary') or '')[:240]} for c in cs]}
    return 404, {'error': 'not found'}


def ok(msg):
    return 200, {'ok': True, 'message': msg}


def api_post(h, me, path, f):
    admin = me['role'] == 'admin'
    if path == '/ui/api/hide':
        return set_hidden(me, str(f.get('name') or '')[:200], bool(f.get('hidden', True)))
    dev = lambda i: (S.q('SELECT * FROM devices WHERE id=?', i or '') or [None])[0]
    if path in ('/ui/api/install', '/ui/api/uninstall'):
        g, d = S.game(f.get('game')), dev(f.get('device'))
        if not g or not d:
            return 400, {'error': 'that game or device is no longer there'}
        if not can_use_device(me, d):
            return 403, {'error': 'you can only install to your own devices'}
        act = path.rsplit('/', 1)[1]
        if S.q("SELECT id FROM jobs WHERE device_id=? AND game_id=? AND action=? AND state IN ('queued','sent','running')", d['id'], g['id'], act):
            return ok('Already on its way.')
        opts = clean_options(f.get('options'), d, g) if act == 'install' else {}
        S.x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
            d['id'], g['id'], act, 'queued', time.time(), time.time(), me['user'], json.dumps({'options': opts}) if opts else '')
        if act == 'install' and S.online(d):
            S.prepare(g['id'])
        return ok(('%s %s on %s.' % ('Installing' if act == 'install' else 'Removing', g.get('name'), d['name'])) +
                  ('' if S.online(d) else ' It starts when %s is on.' % d['name']))
    if path == '/ui/api/p2p-install':
        err = p2p_install(me, f.get('source_device'), f.get('key'), f.get('device'), f.get('options'))
        return (400, {'error': err}) if err else ok('Copying straight from the other device. Follow it in Downloads.')
    if path == '/ui/api/review':
        g = S.game(f.get('game'))
        if not g:
            return 400, {'error': 'no such game'}
        text = (f.get('text') or '').strip()[:4000]
        now = time.time()
        S.x('''INSERT INTO reviews(game, user, name, recommend, text, created, updated) VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(game, user) DO UPDATE SET recommend=excluded.recommend, text=excluded.text, name=excluded.name, updated=excluded.updated''',
            g['id'], me['user'], me['name'], 1 if f.get('recommend') else 0, text, now, now)
        return ok('Review saved.')
    if path == '/ui/api/review-delete':
        S.x('DELETE FROM reviews WHERE game=? AND user=?', f.get('game') or '', me['user'])
        return ok('Review deleted.')
    if path == '/ui/api/pair':
        code = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(8))
        S.x('INSERT INTO pairing(code, created, owner) VALUES(?,?,?)', code, time.time(), me['user'])
        return 200, {'ok': True, 'code': code, 'expires': int(time.time() + S.PAIR_TTL), 'message': 'Pairing code made.'}
    if path == '/ui/api/device-delete':
        d = dev(f.get('device'))
        if not d:
            return 400, {'error': 'no such device'}
        if not can_use_device(me, d):
            return 403, {'error': 'you can only remove your own devices'}
        S.x('DELETE FROM devices WHERE id=?', d['id']); S.x('DELETE FROM installs WHERE device_id=?', d['id']); S.x('DELETE FROM inventory WHERE device_id=?', d['id'])
        for r in S.q("SELECT id FROM jobs WHERE device_id=? AND state IN ('queued','sent','running')", d['id']):
            S.cancel_job(r['id'])
        return ok('%s removed. Its games stay installed on it.' % d['name'])
    if path in ('/ui/api/job-pause', '/ui/api/job-resume'):
        j = S.job(int(f.get('id') or 0))
        d = dev(j['device_id']) if j else None
        if not j or (not admin and (not d or not can_use_device(me, d))):
            return 404, {'error': 'no such job'}
        return set_paused(j, path.endswith('pause'))
    if path in ('/ui/api/job-cancel', '/ui/api/job-retry'):
        j = S.job(int(f.get('id') or 0))
        d = dev(j['device_id']) if j else None
        if not j or (not admin and (not d or not can_use_device(me, d))):
            return 404, {'error': 'no such job'}
        if path.endswith('cancel'):
            S.cancel_job(j['id'])
            if j['action'] == 'p2p':
                p2p_finish(j['id'])
            return ok('Cancelled.')
        if j['action'] == 'p2p':
            S.x("UPDATE jobs SET state='queued', progress=0, message='', updated=? WHERE id=?", time.time(), j['id'])
            S.x("INSERT INTO jobs(device_id, game_id, action, state, created, updated, origin, payload) VALUES(?,?,?,?,?,?,?,?)",
                j['p']['source_device'], j['game_id'], 'serve', 'queued', time.time(), time.time(), me['user'],
                json.dumps({'key': j['p']['key'], 'folder': (S.q('SELECT folder FROM inventory WHERE device_id=? AND key=?', j['p']['source_device'], j['p']['key']) or [{'folder': ''}])[0]['folder'],
                            'token': j['p']['token'], 'for_job': j['id'], 'name': j['p'].get('name')}))
            return ok('Queued again.')
        err = S.retry_job(j)
        return (400, {'error': err}) if err else ok('Queued again.')
    if not admin:
        return 403, {'error': 'only an admin can do that'}
    if path == '/ui/api/bring':
        jid, err = S.queue_upload(f.get('device', ''), f.get('key', ''), f.get('name', ''), f.get('exe', ''))
        return (400, {'error': err}) if err else ok('Queued. The device sends it when it is on.')
    if path == '/ui/api/rescan':
        S.x('UPDATE devices SET rescan=1 WHERE id=?', f.get('device') or '')
        return ok('The device looks again next time it checks in.')
    if path == '/ui/api/game-edit':
        g = S.game(f.get('game'))
        if not g:
            return 400, {'error': 'no such game'}
        name = (f.get('name') or '').strip()[:80]; exe = (f.get('exe') or '').strip().replace('\\', '/')[:300]
        if not name or not exe or exe.startswith('/') or '..' in exe.split('/'):
            return 400, {'error': 'give a name and a start file inside the game folder'}
        mp = os.path.join(S.LIB, g['id'] + '.json'); meta = json.load(open(mp))
        meta.update({'name': name, 'exe': exe, 'args': (f.get('args') or '').strip()[:300], 'proton': bool(f.get('proton'))})
        if f.get('proton_tool'):
            meta['proton_tool'] = re.sub(r'[^A-Za-z0-9_.-]', '', str(f['proton_tool']))[:60]
        with open(mp + '.tmp', 'w') as fh:
            json.dump(meta, fh, indent=2)
        os.replace(mp + '.tmp', mp)
        return ok('Saved.')
    if path == '/ui/api/game-delete':
        g = S.game(f.get('game'))
        if not g:
            return 400, {'error': 'no such game'}
        if S.q("SELECT id FROM jobs WHERE game_id=? AND action='install' AND state IN ('queued','sent','running')", g['id']):
            return 400, {'error': 'an install of this game is still running: cancel it first'}
        for fn in (g['id'] + '.tar.zst', g['id'] + '.json', g['id'] + '.cover'):
            try:
                os.remove(os.path.join(S.LIB, fn))
            except OSError:
                pass
        S.shutil.rmtree(os.path.join(S.CACHE, g['id']), ignore_errors=True)
        return ok('Deleted from the library. Copies on devices stay there.')
    if path == '/ui/api/meta-refresh':
        g = S.game(f.get('game'))
        if not g:
            return 400, {'error': 'no such game'}
        key = g.get('meta_key') or mkey(g.get('name', g['id']))
        with _meta_lock:
            found = lookup(key, g.get('name', g['id']), (f.get('q') or '').strip() or None)
        return ok('Details updated.') if found else (404, {'error': 'no clear match: use Pick the right match'})
    if path == '/ui/api/meta-pick':
        g = S.game(f.get('game'))
        if not g:
            return 400, {'error': 'no such game'}
        try:
            res = igdb('fields %s; where id = %d;' % (FIELDS, int(f.get('igdb_id'))))
        except Exception:
            return 502, {'error': 'the game database did not answer'}
        if not res:
            return 404, {'error': 'no such entry'}
        key = g.get('meta_key') or mkey(g.get('name', g['id']))
        with _meta_lock:
            store_meta(key, res[0], 'picked')
        return ok('Details set from %s.' % res[0].get('name'))
    return 404, {'error': 'not found'}


def cover_upload(h, me, gid, raw, kind):
    if me['role'] != 'admin':
        return 403, {'error': 'only an admin can do that'}
    g = S.game(gid)
    if not g:
        return 404, {'error': 'no such game'}
    if not (raw[:3] == b'\xff\xd8\xff' or raw[:8] == b'\x89PNG\r\n\x1a\n'):
        return 400, {'error': 'choose a JPEG or PNG picture'}
    key = g.get('meta_key') or mkey(g.get('name', g['id']))
    d = os.path.join(MEDIA, key); os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'cover.jpg.tmp'), 'wb') as fh:
        fh.write(raw)
    os.replace(os.path.join(d, 'cover.jpg.tmp'), os.path.join(d, 'cover.jpg'))
    return ok('Cover saved.')


# ---------- Steam artwork (2.2) ----------
# Steam shows five pieces for a game: the portrait capsule (600x900), the wide capsule (920x430), the hero (1920x620),
# the logo (transparent PNG over the hero) and the shortcut icon. SteamGridDB has all five; it needs a free API key in
# secrets/steamgriddb.key. Without it the IGDB pictures stand in: the cover as the capsule, the hero (an IGDB artwork or
# screenshot) as hero and wide capsule; no logo or icon. An admin's uploaded cover always wins for the capsule.
SGDB_KINDS = {'capsule': ('grids', 'dimensions=600x900'), 'wide': ('grids', 'dimensions=920x430,460x215'),
              'hero': ('heroes', ''), 'logo': ('logos', ''), 'icon': ('icons', '')}
_sgdb_tried = {}


def _sgdb(name, key, kind):
    """SteamGridDB picture for a game (cached in media/<key>/sgdb_<kind>.<ext>), or None."""
    d = os.path.join(MEDIA, key)
    for ext in ('png', 'jpg', 'webp', 'ico'):
        p = os.path.join(d, 'sgdb_%s.%s' % (kind, ext))
        if os.path.isfile(p):
            return p
    tok = (_secret('steamgriddb.key') or [''])[0]
    if not tok or time.time() - _sgdb_tried.get((key, kind), 0) < 6 * 3600:
        return None
    _sgdb_tried[(key, kind)] = time.time()
    try:
        def get(path):
            r = urllib.request.Request('https://www.steamgriddb.com/api/v2' + path, headers={'Authorization': 'Bearer ' + tok})
            return json.load(urllib.request.urlopen(r, timeout=20))
        found = get('/search/autocomplete/' + urllib.parse.quote(name)).get('data') or []
        if not found:
            return None
        res, q = SGDB_KINDS[kind]
        imgs = get('/%s/game/%d%s' % (res, found[0]['id'], ('?' + q) if q else '')).get('data') or []
        imgs = [i for i in imgs if not i.get('nsfw') and not i.get('humor')] or imgs
        if not imgs:
            return None
        u = imgs[0]['url']
        ext = u.rsplit('.', 1)[-1].lower()
        ext = ext if ext in ('png', 'jpg', 'jpeg', 'webp', 'ico') else 'png'
        ext = 'jpg' if ext == 'jpeg' else ext
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'sgdb_%s.%s' % (kind, ext))
        data = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Armillary'}), timeout=30).read()
        if len(data) > 12 << 20:
            return None
        with open(p + '.tmp', 'wb') as f:
            f.write(data)
        os.replace(p + '.tmp', p)
        return p
    except Exception as e:
        S.log('steamgriddb', kind, key, type(e).__name__)
        return None


def art_rev(g):
    """A number that changes when any of a game's Steam artwork changes (the Decky plugin re-applies it then)."""
    key = g.get('meta_key') or mkey(g.get('name', g['id']))
    d = os.path.join(MEDIA, key)
    rev = int(g.get('cover_rev') or 0)
    try:
        for f in os.listdir(d):
            if f in ('cover.jpg', 'hero.jpg') or f.startswith('sgdb_'):
                rev = max(rev, int(os.path.getmtime(os.path.join(d, f))))
    except OSError:
        pass
    return rev


ART_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'webp': 'image/webp', 'ico': 'image/x-icon'}


def art_path(gid, kind):
    """(file, content type) of one piece of Steam artwork for a library game, or (None, None)."""
    g = S.game(gid)
    if not g or kind not in SGDB_KINDS:
        return None, None
    if kind == 'capsule' and g.get('has_cover'):
        return os.path.join(S.LIB, gid + '.cover'), g.get('cover_type', 'image/jpeg')
    key = g.get('meta_key') or mkey(g.get('name', gid))
    p = _sgdb(g.get('name', gid), key, kind)
    if not p:
        fallback = {'capsule': 'cover.jpg', 'wide': 'hero.jpg', 'hero': 'hero.jpg'}.get(kind)
        p = media_path(key, fallback) if fallback else None
    if not p:
        return None, None
    return p, ART_TYPES.get(p.rsplit('.', 1)[-1].lower(), 'image/jpeg')


def media_path(key, f):
    if not re.match(r'^[a-z0-9][a-z0-9._-]{0,80}$', key) or not re.match(r'^(cover|hero|s[1-8])\.jpg$', f):
        return None
    p = os.path.join(MEDIA, key, f)
    return p if os.path.isfile(p) else None
