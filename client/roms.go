// Emulated games (2.1, 20 Dec): ROMs in EmuDeck's Emulation/roms/<system> folder, found from Steam shortcuts that run an
// EmuDeck launcher with a ROM (Steam ROM Manager writes the launcher and the ROM together into the shortcut's Exe) and
// from ROM files without a shortcut. They travel like games: the item is the ROM's own folder, or the ROM file alone
// when it sits loose in the system folder (Only). On another device with EmuDeck they install into its
// Emulation/roms/<system>/<game>/ and get a Steam shortcut to that device's own launcher.
package main

import (
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
)

// emuRoots lists this device's EmuDeck folders (the one holding roms/ and tools/launchers/).
func emuRoots() []string {
	if runtime.GOOS == "windows" {
		return nil
	}
	h, _ := os.UserHomeDir()
	cands := []string{filepath.Join(h, "Emulation")}
	for _, g := range []string{"/run/media/*/*/Emulation", "/run/media/*/Emulation", "/run/media/*/*/*/Emulation"} {
		m, _ := filepath.Glob(g)
		cands = append(cands, m...)
	}
	var out []string
	seen := map[string]bool{}
	for _, c := range cands {
		if fi, err := os.Stat(filepath.Join(c, "roms")); err != nil || !fi.IsDir() {
			continue
		}
		if r, err := filepath.EvalSymlinks(c); err == nil && !seen[r] {
			seen[r] = true
			out = append(out, c)
		}
	}
	return out
}

// emuLauncher is the launcher script on this device (tools/launchers/<name>), or "".
func emuLauncher(name string) string {
	if name == "" || strings.Contains(name, "/") {
		return ""
	}
	for _, r := range emuRoots() {
		p := filepath.Join(r, "tools", "launchers", name)
		if fi, err := os.Stat(p); err == nil && fi.Mode().IsRegular() {
			return p
		}
	}
	return ""
}

// splitCmd splits a command line on spaces, keeping quoted parts together (quotes removed).
func splitCmd(s string) []string {
	var out []string
	var cur strings.Builder
	q := rune(0)
	in := false
	for _, r := range s {
		switch {
		case q != 0 && r == q:
			q = 0
		case q == 0 && (r == '"' || r == '\''):
			q, in = r, true
		case q == 0 && (r == ' ' || r == '\t'):
			if in {
				out = append(out, cur.String())
				cur.Reset()
				in = false
			}
		default:
			cur.WriteRune(r)
			in = true
		}
	}
	if in {
		out = append(out, cur.String())
	}
	return out
}

var romSys = regexp.MustCompile(`^(.*/Emulation)/roms/([^/]+)/(.+)$`)
var romExt = regexp.MustCompile(`(?i)\.(iso|cso|chd|cue|rvz|wbfs|gcm|nsp|xci|3ds|cia|gba|gbc|gb|nds|nes|sfc|smc|n64|z64|v64|md|gen|sms|gg|pbp|zip|7z|xex|wua|wux|rpx|pkg|vpk|a26|lnx|pce|ws|wsc|ngp|ngc|32x|sg)$`)

// romItem builds the inventory item for a ROM at an absolute path (inside Emulation/roms/<system>/).
func romItem(name, rom, launcher, tmpl string) (InvItem, bool) {
	m := romSys.FindStringSubmatch(filepath.ToSlash(rom))
	if m == nil {
		return InvItem{}, false
	}
	sys, rest := m[2], m[3]
	sysDir := filepath.Join(filepath.FromSlash(m[1]), "roms", sys)
	parts := strings.Split(rest, "/")
	it := InvItem{Name: name, Kind: "rom", System: sys, Emulator: launcher, Args: tmpl, Source: "emulated"}
	switch {
	case len(parts) == 1: // loose in the system folder: the file alone
		it.Folder, it.Exe, it.Only = sysDir, parts[0], []string{parts[0]}
	case sys == "xbox360" && parts[0] == "roms" && len(parts) >= 3: // EmuDeck's Xenia keeps games in xbox360/roms/<game>/
		it.Folder, it.Exe = filepath.Join(sysDir, "roms", parts[1]), strings.Join(parts[2:], "/")
	default:
		it.Folder, it.Exe = filepath.Join(sysDir, parts[0]), strings.Join(parts[1:], "/")
	}
	if fi, err := os.Stat(filepath.Join(it.Folder, filepath.FromSlash(it.Exe))); err != nil || !fi.Mode().IsRegular() {
		return InvItem{}, false
	}
	return it, true
}

