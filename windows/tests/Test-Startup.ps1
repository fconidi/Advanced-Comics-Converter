#Requires -Version 5.1
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $ProjectRoot 'ComicsConverter.Core.psm1') -Force
$work = Join-Path ([IO.Path]::GetTempPath()) ('acc-startup-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
$originalData = $env:LOCALAPPDATA
try {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'Start-ACC.ps1') -Destination $work
    $env:LOCALAPPDATA = Join-Path $work 'data'
    $hostExecutable = (Get-Process -Id $PID).Path
    $started = Invoke-AccProcess $hostExecutable @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $work 'Start-ACC.ps1'), '-NoErrorDialog') -TimeoutSeconds 20
    if ($started.TimedOut) { throw 'Startup failure handler must return without hanging' }
    if ($started.ExitCode -eq 0) { throw 'Missing startup module must fail' }
    $log = Join-Path $env:LOCALAPPDATA 'ACC-Windows/startup-error.log'
    if (-not (Test-Path -LiteralPath $log)) { throw 'Missing startup module must be logged' }
    if ([IO.File]::ReadAllText($log) -notmatch 'ComicsConverter.Localization') { throw 'Startup log must identify the missing module' }
    Write-Host 'PASS: startup failures are logged even when localization cannot load' -ForegroundColor Green
} finally {
    $env:LOCALAPPDATA = $originalData
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
