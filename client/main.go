// Armillary client (19 Dec 2026: the native Linux and Windows app for the Armillary server.
//
//	homegames                       open the app window (a local page in the browser) and run the agent
//	homegames agent                 run the agent only (autostart): check in, take pushed jobs
//	homegames pair <code> [name]    register this device with a pairing code from the web page
//	homegames list [--json]         games on the server and what is installed here
//	homegames status [--json]       what the agent is doing now
//	homegames install <id>          install a game, or check its files (copies only what is missing or wrong)
//	homegames uninstall <id>        remove an installed game
//	homegames launch <id>           start an installed game (Windows games on Linux run through umu-launcher)
//	homegames autostart on|off|status  start the agent at sign-in (systemd user service on Linux, Run key on Windows)
//	homegames config [key value]    show or set server, install_root
//	homegames scan [--json]         list the games on this device outside Steam (what "Bring to server" offers)
//	homegames scan --add <folder> [--exe <file>] [--name <name>] | --remove <folder>
//
// When the agent runs, the command line and the Decky plugin hand their work to it (one worker per device), through
// its local window API with the key it keeps in ui.key (0600). Standard library only. The device token lives in the
// config file (0600) and is never printed or logged.
package main

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

var version = "2.3.0" // a var so a test build can set it with -ldflags "-X main.version=..."
var defaultServer = "" // set at build time: go build -ldflags "-X main.defaultServer=https://games.example.org"
const uiAddr = "127.0.0.1:47630"
const marker = ".homegames.json"
const manifestName = ".homegames-files.json"

// ---------- config ----------

type Installed struct {
	Name      string `json:"name"`
	Path      string `json:"path"`
	Exe       string `json:"exe"`
	Args      string `json:"args"`
	Proton    bool   `json:"proton"`
	Installed  string `json:"installed"`
	Menu       string `json:"menu,omitempty"`    // the menu entry made for it (Windows .lnk or Linux .desktop)
	Desktop    string `json:"desktop,omitempty"` // the desktop shortcut made for it
	Steam      *bool  `json:"steam,omitempty"`   // add it to the Steam library (nil: yes, as before 2.0)
	ProtonTool string `json:"proton_tool,omitempty"`
	Kind       string `json:"kind,omitempty"`   // "rom": Exe is this device's launcher (absolute) and Args holds the ROM path
	System     string `json:"system,omitempty"`
}

type ManualFolder struct {
	Folder string `json:"folder"`
	Exe    string `json:"exe"`
	Name   string `json:"name"`
}

type Config struct {
	Server        string               `json:"server"`
	DeviceID      string               `json:"device_id"`
	DeviceName    string               `json:"device_name"`
	Token         string               `json:"token"`
	InstallRoot   string               `json:"install_root"`
	Installed     map[string]Installed `json:"installed"`
	ManualFolders []ManualFolder       `json:"manual_folders,omitempty"`
}

var cfgMu sync.Mutex   // the config file
var stMu sync.RWMutex  // the in-memory config: Installed, ManualFolders, Token, InstallRoot (N1: a map read while written kills Go)

func (c *Config) tok() string {
	stMu.RLock()
	defer stMu.RUnlock()
	return c.Token
}

func (c *Config) server() string {
	stMu.RLock()
	defer stMu.RUnlock()
	return c.Server
}

func (c *Config) device() string {
	stMu.RLock()
	defer stMu.RUnlock()
	return c.DeviceName
}

func (c *Config) root() string {
	stMu.RLock()
	defer stMu.RUnlock()
	return c.InstallRoot
}

func (c *Config) installedCopy() map[string]Installed {
	stMu.RLock()
	defer stMu.RUnlock()
	m := make(map[string]Installed, len(c.Installed))
	for k, v := range c.Installed {
		m[k] = v
	}
	return m
}

func (c *Config) getInstalled(id string) (Installed, bool) {
	stMu.RLock()
	defer stMu.RUnlock()
	in, ok := c.Installed[id]
	return in, ok
}

func (c *Config) manualCopy() []ManualFolder {
	stMu.RLock()
	defer stMu.RUnlock()
	return append([]ManualFolder(nil), c.ManualFolders...)
}

func cfgDir() string {
	d, err := os.UserConfigDir()
	if err != nil {
		d = "."
	}
	return filepath.Join(d, "homegames")
}

func cfgPath() string { return filepath.Join(cfgDir(), "config.json") }
func keyPath() string { return filepath.Join(cfgDir(), "ui.key") }

func loadConfig() *Config {
	c := &Config{Server: defaultServer, Installed: map[string]Installed{}}
	if b, err := os.ReadFile(cfgPath()); err == nil {
		_ = json.Unmarshal(b, c)
	}
	if c.Installed == nil {
		c.Installed = map[string]Installed{}
	}
	if c.InstallRoot == "" {
		h, _ := os.UserHomeDir()
		c.InstallRoot = filepath.Join(h, "Games", "HomeGames")
	}
	if c.Server == "" {
		c.Server = defaultServer
	}
	return c
}

func (c *Config) save() error {
	cfgMu.Lock()
	defer cfgMu.Unlock()
	p := cfgPath()
	if err := os.MkdirAll(filepath.Dir(p), 0o700); err != nil {
		return err
	}
	stMu.RLock()
	b, _ := json.MarshalIndent(c, "", "  ")
	stMu.RUnlock()
	tmp := p + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, p)
}

