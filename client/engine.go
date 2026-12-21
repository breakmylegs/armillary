// Install engine (2.0, 20 Dec 2026): installs from the server or straight from another device (device-to-device), in
// stages the web page, the window and the Decky panel all show: unpack on the server (or wait for the other device),
// download (bytes, speed, time left), check files, then the Steam library, a desktop shortcut and a menu entry as the
// person chose. Pause keeps everything (installs carry on file by file, also after a restart or power cut); cancel
// removes what an unfinished install copied. The serving side of device-to-device copies is here too.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var errPaused = errors.New("paused")
var pauseReq atomic.Bool // set by a pause from the web page, the window or the panel

func stopErr() error {
	if cancelReq.Load() {
		return errCancelled
	}
	if pauseReq.Load() {
		return errPaused
	}
	return nil
}

// Options are the install choices (from the web page's install dialog, the window or the panel).
type Options struct {
	Location   string   `json:"location"`
	Steam      bool     `json:"steam"`
	Proton     bool     `json:"proton"`
	Desktop    bool     `json:"desktop"`
	Menu       bool     `json:"menu"`
	Saves      bool     `json:"saves"`
	SaveDirs   []string `json:"save_dirs"`
	ProtonTool string   `json:"proton_tool"`
}

func defaultOptions() Options {
	return Options{Steam: true, Proton: true, Desktop: runtime.GOOS != "linux", Menu: true, ProtonTool: "proton_experimental"}
}

// ---------- stages and progress ----------

type Stage struct {
	ID       string   `json:"id"`
	Label    string   `json:"label"`
	State    string   `json:"state"` // pending, active, done, skipped, failed
	Detail   string   `json:"detail"`
	Progress *float64 `json:"progress"`
}

type Tracker struct {
	c                     *Config
	job, key              int64
	id, name              string
	mu                    sync.Mutex
	stages                []Stage
	bytesDone, bytesTotal int64
	speed                 float64
	samples               []sample
	lastPost              time.Time
}

type sample struct {
	t time.Time
	n int64
}

func newTracker(c *Config, job, key int64, id, name string, stages ...[2]string) *Tracker {
	t := &Tracker{c: c, job: job, key: key, id: id, name: name}
	for _, s := range stages {
		t.stages = append(t.stages, Stage{ID: s[0], Label: s[1], State: "pending"})
	}
	return t
}

func (t *Tracker) set(id, state, detail string, prog *float64) {
	t.mu.Lock()
	for i := range t.stages {
		if t.stages[i].ID == id {
			t.stages[i].State, t.stages[i].Detail, t.stages[i].Progress = state, detail, prog
		}
	}
	t.mu.Unlock()
	t.post(true)
}

func fp(f float64) *float64 { return &f }

// bytes records download progress; speed is measured over the last 5 seconds.
func (t *Tracker) bytes(done, total int64) {
	t.mu.Lock()
	now := time.Now()
	t.bytesDone, t.bytesTotal = done, total
	t.samples = append(t.samples, sample{now, done})
	for len(t.samples) > 2 && now.Sub(t.samples[0].t) > 5*time.Second {
		t.samples = t.samples[1:]
	}
	if s := t.samples[0]; now.Sub(s.t) > 500*time.Millisecond {
		t.speed = float64(done-s.n) / now.Sub(s.t).Seconds()
	}
	t.mu.Unlock()
	t.post(false)
}

func (t *Tracker) overall() float64 {
	n, sum := 0.0, 0.0
	for _, s := range t.stages {
		if s.State == "skipped" {
			continue
		}
		n++
		switch {
		case s.State == "done":
			sum++
		case s.Progress != nil:
			sum += *s.Progress
		}
	}
	if n == 0 {
		return 0
	}
	return sum / n
}

