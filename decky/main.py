"""Armillary Decky plugin backend (19 Dec 2026. Runs as the deck user (no root flag).

The work is done by the Armillary app (homegames, bundled in bin/ and kept at ~/.local/bin/homegames), whose agent
runs as a systemd user service and also takes installs pushed from the web page. 1.1.0 (persona review): the plugin
hands every action to that agent through its local API (127.0.0.1:47630 with the key it keeps in
~/.config/homegames/ui.key), so there is one worker per device and the panel shows installs pushed from the web page
and uploads to the server as well. When the agent is not running the plugin starts it, and falls back to running the
app directly. It also keeps the map of game id to Steam shortcut appid for the frontend.
The device token stays in the app's config and is never sent to the frontend or logged.
"""
import asyncio
import base64
import hashlib
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request

import decky

HOME = getattr(decky, "DECKY_USER_HOME", None) or os.path.expanduser("~")
CFG = os.path.join(HOME, ".config", "homegames", "config.json")
KEY = os.path.join(HOME, ".config", "homegames", "ui.key")
BIN = os.path.join(HOME, ".local", "bin", "homegames")
BUNDLED = os.path.join(decky.DECKY_PLUGIN_DIR, "bin", "homegames")
MAP = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "shortcuts.json")
AGENT = "http://127.0.0.1:47630"


def _env():
    e = dict(os.environ)
    e["HOME"] = HOME
    uid = os.getuid()
    e.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    e.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    e["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
    return e


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _config():
    try:
        with open(CFG) as f:
            return json.load(f)
    except Exception:
        return {}


def _map():
    try:
        with open(MAP) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_map(m):
    os.makedirs(os.path.dirname(MAP), exist_ok=True)
    with open(MAP + ".tmp", "w") as f:
        json.dump(m, f)
    os.replace(MAP + ".tmp", MAP)


def _friendly(e):
    """Plain words for the panel instead of exception names."""
    s = str(e)
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)) or "URLError" in s or "timed out" in s:
        return "Cannot reach the Armillary server. Check the Wi-Fi, then try again."
    if "removed" in s:
        return "This device was removed from Armillary. Pair it again."
    return s[:200]


