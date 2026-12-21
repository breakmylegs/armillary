// Upload (1.1.0): bring a game folder from this device to the server. The folder is written as one deterministic tar
// stream (files sorted, times to the second, no owners), so the same folder always gives the same bytes. The server
// keeps what it has received and tells us its offset; after any break (network, sleep, restart) we write the stream
// again from the start, hash all of it, and send only the bytes after that offset. At the end the server checks the
// size, SHA-256 and file count, then compresses the game into its library.
package main

import (
	"archive/tar"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"
)

type UploadInfo struct {
	Key    string `json:"key"`
	Name   string `json:"name"`
	Folder string `json:"folder"`
	Exe    string `json:"exe"`
	Bytes  int64  `json:"bytes"`
	Files  int    `json:"files"`
	Only   []string `json:"only,omitempty"` // emulated games: just these files of Folder
}

const chunkSize = 32 << 20

var upBytes func(n, total int64) // bytes sent and the estimated total, for the upload's speed and time left

var uploadMu sync.Mutex
var errCancelled = errors.New("cancelled on the web page")

type upFile struct {
	rel  string
	path string
	info os.FileInfo
}

// listOnly lists the named files of dir (an emulated game's ROM, loose in its system folder); all of dir when only is empty.
func listOnly(dir string, only []string) ([]upFile, int64, error) {
	if len(only) == 0 {
		return listFolder(dir)
	}
	var fs []upFile
	var total int64
	for _, rel := range only {
		if strings.Contains(rel, "..") || filepath.IsAbs(rel) {
			return nil, 0, fmt.Errorf("refusing unsafe path %q", rel)
		}
		p := filepath.Join(dir, filepath.FromSlash(rel))
		fi, err := os.Stat(p)
		if err != nil {
			return nil, 0, err
		}
		if fi.Mode().IsRegular() {
			fs = append(fs, upFile{filepath.ToSlash(rel), p, fi})
			total += fi.Size()
		}
	}
	sort.Slice(fs, func(i, j int) bool { return fs[i].rel < fs[j].rel })
	return fs, total, nil
}

func listFolder(dir string) ([]upFile, int64, error) {
	var fs []upFile
	var total int64
	err := filepath.Walk(dir, func(p string, fi os.FileInfo, err error) error {
		if err != nil {
			return err
		}
		if !fi.Mode().IsRegular() {
			return nil // directories come from the paths; links and devices are left out
		}
		rel, _ := filepath.Rel(dir, p)
		fs = append(fs, upFile{filepath.ToSlash(rel), p, fi})
		total += fi.Size()
		return nil
	})
	sort.Slice(fs, func(i, j int) bool { return fs[i].rel < fs[j].rel })
	return fs, total, err
}

// sender takes the tar stream, hashes every byte, drops the bytes the server already has and PUTs the rest in chunks.
type sender struct {
	c        *Config
	job      int64
	skip     int64 // bytes the server already has
	pos      int64 // bytes of the stream produced so far
	sent     int64 // server offset as last confirmed
	h        hashWriter
	buf      bytes.Buffer
	progress func(int64)
	checking func(int64)
}

type hashWriter struct{ h interface{ Write([]byte) (int, error) } }

func (s *sender) Write(b []byte) (int, error) {
	n := len(b)
	_, _ = s.h.h.Write(b)
	start := s.pos
	s.pos += int64(n)
	if s.pos <= s.skip {
		if s.checking != nil && s.pos>>28 != start>>28 { // every 256 MB while re-reading what the server has
			s.checking(s.pos)
		}
		return n, nil
	}
	if start < s.skip {
		b = b[s.skip-start:]
	}
	s.buf.Write(b)
	if s.buf.Len() >= chunkSize {
		if err := s.flush(); err != nil {
			return 0, err
		}
	}
	return n, nil
}

func (s *sender) flush() error {
	for s.buf.Len() > 0 {
		body := s.buf.Bytes()
		off, err := s.c.putChunk(s.job, s.sent, body)
		if err != nil {
			return err
		}
		if off != s.sent+int64(len(body)) {
			return fmt.Errorf("server offset %d, expected %d", off, s.sent+int64(len(body)))
		}
		s.sent = off
		s.buf.Reset()
		s.progress(s.sent)
	}
	return nil
}

type offsetErr struct{ offset int64 }

func (e offsetErr) Error() string { return fmt.Sprintf("server is at offset %d", e.offset) }

