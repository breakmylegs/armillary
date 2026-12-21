// Armillary Decky plugin, formerly Home Games (19 Dec 2026, renamed 21 Dec in 2.3.0. The Quick Access panel and the Steam shortcut reconciler.
// Installs are done by the Armillary app's agent (also for installs pushed from the web page); this plugin keeps a
// Steam shortcut for every installed game (Proton for Windows games) and removes it when the game is uninstalled.
// 1.1.0 (persona review): installed games first with Play as the main action, Check files and Uninstall behind a
// second button, search, live progress of pushed installs and uploads with Cancel, plain messages, re-pairing.
// 2.3.0: shown as "Armillary" with its logo. plugin.json keeps "name": "Home Games" on purpose: Decky Loader finds an
// installed plugin by that name (updates, decky-request-install.py) and the app checks ~/homebrew/plugins/Home Games.
import { callable, definePlugin, toaster } from "@decky/api";
import {
  ButtonItem, ConfirmModal, Field, PanelSection, PanelSectionRow, ProgressBarWithInfo, TextField, showModal, staticClasses,
} from "@decky/ui";
import { useEffect, useRef, useState } from "react";

declare const SteamClient: any;

// The Armillary logo (apps/brand/icons/armillary.svg), drawn inline as the plugin's icon in the Quick Access menu.
function ArmillaryIcon() {
  return (
    <svg viewBox="0 0 64 64" width="1em" height="1em" aria-hidden="true" focusable="false">
      <defs>
        <linearGradient id="armillary-decky-g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#4f46e5" />
          <stop offset="1" stopColor="#06b6d4" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill="url(#armillary-decky-g)" />
      <g fill="none" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="32" cy="32" r="17" />
        <ellipse cx="32" cy="32" rx="17" ry="6.5" />
        <ellipse cx="32" cy="32" rx="6.5" ry="17" transform="rotate(35 32 32)" />
        <circle cx="32" cy="32" r="3.2" fill="#fff" stroke="none" />
        <path d="M32 49v6M24 55h16" />
      </g>
    </svg>
  );
}

// 2.0: steam false means no Steam shortcut was chosen; proton_tool is the tool chosen at install; kind "rom" (2.1) is an
// emulated game whose exe is this device's EmuDeck launcher (an absolute path) and whose args hold the ROM.
type Installed = { name: string; path: string; exe: string; args: string; proton: boolean; steam?: boolean; proton_tool?: string; kind?: string };
const exeOf = (g: Installed) => (g.exe.startsWith("/") ? g.exe : `${g.path}/${g.exe}`);
const wantsShortcut = (g: Installed) => g.steam !== false;
type GameRow = { id: string; name: string; unpacked_bytes: number; proton: boolean; version: string; has_cover?: boolean; cover_rev?: number; art_rev?: number; gone?: boolean };
type Job = { busy: string; name: string; action: string; state: string; pct: number; message: string; error: string };
type Upload = { name: string; pct: number; message: string; error: string };
type State = {
  paired: boolean; device: string; server: string; install_root: string; installed: Record<string, Installed>;
  games: GameRow[]; error: string; job: Job; upload: Upload; shortcuts: Record<string, number>; app: boolean;
  agent: boolean; removed: boolean; default_name: string; free_bytes: number;
};

const getState = callable<[], State>("get_state");
const pairDevice = callable<[string, string], { ok: boolean; error?: string }>("pair");
const install = callable<[string], { ok: boolean; error?: string; message?: string }>("install");
const uninstall = callable<[string], { ok: boolean; error?: string }>("uninstall");
const cancelJob = callable<[], boolean>("cancel");
const setShortcut = callable<[string, number], boolean>("set_shortcut");
const forgetShortcut = callable<[string], boolean>("forget_shortcut");
const getCover = callable<[string, string], { data: string; ext: string }>("get_cover");
const getIcon = callable<[string], { path: string }>("get_icon");