// romFromShortcut reads an emulated game from a Steam shortcut: the launcher (tools/launchers/<x>.sh) and the ROM can sit
// in the Exe field together, or the ROM in the launch options. The launch options keep the ROM as {rom}.
func romFromShortcut(name, exeField, opts string) (InvItem, bool) {
	words := splitCmd(exeField + " " + opts)
	if len(words) < 2 {
		return InvItem{}, false
	}
	launcher := words[0]
	if !strings.Contains(filepath.ToSlash(launcher), "/tools/launchers/") {
		return InvItem{}, false
	}
	var args []string
	rom := ""
	for _, w := range words[1:] {
		p := w
		if len(p) > 2 && p[1] == ':' && (p[0] == 'Z' || p[0] == 'z') { // a Windows emulator's Z: drive
			p = p[2:]
		}
		if rom == "" && strings.Contains(p, "/Emulation/roms/") && romExt.MatchString(p) {
			rom = p
			args = append(args, `"{rom}"`)
			continue
		}
		if strings.ContainsAny(w, " ") {
			w = `"` + w + `"`
		}
		args = append(args, w)
	}
	if rom == "" {
		return InvItem{}, false
	}
	clean := regexp.MustCompile(`\s*\((Ryujinx|Yuzu|Citra|Cemu|RPCS3|Xenia|Dolphin|RetroArch|PCSX2|DuckStation|PPSSPP|Vita3K|shadPS4|Azahar|melonDS)\)\s*$`).ReplaceAllString(name, "")
	return romItem(clean, rom, filepath.Base(launcher), strings.Join(args, " "))
}

// romKey compares game names across punctuation and case: "Midnight Club: Los Angeles" and "Midnight Club - Los Angeles".
func romKey(s string) string {
	var b strings.Builder
	for _, r := range strings.ToLower(s) {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// defaultEmu gives the launcher and launch options for a ROM that has no Steam shortcut, by system.
var defaultEmu = map[string][2]string{
	"switch": {"ryujinx.sh", `--fullscreen "{rom}"`}, "wiiu": {"cemu.sh", `-f -g "{rom}"`}, "ps3": {"rpcs3.sh", `--no-gui "{rom}"`},
	"ps2": {"pcsx2-qt.sh", `-batch -fullscreen "{rom}"`}, "psx": {"duckstation.sh", `-batch -fullscreen "{rom}"`},
	"psp": {"ppsspp.sh", `"{rom}"`}, "gc": {"dolphin-emu.sh", `-b -e "{rom}"`}, "wii": {"dolphin-emu.sh", `-b -e "{rom}"`},
	"xbox360": {"xenia.sh", `"{rom}"`}, "n3ds": {"azahar.sh", `"{rom}"`}, "psvita": {"vita3k.sh", `"{rom}"`},
}

// fromRoms finds ROM files without a Steam shortcut: loose in a system folder, or one per game folder.
func fromRoms(have map[string]bool) []InvItem {
	var out []InvItem
	for _, root := range emuRoots() {
		systems, _ := os.ReadDir(filepath.Join(root, "roms"))
		for _, s := range systems {
			if !s.IsDir() {
				continue
			}
			sysDir := filepath.Join(root, "roms", s.Name())
			scan := []string{sysDir}
			if s.Name() == "xbox360" {
				scan = []string{filepath.Join(sysDir, "roms")}
			}
			for _, d := range scan {
				ents, _ := os.ReadDir(d)
				for _, e := range ents {
					p := filepath.Join(d, e.Name())
					var rom string
					if e.IsDir() {
						if strings.HasPrefix(e.Name(), ".") || skipFolders.MatchString(e.Name()) {
							continue
						}
						sub, _ := os.ReadDir(p)
						var best int64
						for _, f := range sub {
							if fi, err := f.Info(); err == nil && fi.Mode().IsRegular() && romExt.MatchString(f.Name()) && fi.Size() > best {
								best, rom = fi.Size(), filepath.Join(p, f.Name())
							}
						}
					} else if romExt.MatchString(e.Name()) {
						rom = p
					}
					if rom == "" || have[strings.ToLower(filepath.ToSlash(rom))] {
						continue
					}
					base := strings.TrimSuffix(filepath.Base(rom), filepath.Ext(rom))
					if regexp.MustCompile(`(?i)^\[(update|dlc)\]`).MatchString(base) {
						continue // an update or DLC file belongs to its game
					}
					name := strings.TrimSpace(regexp.MustCompile(`\s*[\[(][^\])]*[\])]`).ReplaceAllString(base, ""))
					if name == "" {
						name = base
					}
					if have[s.Name()+"|"+romKey(name)] {
						continue
					}
					emu := defaultEmu[s.Name()]
					if it, ok := romItem(name, rom, emu[0], emu[1]); ok {
						have[s.Name()+"|"+romKey(name)] = true
						out = append(out, it)
					}
				}
			}
		}
	}
	return out
}
