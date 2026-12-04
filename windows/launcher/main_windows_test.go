package main

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"
)

func TestWindowsChildShowsGUIWithoutConsole(t *testing.T) {
	directory := t.TempDir()
	script := filepath.Join(directory, "visible-gui.ps1")
	code := `
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class AccWindowProbe {
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();
}
'@
$form = [Windows.Forms.Form]::new()
try {
    $form.Show()
    [Windows.Forms.Application]::DoEvents()
    [pscustomobject]@{
        Visible = [AccWindowProbe]::IsWindowVisible($form.Handle)
        Console = ([AccWindowProbe]::GetConsoleWindow() -ne [IntPtr]::Zero)
    } | ConvertTo-Json -Compress
} finally { $form.Close(); $form.Dispose() }
`
	if err := os.WriteFile(script, []byte(code), 0600); err != nil {
		t.Fatal(err)
	}
	powershell, err := powerShellPath()
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	command := exec.CommandContext(ctx, powershell, "-NoLogo", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", script)
	output, err := execute(command, directory)
	if err != nil {
		t.Fatal(err)
	}
	var result struct {
		Visible bool
		Console bool
	}
	if err := json.Unmarshal([]byte(output), &result); err != nil {
		t.Fatal(err, output)
	}
	if !result.Visible || result.Console {
		t.Fatalf("GUI must be visible without a console: %+v", result)
	}
}