func (t *Tracker) post(force bool) {
	t.mu.Lock()
	if !force && time.Since(t.lastPost) < 2*time.Second {
		t.mu.Unlock()
		return
	}
	t.lastPost = time.Now()
	stages := append([]Stage(nil), t.stages...)
	done, total, speed := t.bytesDone, t.bytesTotal, t.speed
	frac := t.overall()
	t.mu.Unlock()
	var eta any
	if speed > 1 && total > done {
		eta = float64(total-done) / speed
	}
	msg := ""
	for _, s := range stages {
		if s.State == "active" {
			msg = s.Label
			if s.Detail != "" {
				msg += ": " + s.Detail
			}
		}
	}
	status.Lock()
	if t.key == 0 || status.BusyKey == t.key || status.Busy == "" {
		status.Busy, status.BusyKey, status.BusyName, status.State, status.Fraction, status.Message = t.id, t.key, t.name, "working", frac, msg
		status.BusyJob, status.Stages, status.Speed, status.ETA, status.BytesDone, status.BytesTotal = t.job, stages, speed, eta, done, total
	}
	status.Unlock()
	if t.job <= 0 {
		return
	}
	var r struct{ State string }
	if t.c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", t.job), map[string]any{"state": "running", "progress": frac, "message": msg,
		"bytes_done": done, "bytes_total": total, "speed": speed, "eta": eta, "stages": stages}, &r) == nil {
		switch r.State {
		case "cancelled":
			cancelReq.Store(true)
		case "paused":
			pauseReq.Store(true)
		}
	}
}

func (t *Tracker) failActive(err error) {
	t.mu.Lock()
	for i := range t.stages {
		if t.stages[i].State == "active" {
			t.stages[i].State, t.stages[i].Detail = "failed", err.Error()
		}
	}
	t.mu.Unlock()
}

// ---------- sources ----------

type source interface {
	prepare(t *Tracker) error
	list() (Game, []FileEntry, int64, error)
	fileURL(path string) string
	headers(r *http.Request)
}

type serverSource struct {
	c  *Config
	id string
}

func (s serverSource) prepare(t *Tracker) error {
	t.set("unpack", "active", "getting the game ready on the server", fp(0))
	var st struct {
		State    string
		Progress float64
		Message  string
	}
	if err := s.c.req("POST", "/api/agent/games/"+url.PathEscape(s.id)+"/prepare", map[string]any{}, &st); err != nil {
		return err
	}
	for st.State == "preparing" {
		if err := stopErr(); err != nil {
			return err
		}
		t.set("unpack", "active", fmt.Sprintf("%.0f%%", st.Progress*100), fp(st.Progress))
		time.Sleep(2 * time.Second)
		if err := s.c.req("GET", "/api/agent/games/"+url.PathEscape(s.id)+"/status", nil, &st); err != nil {
			return err
		}
	}
	if st.State != "ready" {
		if st.Message == "" {
			st.Message = st.State
		}
		return fmt.Errorf("the server could not get the game ready: %s", st.Message)
	}
	t.set("unpack", "done", "", fp(1))
	return nil
}

func (s serverSource) list() (Game, []FileEntry, int64, error) {
	var fl struct {
		Game  Game
		Files []FileEntry
		Total int64
	}
	err := s.c.req("GET", "/api/agent/games/"+url.PathEscape(s.id)+"/files", nil, &fl)
	return fl.Game, fl.Files, fl.Total, err
}

func (s serverSource) fileURL(p string) string {
	return strings.TrimRight(s.c.server(), "/") + "/api/agent/games/" + url.PathEscape(s.id) + "/files/" + escapePath(p)
}

func (s serverSource) headers(r *http.Request) { r.Header.Set("Authorization", "Bearer "+s.c.tok()) }

type p2pSource struct {
	c        *Config
	job      int64
	info     P2PInfo
	base, tk string
}

type P2PInfo struct {
	SourceDevice string  `json:"source_device"`
	Key          string  `json:"key"`
	Name         string  `json:"name"`
	Exe          string  `json:"exe"`
	Args         string  `json:"args"`
	Proton       bool    `json:"proton"`
	Bytes        int64   `json:"bytes"`
	Token        string  `json:"token"`
	Options      Options `json:"options"`
	Kind         string  `json:"kind"`
	System       string  `json:"system"`
	Emulator     string  `json:"emulator"`
}

