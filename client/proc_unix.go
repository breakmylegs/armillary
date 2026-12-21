//go:build !windows && !darwin

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

func hide(cmd *exec.Cmd) *exec.Cmd { return cmd }

func appsDir() string {
	d, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return filepath.Join(d, ".local", "share", "applications")
}

// addMenuEntry adds a desktop menu entry (Desktop Mode, other Linux desktops) that starts the game through the app,
// so Windows games run with umu-launcher, and returns its path. In Gaming Mode the Decky plugin adds the Steam
// shortcut instead.
func addMenuEntry(id string, in Installed) string {
	dir := appsDir()
	if dir == "" {
		return ""
	}
	_ = os.MkdirAll(dir, 0o755)
	name := strings.NewReplacer("\n", " ", "\r", " ").Replace(in.Name)
	s := "[Desktop Entry]\nType=Application\nName=" + name + "\nExec=\"" + installedSelf() + "\" launch " + id + "\nPath=" + in.Path +
		"\nCategories=Game;\nComment=Installed by Armillary\n"
	p := filepath.Join(dir, "homegames-"+id+".desktop")
	if os.WriteFile(p, []byte(s), 0o644) != nil {
		return ""
	}
	return p
}

func removeMenuEntry(id string, in Installed) {
	if d := appsDir(); d != "" {
		_ = os.Remove(filepath.Join(d, "homegames-"+id+".desktop"))
	}
}

// appPath is where the app installs itself: ~/.local/bin/homegames (where the Decky plugin keeps it too).
func appPath() string {
	d, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	return filepath.Join(d, ".local", "bin", "homegames")
}

// addAppEntry makes the menu entry for Armillary itself.
func addAppEntry(exe string) {
	dir := appsDir()
	if exe == "" || dir == "" {
		return
	}
	p := filepath.Join(dir, "homegames.desktop")
	if _, err := os.Stat(p); err == nil {
		return
	}
	_ = os.MkdirAll(dir, 0o755)
	_ = os.WriteFile(p, []byte("[Desktop Entry]\nType=Application\nName=Armillary app\nExec=\""+exe+"\"\nCategories=Game;\nComment=Games from the Armillary server\n"), 0o644)
}

func desktopDir() string {
	h, err := os.UserHomeDir()
	if err != nil {
		return ""
	}
	d := filepath.Join(h, "Desktop")
	if fi, err := os.Stat(d); err == nil && fi.IsDir() {
		return d
	}
	return ""
}

// addDesktopEntry puts a launcher for the game on the desktop (SteamOS Desktop Mode and other Linux desktops).
func addDesktopEntry(id string, in Installed) string {
	d := desktopDir()
	if d == "" {
		return ""
	}
	name := strings.NewReplacer("\n", " ", "\r", " ").Replace(in.Name)
	s := "[Desktop Entry]\nType=Application\nName=" + name + "\nExec=\"" + installedSelf() + "\" launch " + id + "\nPath=" + in.Path +
		"\nCategories=Game;\nComment=Installed by Armillary\n"
	p := filepath.Join(d, safeName(in.Name)+".desktop")
	if os.WriteFile(p, []byte(s), 0o755) != nil {
		return ""
	}
	return p
}

func launchAgent() string { return "" }
