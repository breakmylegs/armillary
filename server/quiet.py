"""Armillary quiet hours (2.5.2, 21 Dec 2026, the owner: Guest Mode keeps the NAS as quiet as it can, game transfers included).

While the file data/quiet exists (the house's Guest Mode writes it at the start of the quiet hours and removes it at
the end; any other house can do the same), Armillary leaves the library disks alone:
  - installs to devices and uploads from devices that are waiting or running are paused (and remembered), and new
    ones stay queued instead of being sent; device-to-device copies carry on (they never touch the NAS);
  - nothing is unpacked, compressed, swept, scanned or copied: unpacking waits, a finished upload waits before it is
    checked and compressed, the cache sweep, the catalogue scan, game details, Get games' searches and imports all wait;
  - downloads from the web page (archives and ZIPs) answer with a short "quiet hours" page.
When the file goes, the paused jobs resume and everything else catches up by itself.
"""
import json, os, threading, time

S = None
FLAG = None
MEMO = None
MESSAGE = 'Quiet hours (Guest Mode): the game library rests until the morning, then this carries on by itself.'


def init(server):
    global S, FLAG, MEMO
    S = server
    FLAG = os.path.join(S.DATA, 'quiet')
    MEMO = os.path.join(S.DATA, 'quiet-paused.json')
    threading.Thread(target=watcher, daemon=True).start()


def on():
    return bool(FLAG) and os.path.exists(FLAG)


def until():
    try:
        return open(FLAG).read().strip()[:40]
    except OSError:
        return ''


def wait_while(note=None):
    """blocks a worker thread for as long as the quiet hours last"""
    while on():
        if note:
            note()
        time.sleep(60)


def hold():
    """called inside every long read or write loop: a job already running when the quiet hours begin pauses there
    (21 Dec: a compress that began before the quiet hours kept the disks busy until 22:32) and carries on in the morning"""
    while on():
        time.sleep(30)


def copy_file(src, dst):
    """shutil.copy2 in 8 MB pieces that pause in the quiet hours (for copytree's copy_function)"""
    import shutil
    with open(src, 'rb') as a, open(dst, 'wb') as b:
        while True:
            hold()
            chunk = a.read(8 << 20)
            if not chunk:
                break
            b.write(chunk)
    shutil.copystat(src, dst)
    return dst


class Reader:
    """a file wrapper whose reads pause in the quiet hours (for tarfile.addfile)"""
    def __init__(self, f):
        self.f = f

    def read(self, n=-1):
        hold()
        return self.f.read(n)


def pause_all():
    paused = set(json.load(open(MEMO))) if os.path.exists(MEMO) else set()
    for j in S.q("SELECT id FROM jobs WHERE action IN ('install','upload') AND state IN ('queued','sent','running')"):
        S.x("UPDATE jobs SET state='paused', speed=0, eta=NULL, message=?, updated=? WHERE id=?", MESSAGE, time.time(), j['id'])
        paused.add(j['id'])
    with open(MEMO + '.new', 'w') as f:
        json.dump(sorted(paused), f)
    os.replace(MEMO + '.new', MEMO)
    return len(paused)


def resume_all():
    if not os.path.exists(MEMO):
        return 0
    ids = json.load(open(MEMO))
    n = 0
    for i in ids:
        n += 1 if S.q("SELECT id FROM jobs WHERE id=? AND state='paused'", i) else 0
        S.x("UPDATE jobs SET state='queued', message='', updated=? WHERE id=? AND state='paused'", time.time(), i)
    os.remove(MEMO)
    return n


def watcher():
    was = None
    while True:
        try:
            now = on()
            if now:
                n = pause_all()               # also catches jobs that a person started during the night
                if was is not True:
                    S.log('quiet hours: library resting,', n, 'jobs paused')
            elif was or os.path.exists(MEMO):
                S.log('quiet hours over:', resume_all(), 'jobs resumed')
            was = now
        except Exception as e:
            S.log('quiet watcher', type(e).__name__)
        time.sleep(20)


def page():
    return ('<!doctype html><meta charset="utf-8"><title>Quiet hours</title><p style="font-family:sans-serif;max-width:36em">'
            'Guest Mode quiet hours: the game library rests overnight to keep the NAS quiet. Downloads work again from the '
            'morning%s.</p>' % ((' (' + until() + ')') if until() else ''))