func (s *p2pSource) prepare(t *Tracker) error {
	t.set("wait", "active", "waiting for the other device", nil)
	for i := 0; ; i++ {
		if err := stopErr(); err != nil {
			return err
		}
		var r struct {
			Ready  bool   `json:"ready"`
			URL    string `json:"url"`
			Token  string `json:"token"`
			Reason string `json:"reason"`
			State  string `json:"state"`
		}
		if err := s.c.req("GET", fmt.Sprintf("/api/agent/p2p/%d", s.job), nil, &r); err != nil {
			return err
		}
		if r.State == "cancelled" {
			return errCancelled
		}
		if r.State == "paused" {
			return errPaused
		}
		if r.Ready {
			s.base, s.tk = r.URL, r.Token
			t.set("wait", "done", "", nil)
			return nil
		}
		t.set("wait", "active", r.Reason, nil)
		time.Sleep(5 * time.Second)
	}
}

func (s *p2pSource) list() (Game, []FileEntry, int64, error) {
	var fl struct {
		Files []FileEntry
		Total int64
	}
	r, _ := http.NewRequest("GET", s.base+"/p2p/files", nil)
	s.headers(r)
	resp, err := (&http.Client{Timeout: 2 * time.Minute}).Do(r)
	if err != nil {
		return Game{}, nil, 0, fmt.Errorf("cannot reach the other device: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return Game{}, nil, 0, fmt.Errorf("the other device answered %s", resp.Status)
	}
	err = json.NewDecoder(resp.Body).Decode(&fl)
	return Game{Name: s.info.Name, Exe: s.info.Exe, Args: s.info.Args, Proton: s.info.Proton, Kind: s.info.Kind, System: s.info.System,
		Emulator: s.info.Emulator}, fl.Files, fl.Total, err
}

func (s *p2pSource) fileURL(p string) string { return s.base + "/p2p/file/" + escapePath(p) }
func (s *p2pSource) headers(r *http.Request) { r.Header.Set("X-HG-P2P", s.tk) }

// ---------- the install ----------

func inSaveDir(p string, dirs []string) bool {
	for _, d := range dirs {
		d = strings.TrimSuffix(d, "/")
		if d != "" && (p == d || strings.HasPrefix(p, d+"/")) {
			return true
		}
	}
	return false
}

// installFrom copies a game in stages. The caller holds workMu.
func (c *Config) installFrom(src source, id string, o Options, t *Tracker) error {
	defer forgetUnfinished()
	if c.tok() == "" {
		return errors.New("this device is not paired yet")
	}
	if err := src.prepare(t); err != nil {
		return err
	}
	g, files, total, err := src.list()
	if err != nil {
		return err
	}
	root := c.root()
	if o.Location != "" {
		root = o.Location
	}
	rom := g.Kind == "rom"
	if rom { // an emulated game goes into EmuDeck's folder for its system (the one on the chosen drive, if there is one)
		ers := emuRoots()
		if len(ers) == 0 {
			return errors.New("this is an emulated game and this device has no EmuDeck (Emulation/roms) folder")
		}
		er := ers[0]
		for _, e := range ers {
			if o.Location != "" && strings.HasPrefix(o.Location, filepath.Dir(e)) {
				er = e
			}
		}
		if g.System == "" || strings.ContainsAny(g.System, `/\.`) {
			return errors.New("the game has no emulator system recorded: tell the admin")
		}
		root = filepath.Join(er, "roms", g.System)
	}
	base := filepath.Join(root, safeName(g.Name))
	dir := ""
	if old, ok := c.getInstalled(id); ok && old.Path != "" {
		dir = old.Path // check the files of the existing install
	} else {
		for _, cand := range []string{base, base + " (Home Games)", base + " (Home Games 2)"} {
			m := readMarker(cand)
			if _, err := os.Stat(cand); os.IsNotExist(err) || (m != nil && m.ID == id) {
				dir = cand
				break
			}
		}
		if dir == "" {
			return fmt.Errorf("the folders for %s in %s are used by other files; choose another install location", g.Name, root)
		}
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	if m := readMarker(dir); m == nil || !m.done() {
		f := false
		mb0, _ := json.MarshalIndent(map[string]any{"id": id, "name": g.Name, "complete": &f, "server": c.server()}, "", "  ")
		_ = os.WriteFile(filepath.Join(dir, marker), mb0, 0o644)
	}
	// bundled save games: left out unless chosen; when chosen, saves already on this device are never overwritten
	var want []FileEntry
	for _, f := range files {
		if inSaveDir(f.Path, o.SaveDirs) {
			if !o.Saves {
				continue
			}
			if _, err := os.Stat(filepath.Join(dir, filepath.FromSlash(f.Path))); err == nil {
				continue
			}
		}
		want = append(want, f)
	}
	var wantTotal, need int64
	for _, f := range want {
		wantTotal += f.Size
		if fi, err := os.Stat(filepath.Join(dir, filepath.FromSlash(f.Path))); err != nil || fi.Size() != f.Size {
			need += f.Size
		}
	}
	_ = total
	if free := freeBytes(dir); free > 0 && need > free-(512<<20) {
		return fmt.Errorf("not enough space in %s: %s needs %d MB more, %d MB free", root, g.Name, need>>20, free>>20)
	}
	// download
	t.set("download", "active", "", fp(0))
	var done int64
	for i, f := range want {
		if err := stopErr(); err != nil {
			return err
		}
		rel := filepath.FromSlash(f.Path)
		if strings.Contains(f.Path, "..") || filepath.IsAbs(rel) {
			return fmt.Errorf("refusing unsafe path %q", f.Path)
		}
		dst := filepath.Join(dir, rel)
		if fi, err := os.Stat(dst); err == nil && fi.Size() == f.Size {
			done += f.Size
			t.bytes(done, wantTotal)
			continue
		}
		onBytes := func(n int64) {
			t.bytes(done+n, wantTotal)
			t.mu.Lock()
			for k := range t.stages {
				if t.stages[k].ID == "download" {
					t.stages[k].Progress = fp(float64(done+n) / float64(max64(wantTotal, 1)))
					t.stages[k].Detail = fmt.Sprintf("file %d of %d", i+1, len(want))
				}
			}
			t.mu.Unlock()
		}
		err := c.fetchURL(src, f, dst, onBytes)
		if err != nil && strings.Contains(err.Error(), "404") {
			if _, ok := src.(serverSource); ok { // the server's unpacked copy expired during a long install: unpack again
				if perr := src.prepare(t); perr == nil {
					t.set("download", "active", "", fp(float64(done)/float64(max64(wantTotal, 1))))
					err = c.fetchURL(src, f, dst, onBytes)
				}
			}
		}
		if err != nil {
			if errors.Is(err, errCancelled) || errors.Is(err, errPaused) {
				return err
			}
			return fmt.Errorf("%s: %w", f.Path, err)
		}
		if runtime.GOOS != "windows" && f.Mode&0o111 != 0 {
			_ = os.Chmod(dst, os.FileMode(f.Mode))
		}
		done += f.Size
	}
	t.set("download", "done", "", fp(1))
	// check files
	t.set("verify", "active", "", fp(0))
	for i, f := range want {
		fi, err := os.Stat(filepath.Join(dir, filepath.FromSlash(f.Path)))
		if err != nil || fi.Size() != f.Size {
			return fmt.Errorf("%s is missing or the wrong size after the copy: check files again", f.Path)
		}
		if i%200 == 0 {
			t.set("verify", "active", fmt.Sprintf("%d of %d files", i, len(want)), fp(float64(i)/float64(max(len(want), 1))))
		}
	}
	if _, err := os.Stat(filepath.Join(dir, filepath.FromSlash(g.Exe))); err != nil {
		return fmt.Errorf("the start file %s is not in the game: tell the admin", g.Exe)
	}
	t.set("verify", "done", fmt.Sprintf("%d files", len(want)), fp(1))
	// only files an earlier install put here and the game no longer has are removed; saves are never touched
	keep := map[string]bool{}
	for _, f := range files {
		keep[f.Path] = true
	}
	for old := range readManifest(dir) {
		if !keep[old] && !strings.Contains(old, "..") && !inSaveDir(old, o.SaveDirs) {
			_ = os.Remove(filepath.Join(dir, filepath.FromSlash(old)))
		}
	}
	list := make([]string, 0, len(files))
	for _, f := range want {
		list = append(list, f.Path)
	}
	lb, _ := json.Marshal(list)
	_ = os.WriteFile(filepath.Join(dir, manifestName), lb, 0o644)
	tool := ""
	if g.Proton && o.Proton {
		tool = o.ProtonTool
		if tool == "" {
			tool = "proton_experimental"
		}
	}
	steamWanted := o.Steam
	in := Installed{Name: g.Name, Path: dir, Exe: g.Exe, Args: g.Args, Proton: g.Proton, Installed: time.Now().Format(time.RFC3339),
		Steam: &steamWanted, ProtonTool: tool}
	if rom { // the shortcut runs this device's launcher with the ROM; without the launcher, EmulationStation still finds the ROM
		in.Proton, in.ProtonTool, in.Kind, in.System = false, "", "rom", g.System
		launcher := emuLauncher(g.Emulator)
		romPath := filepath.Join(dir, filepath.FromSlash(g.Exe))
		args := g.Args
		if args == "" {
			args = `"{rom}"`
		}
		if launcher == "" {
			steamWanted = false
		} else {
			in.Exe, in.Args = launcher, strings.ReplaceAll(args, "{rom}", romPath)
		}
		o.Desktop, o.Menu = false, false
	}
	old, had := c.getInstalled(id)
	if had && old.Menu != "" {
		_ = os.Remove(old.Menu)
	}
	if had && old.Desktop != "" {
		_ = os.Remove(old.Desktop)
	}
	// desktop shortcut and menu entry
	if o.Desktop {
		t.set("desktop", "active", "", nil)
		if p := addDesktopEntry(id, in); p != "" {
			in.Desktop = p
			t.set("desktop", "done", p, nil)
		} else {
			t.set("desktop", "skipped", "no desktop folder on this device", nil)
		}
	} else {
		t.set("desktop", "skipped", "not chosen", nil)
	}
	if o.Menu {
		t.set("menu", "active", "", nil)
		if p := addMenuEntry(id, in); p != "" {
			in.Menu = p
			t.set("menu", "done", "", nil)
		} else {
			t.set("menu", "skipped", "not available on this device", nil)
		}
	} else {
		t.set("menu", "skipped", "not chosen", nil)
	}
	mb, _ := json.MarshalIndent(map[string]any{"id": id, "name": in.Name, "exe": in.Exe, "args": in.Args, "proton": in.Proton,
		"installed": in.Installed, "server": c.server(), "complete": true}, "", "  ")
	_ = os.WriteFile(filepath.Join(dir, marker), mb, 0o644)
	stMu.Lock()
	c.Installed[id] = in
	stMu.Unlock()
	if err := c.save(); err != nil {
		return err
	}
	c.reportInstalled()
	// the Steam library: the Decky plugin adds the shortcut (with the Proton tool) and tells the agent
	switch {
	case rom && !steamWanted:
		t.set("steam", "skipped", "this device has no "+g.Emulator+" launcher: the game is in EmulationStation", nil)
	case !o.Steam:
		t.set("steam", "skipped", "not chosen", nil)
	case !hasDecky():
		t.set("steam", "skipped", "no Steam with the Decky plugin on this device", nil)
	default:
		t.set("steam", "active", "the Decky plugin adds it", nil)
		if waitSteam(id, 75*time.Second) {
			t.set("steam", "done", "", nil)
		} else {
			t.set("steam", "skipped", "added when Steam next runs in Gaming Mode", nil)
		}
	}
	return nil
}

// steamDone is signalled by the Decky plugin (through the window API) when it has made a game's shortcut.
var steamMu sync.Mutex
var steamDone = map[string]chan struct{}{}

func steamChan(id string) chan struct{} {
	steamMu.Lock()
	defer steamMu.Unlock()
	ch, ok := steamDone[id]
	if !ok {
		ch = make(chan struct{}, 1)
		steamDone[id] = ch
	}
	return ch
}

func signalSteam(id string) {
	select {
	case steamChan(id) <- struct{}{}:
	default:
	}
}

func waitSteam(id string, d time.Duration) bool {
	select {
	case <-steamChan(id):
		return true
	case <-time.After(d):
		return false
	}
}

func hasDecky() bool {
	h, _ := os.UserHomeDir()
	_, err := os.Stat(filepath.Join(h, "homebrew", "plugins", "Home Games"))
	return err == nil
}

func hasSteam() bool {
	h, _ := os.UserHomeDir()
	for _, p := range []string{filepath.Join(h, ".steam", "steam"), filepath.Join(h, ".local", "share", "Steam"),
		filepath.Join(h, "Library", "Application Support", "Steam"), filepath.Join(os.Getenv("ProgramFiles(x86)"), "Steam", "steam.exe")} {
		if _, err := os.Stat(p); err == nil && p != "" {
			return true
		}
	}
	return false
}

// fetchURL downloads one file with resume from any source (<dst>.part grows across tries).
func (c *Config) fetchURL(src source, f FileEntry, dst string, onBytes func(int64)) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	part := dst + ".part"
	for attempt := 1; attempt <= 6; attempt++ {
		var have int64
		if fi, err := os.Stat(part); err == nil {
			have = fi.Size()
		}
		if have > f.Size {
			_ = os.Remove(part)
			have = 0
		}
		if have < f.Size || f.Size == 0 {
			if err := c.fetchPart(src, f.Path, part, have, onBytes); err != nil {
				if errors.Is(err, errCancelled) || errors.Is(err, errPaused) || strings.Contains(err.Error(), "404") || attempt == 6 {
					return err
				}
				time.Sleep(time.Duration(attempt*3) * time.Second) // Wi-Fi drops, sleep: try again from where it stopped
				continue
			}
		}
		if fi, err := os.Stat(part); err == nil && fi.Size() == f.Size {
			return os.Rename(part, dst)
		}
	}
	return errors.New("size mismatch after download")
}

func (c *Config) fetchPart(src source, rel, part string, from int64, onBytes func(int64)) error {
	r, _ := http.NewRequest("GET", src.fileURL(rel), nil)
	src.headers(r)
	r.Header.Set("User-Agent", "homegames/"+version+" ("+runtime.GOOS+")")
	if from > 0 {
		r.Header.Set("Range", fmt.Sprintf("bytes=%d-", from))
	}
	resp, err := (&http.Client{}).Do(r)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	flag := os.O_CREATE | os.O_WRONLY
	switch resp.StatusCode {
	case 206:
		flag |= os.O_APPEND
	case 200:
		flag |= os.O_TRUNC
		from = 0
	default:
		return fmt.Errorf("answered %s", resp.Status)
	}
	out, err := os.OpenFile(part, flag, 0o644)
	if err != nil {
		return err
	}
	defer out.Close()
	buf := make([]byte, 1<<20)
	n := from
	for {
		if err := stopErr(); err != nil {
			return err
		}
		k, rerr := resp.Body.Read(buf)
		if k > 0 {
			if _, werr := out.Write(buf[:k]); werr != nil {
				return werr
			}
			n += int64(k)
			onBytes(n)
		}
		if rerr == io.EOF {
			return nil
		}
		if rerr != nil {
			return rerr
		}
	}
}

// ---------- running install, uninstall and device-to-device jobs ----------

func installStages(p2p bool) [][2]string {
	first := [2]string{"unpack", "Unpacking on the server"}
	if p2p {
		first = [2]string{"wait", "Waiting for the other device"}
	}
	menu := "App menu"
	if runtime.GOOS == "windows" {
		menu = "Start menu"
	}
	return [][2]string{first, {"download", "Downloading"}, {"verify", "Checking files"}, {"steam", "Adding to the Steam library"},
		{"desktop", "Desktop shortcut"}, {"menu", menu}}
}

// runInstallJob runs an install, an uninstall or a device-to-device copy with stages, pause and cancel.
func (c *Config) runInstallJob(key, jobID int64, action, id string, o Options, p2p *P2PInfo) {
	name := c.gameName(id)
	if p2p != nil {
		name = p2p.Name
	}
	workMu.Lock() // wait our turn; only then does this job own the status
	cancelReq.Store(false)
	pauseReq.Store(false)
	_, wasInstalled := c.getInstalled(id)
	var err error
	var t *Tracker
	switch action {
	case "install":
		t = newTracker(c, jobID, key, id, name, installStages(false)...)
		err = c.installFrom(serverSource{c, id}, id, o, t)
	case "p2p":
		t = newTracker(c, jobID, key, id, name, installStages(true)...)
		err = c.installFrom(&p2pSource{c: c, job: jobID, info: *p2p}, id, p2p.Options, t)
	case "uninstall":
		t = newTracker(c, jobID, key, id, name, [2]string{"remove", "Removing the game"})
		t.set("remove", "active", "", nil)
		err = c.uninstallLocked(id)
		if err == nil {
			t.set("remove", "done", "", nil)
		}
	default:
		err = fmt.Errorf("unknown action %s", action)
	}
	// cancel: an install that was never complete leaves nothing behind
	if errors.Is(err, errCancelled) && (action == "install" || action == "p2p") && !wasInstalled {
		for _, u := range c.unfinished() {
			if u["id"] == id {
				_ = c.removeUnfinished(u["path"].(string))
			}
		}
	}
	workMu.Unlock()
	finish(key, err)
	status.Lock()
	if status.BusyKey == key {
		status.Busy, status.BusyKey, status.BusyName, status.BusyJob, status.Stages = "", 0, "", 0, nil
	}
	switch {
	case err == nil:
		status.LastErr = ""
	case errors.Is(err, errCancelled):
		status.LastErr = name + ": cancelled"
	case errors.Is(err, errPaused):
		status.LastErr = name + ": paused"
	default:
		status.LastErr = name + ": " + err.Error()
	}
	status.Unlock()
	if jobID <= 0 {
		return
	}
	if errors.Is(err, errPaused) {
		return // the server already shows it paused; resume puts it back in the queue
	}
	st, msg := "done", ""
	if err != nil {
		st, msg = "failed", err.Error()
		if errors.Is(err, errCancelled) {
			st, msg = "cancelled", "cancelled; what was copied is removed"
		}
		if t != nil {
			t.failActive(err)
		}
	}
	var stages []Stage
	if t != nil {
		t.mu.Lock()
		stages = append([]Stage(nil), t.stages...)
		t.mu.Unlock()
	}
	_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": st, "progress": 1, "message": msg, "stages": stages}, nil)
}

// ---------- the serving side of a device-to-device copy ----------

type serving struct {
	folder string
	until  time.Time
	only   []string // an emulated game loose in its system folder: only these files may be fetched
}

var p2pMu sync.Mutex
var p2pTokens = map[string]serving{}
var p2pPort int

const p2pFirstPort = 47631

func p2pListener() (int, error) {
	p2pMu.Lock()
	defer p2pMu.Unlock()
	if p2pPort != 0 {
		return p2pPort, nil
	}
	for port := p2pFirstPort; port < p2pFirstPort+10; port++ {
		ln, err := net.Listen("tcp", fmt.Sprintf(":%d", port))
		if err != nil {
			continue
		}
		mux := http.NewServeMux()
		mux.HandleFunc("/p2p/files", p2pFiles)
		mux.HandleFunc("/p2p/file/", p2pFile)
		go func() { _ = http.Serve(ln, mux) }()
		p2pPort = port
		return port, nil
	}
	return 0, errors.New("no free port for device-to-device copies")
}

func p2pFolder(r *http.Request) (string, []string, bool) {
	p2pMu.Lock()
	defer p2pMu.Unlock()
	s, ok := p2pTokens[r.Header.Get("X-HG-P2P")]
	if !ok || time.Now().After(s.until) {
		return "", nil, false
	}
	return s.folder, s.only, true
}

func p2pFiles(w http.ResponseWriter, r *http.Request) {
	dir, only, ok := p2pFolder(r)
	if !ok {
		http.Error(w, "unknown or expired token", 403)
		return
	}
	files, total, err := listOnly(dir, only)
	if err != nil {
		http.Error(w, "cannot read the game folder", 500)
		return
	}
	out := make([]FileEntry, 0, len(files))
	for _, f := range files {
		out = append(out, FileEntry{Path: f.rel, Size: f.info.Size(), Mode: int(f.info.Mode().Perm())})
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(map[string]any{"files": out, "total": total})
}

func p2pFile(w http.ResponseWriter, r *http.Request) {
	dir, only, ok := p2pFolder(r)
	if !ok {
		http.Error(w, "unknown or expired token", 403)
		return
	}
	rel, err := url.PathUnescape(strings.TrimPrefix(r.URL.EscapedPath(), "/p2p/file/"))
	if err != nil || strings.Contains(rel, "..") {
		http.Error(w, "bad path", 400)
		return
	}
	if len(only) > 0 {
		allowed := false
		for _, o := range only {
			allowed = allowed || o == rel
		}
		if !allowed {
			http.Error(w, "not part of this game", 403)
			return
		}
	}
	p := filepath.Join(dir, filepath.FromSlash(rel))
	root, _ := filepath.Abs(dir)
	abs, _ := filepath.Abs(p)
	if !strings.HasPrefix(abs, root+string(os.PathSeparator)) {
		http.Error(w, "bad path", 400)
		return
	}
	f, err := os.Open(abs)
	if err != nil {
		http.Error(w, "no such file", 404)
		return
	}
	defer f.Close()
	fi, _ := f.Stat()
	http.ServeContent(w, r, "", fi.ModTime(), f) // handles Range, so a copy resumes where it stopped
}

// serveJob makes a game folder available to one other device for one copy, then stops.
func (c *Config) serveJob(jobID int64, folder, token string, only []string) {
	port, err := p2pListener()
	if err != nil {
		_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": "failed", "message": err.Error()}, nil)
		return
	}
	if fi, err := os.Stat(folder); err != nil || !fi.IsDir() {
		_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": "failed", "message": "the game folder is no longer on this device"}, nil)
		return
	}
	p2pMu.Lock()
	p2pTokens[token] = serving{folder, time.Now().Add(12 * time.Hour), only}
	p2pMu.Unlock()
	_ = c.req("POST", fmt.Sprintf("/api/agent/serve/%d", jobID), map[string]any{"port": port, "state": "running"}, nil)
	for i := 0; i < 12*60*4; i++ { // until the copy ends (checked every 15 s), at most 12 hours
		time.Sleep(15 * time.Second)
		var r struct{ State string }
		if c.req("GET", fmt.Sprintf("/api/agent/job/%d", jobID), nil, &r) == nil && r.State != "running" && r.State != "sent" && r.State != "queued" {
			break
		}
	}
	p2pMu.Lock()
	delete(p2pTokens, token)
	p2pMu.Unlock()
}
