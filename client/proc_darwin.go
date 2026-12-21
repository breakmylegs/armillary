//go:build darwin

package main

// The Mac version (2.0, 20 Dec 2026): the app lives in ~/Applications/Home Games, starts at sign-in through a launch
// agent, and puts an alias (a symbolic link) of each installed game on the desktop. Native Mac games (.app bundles or
// executables) install and play; Windows games can be downloaded, but need CrossOver or a similar tool to run.

import (
	"os"
	"os/exec"
	"path/filepath"
)

func hide(cmd *exec.Cmd) *exec.Cmd { return cmd }

func home() string {
	h, _ := os.UserHomeDir()
	return h
}

// Macs have no app menu entries to write; the Applications folder and the desktop alias serve instead.
func addMenuEntry(id string, in Installed) string { return "" }
func removeMenuEntry(id string, in Installed)     {}

func appPath() string { return filepath.Join(home(), "Applications", "Home Games", "homegames") }

func addAppEntry(exe string) {}

func desktopDir() string {
	d := filepath.Join(home(), "Desktop")
	if fi, err := os.Stat(d); err == nil && fi.IsDir() {
		return d
	}
	return ""
}

// addDesktopEntry puts an alias of the game (its .app bundle or start file) on the desktop.
func addDesktopEntry(id string, in Installed) string {
	d := desktopDir()
	if d == "" {
		return ""
	}
	target := filepath.Join(in.Path, filepath.FromSlash(in.Exe))
	link := filepath.Join(d, safeName(in.Name))
	_ = os.Remove(link)
	if os.Symlink(target, link) != nil {
		return ""
	}
	return link
}

func launchAgent() string {
	return filepath.Join(home(), "Library", "LaunchAgents", "com.homegames.agent.plist")
}