def _agent_call(path, body=None, timeout=20):
    """Call the running agent; raises when it is not running."""
    with open(KEY) as f:
        key = f.read().strip()
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(AGENT + path, data=data, headers={"X-HG-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.load(resp)


class Plugin:
    job = {"busy": "", "name": "", "action": "", "state": "", "pct": 0, "message": "", "error": ""}

    async def _main(self):
        await self.ensure_app()
        decky.logger.info("Armillary plugin started")

    async def _unload(self):
        pass

    async def ensure_app(self):
        """Put the bundled app at ~/.local/bin/homegames when missing or older than the bundled one (never downgrade a
        newer app put there by hand or by a later plugin), and make sure its agent runs."""
        try:
            if os.path.isfile(BUNDLED) and (not os.path.isfile(BIN) or (_sha(BIN) != _sha(BUNDLED) and await self._ver(BUNDLED) > await self._ver(BIN))):
                os.makedirs(os.path.dirname(BIN), exist_ok=True)
                shutil.copy2(BUNDLED, BIN + ".new")
                os.chmod(BIN + ".new", 0o755)
                os.replace(BIN + ".new", BIN)
                decky.logger.info("installed the Armillary app at ~/.local/bin/homegames")
                await self._run(["systemctl", "--user", "restart", "homegames-agent.service"])
            if os.path.isfile(BIN):
                await self._run([BIN, "autostart", "on"])  # enables and starts the agent (a second copy exits)
            return True
        except Exception as e:
            decky.logger.error(f"ensure_app: {type(e).__name__}")
            return False

    async def _ver(self, path):
        """The app's version as a tuple, (0,) when it cannot be read."""
        try:
            p = await asyncio.create_subprocess_exec(path, "version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=_env())
            out, _ = await asyncio.wait_for(p.communicate(), 10)
            return tuple(int(x) for x in out.decode().split()[1].split("."))
        except Exception:
            return (0,)

    async def _run(self, args, on_line=None):
        p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=_env())
        lines = []
        while True:
            line = await p.stdout.readline()
            if not line:
                break
            s = line.decode(errors="replace").strip()
            lines.append(s)
            if on_line:
                on_line(s)
        rc = await p.wait()
        return rc, lines[-5:]

    async def _agent(self, path, body=None, timeout=20):
        return await asyncio.get_running_loop().run_in_executor(None, lambda: _agent_call(path, body, timeout))

    def _games_direct(self, c):
        r = urllib.request.Request(c["server"].rstrip("/") + "/api/agent/games",
                                   headers={"Authorization": "Bearer " + c["token"], "User-Agent": "homegames-decky/1.1.0"})
        with urllib.request.urlopen(r, timeout=15) as resp:
            return json.load(resp).get("games", [])

    @staticmethod
    def _slim(gs):
        return [{"id": g["id"], "name": g.get("name", g["id"]), "unpacked_bytes": g.get("unpacked_bytes", 0),
                 "proton": bool(g.get("proton")), "version": g.get("version", ""), "has_cover": bool(g.get("has_cover")),
                 "cover_rev": int(g.get("cover_rev") or 0), "art_rev": int(g.get("art_rev") or g.get("cover_rev") or 0)}
                for g in (gs or [])]

    async def get_state(self):
        c = _config()
        out = {"paired": bool(c.get("token")), "device": c.get("device_name", ""), "server": c.get("server", ""),
               "install_root": c.get("install_root", ""), "installed": c.get("installed", {}), "games": [], "error": "",
               "job": dict(self.job), "upload": {"name": "", "pct": 0, "message": "", "error": ""}, "shortcuts": _map(),
               "app": os.path.isfile(BIN), "agent": False, "removed": False, "default_name": "Legion Go", "free_bytes": 0}
        try:
            s = await self._agent("/api/state", timeout=25)
            st = s.get("status", {})
            out.update(paired=s.get("paired", False), device=s.get("device", ""), server=s.get("server", ""), install_root=s.get("install_root", ""),
                       installed=s.get("installed") or {}, games=self._slim(s.get("games")), agent=True, removed=bool(st.get("removed")),
                       default_name=s.get("default_name") or "Legion Go", free_bytes=s.get("free_bytes", 0))
            if s.get("games_error"):
                out["error"] = _friendly(s["games_error"])
            if st.get("busy"):
                out["job"] = {"busy": st["busy"], "name": st.get("busy_name") or st["busy"], "action": "", "state": st.get("state", ""),
                              "pct": int(round((st.get("fraction") or 0) * 100)), "message": st.get("message", ""), "error": ""}
            elif not self.job.get("busy"):
                out["job"] = {"busy": "", "name": "", "action": "", "state": "", "pct": 0, "message": "", "error": st.get("last_error", "")}
            out["upload"] = {"name": st.get("up_name", ""), "pct": int(round((st.get("up_fraction") or 0) * 100)),
                             "message": st.get("up_message", ""), "error": st.get("up_error", "")}
            return out
        except Exception:
            pass  # agent not running: start it (at most once a minute), and answer from the config and the server meanwhile
        now = asyncio.get_running_loop().time()
        if now - getattr(self, "_ensured", -999) > 60:
            self._ensured = now
            asyncio.get_running_loop().create_task(self.ensure_app())
        if out["paired"]:
            try:
                out["games"] = self._slim(await asyncio.get_running_loop().run_in_executor(None, self._games_direct, c))
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    out["removed"] = True
                else:
                    out["error"] = _friendly(e)
            except Exception as e:
                out["error"] = _friendly(e)
        return out

    async def pair(self, code, name):
        code = (code or "").strip().upper()
        if not code:
            return {"ok": False, "error": "Type the pairing code from the Armillary web page."}
        await self.ensure_app()
        try:
            r = await self._agent("/api/do", {"action": "pair", "code": code, "name": name or "", "auto": True}, timeout=30)
            if r.get("error"):
                return {"ok": False, "error": _friendly(r["error"])}
            return {"ok": True}
        except Exception:
            pass
        rc, tail = await self._run([BIN, "pair", code, name or "Legion Go"])
        if rc == 0:
            await self.ensure_app()
            return {"ok": True}
        return {"ok": False, "error": _friendly(tail[-1] if tail else "pairing failed")}

    async def _work(self, action, gid):
        self.job = {"busy": gid, "name": gid, "action": action, "state": "starting", "pct": 0, "message": "", "error": ""}

        def line(s):
            parts = s.split(None, 2)
            if len(parts) >= 2 and parts[1].endswith("%"):
                try:
                    self.job.update(state=parts[0], pct=int(float(parts[1][:-1])), message=parts[2] if len(parts) > 2 else "")
                except ValueError:
                    pass
        rc, tail = await self._run([BIN, action, gid], line)
        self.job.update(busy="", state="done" if rc == 0 else "failed", pct=100 if rc == 0 else self.job["pct"],
                        error="" if rc == 0 else _friendly(tail[-1] if tail else "failed"))

    async def _do(self, action, gid):
        try:
            r = await self._agent("/api/do", {"action": action, "game": gid})
            if r.get("error"):
                return {"ok": False, "error": _friendly(r["error"])}
            return {"ok": True, "message": r.get("message", "")}
        except Exception:
            pass
        if self.job.get("busy"):
            return {"ok": False, "error": "Another job is running. Wait for it to finish."}
        asyncio.get_running_loop().create_task(self._work(action, gid))
        return {"ok": True}

    async def install(self, gid):
        return await self._do("install", gid)

    async def uninstall(self, gid):
        return await self._do("uninstall", gid)

    async def cancel(self):
        try:
            await self._agent("/api/do", {"action": "cancel"})
            return True
        except Exception:
            return False

    async def get_cover(self, gid, kind=""):
        """A game's artwork (base64 and type) through the agent, for the Steam shortcut. kind (2.2): capsule, wide, hero,
        logo or icon; empty is the admin's uploaded cover, as before."""
        def fetch():
            with open(KEY) as f:
                key = f.read().strip()
            url = AGENT + "/api/cover?k=" + urllib.parse.quote(key) + "&id=" + urllib.parse.quote(gid)
            if kind:
                url += "&kind=" + urllib.parse.quote(kind)
            with urllib.request.urlopen(url, timeout=30) as resp:
                kind = resp.headers.get("Content-Type", "image/jpeg")
                return {"data": base64.b64encode(resp.read()).decode(), "ext": {"image/png": "png", "image/webp": "webp"}.get(kind, "jpg")}
        try:
            return await asyncio.get_running_loop().run_in_executor(None, fetch)
        except Exception:
            return {"data": "", "ext": ""}

    async def get_icon(self, gid):
        """The game's icon saved under ~/.local/share/homegames/art (Steam's shortcut icon must be a file); its path."""
        r = await self.get_cover(gid, "icon")
        if not r.get("data"):
            return {"path": ""}
        d = os.path.join(os.path.expanduser("~"), ".local", "share", "homegames", "art")
        os.makedirs(d, exist_ok=True)
        safe = "".join(ch for ch in gid if ch.isalnum() or ch in "-_")[:80] or "game"
        p = os.path.join(d, safe + "." + (r.get("ext") or "png"))
        with open(p + ".tmp", "wb") as f:
            f.write(base64.b64decode(r["data"]))
        os.replace(p + ".tmp", p)
        return {"path": p}

    async def set_shortcut(self, gid, appid):
        m = _map()
        m[gid] = int(appid)
        _save_map(m)
        try:  # 2.0: the install's "Steam shortcut" stage waits for this
            await self._agent("/api/do", {"action": "steam_done", "game": gid}, timeout=5)
        except Exception:
            pass
        return True

    async def forget_shortcut(self, gid):
        m = _map()
        m.pop(gid, None)
        _save_map(m)
        return True
