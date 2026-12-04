#Requires -Version 5.1
param([switch]$SmokeTest, [string]$ReportFile, [switch]$LauncherManaged, [string]$Language = 'Auto', [switch]$NoErrorDialog)
$ErrorActionPreference = 'Stop'
$text = @{StartupError='ACC-Windows - Startup error'; LogDetails='Details: {0}'}
try {
    Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Localization.psm1') -Force
    $text = Get-AccTranslations -Language $Language
    if ($SmokeTest) {
        Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1') -Force
        $dependencies = Get-AccDependencies -RequireRar
        if (-not $dependencies.Ready) { throw ($dependencies.Missing -join '; ') }
        $gui = & (Join-Path $PSScriptRoot 'Advanced-Comics-Converter-GUI.ps1') -SmokeTest -Language $Language
        $report = [pscustomobject]@{Dependencies=$dependencies; GUI=(($gui -join [Environment]::NewLine) | ConvertFrom-Json)} | ConvertTo-Json -Depth 6
        if ($ReportFile) { [IO.File]::WriteAllText([IO.Path]::GetFullPath($ReportFile), $report) }
        else { $report }
        return
    }
    & (Join-Path $PSScriptRoot 'Advanced-Comics-Converter-GUI.ps1') -Language $Language
} catch {
    if ($SmokeTest -or $LauncherManaged) { throw }
    $message = $_.Exception.Message
    $log = $null
    try {
        $root = Join-Path $env:LOCALAPPDATA 'ACC-Windows'
        [void][IO.Directory]::CreateDirectory($root)
        $log = Join-Path $root 'startup-error.log'
        [IO.File]::WriteAllText($log, ($_ | Out-String), (New-Object Text.UTF8Encoding($false)))
    } catch { $log = $null }
    if ($log) { $message += "`r`n`r`n" + ($text.LogDetails -f $log) }
    if ($NoErrorDialog) { [Console]::Error.WriteLine($message) }
    else {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [void][Windows.Forms.MessageBox]::Show($message, $text.StartupError, 'OK', 'Error')
        } catch { [Console]::Error.WriteLine($message) }
    }
    exit 1
}
