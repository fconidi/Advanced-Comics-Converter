#Requires -Version 5.1
<#
.SYNOPSIS
    Installs verified Python/PDF dependencies and 7-Zip using official sources.
    CheckOnly and VerifyDownloads do not install software and do not require elevation.
#>
param([switch]$CheckOnly, [switch]$VerifyDownloads, [switch]$NoPause, [switch]$SkipRar, [string]$Language = 'Auto')
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Localization.psm1') -Force
$text = Get-AccTranslations -Language $Language
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1') -Force
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Install.psm1') -Force
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$exitCode = 1
$logFile = $null
$transcriptStarted = $false
try {
    if ($CheckOnly) {
        $dependencies = Get-AccDependencies -RequireRar:(-not $SkipRar)
        $dependencies | ConvertTo-Json -Depth 5
        $exitCode = 0
        if (-not $dependencies.Ready) { $exitCode = 1 }
    } elseif ($VerifyDownloads) {
        $downloads = @(Test-AccDownloads)
        $downloads | Format-Table Name, StatusCode, Available, Uri -AutoSize
        $exitCode = 0
        if ($downloads | Where-Object { -not $_.Available }) {
            $downloads | Where-Object { -not $_.Available } | ForEach-Object { Write-Host "$($_.Name): $($_.Message)" -ForegroundColor Red }
            $exitCode = 1
        }
    } else {
        if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw $text.InstallWindows }
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw $text.InstallAdmin }
        $data = Get-AccDataDirectory
        [void][IO.Directory]::CreateDirectory($data)
        $logFile = Join-Path $data ('install-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
        Start-Transcript -LiteralPath $logFile | Out-Null
        $transcriptStarted = $true
        Write-Host ('ACC-Windows 2.4.0 - ' + $text.InstallTitle) -ForegroundColor Cyan
        Write-Host $text.InstallSources
        Write-Host $text.LegacyTools
        $restartNeeded = $false
        $pythonState = Get-AccDependencies -PythonOnly
        $rarTool = Get-AccRarTool
        if (-not $pythonState.Ready -or (-not $SkipRar -and -not $rarTool)) {
            $chocolatey = Install-AccChocolatey
            if (-not $pythonState.Ready) {
                $installed = Invoke-AccPackageInstall $chocolatey 'python314' { (Get-AccDependencies -PythonOnly).Ready }
                Write-Host "Python: $($installed.Status) - $($installed.Message)"
                if ($installed.Status -eq 'Failed') { throw $installed.Message }
                if ($installed.Status -eq 'RestartRequired') { $restartNeeded = $true }
            }
            if (-not $SkipRar -and -not $rarTool) {
                $installed = Invoke-AccPackageInstall $chocolatey '7zip' { [bool](Get-AccRarTool) }
                Write-Host "7-Zip: $($installed.Status) - $($installed.Message)"
                if ($installed.Status -eq 'Failed') { throw $installed.Message }
                if ($installed.Status -eq 'RestartRequired') { $restartNeeded = $true }
            }
        }
        $pythonState = Get-AccDependencies -PythonOnly
        if (-not $pythonState.Ready) {
            if ($restartNeeded) { $exitCode = 3; throw $text.RestartRetry }
            throw $text.PythonInstallFailed
        }
        $venv = Join-Path $data 'venv'
        $privatePython = Join-Path $venv 'Scripts\python.exe'
        $createEnvironment = -not (Test-Path -LiteralPath $privatePython)
        $venvArguments = @('-m','venv',$venv)
        if (-not $createEnvironment) {
            $versionCheck = Invoke-AccProcess $privatePython @('-c','import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)') -TimeoutSeconds 15
            if ($versionCheck.ExitCode -ne 0 -or $versionCheck.TimedOut -or $versionCheck.Cancelled) { $createEnvironment = $true; $venvArguments += '--upgrade' }
        }
        if ($createEnvironment) {
            $execution = Invoke-AccProcess $pythonState.Python.Path (@($pythonState.Python.Arguments) + $venvArguments) -TimeoutSeconds 120
            if ($execution.ExitCode -ne 0 -or $execution.TimedOut -or $execution.Cancelled) { throw ($text.VenvFailed -f ($execution.Error + " " + $execution.Output)) }
        }
        $requirements = Join-Path $PSScriptRoot 'requirements.txt'
        $execution = Invoke-AccProcess $privatePython @('-m','pip','install','--upgrade','--only-binary=:all:','--index-url','https://pypi.org/simple/','-r',$requirements) -TimeoutSeconds 1800
        Write-Host $execution.Output
        if ($execution.ExitCode -ne 0 -or $execution.TimedOut -or $execution.Cancelled) { throw ($text.ModulesFailed -f $execution.ExitCode, $execution.Error) }
        $final = Get-AccDependencies -RequireRar:(-not $SkipRar)
        if (-not $final.Ready) {
            if ($restartNeeded) { $exitCode = 3 }
            throw ($text.FinalCheckFailed -f ($final.Missing -join '; '))
        }
        Write-Host ($text.InstallCompleted -f $final.Python.Path) -ForegroundColor Green
        if ($restartNeeded) { Write-Host $text.RestartNeeded -ForegroundColor Yellow }
        Write-Host $text.StartNormal
        $exitCode = 0
        if ($restartNeeded) { $exitCode = 3 }
    }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host $text.ManualDownloads
} finally {
    if ($transcriptStarted) { Stop-Transcript | Out-Null; Write-Host ($text.InstallLog -f $logFile) }
    if (-not $NoPause -and -not $CheckOnly) { [void](Read-Host $text.PressEnter) }
}
exit $exitCode