// putChunk sends one chunk, retrying network failures for as long as the job is not cancelled (sleep, Wi-Fi drops).
func (c *Config) putChunk(job, offset int64, body []byte) (int64, error) {
	wait := 5 * time.Second
	for {
		u := fmt.Sprintf("%s/api/agent/uploads/%d?offset=%d", strings.TrimRight(c.Server, "/"), job, offset)
		r, _ := http.NewRequest("PUT", u, bytes.NewReader(body))
		r.ContentLength = int64(len(body))
		r.Header.Set("Authorization", "Bearer "+c.Token)
		r.Header.Set("Content-Type", "application/octet-stream")
		r.Header.Set("User-Agent", "homegames/"+version+" ("+runtime.GOOS+")")
		resp, err := (&http.Client{Timeout: 10 * time.Minute}).Do(r)
		if err == nil {
			var a struct {
				Offset int64  `json:"offset"`
				State  string `json:"state"`
				Error  string `json:"error"`
			}
			_ = json.NewDecoder(io.LimitReader(resp.Body, 1<<16)).Decode(&a)
			resp.Body.Close()
			switch {
			case resp.StatusCode == 200:
				return a.Offset, nil
			case resp.StatusCode == 409 && a.State == "cancelled":
				return 0, errCancelled
			case resp.StatusCode == 409 && a.State == "paused":
				return 0, errPaused
			case resp.StatusCode == 409 && a.State == "":
				return 0, offsetErr{a.Offset}
			case resp.StatusCode == 409:
				return 0, fmt.Errorf("server: %s", a.Error)
			case resp.StatusCode == 507:
				return 0, fmt.Errorf("the server is out of space: %s", a.Error)
			case resp.StatusCode == 401 || resp.StatusCode == 404:
				return 0, fmt.Errorf("server refused the upload (%s)", resp.Status)
			}
			err = fmt.Errorf("server answered %s", resp.Status)
		}
		status.Lock()
		status.UpMessage = "waiting for the network: " + err.Error()
		status.Unlock()
		time.Sleep(wait)
		if wait < time.Minute {
			wait *= 2
		}
	}
}

func (c *Config) uploadOffset(job int64) (int64, string, error) {
	var r struct {
		Offset int64  `json:"offset"`
		State  string `json:"state"`
	}
	err := c.req("GET", fmt.Sprintf("/api/agent/uploads/%d", job), nil, &r)
	return r.Offset, r.State, err
}

// upload sends one game folder; report gets the fraction done and a message.
func (c *Config) upload(job int64, u UploadInfo, report Progress) error {
	uploadMu.Lock()
	defer uploadMu.Unlock()
	fi, err := os.Stat(u.Folder)
	if err != nil || !fi.IsDir() {
		return fmt.Errorf("the game folder %s is not on this device any more", u.Folder)
	}
	if _, err := os.Stat(filepath.Join(u.Folder, filepath.FromSlash(u.Exe))); err != nil {
		return fmt.Errorf("the start file %s is not in %s", u.Exe, u.Folder)
	}
	for attempt := 1; attempt <= 3; attempt++ {
		files, total, err := listOnly(u.Folder, u.Only)
		if err != nil {
			return fmt.Errorf("reading the game folder: %w", err)
		}
		est := total + int64(len(files))*1536 + 2048
		off, state, err := c.uploadOffset(job)
		if err != nil {
			return err
		}
		if state == "cancelled" {
			return errCancelled
		}
		if state == "paused" {
			return errPaused
		}
		h := sha256.New()
		s := &sender{c: c, job: job, skip: off, sent: off, h: hashWriter{h}, progress: func(n int64) {
			if upBytes != nil {
				upBytes(n, est)
			}
			report("uploading", 0.98*float64(n)/float64(max64(est, 1)), fmt.Sprintf("%d of %d MB sent", n>>20, est>>20))
		}}
		if off > 0 {
			report("uploading", 0.98*float64(off)/float64(max64(est, 1)), fmt.Sprintf("checking what was already sent: 0 of %d MB", off>>20))
			s.checking = func(n int64) {
				report("uploading", 0.98*float64(off)/float64(max64(est, 1)), fmt.Sprintf("checking what was already sent: %d of %d MB", n>>20, off>>20))
			}
		}
		tw := tar.NewWriter(s)
		werr := func() error {
			for _, f := range files {
				hd := &tar.Header{Name: f.rel, Mode: int64(f.info.Mode().Perm()), Size: f.info.Size(), ModTime: f.info.ModTime().Truncate(time.Second),
					Typeflag: tar.TypeReg, Format: tar.FormatGNU}
				if runtime.GOOS == "windows" {
					hd.Mode = 0o644
					if isWinExe(f.rel) {
						hd.Mode = 0o755
					}
				}
				if err := tw.WriteHeader(hd); err != nil {
					return err
				}
				in, err := os.Open(f.path)
				if err != nil {
					return err
				}
				n, err := io.Copy(tw, in)
				in.Close()
				if err != nil {
					return err
				}
				if n != f.info.Size() {
					return fmt.Errorf("%s changed while it was being sent", f.rel)
				}
			}
			if err := tw.Close(); err != nil {
				return err
			}
			return s.flush()
		}()
		var oe offsetErr
		switch {
		case werr == nil:
		case errors.Is(werr, errCancelled):
			return werr
		case errors.As(werr, &oe):
			continue // the server's offset moved (an earlier attempt landed): start again from its offset
		default:
			return werr
		}
		if s.pos < off {
			return fmt.Errorf("the folder is now smaller than what the server already has; cancel and bring it again")
		}
		report("checking", 0.99, "the server is checking the upload")
		var fin struct {
			State  string `json:"state"`
			Offset int64  `json:"offset"`
		}
		err = c.req("POST", fmt.Sprintf("/api/agent/uploads/%d/finish", job), map[string]any{"size": s.pos, "sha256": hex.EncodeToString(h.Sum(nil)), "files": len(files)}, &fin)
		if err != nil {
			return err
		}
		return nil
	}
	return errors.New("the upload kept losing its place; try again")
}