// What each shortcut was made from, and whether its artwork is set, kept in Steam's own page storage.
const sigOf = (g: Installed) => `${g.path}|${g.exe}|${g.args}|${g.proton_tool ?? ""}|${g.proton}`;
const store = {
  get: (k: string) => { try { return window.localStorage.getItem("home-games:" + k) ?? ""; } catch { return ""; } },
  set: (k: string, v: string) => { try { window.localStorage.setItem("home-games:" + k, v); } catch { /* ignore */ } },
};

// 2.2: all of Steam's artwork for the shortcut: portrait capsule (0), hero (1), logo (2), wide capsule (3), and the
// shortcut icon (a file the backend saves). Pieces the server does not have are skipped.
const ART_KINDS: [string, number][] = [["capsule", 0], ["hero", 1], ["logo", 2], ["wide", 3]];
async function setArt(id: string, appId: number, rev: number) {
  let any = false;
  for (const [kind, slot] of ART_KINDS) {
    const c = await getCover(id, kind);
    if (!c.data) continue;
    try {
      await SteamClient.Apps.SetCustomArtworkForApp(appId, c.data, c.ext, slot);
      any = true;
    } catch (e) {
      console.error("[home-games] artwork", id, kind, e);
    }
  }
  try {
    const ic = await getIcon(id);
    if (ic.path) { SteamClient.Apps.SetShortcutIcon(appId, ic.path); any = true; }
  } catch (e) {
    console.error("[home-games] icon", id, e);
  }
  if (any) store.set("art:" + id, `${appId}:${rev}`);
  return any;
}

