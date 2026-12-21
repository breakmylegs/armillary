// Install locations (2.0): the default install folder plus the other places on this device a game could go: an SD card
// or USB drive on a Legion Go or other Linux machine (/run/media), other drives on Windows, external volumes on a Mac.
// Each comes with its free space; the web page's install dialog offers them.
package main

import (
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

func (c *Config) locations() []map[string]any {
	seen := map[string]bool{}
	var out []map[string]any
	add := func(path, label string, def bool) {
		p, _ := filepath.Abs(path)
		if seen[strings.ToLower(p)] {
			return
		}
		seen[strings.ToLower(p)] = true
		out = append(out, map[string]any{"path": p, "label": label, "free_bytes": freeAt(p), "default": def})
	}
	add(c.root(), "Default", true)
	switch runtime.GOOS {
	case "windows":
		for d := 'C'; d <= 'Z'; d++ {
			root := string(d) + `:\`
			if _, err := os.Stat(root); err != nil {
				continue
			}
			add(filepath.Join(root, "Games", "HomeGames"), "Drive "+string(d), false)
		}
	case "darwin":
		ents, _ := os.ReadDir("/Volumes")
		for _, e := range ents {
			if e.Name() == "Macintosh HD" || strings.HasPrefix(e.Name(), ".") {
				continue
			}
			add(filepath.Join("/Volumes", e.Name(), "Games", "HomeGames"), e.Name(), false)
		}
	default:
		mounts, _ := filepath.Glob("/run/media/*/*")
		m2, _ := filepath.Glob("/run/media/*")
		for _, m := range append(mounts, m2...) {
			if fi, err := os.Stat(m); err != nil || !fi.IsDir() {
				continue
			}
			if _, err := os.Stat(filepath.Join(m, "lost+found")); err != nil {
				if g, _ := filepath.Glob(filepath.Join(m, "*")); len(g) == 0 {
					continue
				}
			}
			label := "SD card or drive: " + filepath.Base(m)
			add(filepath.Join(m, "Games", "HomeGames"), label, false)
		}
	}
	return out
}
