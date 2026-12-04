#Requires -Version 5.1
Set-StrictMode -Version 2.0
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1')

function Get-AccDownloadCatalog {
    @(
        [pscustomobject]@{Name='Chocolatey bootstrap'; Uri='https://community.chocolatey.org/install.ps1'}
        [pscustomobject]@{Name='Python 3.14 package'; Uri='https://community.chocolatey.org/packages/python314'}
        [pscustomobject]@{Name='7-Zip package'; Uri='https://community.chocolatey.org/packages/7zip'}
        [pscustomobject]@{Name='Python manual download'; Uri='https://www.python.org/downloads/windows/'}
        [pscustomobject]@{Name='7-Zip manual download'; Uri='https://www.7-zip.org/download.html'}
        [pscustomobject]@{Name='img2pdf'; Uri='https://pypi.org/project/img2pdf/'}
        [pscustomobject]@{Name='pikepdf'; Uri='https://pypi.org/project/pikepdf/'}
        [pscustomobject]@{Name='Pillow'; Uri='https://pypi.org/project/pillow/'}
        [pscustomobject]@{Name='rarfile'; Uri='https://pypi.org/project/rarfile/'}
    )
}

function Test-AccDownloads {
    foreach ($item in Get-AccDownloadCatalog) {
        try {
            $response = Invoke-WebRequest -Uri $item.Uri -Method Head -UseBasicParsing -TimeoutSec 30 -MaximumRedirection 5 -ErrorAction Stop
            [pscustomobject]@{Name=$item.Name; Uri=$item.Uri; Available=($response.StatusCode -eq 200); StatusCode=[int]$response.StatusCode; Message=''}
        } catch {
            [pscustomobject]@{Name=$item.Name; Uri=$item.Uri; Available=$false; StatusCode=0; Message=$_.Exception.Message}
        }
    }
}

function Update-AccEnvironmentPath {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { return }
    $seen = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    $paths = New-Object 'Collections.Generic.List[string]'
    foreach ($scope in @('Machine','User','Process')) {
        foreach ($path in ([Environment]::GetEnvironmentVariable('Path', $scope) -split ';')) {
            if ($path -and $seen.Add($path)) { $paths.Add($path) }
        }
    }
    $env:Path = $paths -join ';'
}

function Get-AccChocolateyPath {
    $command = Get-Command choco -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    $root = $env:ChocolateyInstall
    if (-not $root -and $env:ProgramData) { $root = Join-Path $env:ProgramData 'chocolatey' }
    if ($root) {
        $path = Join-Path $root 'bin\choco.exe'
        if (Test-Path -LiteralPath $path) { return $path }
    }
    return $null
}

function Install-AccChocolatey {
    $existing = Get-AccChocolateyPath
    if ($existing) { return $existing }
    $scratch = Join-Path ([IO.Path]::GetTempPath()) ('acc-bootstrap-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($scratch)
    try {
        $bootstrap = Join-Path $scratch 'install.ps1'
        # Run the downloaded official script in a separate process; preserve its exit code.
        Invoke-WebRequest -Uri 'https://community.chocolatey.org/install.ps1' -OutFile $bootstrap -UseBasicParsing -TimeoutSec 60 -ErrorAction Stop
        $tokens = $null; $errors = $null
        [void][Management.Automation.Language.Parser]::ParseFile($bootstrap, [ref]$tokens, [ref]$errors)
        if ($errors.Count -gt 0 -or (Get-Item -LiteralPath $bootstrap).Length -lt 1000) { throw 'Invalid Chocolatey bootstrap download' }
        $engine = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
        $execution = Invoke-AccProcess $engine @('-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',$bootstrap) -TimeoutSeconds 1800
        if ($execution.TimedOut -or $execution.Cancelled) { throw 'Chocolatey bootstrap did not complete before timeout or cancellation' }
        if ($execution.ExitCode -ne 0) { throw "Chocolatey bootstrap failed (exit $($execution.ExitCode)): $($execution.Error) $($execution.Output)" }
        Update-AccEnvironmentPath
        $installed = Get-AccChocolateyPath
        if (-not $installed) { throw 'Chocolatey completed but choco.exe was not found' }
        return $installed
    } finally { Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue }
}

function Invoke-AccPackageInstall {
    param(
        [Parameter(Mandatory=$true)][string]$ChocolateyPath,
        [Parameter(Mandatory=$true)][ValidatePattern('^[a-zA-Z0-9.-]+$')][string]$PackageName,
        [Parameter(Mandatory=$true)][scriptblock]$Verify
    )
    if (& $Verify) { return [pscustomobject]@{Status='Present'; ExitCode=0; Message="$PackageName already verified"} }
    $arguments = @('upgrade', $PackageName, '-y', '--no-progress', '--use-package-exit-codes', '--execution-timeout=1800', '--source=https://community.chocolatey.org/api/v2/')
    $executable = $ChocolateyPath
    if ([IO.Path]::GetExtension($ChocolateyPath) -eq '.ps1') {
        $executable = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName
        $arguments = @('-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',$ChocolateyPath) + $arguments
    }
    try {
        $execution = Invoke-AccProcess $executable $arguments -TimeoutSeconds 1900
        Update-AccEnvironmentPath
        if ($execution.TimedOut -or $execution.Cancelled) {
            return [pscustomobject]@{Status='Failed'; ExitCode=$execution.ExitCode; Message="$PackageName did not complete before timeout or cancellation"}
        }
        if ($execution.ExitCode -notin @(0,1641,3010)) {
            return [pscustomobject]@{Status='Failed'; ExitCode=$execution.ExitCode; Message=($execution.Output + $execution.Error)}
        }
        if ($execution.ExitCode -in @(1641,3010)) {
            return [pscustomobject]@{Status='RestartRequired'; ExitCode=$execution.ExitCode; Message="$PackageName requires a restart. Run this installer again afterwards."}
        }
        if (-not (& $Verify)) {
            return [pscustomobject]@{Status='Failed'; ExitCode=$execution.ExitCode; Message="$PackageName returned success but the tool failed verification. $($execution.Error)"}
        }
        return [pscustomobject]@{Status='Installed'; ExitCode=$execution.ExitCode; Message="$PackageName installed and verified"}
    } catch { return [pscustomobject]@{Status='Failed'; ExitCode=-1; Message=$_.Exception.Message} }
}

Export-ModuleMember -Function Get-AccDownloadCatalog, Test-AccDownloads, Update-AccEnvironmentPath, Get-AccChocolateyPath, Install-AccChocolatey, Invoke-AccPackageInstall
