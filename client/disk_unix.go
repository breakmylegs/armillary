//go:build !windows

package main

import "syscall"

// freeBytes is the space free to this user on the file system holding path (0 when it cannot be read).
func freeBytes(path string) int64 {
	var s syscall.Statfs_t
	if err := syscall.Statfs(path, &s); err != nil {
		return 0
	}
	return int64(s.Bavail) * int64(s.Bsize)
}
