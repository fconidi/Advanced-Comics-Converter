#Requires -Version 5.1
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = 'Stop'
$script:Assertions = 0
function Assert-True {
    param([bool]$Condition, [string]$Message)
    $script:Assertions++
    if (-not $Condition) { throw "Assertion failed: $Message" }
}

$installModule = Import-Module (Join-Path $ProjectRoot 'ComicsConverter.Install.psm1') -Force -PassThru
$work = Join-Path ([IO.Path]::GetTempPath()) ('acc-installer-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
$previousExit = $env:ACC_TEST_CHOCO_EXIT
$previousLog = $env:ACC_TEST_CHOCO_LOG
$previousTimeout = $env:ACC_TEST_CHOCO_TIMEOUT
$previousCancelled = $env:ACC_TEST_CHOCO_CANCELLED
$previousPath = $env:Path
try {
    # An isolated PowerShell command stands in for Chocolatey. No package is installed.
    $fakeChocolatey = Join-Path $work 'fake-choco.ps1'
    $marker = Join-Path $work 'command-ran'
    $fakeCode = @'
[IO.File]::WriteAllText($env:ACC_TEST_CHOCO_LOG, 'command ran')
exit ([int]$env:ACC_TEST_CHOCO_EXIT)
'@
    [IO.File]::WriteAllText($fakeChocolatey, $fakeCode)
    $env:ACC_TEST_CHOCO_LOG = $marker
    $env:ACC_TEST_CHOCO_EXIT = '42'
    $env:ACC_TEST_CHOCO_TIMEOUT = '0'
    $env:ACC_TEST_CHOCO_CANCELLED = '0'
    $failed = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify { $false }
    Assert-True ($failed.Status -eq 'Failed') 'Chocolatey exit code 42 must not report success'
    Assert-True ($failed.ExitCode -eq 42) 'Failed installation must preserve the command exit code'
    Assert-True ([IO.File]::Exists($marker)) 'The isolated installer stub must have run'

    # Unix truncates native exit codes to eight bits. Simulate the process boundary for
    # full Windows installer codes; the 42/0 cases still run actual isolated processes.
    $originalProcess = & $installModule { (Get-Item function:Invoke-AccProcess).ScriptBlock }
    try {
        & $installModule {
            function script:Invoke-AccProcess {
                param($FilePath, $ArgumentList, $TimeoutSeconds, $CancelFile, $OnLine)
                return [pscustomobject]@{ ExitCode = [int]$env:ACC_TEST_CHOCO_EXIT
                    Output = ''; Error = ''
                    Cancelled = ($env:ACC_TEST_CHOCO_CANCELLED -eq '1')
                    TimedOut = ($env:ACC_TEST_CHOCO_TIMEOUT -eq '1') }
            }
        }
        foreach ($failureCode in @(1, 1603)) {
            $env:ACC_TEST_CHOCO_EXIT = [string]$failureCode
            $failure = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify { $false }
            Assert-True ($failure.Status -eq 'Failed') ("Exit code $failureCode must report failure")
            Assert-True ($failure.ExitCode -eq $failureCode) 'The exact failed exit code must be retained'
        }
        foreach ($restartCode in @(3010, 1641)) {
            $env:ACC_TEST_CHOCO_EXIT = [string]$restartCode
            $restart = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify { $false }
            Assert-True ($restart.Status -eq 'RestartRequired') ("Exit code $restartCode must request restart")
            Assert-True ($restart.ExitCode -eq $restartCode) 'The exact restart exit code must be retained'
        }
        $env:ACC_TEST_CHOCO_EXIT = '0'
        foreach ($interruption in @('Timeout', 'Cancellation')) {
            $env:ACC_TEST_CHOCO_TIMEOUT = '0'
            $env:ACC_TEST_CHOCO_CANCELLED = '0'
            if ($interruption -eq 'Timeout') { $env:ACC_TEST_CHOCO_TIMEOUT = '1' }
            else { $env:ACC_TEST_CHOCO_CANCELLED = '1' }
            # A completed command could pass tool verification. Its interrupted
            # process result must still prevent installation from reporting success.
            $verification = [pscustomobject]@{ Calls = 0 }
            $verifyAfterCommand = {
                $verification.Calls++
                return $verification.Calls -gt 1
            }.GetNewClosure()
            $interrupted = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify $verifyAfterCommand
            Assert-True ($interrupted.Status -eq 'Failed') ("$interruption must report failure even with exit code 0")
            Assert-True ($interrupted.ExitCode -eq 0) 'Interrupted installation must preserve exit code 0'
        }
        $env:ACC_TEST_CHOCO_TIMEOUT = '0'
        $env:ACC_TEST_CHOCO_CANCELLED = '0'
    } finally {
        & $installModule {
            param($Implementation)
            Set-Item function:script:Invoke-AccProcess -Value $Implementation
        } $originalProcess
    }

    Remove-Item -LiteralPath $marker
    $env:ACC_TEST_CHOCO_EXIT = '0'
    $unverified = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify { $false }
    Assert-True ($unverified.Status -eq 'Failed') 'Exit code 0 cannot hide missing tools after installation'
    Assert-True ($unverified.ExitCode -eq 0) 'Post-install verification failure must retain exit code 0'

    Remove-Item -LiteralPath $marker
    $verifyMarker = { [IO.File]::Exists($marker) }.GetNewClosure()
    $installed = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify $verifyMarker
    Assert-True ($installed.Status -eq 'Installed') 'Successful installation must pass actual tool verification'
    Assert-True ($installed.ExitCode -eq 0) 'Verified successful installation must report exit code 0'

    Remove-Item -LiteralPath $marker
    $present = Invoke-AccPackageInstall -ChocolateyPath $fakeChocolatey -PackageName 'fake-package' -Verify { $true }
    Assert-True ($present.Status -eq 'Present') 'A tool already verified must not need installation'
    Assert-True (-not [IO.File]::Exists($marker)) 'Already-present tools must not invoke Chocolatey'

    # The simulated installs refresh PATH from the registry; the checker must see the original one.
    $env:Path = $previousPath
    $checkerOutput = & (Join-Path $ProjectRoot 'Check-Dependencies.ps1') -Json -NoPause
    $checker = ($checkerOutput -join [Environment]::NewLine) | ConvertFrom-Json
    Assert-True $checker.Ready 'The checker must detect the test environment dependencies'
    Assert-True (-not [string]::IsNullOrWhiteSpace($checker.Python.Path)) 'The checker must report its selected Python interpreter'
} finally {
    $env:ACC_TEST_CHOCO_EXIT = $previousExit
    $env:ACC_TEST_CHOCO_LOG = $previousLog
    $env:ACC_TEST_CHOCO_TIMEOUT = $previousTimeout
    $env:ACC_TEST_CHOCO_CANCELLED = $previousCancelled
    $env:Path = $previousPath
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host ("PASS: " + $script:Assertions + ' installer/checker assertions; no software installed') -ForegroundColor Green
