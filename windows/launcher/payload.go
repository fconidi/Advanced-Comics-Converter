package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"strings"
	"sync"
	"unicode/utf8"
)

const maxPayloadBytes = 512 * 1024 * 1024

type buildManifest struct {
	Version string
	Files   map[string]string
}

type launchOptions struct {
	Mode       string
	ReportPath string
}

func safePath(name string) bool {
	if name == "" || !utf8.ValidString(name) || strings.HasPrefix(name, "/") || path.Clean(name) != name || strings.ContainsAny(name, `\<>:"|?*`) {
		return false
	}
	for _, character := range name {
		if character < 32 {
			return false
		}
	}
	for _, part := range strings.Split(name, "/") {
		if part == "." || part == ".." || strings.TrimRight(part, ". ") != part {
			return false
		}
		base := strings.ToUpper(strings.SplitN(part, ".", 2)[0])
		if base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" {
			return false
		}
		if len([]rune(base)) == 4 && (strings.HasPrefix(base, "COM") || strings.HasPrefix(base, "LPT")) {
			if strings.ContainsRune("123456789¹²³", []rune(base)[3]) {
				return false
			}
		}
	}
	return true
}

// Validate the full file list before writing; verify every extracted SHA-256.
// https://pkg.go.dev/archive/zip#NewReader
func extractPayload(data []byte, directory string) (*buildManifest, error) {
	reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		return nil, fmt.Errorf("Invalid embedded archive: %w", err)
	}
	if len(reader.File) > 2000 {
		return nil, fmt.Errorf("Too many files in the package")
	}
	entries := make(map[string]*zip.File)
	folded := make(map[string]bool)
	var total uint64
	for _, file := range reader.File {
		lower := strings.ToLower(file.Name)
		if !safePath(file.Name) || !file.Mode().IsRegular() || folded[lower] || file.UncompressedSize64 > maxPayloadBytes {
			return nil, fmt.Errorf("Invalid embedded file: %s", file.Name)
		}
		total += file.UncompressedSize64
		if total > maxPayloadBytes {
			return nil, fmt.Errorf("Package too large")
		}
		folded[lower] = true
		entries[file.Name] = file
	}
	manifestFile := entries["BUILD-MANIFEST.json"]
	if manifestFile == nil || manifestFile.UncompressedSize64 > 2*1024*1024 {
		return nil, fmt.Errorf("Missing or invalid package manifest")
	}
	stream, err := manifestFile.Open()
	if err != nil {
		return nil, err
	}
	manifestData, readErr := io.ReadAll(io.LimitReader(stream, 2*1024*1024+1))
	closeErr := stream.Close()
	if readErr != nil {
		return nil, readErr
	}
	if closeErr != nil {
		return nil, closeErr
	}
	var manifest buildManifest
	if err := json.Unmarshal(manifestData, &manifest); err != nil {
		return nil, err
	}
	if manifest.Version == "" || len(manifest.Files) == 0 || len(manifest.Files)+1 != len(entries) {
		return nil, fmt.Errorf("Incomplete file list")
	}
	for name, expected := range manifest.Files {
		digest, err := hex.DecodeString(expected)
		if entries[name] == nil || name == "BUILD-MANIFEST.json" || err != nil || len(digest) != sha256.Size {
			return nil, fmt.Errorf("Invalid manifest: %s", name)
		}
		for parent := path.Dir(name); parent != "."; parent = path.Dir(parent) {
			if folded[strings.ToLower(parent)] {
				return nil, fmt.Errorf("Conflicting paths: %s", name)
			}
		}
	}
	for _, file := range reader.File {
		target := filepath.Join(directory, filepath.FromSlash(file.Name))
		if err := os.MkdirAll(filepath.Dir(target), 0700); err != nil {
			return nil, err
		}
		incoming, err := file.Open()
		if err != nil {
			return nil, err
		}
		outgoing, err := os.OpenFile(target, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			incoming.Close()
			return nil, err
		}
		digest := sha256.New()
		count, copyErr := io.Copy(io.MultiWriter(outgoing, digest), io.LimitReader(incoming, maxPayloadBytes+1))
		inErr, outErr := incoming.Close(), outgoing.Close()
		if copyErr != nil {
			return nil, copyErr
		}
		if inErr != nil {
			return nil, inErr
		}
		if outErr != nil {
			return nil, outErr
		}
		if uint64(count) != file.UncompressedSize64 {
			return nil, fmt.Errorf("Invalid size: %s", file.Name)
		}
		if file.Name != "BUILD-MANIFEST.json" && !strings.EqualFold(hex.EncodeToString(digest.Sum(nil)), manifest.Files[file.Name]) {
			return nil, fmt.Errorf("Damaged file: %s", file.Name)
		}
	}
	return &manifest, nil
}

func parseArguments(args []string) (launchOptions, error) {
	if len(args) == 0 {
		return launchOptions{}, nil
	}
	if len(args) == 3 && args[0] == "-SmokeTest" && args[1] == "-ReportFile" && args[2] != "" {
		return launchOptions{Mode: "smoke", ReportPath: args[2]}, nil
	}
	return launchOptions{}, fmt.Errorf("Use ACC-Windows.exe or -SmokeTest -ReportFile report-path.json")
}

// Separate arguments preserve Windows quoting without an intermediate shell.
// https://pkg.go.dev/os/exec#Command
func powerShellArguments(script string, options launchOptions) []string {
	args := []string{"-NoLogo", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", script, "-LauncherManaged"}
	if options.Mode == "smoke" {
		args = append(args, "-SmokeTest", "-ReportFile", options.ReportPath)
	}
	return args
}

func errorExitCode(err error) int {
	if err == nil {
		return 0
	}
	var exit *exec.ExitError
	if errors.As(err, &exit) && exit.ExitCode() > 0 {
		return exit.ExitCode()
	}
	return 1
}

type limitedOutput struct {
	mutex sync.Mutex
	limit int
	data  []byte
}

func (buffer *limitedOutput) Write(data []byte) (int, error) {
	buffer.mutex.Lock()
	defer buffer.mutex.Unlock()
	n := len(data)
	if n >= buffer.limit {
		buffer.data = append(buffer.data[:0], data[n-buffer.limit:]...)
	} else {
		buffer.data = append(buffer.data, data...)
		if len(buffer.data) > buffer.limit {
			buffer.data = buffer.data[len(buffer.data)-buffer.limit:]
		}
	}
	return n, nil
}

func (buffer *limitedOutput) String() string {
	buffer.mutex.Lock()
	defer buffer.mutex.Unlock()
	return string(buffer.data)
}
