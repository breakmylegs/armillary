//go:build windows

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
)

// hide keeps helper programs (reg, powershell) from flashing a console window from the windowed app.
func hide(cmd *exec.Cmd) *exec.Cmd {
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000} // CREATE_NO_WINDOW
	return cmd
}

func menuDir() string {
	return filepath.Join(os.Getenv("APPDATA"), "Microsoft", "Windows", "Start Menu", "Programs", "Home Games")
}

func psq(s string) string { return "'" + strings.ReplaceAll(s, "'", "''") + "'" }

func makeLink(lnk, target, dir, args string) error {
	_ = os.MkdirAll(filepath.Dir(lnk), 0o755)
	ps := "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + psq(lnk) + ");$s.TargetPath=" + psq(target) + ";$s.WorkingDirectory=" + psq(dir) +
		";$s.Arguments=" + psq(args) + ";$s.Save()"
	return hide(exec.Command("powershell", "-NoProfile", "-NonInteractive", "-Command", ps)).Run()
}

// addMenuEntry puts a Start menu shortcut for an installed game (Start menu, Home Games, <name>) and returns its path.
func addMenuEntry(id string, in Installed) string {
	lnk := filepath.Join(menuDir(), safeName(in.Name)+".lnk")
	exe := filepath.Join(in.Path, filepath.FromSlash(in.Exe))
	if makeLink(lnk, exe, filepath.Dir(exe), in.Args) != nil {
		return ""
	}
	return lnk
}

func removeMenuEntry(id string, in Installed) {
	_ = os.Remove(filepath.Join(menuDir(), safeName(in.Name)+".lnk"))
}

// appPath is where the app installs itself: %LOCALAPPDATA%\HomeGames\homegames.exe.
func appPath() string {
	d := os.Getenv("LOCALAPPDATA")
	if d == "" {
		return ""
	}
	return filepath.Join(d, "HomeGames", "homegames.exe")
}

// addAppEntry makes the Start menu entry for Home Games itself (Start menu, Home Games, Home Games).
func addAppEntry(exe string) {
	if exe == "" {
		return
	}
	lnk := filepath.Join(menuDir(), "Home Games app.lnk") // not "Home Games.lnk", which a game of that name could take
	if _, err := os.Stat(lnk); err == nil {
		return
	}
	_ = makeLink(lnk, exe, filepath.Dir(exe), "")
}

func desktopDir() string {
	for _, d := range []string{filepath.Join(os.Getenv("USERPROFILE"), "Desktop"), filepath.Join(os.Getenv("OneDrive"), "Desktop")} {
		if fi, err := os.Stat(d); err == nil && fi.IsDir() && d != "Desktop" {
			return d
		}
	}
	return ""
}

// addDesktopEntry puts a shortcut to the game on the desktop.
func addDesktopEntry(id string, in Installed) string {
	d := desktopDir()
	if d == "" {
		return ""
	}
	lnk := filepath.Join(d, safeName(in.Name)+".lnk")
	exe := filepath.Join(in.Path, filepath.FromSlash(in.Exe))
	if makeLink(lnk, exe, filepath.Dir(exe), in.Args) != nil {
		return ""
	}
	return lnk
}

func launchAgent() string { return "" }
