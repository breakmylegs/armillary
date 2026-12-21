// Inventory (1.1.0): the games on this device that live outside Steam, reported to the server so the web page can offer
// "Bring to server" for them, even while this device is off. Sources: Steam's non-Steam shortcuts (shortcuts.vdf) and
// the usual game folders (~/Games/<game>, Heroic's folder, an SD card's Games folder, C:\Games and so on). Emulators and
// ROM shortcuts are left out (they belong in RomM), and so is anything Armillary installed itself.
package main

import (
	"bytes"
	"crypto/sha1"
	"encoding/binary"
	"encoding/hex"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"time"
)

type InvItem struct {
	Key    string `json:"key"`
	Name   string `json:"name"`
	Folder string `json:"folder"`
	Exe    string `json:"exe"` // relative to Folder, forward slashes
	Args   string `json:"args"`
	Proton bool   `json:"proton"`
	Bytes  int64  `json:"bytes"`
	Files  int    `json:"files"`
	Source string `json:"source"` // steam-shortcut | folder | manual | emulated
	// emulated games (2.1): the ROM is Exe, Args holds {rom}, Only lists the files when the ROM sits loose in its system folder
	Kind     string   `json:"kind,omitempty"`
	System   string   `json:"system,omitempty"`
	Emulator string   `json:"emulator,omitempty"`
	Only     []string `json:"only,omitempty"`
}

// ---------- shortcuts.vdf (Steam's binary key/value format) ----------

type vdfMap map[string]any

func parseVDF(b []byte) (vdfMap, error) {
	pos := 0
	var readStr = func() string {
		i := bytes.IndexByte(b[pos:], 0)
		if i < 0 {
			pos = len(b)
			return ""
		}
		s := string(b[pos : pos+i])
		pos += i + 1
		return s
	}
	var readMap func() vdfMap
	readMap = func() vdfMap {
		m := vdfMap{}
		for pos < len(b) {
			t := b[pos]
			pos++
			if t == 0x08 {
				return m
			}
			k := readStr()
			switch t {
			case 0x00:
				m[k] = readMap()
			case 0x01:
				m[k] = readStr()
			case 0x02:
				if pos+4 <= len(b) {
					m[k] = int64(binary.LittleEndian.Uint32(b[pos : pos+4]))
				}
				pos += 4
			case 0x07:
				pos += 8
			default:
				return m
			}
		}
		return m
	}
	return readMap(), nil
}

func vget(m vdfMap, keys ...string) string {
	for k, v := range m {
		for _, want := range keys {
			if strings.EqualFold(k, want) {
				if s, ok := v.(string); ok {
					return s
				}
			}
		}
	}
	return ""
}

func shortcutFiles() []string {
	var roots []string
	h, _ := os.UserHomeDir()
	if runtime.GOOS == "windows" {
		for _, p := range []string{os.Getenv("ProgramFiles(x86)"), os.Getenv("ProgramFiles")} {
			if p != "" {
				roots = append(roots, filepath.Join(p, "Steam", "userdata"))
			}
		}
	} else {
		roots = append(roots, filepath.Join(h, ".steam", "steam", "userdata"), filepath.Join(h, ".local", "share", "Steam", "userdata"))
	}
	seen := map[string]bool{}
	var out []string
	for _, r := range roots {
		m, _ := filepath.Glob(filepath.Join(r, "*", "config", "shortcuts.vdf"))
		for _, f := range m {
			if rf, err := filepath.EvalSymlinks(f); err == nil && !seen[rf] {
				seen[rf] = true
				out = append(out, f)
			}
		}
	}
	return out
}

var emuNames = regexp.MustCompile(`(?i)\b(emulator|emulation|retroarch|dolphin|yuzu|ryujinx|suyu|sudachi|citra|lime3ds|azahar|pcsx2|rpcs3|duckstation|ppsspp|cemu|xemu|xenia|melonds|mgba|desmume|flycast|mame|scummvm|emulationstation|es-de|steamrom|srm|primehack|vita3k|shadps4|bottles|lutris|heroic|itch|playnite|ludusavi|decky|moonlight|chiaki|greenlight|xcloud|geforcenow|chrome|google-chrome|firefox|msedge|kodi|plex|jellyfin|emby|spotify|discord|protonup|boilr)\b`)
var romArgs = regexp.MustCompile(`(?i)\.(iso|cso|chd|cue|bin|rvz|wbfs|gcm|nsp|xci|nso|3ds|cia|gba|gbc|gb|nds|nes|sfc|smc|n64|z64|v64|md|gen|sms|gg|pbp|psvita|zip|7z|elf|wua|wux|rpx|xex|lnk|url)(["' ]|$)`)

