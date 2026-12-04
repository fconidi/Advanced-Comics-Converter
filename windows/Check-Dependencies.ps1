#Requires -Version 5.1
param([switch]$NoPause, [switch]$Json, [switch]$RequireRar, [string]$Language = 'Auto')
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Localization.psm1') -Force
$text = Get-AccTranslations -Language $Language
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1') -Force
$dependencies = Get-AccDependencies -RequireRar:$RequireRar
if ($Json) { $dependencies | ConvertTo-Json -Depth 5 }
else {
    Write-Host ('ACC-Windows 2.4.0 - ' + $text.DependencyCheck) -ForegroundColor Cyan
    if ($dependencies.Python) { Write-Host "Python: $($dependencies.Python.Path)" }
    if ($dependencies.Details) {
        foreach ($version in $dependencies.Details.Versions.PSObject.Properties) {
            Write-Host "$($version.Name): $($version.Value)"
        }
    }
    if ($dependencies.RarTool) { Write-Host ($text.RarDecoder -f $dependencies.RarTool) }
    elseif (-not $RequireRar) { Write-Host $text.RarMissing -ForegroundColor Yellow }
    if ($dependencies.Ready) {
        Write-Host $text.DependenciesReady -ForegroundColor Green
    } else {
        Write-Host ($text.DependenciesMissing -f ($dependencies.Missing -join '; ')) -ForegroundColor Red
        Write-Host $text.InstallHint
    }
    if (-not $NoPause) { [void](Read-Host $text.PressEnter) }
}
if (-not $dependencies.Ready) { exit 1 }