func defaultName() string {
	if runtime.GOOS == "linux" {
		ver, _ := os.ReadFile("/sys/class/dmi/id/product_version")
		v := strings.TrimSpace(string(ver))
		if strings.Contains(strings.ToLower(v), "legion go") {
			if strings.Contains(strings.ToLower(v), "go 2") || strings.Contains(v, "8AHP2") {
				return "Legion Go 2"
			}
			return "Legion Go"
		}
	}
	if runtime.GOOS == "windows" {
		if u, err := user.Current(); err == nil {
			n := u.Username
			if i := strings.LastIndex(n, `\`); i >= 0 {
				n = n[i+1:]
			}
			if n != "" {
				return n + "'s PC"
			}
		}
	}
	h, _ := os.Hostname()
	return h
}

// freeAt is the free space where path is, or where its nearest existing parent is.
func freeAt(path string) int64 {
	p := path
	for i := 0; i < 20; i++ {
		if _, err := os.Stat(p); err == nil {
			return freeBytes(p)
		}
		np := filepath.Dir(p)
		if np == p {
			break
		}
		p = np
	}
	return 0
}

// ---------- server API ----------

type Game struct {
	ID            string `json:"id"`
	Name          string `json:"name"`
	Exe           string `json:"exe"`
	Args          string `json:"args"`
	Proton        bool   `json:"proton"`
	Version       string `json:"version"`
	UnpackedBytes int64  `json:"unpacked_bytes"`
	ArchiveBytes  int64  `json:"archive_bytes"`
	Files         int    `json:"files"`
	HasCover      bool   `json:"has_cover"`
	ArtRev        int64  `json:"art_rev,omitempty"` // 2.2: changes when the game's Steam artwork changes
	Kind          string `json:"kind,omitempty"`     // "rom" for an emulated game (2.1)
	System        string `json:"system,omitempty"`   // EmuDeck's folder name: switch, snes, xbox360...
	Emulator      string `json:"emulator,omitempty"` // EmuDeck launcher: ryujinx.sh...
	Cache         struct {
		State    string  `json:"state"`
		Progress float64 `json:"progress"`
	} `json:"cache"`
}

type FileEntry struct {
	Path string `json:"path"`
	Size int64  `json:"size"`
	Mode int    `json:"mode"`
}

var httpc = &http.Client{Timeout: 60 * time.Second}
var errRemoved = errors.New("this device was removed from Armillary: pair it again")

func (c *Config) reqWith(cl *http.Client, method, path string, body any, out any) error {
	var rd io.Reader
	if body != nil {
		b, _ := json.Marshal(body)
		rd = bytes.NewReader(b)
	}
	r, err := http.NewRequest(method, strings.TrimRight(c.server(), "/")+path, rd)
	if err != nil {
		return err
	}
	if body != nil {
		r.Header.Set("Content-Type", "application/json")
	}
	tk := c.tok()
	if tk != "" {
		r.Header.Set("Authorization", "Bearer "+tk)
	}
	r.Header.Set("User-Agent", "homegames/"+version+" ("+runtime.GOOS+")")
	resp, err := cl.Do(r)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	if resp.StatusCode == 401 && tk != "" && strings.HasPrefix(path, "/api/agent/") {
		return errRemoved
	}
	if resp.StatusCode >= 300 {
		var e struct{ Error string }
		_ = json.Unmarshal(b, &e)
		if e.Error == "" {
			e.Error = resp.Status
		}
		return fmt.Errorf("server: %s", e.Error)
	}
	if out != nil {
		return json.Unmarshal(b, out)
	}
	return nil
}

func (c *Config) req(method, path string, body any, out any) error {
	return c.reqWith(httpc, method, path, body, out)
}

func (c *Config) games() ([]Game, error) {
	var r struct{ Games []Game }
	err := c.req("GET", "/api/agent/games", nil, &r)
	return r.Games, err
}

// ---------- install, uninstall, launch ----------

type Progress func(state string, fraction float64, msg string)

var workMu sync.Mutex     // one install or uninstall at a time
var cancelReq atomic.Bool // set by a cancel from the web page or the window; checked while copying

func safeName(s string) string {
	s = strings.Map(func(r rune) rune {
		if strings.ContainsRune(`<>:"/\|?*`, r) || r < 32 {
			return '_'
		}
		return r
	}, s)
	return strings.TrimRight(strings.TrimSpace(s), ".")
}

func readManifest(dir string) map[string]bool {
	m := map[string]bool{}
	b, err := os.ReadFile(filepath.Join(dir, manifestName))
	if err != nil {
		return m
	}
	var l []string
	if json.Unmarshal(b, &l) == nil {
		for _, p := range l {
			m[p] = true
		}
	}
	return m
}

type markerInfo struct {
	ID       string `json:"id"`
	Name     string `json:"name"`
	Complete *bool  `json:"complete"`
}

func readMarker(dir string) *markerInfo {
	b, err := os.ReadFile(filepath.Join(dir, marker))
	if err != nil {
		return nil
	}
	var m markerInfo
	if json.Unmarshal(b, &m) != nil {
		return &markerInfo{}
	}
	return &m
}

func (m *markerInfo) done() bool { return m.Complete == nil || *m.Complete } // 1.0 markers had no field: complete

// unfinished lists installs that stopped part way (cancelled, failed, device off), for Carry on or Remove.
func (c *Config) unfinished() []map[string]any {
	out := []map[string]any{}
	ents, _ := os.ReadDir(c.root())
	inst := c.installedCopy()
	for _, e := range ents {
		if !e.IsDir() {
			continue
		}
		dir := filepath.Join(c.root(), e.Name())
		m := readMarker(dir)
		if m == nil || m.done() || m.ID == "" {
			continue
		}
		if _, ok := inst[m.ID]; ok {
			continue
		}
		var n int64
		_ = filepath.Walk(dir, func(_ string, fi os.FileInfo, err error) error {
			if err == nil && fi.Mode().IsRegular() {
				n += fi.Size()
			}
			return nil
		})
		out = append(out, map[string]any{"id": m.ID, "name": m.Name, "path": dir, "bytes": n})
	}
	return out
}

var unfMu sync.Mutex
var unfAt time.Time
var unfVal []map[string]any

func (c *Config) unfinishedCached() []map[string]any {
	unfMu.Lock()
	defer unfMu.Unlock()
	if time.Since(unfAt) > 30*time.Second {
		unfVal, unfAt = c.unfinished(), time.Now()
	}
	return unfVal
}

func forgetUnfinished() {
	unfMu.Lock()
	unfAt = time.Time{}
	unfMu.Unlock()
}

func (c *Config) removeUnfinished(path string) error {
	defer forgetUnfinished()
	root, _ := filepath.Abs(c.root())
	abs, _ := filepath.Abs(path)
	m := readMarker(abs)
	if !strings.HasPrefix(abs, root+string(os.PathSeparator)) || m == nil || m.done() {
		return errors.New("that is not an unfinished Armillary install")
	}
	return os.RemoveAll(abs)
}

func (c *Config) install(id string, p Progress) error {
	workMu.Lock()
	defer workMu.Unlock()
	return c.installLocked(id, p)
}

// installLocked does the install; the caller holds workMu (one install or uninstall at a time).
func (c *Config) installLocked(id string, p Progress) error {
	t := newTracker(c, 0, 0, id, c.gameName(id), installStages(false)...)
	return c.installFrom(serverSource{c, id}, id, defaultOptions(), t)
}