func unquote(s string) string {
	return strings.Trim(strings.TrimSpace(s), `"'`)
}

func underSystem(p string) bool {
	if runtime.GOOS == "windows" {
		lp := strings.ToLower(p)
		return strings.Contains(lp, `\windows\`) || strings.Contains(lp, `\steamapps\`)
	}
	for _, pre := range []string{"/usr/", "/bin/", "/app/", "/opt/", "/var/lib/flatpak", "/snap/"} {
		if strings.HasPrefix(p, pre) {
			return true
		}
	}
	if strings.Contains(p, "/.var/app/") {
		return true
	}
	// a game installed by its own installer into a Proton prefix (steamapps/compatdata/<id>/pfx/drive_c/<game>) is a
	// real game; the rest of steamapps is Steam's own (20 Dec: 25 of the Legion Go 1's games live in prefixes)
	return strings.Contains(p, "/steamapps/") && !strings.Contains(p, "/pfx/drive_c/")
}

// prefixGame turns an exe inside a Proton prefix into the game's own folder under drive_c and the exe within it:
// drive_c/Factorio/bin/x64/factorio.exe gives drive_c/Factorio and bin/x64/factorio.exe; under "Program Files",
// "Program Files (x86)", "GOG Games" or "Games" the game is the folder one level further down.
func prefixGame(exe string) (string, string, bool) {
	i := strings.Index(exe, "/pfx/drive_c/")
	if i < 0 {
		return "", "", false
	}
	base := exe[:i+len("/pfx/drive_c")]
	parts := strings.Split(exe[i+len("/pfx/drive_c/"):], "/")
	n := 1
	switch strings.ToLower(parts[0]) {
	case "program files", "program files (x86)", "gog games", "games":
		n = 2
	case "users", "windows", "programdata":
		return "", "", false // not a game folder of its own
	}
	if len(parts) <= n {
		return "", "", false
	}
	return base + "/" + strings.Join(parts[:n], "/"), strings.Join(parts[n:], "/"), true
}

func (c *Config) fromShortcuts() []InvItem {
	var out []InvItem
	for _, f := range shortcutFiles() {
		b, err := os.ReadFile(f)
		if err != nil {
			continue
		}
		root, _ := parseVDF(b)
		sc, _ := root["shortcuts"].(vdfMap)
		for _, v := range sc {
			m, ok := v.(vdfMap)
			if !ok {
				continue
			}
			name := strings.TrimSpace(vget(m, "AppName", "appname"))
			rawExe := vget(m, "Exe", "exe")
			exe := unquote(rawExe)
			dir := unquote(vget(m, "StartDir"))
			args := vget(m, "LaunchOptions")
			if name == "" || exe == "" {
				continue
			}
			if it, ok := romFromShortcut(name, rawExe, args); ok { // an EmuDeck launcher with a ROM
				out = append(out, it)
				continue
			}
			if dir == "" {
				dir = filepath.Dir(exe)
			}
			fi, err := os.Stat(exe)
			if err != nil || !fi.Mode().IsRegular() || underSystem(exe) || emuNames.MatchString(filepath.Base(exe)) || emuNames.MatchString(filepath.Base(dir)) || romArgs.MatchString(args) || badExe.MatchString(filepath.Base(exe)) {
				continue
			}
			// launch options that wrap Steam's command (~/lsfg %command%, gamemoderun %command%) belong to this device
			if strings.Contains(args, "%command%") {
				args = ""
			}
			if pdir, prel, ok := prefixGame(exe); ok {
				out = append(out, InvItem{Name: name, Folder: pdir, Exe: prel, Args: args, Source: "steam-shortcut", Proton: runtime.GOOS != "windows" && isWinExe(prel)})
				continue
			}
			if strings.Contains(strings.ToLower(exe), string(os.PathSeparator)+"emulation"+string(os.PathSeparator)) {
				continue
			}
			rel, err := filepath.Rel(dir, exe)
			if err != nil || strings.HasPrefix(rel, "..") {
				dir, rel = filepath.Dir(exe), filepath.Base(exe)
			}
			// a shortcut that starts deep inside a game (Binaries/Win64) belongs to the game's top folder in a Games folder
			for _, root := range folderRoots() {
				if r, err := filepath.Rel(root, dir); err == nil && r != "." && !strings.HasPrefix(r, "..") {
					top := filepath.Join(root, strings.Split(filepath.ToSlash(r), "/")[0])
					if r2, err := filepath.Rel(top, exe); err == nil && !strings.HasPrefix(r2, "..") {
						dir, rel = top, r2
					}
					break
				}
			}
			out = append(out, InvItem{Name: name, Folder: dir, Exe: filepath.ToSlash(rel), Args: args, Source: "steam-shortcut",
				Proton: runtime.GOOS != "windows" && isWinExe(rel)})
		}
	}
	return out
}

func isWinExe(p string) bool {
	l := strings.ToLower(p)
	return strings.HasSuffix(l, ".exe") || strings.HasSuffix(l, ".bat")
}

// ---------- game folders ----------

func folderRoots() []string {
	h, _ := os.UserHomeDir()
	var r []string
	if runtime.GOOS == "windows" {
		r = []string{`C:\Games`, `D:\Games`, `E:\Games`, filepath.Join(h, "Games")}
		for _, pf := range []string{os.Getenv("ProgramFiles(x86)"), os.Getenv("ProgramFiles")} {
			if pf != "" {
				r = append(r, filepath.Join(pf, "GOG Galaxy", "Games"))
			}
		}
	} else {
		r = []string{filepath.Join(h, "Games"), filepath.Join(h, "Games", "Heroic")}
		m, _ := filepath.Glob("/run/media/*/*/Games")
		r = append(r, m...)
		m, _ = filepath.Glob("/run/media/*/Games")
		r = append(r, m...)
	}
	return r
}

var skipFolders = regexp.MustCompile(`(?i)^(heroic|prefixes|homegames|\.prefixes|steam|steamlibrary|lutris|bottles|emulation|roms|bios|saves|legendary|gog|itch|\..*)$`)
var badExe = regexp.MustCompile(`(?i)(unins|setup|install|redist|vcredist|dxsetup|directx|crash|report|launcherhelper|updater|dotnet|ue4prereq|easyanticheat|be_service|cleanup)`)

// bestExe finds the start file of a game folder: the largest .exe (Windows game) or executable file (Linux game) in the
// folder or one level down, leaving out installers and helpers.
func bestExe(dir string) (string, bool) {
	type cand struct {
		rel  string
		size int64
		win  bool
	}
	var cs []cand
	for _, pattern := range []string{"*", filepath.Join("*", "*")} {
		m, _ := filepath.Glob(filepath.Join(dir, pattern))
		for _, p := range m {
			fi, err := os.Stat(p)
			if err != nil || !fi.Mode().IsRegular() || badExe.MatchString(filepath.Base(p)) {
				continue
			}
			rel, _ := filepath.Rel(dir, p)
			switch {
			case isWinExe(p):
				cs = append(cs, cand{rel, fi.Size(), true})
			case runtime.GOOS != "windows" && fi.Mode()&0o111 != 0 && !strings.Contains(filepath.Base(p), ".") && fi.Size() > 512<<10:
				cs = append(cs, cand{rel, fi.Size(), false})
			case runtime.GOOS != "windows" && strings.HasSuffix(p, ".x86_64"):
				cs = append(cs, cand{rel, fi.Size(), false})
			}
		}
		if len(cs) > 0 {
			break
		}
	}
	if len(cs) == 0 {
		return "", false
	}
	sort.Slice(cs, func(i, j int) bool { return cs[i].size > cs[j].size })
	return filepath.ToSlash(cs[0].rel), cs[0].win
}

func (c *Config) fromFolders() []InvItem {
	var out []InvItem
	for _, root := range folderRoots() {
		ents, err := os.ReadDir(root)
		if err != nil {
			continue
		}
		for _, e := range ents {
			if !e.IsDir() || skipFolders.MatchString(e.Name()) {
				continue
			}
			dir := filepath.Join(root, e.Name())
			exe, win := bestExe(dir)
			if exe == "" || emuNames.MatchString(e.Name()) {
				continue
			}
			out = append(out, InvItem{Name: e.Name(), Folder: dir, Exe: exe, Source: "folder", Proton: runtime.GOOS != "windows" && win})
		}
	}
	return out
}

// scanGames returns this device's games outside Steam, each with its size (up to 200,000 files a folder).
func (c *Config) scanGames() []InvItem {
	inst, _ := filepath.Abs(c.InstallRoot)
	var manual []InvItem
	for _, m := range c.ManualFolders {
		manual = append(manual, InvItem{Name: m.Name, Folder: m.Folder, Exe: m.Exe, Source: "manual", Proton: runtime.GOOS != "windows" && isWinExe(m.Exe)})
	}
	all := append(append(manual, c.fromShortcuts()...), c.fromFolders()...)
	haveRom := map[string]bool{}
	for _, it := range all {
		if it.Kind == "rom" {
			haveRom[strings.ToLower(filepath.ToSlash(filepath.Join(it.Folder, filepath.FromSlash(it.Exe))))] = true
			haveRom[it.System+"|"+romKey(it.Name)] = true // a second copy of the same game (an archive beside it) is left out
		}
	}
	all = append(all, fromRoms(haveRom)...)
	seen := map[string]bool{}
	var out []InvItem
	deadline := time.Now().Add(3 * time.Minute)
	for _, it := range all {
		abs, err := filepath.Abs(it.Folder)
		if err != nil {
			continue
		}
		h, _ := os.UserHomeDir()
		if abs == h || abs == filepath.Dir(abs) || (inst != "" && (abs == inst || strings.HasPrefix(abs, inst+string(os.PathSeparator)))) {
			continue
		}
		if it.Kind == "rom" && len(it.Only) > 0 { // the file alone
			fi, err := os.Stat(filepath.Join(abs, filepath.FromSlash(it.Only[0])))
			if err != nil {
				continue
			}
			k := strings.ToLower(abs + "|" + strings.Join(it.Only, "|"))
			if seen[k] {
				continue
			}
			seen[k] = true
			it.Folder = abs
			sum := sha1.Sum([]byte(k))
			it.Key, it.Bytes, it.Files = hex.EncodeToString(sum[:8]), fi.Size(), 1
			out = append(out, it)
			continue
		}
		if _, err := os.Stat(filepath.Join(abs, marker)); err == nil {
			continue // an Armillary install
		}
		k := strings.ToLower(abs)
		if len(it.Only) > 0 {
			k += "|" + strings.ToLower(strings.Join(it.Only, "|"))
		}
		if seen[k] {
			continue
		}
		seen[k] = true
		it.Folder = abs
		sum := sha1.Sum([]byte(k))
		it.Key = hex.EncodeToString(sum[:8])
		counted := time.Now().Before(deadline)
		if counted {
			n := 0
			_ = filepath.Walk(abs, func(p string, fi os.FileInfo, err error) error {
				if err != nil {
					return nil
				}
				if fi.Mode().IsRegular() {
					it.Bytes += fi.Size()
					it.Files++
				}
				n++
				if n > 200000 {
					return filepath.SkipAll
				}
				return nil
			})
		}
		if !counted {
			it.Bytes, it.Files = -1, -1 // sizes come with the next scan
		} else if it.Files == 0 {
			continue
		}
		out = append(out, it)
	}
	sort.Slice(out, func(i, j int) bool { return strings.ToLower(out[i].Name) < strings.ToLower(out[j].Name) })
	return out
}

func (c *Config) sendInventory() error {
	items := c.scanGames()
	return c.req("POST", "/api/agent/inventory", map[string]any{"games": items}, nil)
}
