package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func testArchive(t *testing.T, entries map[string][]byte, declared map[string][]byte) []byte {
	t.Helper()
	files := make(map[string]string)
	for name, content := range declared {
		files[name] = hashBytes(content)
	}
	manifest, err := json.Marshal(map[string]any{"Version": "2.1.0", "Files": files})
	if err != nil {
		t.Fatal(err)
	}
	var data bytes.Buffer
	w := zip.NewWriter(&data)
	for name, content := range entries {
		stream, err := w.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := stream.Write(content); err != nil {
			t.Fatal(err)
		}
	}
	stream, err := w.Create("BUILD-MANIFEST.json")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := stream.Write(manifest); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return data.Bytes()
}

func hashBytes(data []byte) string { return fmt.Sprintf("%x", sha256.Sum256(data)) }

func TestExtractsAndVerifiesPayload(t *testing.T) {
	entries := map[string][]byte{"runtime/python.exe": []byte("native"), "licenze/LICENSE.txt": []byte("license"), "fumetti/è.txt": []byte("unicode")}
	directory := t.TempDir()
	manifest, err := extractPayload(testArchive(t, entries, entries), directory)
	if err != nil {
		t.Fatal(err)
	}
	if manifest.Version != "2.1.0" || len(manifest.Files) != 3 {
		t.Fatal(manifest)
	}
	for name, content := range entries {
		actual, err := os.ReadFile(filepath.Join(directory, filepath.FromSlash(name)))
		if err != nil || !bytes.Equal(content, actual) {
			t.Fatalf("%s: %v", name, err)
		}
	}
}

func TestRejectsWindowsEscapeAndAliasPathsBeforeWriting(t *testing.T) {
	for _, name := range []string{"../escape", "/rooted", "C:/drive", "sub\\escape", "sub/file:stream", "sub/./file", "sub//file", "file.", "dir /file", "CON.txt", "sub/LPT1", "sub/LPT¹.txt"} {
		t.Run(name, func(t *testing.T) {
			entries := map[string][]byte{"good.txt": []byte("ok"), name: []byte("bad")}
			directory := t.TempDir()
			if _, err := extractPayload(testArchive(t, entries, entries), directory); err == nil {
				t.Fatal("unsafe path accepted")
			}
			if _, err := os.Stat(filepath.Join(directory, "good.txt")); !os.IsNotExist(err) {
				t.Fatal("wrote before validation")
			}
		})
	}
}

func TestRejectsMissingUnexpectedAndCaseDuplicateFiles(t *testing.T) {
	for _, entries := range []map[string][]byte{{}, {"unknown.txt": []byte("bad")}, {"good.txt": []byte("ok"), "GOOD.TXT": []byte("ok")}} {
		if _, err := extractPayload(testArchive(t, entries, map[string][]byte{"good.txt": []byte("ok")}), t.TempDir()); err == nil {
			t.Fatal("invalid file set accepted")
		}
	}
}

func TestRejectsDamagedContent(t *testing.T) {
	if _, err := extractPayload(testArchive(t, map[string][]byte{"good.txt": []byte("damaged")}, map[string][]byte{"good.txt": []byte("ok")}), t.TempDir()); err == nil {
		t.Fatal("bad hash accepted")
	}
}

func TestParsesOnlySupportedDiagnosticModes(t *testing.T) {
	for _, args := range [][]string{{}, {"-SmokeTest", "-ReportFile", "report è.json"}} {
		if _, err := parseArguments(args); err != nil {
			t.Fatal(args, err)
		}
	}
	for _, args := range [][]string{{"--self-test", "r"}, {"-SmokeTest"}, {"-ReportFile", "r"}, {"unknown"}} {
		if _, err := parseArguments(args); err == nil {
			t.Fatal("invalid arguments accepted", args)
		}
	}
}

func TestKeepsPowerShellArgumentsSeparate(t *testing.T) {
	args := powerShellArguments(`C:\app & test\Start-ACC.ps1`, launchOptions{Mode: "smoke", ReportPath: `C:\report è.json`})
	if args[len(args)-1] != `C:\report è.json` || !contains(args, "-STA") || !contains(args, "-SmokeTest") || !contains(args, "-LauncherManaged") {
		t.Fatal(args)
	}
	if contains(args, "-WindowStyle") || contains(args, "Hidden") {
		t.Fatal("PowerShell must not request hidden GUI windows", args)
	}
}

func contains(items []string, value string) bool {
	for _, item := range items {
		if item == value {
			return true
		}
	}
	return false
}

func TestReturnsChildExitCode(t *testing.T) {
	if os.Getenv("ACC_LAUNCHER_EXIT_HELPER") == "1" {
		os.Exit(42)
	}
	command := exec.Command(os.Args[0], "-test.run=^TestReturnsChildExitCode$")
	command.Env = append(os.Environ(), "ACC_LAUNCHER_EXIT_HELPER=1")
	if code := errorExitCode(fmt.Errorf("child failed: %w", command.Run())); code != 42 {
		t.Fatalf("lost child error: %d", code)
	}
}

func TestDiagnosticOutputIsBounded(t *testing.T) {
	buffer := &limitedOutput{limit: 16}
	for _, chunk := range []string{"first-output", "second-output", "final"} {
		if n, err := buffer.Write([]byte(chunk)); n != len(chunk) || err != nil {
			t.Fatal(n, err)
		}
	}
	if len(buffer.String()) != 16 || !strings.HasSuffix(buffer.String(), "final") {
		t.Fatal(buffer.String())
	}
}