// installLockedOld is the 1.x install, kept for reference until 2.0 has run for a while.
func (c *Config) installLockedOld(id string, p Progress) error {
	defer forgetUnfinished()
	if c.tok() == "" {
		return errors.New("this device is not paired yet")
	}
	prepare := func() error {
		var st struct {
			State    string
			Progress float64
			Message  string
		}
		if err := c.req("POST", "/api/agent/games/"+url.PathEscape(id)+"/prepare", map[string]any{}, &st); err != nil {
			return err
		}
		for st.State == "preparing" {
			if cancelReq.Load() {
				return errCancelled
			}
			p("preparing", st.Progress*0.1, "getting the game ready on the server")
			time.Sleep(2 * time.Second)
			if err := c.req("GET", "/api/agent/games/"+url.PathEscape(id)+"/status", nil, &st); err != nil {
				return err
			}
		}
		if st.State != "ready" {
			if st.Message == "" {
				st.Message = st.State
			}
			return fmt.Errorf("the server could not get the game ready: %s", st.Message)
		}
		return nil
	}
	if err := prepare(); err != nil {
		return err
	}
	var fl struct {
		Game  Game
		Files []FileEntry
		Total int64
	}
	if err := c.req("GET", "/api/agent/games/"+url.PathEscape(id)+"/files", nil, &fl); err != nil {
		return err
	}
	base := filepath.Join(c.root(), safeName(fl.Game.Name))
	dir := ""
	if old, ok := c.getInstalled(id); ok && old.Path != "" {
		dir = old.Path // check the files of the existing install
	} else {
		// a free folder, or one that already holds this game (an unfinished install carries on there); never a folder
		// Armillary did not make
		for _, cand := range []string{base, base + " (Home Games)", base + " (Home Games 2)"} {
			m := readMarker(cand)
			if _, err := os.Stat(cand); os.IsNotExist(err) || (m != nil && m.ID == id) {
				dir = cand
				break
			}
		}
		if dir == "" {
			return fmt.Errorf("the folders for %s in %s are used by other files; choose another install folder", fl.Game.Name, c.root())
		}
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	if m := readMarker(dir); m == nil || !m.done() {
		f := false
		mb0, _ := json.MarshalIndent(map[string]any{"id": id, "name": fl.Game.Name, "complete": &f, "server": c.Server}, "", "  ")
		_ = os.WriteFile(filepath.Join(dir, marker), mb0, 0o644)
	}
	// free space: only what is missing has to fit
	var need int64
	for _, f := range fl.Files {
		if fi, err := os.Stat(filepath.Join(dir, filepath.FromSlash(f.Path))); err != nil || fi.Size() != f.Size {
			need += f.Size
		}
	}
	if free := freeBytes(dir); free > 0 && need > free-(512<<20) {
		return fmt.Errorf("not enough space on this device: %s needs %d MB more, %d MB free", fl.Game.Name, need>>20, free>>20)
	}
	var done int64
	for i, f := range fl.Files {
		if cancelReq.Load() {
			return errCancelled
		}
		rel := filepath.FromSlash(f.Path)
		if strings.Contains(f.Path, "..") || filepath.IsAbs(rel) {
			return fmt.Errorf("refusing unsafe path %q", f.Path)
		}
		dst := filepath.Join(dir, rel)
		if fi, err := os.Stat(dst); err == nil && fi.Size() == f.Size {
			done += f.Size
			continue // already here with the right size
		}
		onBytes := func(n int64) {
			p("copying", 0.1+0.9*float64(done+n)/float64(max64(fl.Total, 1)), fmt.Sprintf("file %d of %d, %d of %d MB", i+1, len(fl.Files), (done+n)>>20, fl.Total>>20))
		}
		err := c.fetch(id, f, dst, onBytes)
		if err != nil && strings.Contains(err.Error(), "404") {
			// the server's unpacked copy expired during a long install: unpack again and carry on
			if perr := prepare(); perr == nil {
				err = c.fetch(id, f, dst, onBytes)
			}
		}
		if err != nil {
			if errors.Is(err, errCancelled) {
				return err
			}
			return fmt.Errorf("%s: %w", f.Path, err)
		}
		if runtime.GOOS != "windows" && f.Mode&0o111 != 0 {
			_ = os.Chmod(dst, os.FileMode(f.Mode))
		}
		done += f.Size
	}
	// remove only files that an earlier install of this game put here and the server no longer has: saves and
	// settings the game writes beside itself are never touched
	want := map[string]bool{}
	for _, f := range fl.Files {
		want[f.Path] = true
	}
	for old := range readManifest(dir) {
		if !want[old] && !strings.Contains(old, "..") {
			_ = os.Remove(filepath.Join(dir, filepath.FromSlash(old)))
		}
	}
	list := make([]string, 0, len(fl.Files))
	for _, f := range fl.Files {
		list = append(list, f.Path)
	}
	lb, _ := json.Marshal(list)
	_ = os.WriteFile(filepath.Join(dir, manifestName), lb, 0o644)
	in := Installed{Name: fl.Game.Name, Path: dir, Exe: fl.Game.Exe, Args: fl.Game.Args, Proton: fl.Game.Proton, Installed: time.Now().Format(time.RFC3339)}
	if old, ok := c.getInstalled(id); ok && old.Menu != "" {
		_ = os.Remove(old.Menu) // a renamed game gets a fresh entry
	}
	in.Menu = addMenuEntry(id, in)
	mb, _ := json.MarshalIndent(map[string]any{"id": id, "name": in.Name, "exe": in.Exe, "args": in.Args, "proton": in.Proton,
		"installed": in.Installed, "server": c.Server, "complete": true}, "", "  ")
	_ = os.WriteFile(filepath.Join(dir, marker), mb, 0o644)
	stMu.Lock()
	c.Installed[id] = in
	stMu.Unlock()
	if err := c.save(); err != nil {
		return err
	}
	c.reportInstalled()
	p("done", 1, "installed in "+dir)
	return nil
}

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

// fetch downloads one file with resume: <dst>.part grows across tries, then is renamed into place.
func (c *Config) fetch(id string, f FileEntry, dst string, onBytes func(int64)) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	part := dst + ".part"
	for attempt := 1; attempt <= 4; attempt++ {
		var have int64
		if fi, err := os.Stat(part); err == nil {
			have = fi.Size()
		}
		if have > f.Size {
			_ = os.Remove(part)
			have = 0
		}
		if have < f.Size || f.Size == 0 {
			err := c.fetchRange(id, f.Path, part, have, onBytes)
			if err != nil {
				if errors.Is(err, errCancelled) || strings.Contains(err.Error(), "404") || attempt == 4 {
					return err
				}
				time.Sleep(time.Duration(attempt*2) * time.Second)
				continue
			}
		}
		if fi, err := os.Stat(part); err == nil && fi.Size() == f.Size {
			return os.Rename(part, dst)
		}
	}
	return errors.New("size mismatch after download")
}

