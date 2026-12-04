package main

import (
	"context"
	_ "embed"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

//go:embed payload.zip
var payload []byte

var version = "2.4.0"

func main() {
	if err := run(os.Args[1:]); err != nil {
		message := err.Error()
		if log, logErr := writeStartupLog(message); logErr == nil {
			message += "\n\nDetails: " + log
		}
		if len(os.Args) > 1 {
			fmt.Fprintln(os.Stderr, message)
		} else {
			showError(message)
		}
		os.Exit(errorExitCode(err))
	}
}

func run(args []string) error {
	options, err := parseArguments(args)
	if err != nil {
		return err
	}
	if options.ReportPath != "" {
		options.ReportPath, err = filepath.Abs(options.ReportPath)
		if err != nil {
			return err
		}
	}
	directory, err := os.MkdirTemp("", "ACCWindows-"+version+"-")
	if err != nil {
		return fmt.Errorf("Unable to create the temporary folder: %w", err)
	}
	defer os.RemoveAll(directory)
	manifest, err := extractPayload(payload, directory)
	if err != nil {
		return err
	}
	if manifest.Version != version {
		return fmt.Errorf("Application and package versions do not match")
	}
	powershell, err := powerShellPath()
	if err != nil {
		return err
	}
	if info, err := os.Stat(powershell); err != nil || info.IsDir() {
		return fmt.Errorf("Windows PowerShell 5.1 not found: %s", powershell)
	}
	ctx := context.Background()
	if options.Mode == "smoke" {
		var cancel context.CancelFunc
		ctx, cancel = context.WithTimeout(ctx, 3*time.Minute)
		defer cancel()
	}
	command := exec.CommandContext(ctx, powershell, powerShellArguments(filepath.Join(directory, "Start-ACC.ps1"), options)...)
	_, err = execute(command, directory)
	return err
}

func execute(command *exec.Cmd, directory string) (string, error) {
	command.Dir = directory
	command.Env = append(os.Environ(), "PYTHONUTF8=1")
	// Suppress the console without setting STARTUPINFO's SW_HIDE for GUI windows.
	// https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags
	command.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
	command.WaitDelay = 3 * time.Second
	buffer := &limitedOutput{limit: 64 * 1024}
	command.Stdout, command.Stderr = buffer, buffer
	err := command.Run()
	output := strings.TrimSpace(buffer.String())
	if err != nil {
		return "", fmt.Errorf("ACC startup failed: %w\n%s", err, output)
	}
	return output, nil
}

func writeReport(name string, data []byte) error {
	handle, err := os.CreateTemp(filepath.Dir(name), ".acc-report-*.json")
	if err != nil {
		return err
	}
	defer os.Remove(handle.Name())
	_, writeErr := handle.Write(data)
	closeErr := handle.Close()
	if writeErr != nil {
		return writeErr
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(handle.Name(), name)
}

func powerShellPath() (string, error) {
	buffer := make([]uint16, 32768)
	// Use the actual Windows system directory, never a PATH lookup.
	// https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-getsystemdirectoryw
	length, _, err := syscall.NewLazyDLL("kernel32.dll").NewProc("GetSystemDirectoryW").Call(uintptr(unsafe.Pointer(&buffer[0])), uintptr(len(buffer)))
	if length == 0 || length >= uintptr(len(buffer)) {
		return "", fmt.Errorf("System directory unavailable: %v", err)
	}
	return filepath.Join(syscall.UTF16ToString(buffer[:length]), "WindowsPowerShell", "v1.0", "powershell.exe"), nil
}

func writeStartupLog(message string) (string, error) {
	root, err := os.UserCacheDir()
	if err != nil {
		return "", err
	}
	root = filepath.Join(root, "ACC-Windows")
	if err := os.MkdirAll(root, 0700); err != nil {
		return "", err
	}
	log := filepath.Join(root, "startup-error.log")
	return log, os.WriteFile(log, []byte(message+"\n"), 0600)
}

func showError(message string) {
	text, _ := syscall.UTF16PtrFromString(message)
	title, _ := syscall.UTF16PtrFromString("ACC-Windows - Startup error")
	syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(text)), uintptr(unsafe.Pointer(title)), 0x10)
}
