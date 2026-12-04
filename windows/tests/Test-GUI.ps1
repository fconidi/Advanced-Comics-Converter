#Requires -Version 5.1
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'This runtime test requires Windows; Linux parsing cannot validate WinForms controls.'
}
if ([Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') {
    throw 'Run this test with powershell.exe -STA -NoProfile -File tests\Test-GUI.ps1'
}

$output = & (Join-Path $ProjectRoot 'Advanced-Comics-Converter-GUI.ps1') -SmokeTest
$gui = ($output -join [Environment]::NewLine) | ConvertFrom-Json
if ($gui.Version -notmatch '^\d+\.\d+\.\d+$') { throw 'The GUI must report its application version' }
foreach ($property in @('Resizable', 'ProgressBar', 'CancelButton', 'RetryButton')) {
    if (-not $gui.$property) { throw "The GUI must provide $property" }
}
if (-not $gui.RecursiveDefault) { throw 'Include subfolders must be on by default' }
Write-Host 'PASS: 6 Windows WinForms smoke assertions; no dialog opened' -ForegroundColor Green
Import-Module (Join-Path $ProjectRoot 'ComicsConverter.Localization.psm1') -Force
foreach ($language in @('en','it','es','de','fr','ja-JP')) {
    $output = & (Join-Path $ProjectRoot 'Advanced-Comics-Converter-GUI.ps1') -SmokeTest -Language $language
    $gui = ($output -join [Environment]::NewLine) | ConvertFrom-Json
    $expected = Get-AccTranslations -Language $language
    if ($gui.Language -ne (Get-AccLanguage -Language $language)) { throw "Wrong GUI language: $language" }
    if ($gui.ConvertText -cne $expected.Convert) { throw "Wrong convert button: $language" }
    if ($gui.OutputLabel -cne $expected.OutputLabel) { throw "Wrong output label: $language" }
    if ($gui.ReadyText -cne $expected.ReadyAdd) { throw "Wrong ready message: $language" }
}
Write-Host 'PASS: 24 localized Windows WinForms assertions; no dialog opened' -ForegroundColor Green