func (c *Config) fetchRange(id, rel, part string, from int64, onBytes func(int64)) error {
	u := strings.TrimRight(c.server(), "/") + "/api/agent/games/" + url.PathEscape(id) + "/files/" + escapePath(rel)
	r, _ := http.NewRequest("GET", u, nil)
	r.Header.Set("Authorization", "Bearer "+c.tok())
	r.Header.Set("User-Agent", "homegames/"+version+" ("+runtime.GOOS+")")
	if from > 0 {
		r.Header.Set("Range", fmt.Sprintf("bytes=%d-", from))
	}
	dl := &http.Client{} // no overall timeout for large files
	resp, err := dl.Do(r)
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
		return fmt.Errorf("server answered %s", resp.Status)
	}
	out, err := os.OpenFile(part, flag, 0o644)
	if err != nil {
		return err
	}
	defer out.Close()
	buf := make([]byte, 1<<20)
	n := from
	for {
		if cancelReq.Load() {
			return errCancelled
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

func escapePath(p string) string {
	parts := strings.Split(p, "/")
	for i := range parts {
		parts[i] = url.PathEscape(parts[i])
	}
	return strings.Join(parts, "/")
}

func (c *Config) uninstall(id string) error {
	workMu.Lock()
	defer workMu.Unlock()
	return c.uninstallLocked(id)
}

func (c *Config) uninstallLocked(id string) error {
	in, ok := c.getInstalled(id)
	if !ok {
		return errors.New("that game is not installed here")
	}
	root, _ := filepath.Abs(c.root())
	path, _ := filepath.Abs(in.Path)
	if !strings.HasPrefix(path, root+string(os.PathSeparator)) {
		return fmt.Errorf("refusing to remove %s: it is outside the install folder", path)
	}
	if _, err := os.Stat(filepath.Join(path, marker)); err != nil {
		return fmt.Errorf("refusing to remove %s: no Armillary marker in it", path)
	}
	if err := os.RemoveAll(path); err != nil {
		return err
	}
	stMu.Lock()
	delete(c.Installed, id)
	stMu.Unlock()
	if in.Menu != "" {
		_ = os.Remove(in.Menu)
	}
	if in.Desktop != "" {
		_ = os.Remove(in.Desktop)
	}
	removeMenuEntry(id, in)
	if err := c.save(); err != nil {
		return err
	}
	c.reportInstalled()
	return nil
}

func (c *Config) launch(id string) error {
	in, ok := c.getInstalled(id)
	if !ok {
		return errors.New("that game is not installed here")
	}
	exe := filepath.Join(in.Path, filepath.FromSlash(in.Exe))
	if filepath.IsAbs(in.Exe) { // an emulated game: this device's EmuDeck launcher
		exe = in.Exe
	}
	args := splitCmd(in.Args) // keeps a quoted path with spaces (a ROM) together
	var cmd *exec.Cmd
	switch {
	case runtime.GOOS == "darwin" && strings.HasSuffix(strings.ToLower(exe), ".app"):
		cmd = exec.Command("open", append([]string{exe, "--args"}, args...)...)
	case runtime.GOOS == "windows" || !in.Proton:
		cmd = exec.Command(exe, args...)
	default:
		umu, err := exec.LookPath("umu-run")
		if err != nil {
			return errors.New("this is a Windows game: play it from the Steam library (the Decky plugin adds it there) or install umu-launcher to play it here")
		}
		cmd = exec.Command(umu, append([]string{exe}, args...)...)
		cmd.Env = append(os.Environ(), "GAMEID=umu-default", "WINEPREFIX="+filepath.Join(c.root(), ".prefixes", safeName(in.Name)))
	}
	cmd.Dir = filepath.Dir(exe)
	return cmd.Start()
}

func (c *Config) reportInstalled() {
	list := []map[string]string{}
	for id, in := range c.installedCopy() {
		list = append(list, map[string]string{"id": id, "path": in.Path})
	}
	_, umuErr := exec.LookPath("umu-run")
	caps := map[string]bool{"steam": hasSteam(), "decky": hasDecky(), "umu": umuErr == nil, "desktop": desktopDir() != "", "menu": runtime.GOOS != "darwin", "emudeck": len(emuRoots()) > 0}
	_ = c.req("POST", "/api/agent/installed", map[string]any{"games": list, "install_root": c.root(), "free_bytes": freeAt(c.root()),
		"caps": caps, "locations": c.locations(), "platform": runtime.GOOS}, nil)
}

func (c *Config) gameName(id string) string {
	if in, ok := c.getInstalled(id); ok && in.Name != "" {
		return in.Name
	}
	if gs, err := c.games(); err == nil {
		for _, g := range gs {
			if g.ID == id {
				return g.Name
			}
		}
	}
	return id
}

// ---------- agent ----------

type Status struct {
	sync.Mutex
	Busy       string  `json:"busy"`
	BusyKey    int64   `json:"busy_key"`
	BusyJob    int64   `json:"busy_job"`
	Stages     []Stage `json:"stages"`
	Speed      float64 `json:"speed"`
	ETA        any     `json:"eta"`
	BytesDone  int64   `json:"bytes_done"`
	BytesTotal int64   `json:"bytes_total"`
	BusyName   string  `json:"busy_name"`
	State    string  `json:"state"`
	Fraction float64 `json:"fraction"`
	Message  string  `json:"message"`
	LastErr  string  `json:"last_error"`
	Online   bool    `json:"online"`
	Removed  bool    `json:"removed"`
	// an upload to the server runs beside installs
	UpName     string  `json:"up_name"`
	UpFraction float64 `json:"up_fraction"`
	UpMessage  string  `json:"up_message"`
	UpErr      string  `json:"up_error"`
}

var status = &Status{}
var jobSeq atomic.Int64
var resMu sync.Mutex
var results = map[int64]string{} // finished job key -> "" or its error (the last 50)

func finish(key int64, err error) {
	resMu.Lock()
	defer resMu.Unlock()
	if err != nil {
		results[key] = err.Error()
	} else {
		results[key] = ""
	}
	for k := range results {
		if k < key-50 {
			delete(results, k)
		}
	}
}

func (c *Config) runJob(jobID int64, action, id string) { c.runJobKey(jobSeq.Add(1), jobID, action, id) }

func (c *Config) runJobKey(key, jobID int64, action, id string) {
	c.runInstallJob(key, jobID, action, id, defaultOptions(), nil)
}

// runJobKeyOld is the 1.x runner, kept for reference until 2.0 has run for a while.
func (c *Config) runJobKeyOld(key, jobID int64, action, id string) {
	name := c.gameName(id)
	var lastPost time.Time
	var lastFrac float64
	lastState := ""
	report := func(state string, frac float64, msg string) {
		status.Lock()
		status.Busy, status.BusyKey, status.BusyName, status.State, status.Fraction, status.Message = id, key, name, state, frac, msg
		status.Unlock()
		// at most one post every 2 seconds (or on a new step), never one per network read
		if jobID > 0 && (state != lastState || time.Since(lastPost) > 2*time.Second || frac-lastFrac > 0.05) {
			lastPost, lastFrac, lastState = time.Now(), frac, state
			var r struct{ State string }
			if c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": "running", "progress": frac, "message": msg}, &r) == nil && r.State == "cancelled" {
				cancelReq.Store(true)
			}
		}
	}
	var err error
	workMu.Lock() // wait our turn; only then does this job own the status
	cancelReq.Store(false)
	switch action {
	case "install":
		report("starting", 0, "")
		err = c.installLocked(id, report)
	case "uninstall":
		report("removing", 0, "")
		err = c.uninstallLocked(id)
	default:
		err = fmt.Errorf("unknown action %s", action)
	}
	workMu.Unlock()
	finish(key, err)
	status.Lock()
	if status.BusyKey == key { // another job may already have started: leave its status alone
		status.Busy, status.BusyKey, status.BusyName = "", 0, ""
	}
	switch {
	case err == nil:
		status.LastErr = ""
	case errors.Is(err, errCancelled):
		status.LastErr = name + ": cancelled"
	default:
		status.LastErr = name + ": " + err.Error()
	}
	status.Unlock()
	if jobID > 0 {
		st, msg := "done", ""
		if err != nil {
			st, msg = "failed", err.Error()
			if errors.Is(err, errCancelled) {
				st = "cancelled"
			}
		}
		_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": st, "progress": 1, "message": msg}, nil)
	}
}

func (c *Config) runUpload(jobID int64, u UploadInfo) {
	t := newTracker(c, jobID, -1, u.Key, u.Name, [2]string{"pack", "Reading the game folder"}, [2]string{"upload", "Sending to the server"},
		[2]string{"check", "Checking on the server"}, [2]string{"compress", "Compressing into the library"})
	t.set("pack", "active", "", nil)
	report := func(state string, frac float64, msg string) {
		status.Lock()
		status.UpName, status.UpFraction, status.UpMessage = u.Name, frac, msg
		status.Unlock()
		switch state {
		case "uploading":
			t.mu.Lock()
			for i := range t.stages {
				switch t.stages[i].ID {
				case "pack":
					t.stages[i].State = "done"
				case "upload":
					t.stages[i].State, t.stages[i].Detail, t.stages[i].Progress = "active", msg, fp(frac/0.98)
				}
			}
			t.mu.Unlock()
			t.post(false)
		case "checking":
			t.set("upload", "done", "", fp(1))
			t.set("check", "active", msg, nil)
		}
	}
	upBytes = func(n, total int64) { t.bytes(n, total) }
	err := c.upload(jobID, u, report)
	upBytes = nil
	if errors.Is(err, errPaused) {
		status.Lock()
		status.UpName, status.UpFraction, status.UpMessage = "", 0, ""
		status.Unlock()
		return
	}
	status.Lock()
	status.UpName, status.UpFraction, status.UpMessage = "", 0, ""
	if err != nil && !errors.Is(err, errCancelled) {
		status.UpErr = u.Name + ": " + err.Error()
	} else {
		status.UpErr = ""
	}
	status.Unlock()
	if err != nil && !errors.Is(err, errCancelled) {
		_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d", jobID), map[string]any{"state": "failed", "progress": 0, "message": err.Error()}, nil)
	}
}

func (c *Config) agentLoop() {
	reported := false
	resume := "&resume=1"
	var lastInv time.Time
	lp := &http.Client{Timeout: 45 * time.Second}
	for {
		if c.tok() == "" {
			time.Sleep(5 * time.Second)
			continue
		}
		if !reported {
			c.reportInstalled()
			reported = true
		}
		if time.Since(lastInv) > 6*time.Hour {
			lastInv = time.Now()
			go func() { _ = c.sendInventory() }()
		}
		var r struct {
			Jobs []struct {
				ID      int64       `json:"id"`
				Action  string      `json:"action"`
				Game    string      `json:"game"`
				Upload  *UploadInfo `json:"upload"`
				Options *Options    `json:"options"`
				P2P     *P2PInfo    `json:"p2p"`
				Serve   *struct {
					Folder string   `json:"folder"`
					Token  string   `json:"token"`
					Only   []string `json:"only"`
				} `json:"serve"`
			}
			Rescan bool `json:"rescan"`
		}
		tok := c.tok()
		err := c.reqWith(lp, "GET", "/api/agent/jobs?wait=25"+resume, nil, &r)
		status.Lock()
		status.Online = err == nil
		status.Removed = errors.Is(err, errRemoved)
		status.Unlock()
		if errors.Is(err, errRemoved) {
			for i := 0; i < 60 && c.tok() == tok; i++ { // wait for a new pairing (checked every 5 s, up to 5 min)
				time.Sleep(5 * time.Second)
			}
			continue
		}
		if err != nil {
			time.Sleep(15 * time.Second)
			continue
		}
		resume = ""
		if r.Rescan {
			lastInv = time.Now()
			go func() { _ = c.sendInventory() }()
		}
		for _, j := range r.Jobs {
			switch {
			case j.Action == "upload" && j.Upload != nil:
				go c.runUpload(j.ID, *j.Upload)
			case j.Action == "serve" && j.Serve != nil:
				go c.serveJob(j.ID, j.Serve.Folder, j.Serve.Token, j.Serve.Only)
			case j.Action == "p2p" && j.P2P != nil:
				go c.runInstallJob(jobSeq.Add(1), j.ID, "p2p", j.Game, j.P2P.Options, j.P2P)
			default:
				o := defaultOptions()
				if j.Options != nil {
					o = *j.Options
				}
				go c.runInstallJob(jobSeq.Add(1), j.ID, j.Action, j.Game, o, nil) // installs queue on workMu; the loop keeps checking in
			}
		}
	}
}

// ---------- local window and agent API (a page on 127.0.0.1 with a random key) ----------

var autoMu sync.Mutex
var autoAt time.Time
var autoVal bool

func autostartOn() bool {
	autoMu.Lock()
	defer autoMu.Unlock()
	if time.Since(autoAt) < time.Minute {
		return autoVal
	}
	autoVal, autoAt = autostartRead(), time.Now()
	return autoVal
}

func autostartRead() bool {
	switch runtime.GOOS {
	case "darwin":
		_, err := os.Stat(launchAgent())
		return err == nil
	case "windows":
		return hide(exec.Command("reg", "query", `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, "/v", "HomeGames")).Run() == nil
	default:
		d, _ := os.UserConfigDir()
		_, err := os.Stat(filepath.Join(d, "systemd", "user", "default.target.wants", "homegames-agent.service"))
		return err == nil
	}
}

func (c *Config) serveUI(ln net.Listener, open bool) error {
	keyb := make([]byte, 16)
	_, _ = rand.Read(keyb)
	key := hex.EncodeToString(keyb)
	_ = os.MkdirAll(cfgDir(), 0o700)
	_ = os.WriteFile(keyPath(), []byte(key), 0o600)
	mux := http.NewServeMux()
	ok := func(w http.ResponseWriter, r *http.Request) bool {
		if r.Header.Get("X-HG-Key") != key {
			http.Error(w, "forbidden", 403)
			return false
		}
		return true
	}
	js := func(w http.ResponseWriter, v any) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(v)
	}
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		if r.URL.Query().Get("k") != key {
			fmt.Fprint(w, "<p style='font-family:sans-serif'>Armillary is running. Open it from its menu entry, or run <code>homegames</code>, which opens this window.</p>")
			return
		}
		w.Header().Set("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
		fmt.Fprint(w, strings.Replace(uiPage, "__KEY__", key, 1))
	})
	mux.HandleFunc("/api/ping", func(w http.ResponseWriter, r *http.Request) {
		if ok(w, r) {
			js(w, map[string]string{"version": version})
		}
	})
	mux.HandleFunc("/api/job", func(w http.ResponseWriter, r *http.Request) {
		if !ok(w, r) {
			return
		}
		var key int64
		fmt.Sscan(r.URL.Query().Get("key"), &key)
		resMu.Lock()
		res, done := results[key]
		resMu.Unlock()
		status.Lock()
		st := map[string]any{"done": done, "error": res, "running": status.BusyKey == key, "state": status.State, "fraction": status.Fraction, "message": status.Message}
		status.Unlock()
		js(w, st)
	})
	// a cover picture for the window (images cannot send the key header, so the key comes in the query)
	mux.HandleFunc("/api/cover", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("k") != key {
			http.Error(w, "forbidden", 403)
			return
		}
		u := strings.TrimRight(c.server(), "/") + "/api/agent/games/" + url.PathEscape(r.URL.Query().Get("id")) + "/cover"
		// 2.2: kind = capsule | wide | hero | logo | icon picks one piece of Steam artwork (server art route)
		switch kind := r.URL.Query().Get("kind"); kind {
		case "capsule", "wide", "hero", "logo", "icon":
			u = strings.TrimRight(c.server(), "/") + "/api/agent/games/" + url.PathEscape(r.URL.Query().Get("id")) + "/art/" + kind
		}
		rq, _ := http.NewRequest("GET", u, nil)
		rq.Header.Set("Authorization", "Bearer "+c.tok())
		resp, err := httpc.Do(rq)
		if err != nil {
			http.Error(w, "no cover", 404)
			return
		}
		defer resp.Body.Close()
		if resp.StatusCode != 200 {
			http.Error(w, "no cover", 404)
			return
		}
		w.Header().Set("Content-Type", resp.Header.Get("Content-Type"))
		w.Header().Set("Cache-Control", "max-age=3600")
		_, _ = io.Copy(w, io.LimitReader(resp.Body, 6<<20))
	})
	mux.HandleFunc("/api/state", func(w http.ResponseWriter, r *http.Request) {
		if !ok(w, r) {
			return
		}
		var gs []Game
		var gerr error
		if r.URL.Query().Get("games") != "0" {
			gs, gerr = c.games()
		}
		status.Lock()
		st := map[string]any{"busy": status.Busy, "busy_key": status.BusyKey, "busy_name": status.BusyName, "busy_job": status.BusyJob,
			"stages": status.Stages, "speed": status.Speed, "eta": status.ETA, "bytes_done": status.BytesDone, "bytes_total": status.BytesTotal, "state": status.State, "fraction": status.Fraction, "message": status.Message,
			"last_error": status.LastErr, "online": status.Online, "removed": status.Removed, "up_name": status.UpName, "up_fraction": status.UpFraction,
			"up_message": status.UpMessage, "up_error": status.UpErr}
		status.Unlock()
		e := ""
		if gerr != nil {
			e = gerr.Error()
		}
		js(w, map[string]any{"paired": c.tok() != "", "device": c.device(), "server": c.server(), "install_root": c.root(),
			"games": gs, "games_error": e, "installed": c.installedCopy(), "status": st, "version": version, "os": runtime.GOOS,
			"autostart": autostartOn(), "manual": c.manualCopy(), "free_bytes": freeAt(c.root()), "default_name": defaultName(),
			"unfinished": c.unfinishedCached(), "app_note": appNote})
	})
	mux.HandleFunc("/api/do", func(w http.ResponseWriter, r *http.Request) {
		if !ok(w, r) || r.Method != "POST" {
			return
		}
		var a struct {
			Action, Game, Code, Name, Server, Root, Folder, Exe string
			Auto, On                                            bool
			Job                                                 int64
			Options                                             *Options
		}
		_ = json.NewDecoder(io.LimitReader(r.Body, 1<<16)).Decode(&a)
		var err error
		msg := ""
		switch a.Action {
		case "pair":
			if a.Server != "" {
				stMu.Lock()
				c.Server = strings.TrimRight(a.Server, "/")
				stMu.Unlock()
			}
			if err = c.pair(a.Code, a.Name); err == nil {
				status.Lock()
				status.Removed = false
				status.Unlock()
				if a.Auto {
					_ = autostart(true)
				}
				go c.reportInstalled()
				go func() { _ = c.sendInventory() }()
			}
		case "install", "uninstall":
			status.Lock()
			busy := status.Busy
			status.Unlock()
			if busy != "" {
				msg = "Queued: it starts when the current job finishes."
			}
			var jid struct{ ID int64 }
			_ = c.req("POST", "/api/agent/jobs", map[string]any{"game": a.Game, "action": a.Action}, &jid)
			key := jobSeq.Add(1)
			o := defaultOptions()
			if a.Options != nil {
				o = *a.Options
			}
			go c.runInstallJob(key, jid.ID, a.Action, a.Game, o, nil)
			js(w, map[string]any{"ok": "1", "message": msg, "job": key})
			return
		case "cancel":
			cancelReq.Store(true)
			msg = "Cancelling. What was copied is removed."
		case "pause":
			pauseReq.Store(true)
			status.Lock()
			j := status.BusyJob
			status.Unlock()
			if a.Job > 0 {
				j = a.Job
			}
			if j > 0 {
				_ = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d/pause", j), map[string]any{}, nil)
			}
			msg = "Paused. It carries on from where it stopped."
		case "resume":
			if a.Job > 0 {
				err = c.req("POST", fmt.Sprintf("/api/agent/jobs/%d/resume", a.Job), map[string]any{}, nil)
				msg = "Resumed."
			}
		case "steam_done":
			signalSteam(a.Game)
		case "launch":
			if err = c.launch(a.Game); err == nil {
				msg = "Starting " + c.gameName(a.Game) + "..."
			}
		case "root":
			if a.Root != "" {
				stMu.Lock()
				c.InstallRoot = a.Root
				stMu.Unlock()
				err = c.save()
				msg = "Install folder saved."
			}
		case "autostart":
			err = autostart(a.On)
		case "rmunfinished":
			if err = c.removeUnfinished(a.Folder); err == nil {
				msg = "Removed."
			}
		case "addfolder":
			err = c.addFolder(a.Folder, a.Exe, a.Name)
			if err == nil {
				msg = "Added. The web page offers it in a minute."
				go func() { _ = c.sendInventory() }()
			}
		case "rmfolder":
			err = c.removeFolder(a.Folder)
			go func() { _ = c.sendInventory() }()
		case "rescan":
			go func() { _ = c.sendInventory() }()
		case "quit": // a newer copy of the app is taking over: finish the current install or uninstall first
			go func() {
				time.Sleep(300 * time.Millisecond)
				workMu.Lock()
				os.Exit(0)
			}()
			msg = "Quitting after the current job."
		default:
			err = fmt.Errorf("unknown action %q", a.Action)
		}
		if err != nil {
			js(w, map[string]string{"error": err.Error()})
			return
		}
		js(w, map[string]string{"ok": "1", "message": msg})
	})
	if open {
		go func() {
			time.Sleep(300 * time.Millisecond)
			openBrowser("http://" + uiAddr + "/?k=" + key)
		}()
	}
	return http.Serve(ln, mux)
}

func (c *Config) addFolder(folder, exe, name string) error {
	folder = strings.TrimSpace(folder)
	if folder == "" {
		return errors.New("type the game's folder")
	}
	abs, err := filepath.Abs(folder)
	if err != nil {
		return err
	}
	if fi, err := os.Stat(abs); err != nil || !fi.IsDir() {
		return fmt.Errorf("%s is not a folder on this device", abs)
	}
	exe = strings.TrimSpace(filepath.ToSlash(exe))
	if exe == "" {
		exe, _ = bestExe(abs)
		if exe == "" {
			return errors.New("no start file found in that folder: type it in Start file")
		}
	} else if _, err := os.Stat(filepath.Join(abs, filepath.FromSlash(exe))); err != nil {
		return fmt.Errorf("%s is not in that folder", exe)
	}
	if name == "" {
		name = filepath.Base(abs)
	}
	stMu.Lock()
	found := false
	for i, m := range c.ManualFolders {
		if strings.EqualFold(m.Folder, abs) {
			c.ManualFolders[i] = ManualFolder{abs, exe, name}
			found = true
		}
	}
	if !found {
		c.ManualFolders = append(c.ManualFolders, ManualFolder{abs, exe, name})
	}
	stMu.Unlock()
	return c.save()
}

func (c *Config) removeFolder(folder string) error {
	stMu.Lock()
	var out []ManualFolder
	for _, m := range c.ManualFolders {
		if !strings.EqualFold(m.Folder, folder) {
			out = append(out, m)
		}
	}
	c.ManualFolders = out
	stMu.Unlock()
	return c.save()
}

func openBrowser(u string) {
	switch runtime.GOOS {
	case "windows":
		_ = hide(exec.Command("rundll32", "url.dll,FileProtocolHandler", u)).Start()
	case "darwin":
		_ = exec.Command("open", u).Start()
	default:
		_ = exec.Command("xdg-open", u).Start()
	}
}

// ---------- talking to a running agent ----------

func agentKey() string {
	b, err := os.ReadFile(keyPath())
	if err != nil {
		return ""
	}
	k := strings.TrimSpace(string(b))
	r, _ := http.NewRequest("GET", "http://"+uiAddr+"/api/ping", nil)
	r.Header.Set("X-HG-Key", k)
	resp, err := (&http.Client{Timeout: 3 * time.Second}).Do(r)
	if err != nil {
		return ""
	}
	resp.Body.Close()
	if resp.StatusCode != 200 {
		return ""
	}
	return k
}

func agentCall(key, path string, body any, out any) error {
	var rd io.Reader
	method := "GET"
	if body != nil {
		b, _ := json.Marshal(body)
		rd, method = bytes.NewReader(b), "POST"
	}
	r, _ := http.NewRequest(method, "http://"+uiAddr+path, rd)
	r.Header.Set("X-HG-Key", key)
	r.Header.Set("Content-Type", "application/json")
	resp, err := (&http.Client{Timeout: 90 * time.Second}).Do(r)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	var e struct {
		Error string `json:"error"`
	}
	b, _ := io.ReadAll(resp.Body)
	if json.Unmarshal(b, &e) == nil && e.Error != "" {
		return errors.New(e.Error)
	}
	if out != nil {
		return json.Unmarshal(b, out)
	}
	return nil
}

// followAgent prints the progress of one job the running agent took, until that job (not another) is finished.
func followAgent(key string, job int64) error {
	last := ""
	for {
		var s struct {
			Done     bool    `json:"done"`
			Error    string  `json:"error"`
			Running  bool    `json:"running"`
			State    string  `json:"state"`
			Fraction float64 `json:"fraction"`
			Message  string  `json:"message"`
		}
		if err := agentCall(key, fmt.Sprintf("/api/job?key=%d", job), nil, &s); err != nil {
			return err
		}
		if s.Done {
			if s.Error != "" {
				return errors.New(s.Error)
			}
			fmt.Println("done")
			return nil
		}
		line := "waiting for the job before it"
		if s.Running {
			line = fmt.Sprintf("%s %3.0f%% %s", s.State, s.Fraction*100, s.Message)
		}
		if line != last {
			fmt.Println(line)
			last = line
		}
		time.Sleep(time.Second)
	}
}

func toF(v any) float64 {
	f, _ := v.(float64)
	return f
}

// ---------- pairing and autostart ----------

func (c *Config) pair(code, name string) error {
	if strings.TrimSpace(code) == "" {
		return errors.New("type the pairing code from the web page")
	}
	if name == "" {
		name = defaultName()
	}
	var r struct {
		DeviceID string `json:"device_id"`
		Token    string `json:"token"`
		Name     string `json:"name"`
	}
	stMu.Lock()
	tok := c.Token
	c.Token = ""
	stMu.Unlock()
	if err := c.req("POST", "/api/agent/register", map[string]any{"code": strings.ToUpper(strings.TrimSpace(code)), "name": name,
		"platform": runtime.GOOS, "install_root": c.root()}, &r); err != nil {
		stMu.Lock()
		c.Token = tok
		stMu.Unlock()
		return err
	}
	stMu.Lock()
	c.DeviceID, c.Token, c.DeviceName = r.DeviceID, r.Token, r.Name
	stMu.Unlock()
	return c.save()
}

var appNote string

// selfInstall copies the running app to its own home (when started from somewhere else, such as Downloads) and adds
// a menu entry for Armillary itself, so it can be found again and autostart does not depend on the download.
func selfInstall() {
	self, err := os.Executable()
	if err != nil {
		return
	}
	dest := appPath()
	if dest == "" || strings.EqualFold(filepath.Clean(self), filepath.Clean(dest)) {
		addAppEntry(dest)
		return
	}
	b, err := os.ReadFile(self)
	if err != nil {
		return
	}
	if old, err := os.ReadFile(dest); err == nil && (bytes.Equal(old, b) || !newer(version, versionOf(dest))) {
		addAppEntry(dest) // the installed copy is the same or newer: leave it
		return
	}
	_ = os.MkdirAll(filepath.Dir(dest), 0o755)
	tmp := dest + ".new"
	if os.WriteFile(tmp, b, 0o755) != nil || os.Rename(tmp, dest) != nil {
		_ = os.Remove(tmp)
		return // the installed copy is running (Windows locks it): keep using it
	}
	addAppEntry(dest)
	appNote = "Armillary is installed (" + dest + "). You can delete the file you downloaded."
	if autostartOn() {
		_ = autostart(true) // point autostart at the installed copy
	}
}

// newer reports whether version a is later than b ("1.1.2" > "1.1.1"; anything beats an unreadable version).
func newer(a, b string) bool {
	pa, pb := strings.Split(a, "."), strings.Split(b, ".")
	for i := 0; i < 3; i++ {
		var x, y int
		if i < len(pa) {
			fmt.Sscan(pa[i], &x)
		}
		if i < len(pb) {
			fmt.Sscan(pb[i], &y)
		}
		if x != y {
			return x > y
		}
	}
	return false
}

// versionOf asks an installed copy of the app for its version ("" when it cannot say).
func versionOf(path string) string {
	out, err := hide(exec.Command(path, "version")).Output()
	if err != nil {
		return ""
	}
	f := strings.Fields(string(out))
	if len(f) >= 2 {
		return f[1]
	}
	return ""
}

func installedSelf() string {
	if p := appPath(); p != "" {
		if _, err := os.Stat(p); err == nil {
			return p
		}
	}
	self, _ := os.Executable()
	return self
}

func autostart(on bool) error {
	autoMu.Lock()
	autoAt = time.Time{} // read it again after a change
	autoMu.Unlock()
	self := installedSelf()
	switch runtime.GOOS {
	case "darwin":
		p := launchAgent()
		if on {
			_ = os.MkdirAll(filepath.Dir(p), 0o755)
			plist := `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>com.homegames.agent</string>
<key>ProgramArguments</key><array><string>` + self + `</string><string>agent</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/></dict></plist>
`
			if err := os.WriteFile(p, []byte(plist), 0o644); err != nil {
				return err
			}
			return exec.Command("launchctl", "load", "-w", p).Run()
		}
		_ = exec.Command("launchctl", "unload", "-w", p).Run()
		_ = os.Remove(p)
		return nil
	case "windows":
		if on {
			return hide(exec.Command("reg", "add", `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, "/v", "HomeGames", "/t", "REG_SZ", "/d", `"`+self+`" agent`, "/f")).Run()
		}
		_ = hide(exec.Command("reg", "delete", `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, "/v", "HomeGames", "/f")).Run()
		return nil
	default:
		d, _ := os.UserConfigDir()
		unit := filepath.Join(d, "systemd", "user", "homegames-agent.service")
		if on {
			_ = os.MkdirAll(filepath.Dir(unit), 0o755)
			s := "[Unit]\nDescription=Armillary agent\nAfter=network-online.target\n\n[Service]\nExecStart=" + self + " agent\nRestart=on-failure\nRestartSec=30\n\n[Install]\nWantedBy=default.target\n"
			if err := os.WriteFile(unit, []byte(s), 0o644); err != nil {
				return err
			}
			_ = exec.Command("systemctl", "--user", "daemon-reload").Run()
			// --now also starts it; a second copy finds the running one and exits cleanly
			return exec.Command("systemctl", "--user", "enable", "--now", "homegames-agent.service").Run()
		}
		_ = exec.Command("systemctl", "--user", "disable", "homegames-agent.service").Run()
		return nil
	}
}

// ---------- main ----------

const usage = "usage: homegames [agent | pair <code> [name] | list [--json] | status [--json] | install <id> | uninstall <id> | launch <id> | scan [--json | --add <folder> [--exe <file>] [--name <name>] | --remove <folder>] | autostart on|off|status | config [key value] | version]"

func main() {
	c := loadConfig()
	args := os.Args[1:]
	cmd := ""
	if len(args) > 0 {
		cmd = args[0]
	}
	die := func(err error) {
		if err != nil {
			fmt.Fprintln(os.Stderr, "homegames:", err)
			os.Exit(1)
		}
	}
	hasFlag := func(f string) bool {
		for _, a := range args[1:] {
			if a == f {
				return true
			}
		}
		return false
	}
	switch cmd {
	case "", "agent":
		ln, err := net.Listen("tcp", uiAddr)
		if err != nil { // a copy is already running
			k := agentKey()
			if k == "" {
				die(fmt.Errorf("port %s is in use by another program", uiAddr))
			}
			var ping struct {
				Version string `json:"version"`
			}
			_ = agentCall(k, "/api/ping", nil, &ping)
			if cmd == "" && newer(version, ping.Version) {
				fmt.Println("Updating Armillary from", ping.Version, "to", version, "...")
				if qerr := agentCall(k, "/api/do", map[string]any{"action": "quit"}, nil); qerr != nil {
					// before 1.1.3 the app could not hand over: it has to be closed by hand (Linux: systemctl --user stop homegames-agent)
					fmt.Println("The running Armillary", ping.Version, "cannot hand over to this version. Close it (Task Manager, or sign out and in), then open this file again.")
				}
				for i := 0; i < 600 && err != nil && ping.Version != "" && newer(ping.Version, "1.1.2"); i++ { // up to 10 minutes, so a running install can finish
					time.Sleep(time.Second)
					ln, err = net.Listen("tcp", uiAddr)
				}
			}
			if err != nil { // the same or a newer copy runs: open its window (the agent leaves it be)
				if cmd == "" {
					openBrowser("http://" + uiAddr + "/?k=" + k)
				}
				return
			}
		}
		if cmd == "" {
			selfInstall()
		}
		go c.agentLoop()
		die(c.serveUI(ln, cmd == ""))
	case "pair":
		if len(args) < 2 {
			die(errors.New("usage: homegames pair <code> [name]"))
		}
		name := ""
		if len(args) > 2 {
			name = strings.Join(args[2:], " ")
		}
		if k := agentKey(); k != "" {
			die(agentCall(k, "/api/do", map[string]any{"action": "pair", "code": args[1], "name": name}, nil))
			fmt.Println("paired (through the running agent)")
			return
		}
		die(c.pair(args[1], name))
		fmt.Printf("paired as %q with %s\n", c.DeviceName, c.Server)
	case "list":
		gs, err := c.games()
		die(err)
		sort.Slice(gs, func(i, j int) bool { return gs[i].Name < gs[j].Name })
		if hasFlag("--json") {
			type row struct {
				Game
				InstalledPath string `json:"installed_path,omitempty"`
			}
			out := []row{}
			for _, g := range gs {
				out = append(out, row{g, c.Installed[g.ID].Path})
			}
			b, _ := json.MarshalIndent(out, "", "  ")
			fmt.Println(string(b))
			return
		}
		for _, g := range gs {
			here := ""
			if in, ok := c.Installed[g.ID]; ok {
				here = "  installed: " + in.Path
			}
			fmt.Printf("%-20s %-30s %6d MB (server: %s)%s\n", g.ID, g.Name, g.UnpackedBytes>>20, g.Cache.State, here)
		}
	case "status":
		k := agentKey()
		if k == "" {
			fmt.Println("the agent is not running (start it with: homegames autostart on)")
			os.Exit(3)
		}
		var s map[string]any
		die(agentCall(k, "/api/state?games=0", nil, &s))
		if hasFlag("--json") {
			b, _ := json.MarshalIndent(s, "", "  ")
			fmt.Println(string(b))
			return
		}
		st, _ := s["status"].(map[string]any)
		fmt.Printf("device: %v  online: %v  autostart: %v\n", s["device"], st["online"], s["autostart"])
		if b, _ := st["busy"].(string); b != "" {
			fmt.Printf("working on %v: %v %.0f%% %v\n", st["busy_name"], st["state"], toF(st["fraction"])*100, st["message"])
		}
		if u, _ := st["up_name"].(string); u != "" {
			fmt.Printf("sending %v to the server: %.0f%% %v\n", u, toF(st["up_fraction"])*100, st["up_message"])
		}
		if e, _ := st["last_error"].(string); e != "" {
			fmt.Println("last problem:", e)
		}
	case "install", "uninstall":
		if len(args) < 2 {
			die(fmt.Errorf("usage: homegames %s <id>", cmd))
		}
		if k := agentKey(); k != "" { // one worker per device: hand it to the agent and follow it
			var r struct {
				Job int64 `json:"job"`
			}
			die(agentCall(k, "/api/do", map[string]any{"action": cmd, "game": args[1]}, &r))
			die(followAgent(k, r.Job))
			return
		}
		if cmd == "uninstall" {
			die(c.uninstall(args[1]))
			fmt.Println("uninstalled", args[1])
			return
		}
		last := ""
		die(c.install(args[1], func(state string, f float64, msg string) {
			line := fmt.Sprintf("%s %3.0f%% %s", state, f*100, msg)
			if line != last {
				fmt.Println(line)
				last = line
			}
		}))
	case "launch":
		if len(args) < 2 {
			die(errors.New("usage: homegames launch <id>"))
		}
		die(c.launch(args[1]))
	case "autostart":
		if len(args) < 2 {
			fmt.Fprintln(os.Stderr, "usage: homegames autostart on|off|status")
			os.Exit(2)
		}
		switch args[1] {
		case "on", "off":
			die(autostart(args[1] == "on"))
			fmt.Println("autostart", args[1])
		case "status":
			fmt.Println("autostart", map[bool]string{true: "on", false: "off"}[autostartOn()])
		default:
			fmt.Fprintln(os.Stderr, "usage: homegames autostart on|off|status")
			os.Exit(2)
		}
	case "config":
		if len(args) == 3 {
			switch args[1] {
			case "server":
				c.Server = strings.TrimRight(args[2], "/")
			case "install_root":
				c.InstallRoot = args[2]
			default:
				die(errors.New("keys: server, install_root"))
			}
			die(c.save())
		}
		fmt.Printf("server: %s\ndevice: %s (%s)\npaired: %v\ninstall_root: %s\nconfig: %s\n", c.Server, c.DeviceName, c.DeviceID, c.Token != "", c.InstallRoot, cfgPath())
	case "scan":
		if len(args) >= 3 && args[1] == "--add" {
			exe, name := "", ""
			for i := 3; i+1 < len(args); i += 2 {
				switch args[i] {
				case "--exe":
					exe = args[i+1]
				case "--name":
					name = args[i+1]
				}
			}
			if k := agentKey(); k != "" {
				die(agentCall(k, "/api/do", map[string]any{"action": "addfolder", "folder": args[2], "exe": exe, "name": name}, nil))
			} else {
				die(c.addFolder(args[2], exe, name))
			}
			fmt.Println("added")
			return
		}
		if len(args) >= 3 && args[1] == "--remove" {
			if k := agentKey(); k != "" {
				die(agentCall(k, "/api/do", map[string]any{"action": "rmfolder", "folder": args[2]}, nil))
			} else {
				die(c.removeFolder(args[2]))
			}
			fmt.Println("removed")
			return
		}
		items := c.scanGames()
		if hasFlag("--json") {
			b, _ := json.MarshalIndent(items, "", "  ")
			fmt.Println(string(b))
			return
		}
		for _, it := range items {
			kind := "native"
			if it.Proton {
				kind = "Proton"
			}
			fmt.Printf("%-32s %7d MB %6d files  %-6s %s  [%s]\n    %s\n", it.Name, it.Bytes>>20, it.Files, kind, it.Exe, it.Source, it.Folder)
		}
	case "version", "--version":
		fmt.Println("homegames", version, runtime.GOOS+"/"+runtime.GOARCH)
	case "help", "--help", "-h":
		fmt.Println(usage)
	default:
		fmt.Fprintln(os.Stderr, usage)
		os.Exit(2)
	}
}