// The server's details changed (Edit on the web page, or Check files brought a new start file): update the shortcut.
async function updateShortcut(appId: number, g: Installed) {
  const exe = exeOf(g);
  const startDir = exe.slice(0, exe.lastIndexOf("/")) || g.path;
  SteamClient.Apps.SetShortcutName(appId, g.name);
  SteamClient.Apps.SetShortcutExe(appId, quote(exe));
  SteamClient.Apps.SetShortcutStartDir(appId, quote(startDir));
  SteamClient.Apps.SetAppLaunchOptions(appId, g.args || "");
  if (g.proton) SteamClient.Apps.SpecifyCompatTool(appId, g.proton_tool || (await pickCompatTool(appId)));
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const quote = (s: string) => `"${s}"`;
const mb = (n: number) => (n >= 10 * 1073741824 ? `${(n / 1073741824).toFixed(1)} GB` : `${Math.round(n / 1048576)} MB`);
const STATE_WORDS: Record<string, string> = { starting: "starting", preparing: "getting it ready on the server", copying: "copying", removing: "removing", done: "done" };

function overview(appId: number): any {
  try {
    return (window as any).appStore?.GetAppOverviewByAppID(appId) ?? null;
  } catch {
    return null;
  }
}

// Proton Experimental first, then the newest numbered Proton. Never "" (current Steam reads it as the default tool).
async function pickCompatTool(appId: number): Promise<string> {
  try {
    const names: string[] = ((await SteamClient.Apps.GetAvailableCompatTools(appId)) ?? []).map((t: any) => t.strToolName);
    if (names.includes("proton_experimental")) return "proton_experimental";
    const numbered = names.filter((n) => /^proton_\d+$/.test(n)).sort((a, b) => parseInt(b.slice(7)) - parseInt(a.slice(7)));
    return numbered[0] ?? names.find((n) => n.toLowerCase().includes("proton")) ?? "proton_experimental";
  } catch {
    return "proton_experimental";
  }
}

async function addShortcut(id: string, g: Installed): Promise<number> {
  const exe = exeOf(g);
  // start in the start file's own folder: many games (Unreal's Binaries/Win64) look for their files beside it
  const startDir = exe.slice(0, exe.lastIndexOf("/")) || g.path;
  const appId: number = await SteamClient.Apps.AddShortcut(g.name, exe, startDir, "");
  if (typeof appId !== "number") throw new Error("Steam did not create the shortcut");
  await sleep(600);
  SteamClient.Apps.SetShortcutName(appId, g.name);
  SteamClient.Apps.SetShortcutExe(appId, quote(exe));
  SteamClient.Apps.SetShortcutStartDir(appId, quote(startDir));
  if (g.args) SteamClient.Apps.SetAppLaunchOptions(appId, g.args);
  if (g.proton) {
    SteamClient.Apps.SpecifyCompatTool(appId, g.proton_tool || (await pickCompatTool(appId)));
    await sleep(200);
  }
  await setShortcut(id, appId);
  store.set("sig:" + id, sigOf(g));
  return appId;
}

function play(appId: number, name: string): boolean {
  const ov = overview(appId);
  if (!ov) {
    toaster.toast({ title: "Armillary", body: `${name} is not in the Steam library yet. Try again in a moment.` });
    return false;
  }
  SteamClient.Apps.RunGame(ov.m_gameid ?? String(appId), "", -1, 100);
  return true;
}

// A shortcut missing at one check may only mean Steam has not loaded its non-Steam games yet (just after boot):
// add one only when it is still missing at the next check.
const missingOnce = new Set<string>();
let reconciling = false;
async function reconcile(s?: State): Promise<void> {
  if (reconciling) return;
  reconciling = true;
  try {
    const st = s ?? (await getState());
    const covers = new Map(st.games.map((g) => [g.id, g.art_rev ?? g.cover_rev ?? 0] as [string, number]));
    for (const [id, g] of Object.entries(st.installed)) {
      const have = st.shortcuts[id];
      if (!wantsShortcut(g)) { // installed without a Steam shortcut: remove one made earlier
        if (have && overview(have)) SteamClient.Apps.RemoveShortcut(have);
        if (have) await forgetShortcut(id);
        continue;
      }
      if (have && overview(have)) {
        missingOnce.delete(id);
        const old = store.get("sig:" + id);
        if (old && old !== sigOf(g) && old.endsWith("|true") && !g.proton) {
          SteamClient.Apps.RemoveShortcut(have); // was a Windows game, now native: make it again without Proton
          await forgetShortcut(id);
          const appId = await addShortcut(id, g);
          if (covers.has(id)) await setArt(id, appId, covers.get(id)!);
          continue;
        }
        if (old !== sigOf(g)) {
          await updateShortcut(have, g);
          store.set("sig:" + id, sigOf(g));
        }
        if (covers.has(id) && store.get("art:" + id) !== `${have}:${covers.get(id)}`) await setArt(id, have, covers.get(id)!);
        continue;
      }
      if (have && !missingOnce.has(id)) {
        missingOnce.add(id);
        continue;
      }
      try {
        const appId = await addShortcut(id, g);
        missingOnce.delete(id);
        if (covers.has(id)) await setArt(id, appId, covers.get(id)!);
        toaster.toast({ title: "Armillary", body: `${g.name} added to your library` });
      } catch (e) {
        console.error("[home-games] add shortcut", id, e);
      }
    }
    for (const [id, appId] of Object.entries(st.shortcuts)) {
      if (st.installed[id]) continue;
      if (overview(appId)) SteamClient.Apps.RemoveShortcut(appId);
      await forgetShortcut(id);
    }
  } finally {
    reconciling = false;
  }
}

function Pairing({ s, setMsg, msg }: { s: State; setMsg: (m: string) => void; msg: string }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  useEffect(() => {
    if (!name) setName(s.default_name || "Legion Go");
  }, [s.default_name]);
  return (
    <PanelSection title={s.removed ? "Pair this device again" : "Pair this device"}>
      <PanelSectionRow>
        <Field description={(s.removed ? "This device was removed from Armillary. " : "") +
          'On the Armillary web page press "Add a device", then type the code here.'} />
      </PanelSectionRow>
      <PanelSectionRow>
        <TextField label="Pairing code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} />
      </PanelSectionRow>
      <PanelSectionRow>
        <TextField label="Device name" value={name} onChange={(e) => setName(e.target.value)} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={async () => {
          setMsg("Pairing...");
          const r = await pairDevice(code, name);
          setMsg(r.ok ? "Paired. Games sent from the web page now arrive here." : r.error ?? "Pairing failed");
        }}>Pair</ButtonItem>
      </PanelSectionRow>
      {msg && <PanelSectionRow><Field description={msg} /></PanelSectionRow>}
    </PanelSection>
  );
}

function Content() {
  const [s, setS] = useState<State | null>(null);
  const [msg, setMsg] = useState("");
  const [find, setFind] = useState("");
  const lastBusy = useRef("");

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const st = await getState();
        if (!alive) return;
        setS(st);
        // a job just finished: bring the Steam shortcuts in step at once
        if (lastBusy.current && !st.job.busy) await reconcile(st);
        lastBusy.current = st.job.busy;
      } catch (e) {
        if (alive) setMsg("The Armillary plugin could not read its state. Try again in a moment.");
      }
    };
    tick();
    const t = setInterval(tick, 2000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);

  if (!s) return <PanelSection><PanelSectionRow>Loading…</PanelSectionRow></PanelSection>;
  if (!s.paired || s.removed) return <Pairing s={s} setMsg={setMsg} msg={msg} />;

  const job = s.job;
  const up = s.upload;
  const f = find.trim().toLowerCase();
  const byId: Record<string, GameRow> = {};
  s.games.forEach((g) => { byId[g.id] = g; });
  const match = (g: GameRow) => !f || g.name.toLowerCase().includes(f);
  // installed games come from this device's own list, so they stay playable when the server is out of reach
  const mine = Object.entries(s.installed).map(([id, i]) => byId[id] ?? { id, name: i.name, unpacked_bytes: 0, proton: i.proton, version: "", gone: !s.error })
    .filter(match).sort((a, b) => a.name.localeCompare(b.name));
  const others = s.games.filter((g) => !s.installed[g.id]).filter(match).sort((a, b) => a.name.localeCompare(b.name));

  const removeOnly = (g: GameRow) => showModal(
    <ConfirmModal strTitle={`Uninstall ${g.name}?`} strDescription="It is no longer on the server. Its files on this device are deleted, including saves kept in the game folder."
      strOKButtonText="Uninstall" bDestructiveWarning={true}
      onOK={async () => { const r = await uninstall(g.id); setMsg(r.ok ? `Removing ${g.name}...` : r.error ?? ""); }} />);
  const more = (g: GameRow) => g.gone ? removeOnly(g) : showModal(
    <ConfirmModal strTitle={g.name} strDescription="Check files copies anything missing or damaged again. Uninstall deletes the game from this device, including saves kept in its folder; it stays on the server."
      strOKButtonText="Check files" strCancelButtonText="Close" strMiddleButtonText="Uninstall"
      onOK={async () => { const r = await install(g.id); setMsg(r.ok ? (r.message || `Checking the files of ${g.name}...`) : r.error ?? ""); }}
      onMiddleButton={() => showModal(
        <ConfirmModal strTitle={`Uninstall ${g.name}?`} strDescription="Its files on this device are deleted, including saves kept in the game folder. It stays on the server."
          strOKButtonText="Uninstall" bDestructiveWarning={true}
          onOK={async () => { const r = await uninstall(g.id); setMsg(r.ok ? `Removing ${g.name}...` : r.error ?? ""); }} />)} />,
  );

  return (
    <>
      {(job.busy || job.error || up.name || up.error || s.error) && (
        <PanelSection title="Now">
          {job.busy && (
            <PanelSectionRow>
              <ProgressBarWithInfo nProgress={job.pct} sOperationText={`${job.name}: ${STATE_WORDS[job.state] ?? job.state}`} description={job.message} />
            </PanelSectionRow>
          )}
          {job.busy && <PanelSectionRow><ButtonItem layout="below" onClick={() => cancelJob()}>Cancel</ButtonItem></PanelSectionRow>}
          {!job.busy && job.error && <PanelSectionRow><Field label="Last job" description={job.error} /></PanelSectionRow>}
          {up.name && (
            <PanelSectionRow>
              <ProgressBarWithInfo nProgress={up.pct} sOperationText={`Sending ${up.name} to the server`} description={up.message} />
            </PanelSectionRow>
          )}
          {!up.name && up.error && <PanelSectionRow><Field label="Last upload" description={up.error} /></PanelSectionRow>}
          {s.error && <PanelSectionRow><Field label="Server" description={s.error} /></PanelSectionRow>}
        </PanelSection>
      )}
      <PanelSection title={s.device || "Armillary"}>
        <PanelSectionRow>
          <TextField label="Find a game" value={find} onChange={(e) => setFind(e.target.value)} />
        </PanelSectionRow>
        {msg && <PanelSectionRow><Field description={msg} /></PanelSectionRow>}
      </PanelSection>
      <PanelSection title="Installed">
        {mine.length === 0 && <PanelSectionRow><Field description={f ? "No installed game matches." : "Nothing installed yet. Pick a game below."} /></PanelSectionRow>}
        {mine.map((g) => {
          const appId = s.shortcuts[g.id];
          return (
            <PanelSectionRow key={g.id}>
              <ButtonItem layout="below" label={g.name}
                description={g.gone ? "No longer on the server" : `${g.unpacked_bytes ? mb(g.unpacked_bytes) : ""}${g.proton ? " · Windows game (Proton)" : ""}`}
                disabled={job.busy === g.id}
                onClick={() => { if (!appId || !play(appId, g.name)) reconcile(); }}>Play</ButtonItem>
              <ButtonItem layout="below" disabled={job.busy === g.id} onClick={() => more(g)}>{g.gone ? "Uninstall" : "Check files or uninstall"}</ButtonItem>
            </PanelSectionRow>
          );
        })}
      </PanelSection>
      <PanelSection title="On the server">
        {others.length === 0 && <PanelSectionRow><Field description={f ? "No game matches." : s.error ? "Cannot list the server's games right now." : s.games.length ? "Every game on the server is installed here." : "No games on the server yet."} /></PanelSectionRow>}
        {others.map((g) => (
          <PanelSectionRow key={g.id}>
            <ButtonItem layout="below" label={g.name}
              description={`${mb(g.unpacked_bytes)}${g.proton ? " · Windows game (Proton)" : ""}${s.free_bytes && g.unpacked_bytes > s.free_bytes ? " · not enough space here" : ""}`}
              disabled={job.busy === g.id || (!!s.free_bytes && g.unpacked_bytes > s.free_bytes)}
              onClick={async () => {
                const r = await install(g.id);
                setMsg(r.ok ? (r.message || `Installing ${g.name}. It appears in your Steam library when it is done.`) : r.error ?? "");
              }}>
              Install
            </ButtonItem>
          </PanelSectionRow>
        ))}
      </PanelSection>
      <PanelSection>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={async () => { await reconcile(); setMsg("Steam library checked."); }}>Check Steam library</ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <Field description={`Installs go to ${s.install_root}${s.free_bytes ? ` (${mb(s.free_bytes)} free)` : ""}.${s.agent ? "" : " Starting the Armillary app..."}`} />
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
  // Keep Steam shortcuts in step with installed games, including installs pushed from the web page.
  setTimeout(() => reconcile().catch(() => undefined), 5000);
  const timer = setInterval(() => reconcile().catch(() => undefined), 30000);
  return {
    name: "Armillary",
    titleView: <div className={staticClasses.Title}>Armillary</div>,
    content: <Content />,
    icon: <ArmillaryIcon />,
    onDismount() {
      clearInterval(timer);
    },
  };
});
