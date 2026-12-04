#Requires -Version 5.1
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))

$ErrorActionPreference = 'Stop'
$script:Assertions = 0

function Assert-True {
    param([bool]$Condition, [string]$Message)
    $script:Assertions++
    if (-not $Condition) { throw "Assertion failed: $Message" }
}

function Wait-TestBatch {
    param($Batch)
    $events = [Collections.Generic.List[object]]::new()
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        foreach ($event in @(Receive-AccBatch -Batch $Batch)) { $events.Add($event) }
        $status = Get-AccBatchStatus -Batch $Batch
        if ($status.IsCompleted) { break }
        if ([DateTime]::UtcNow -gt $deadline) { throw 'Batch did not complete within 45 seconds' }
        Start-Sleep -Milliseconds 25
    } while ($true)
    foreach ($event in @(Receive-AccBatch -Batch $Batch)) { $events.Add($event) }
    return [pscustomobject]@{ Status = $status; Events = @($events.ToArray()) }
}

# Parse all shipped PowerShell files and reject syntax unavailable to Windows PowerShell 5.1.
# Running this under PowerShell 7 is a compatibility guard, not a substitute for a Windows run.
$sources = @(Get-ChildItem -LiteralPath $ProjectRoot -File |
    Where-Object { $_.Extension -in @('.ps1', '.psm1') })
Assert-True ($sources.Count -ge 5) 'All entry scripts and the shared module must exist'
foreach ($source in $sources) {
    $tokens = $null
    $errors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($source.FullName, [ref]$tokens, [ref]$errors)
    Assert-True ($errors.Count -eq 0) ("PowerShell parse errors in " + $source.Name + ': ' + ($errors -join '; '))
    $unsupportedNodes = @($ast.FindAll({
        param($node)
        $node.GetType().Name -in @('TernaryExpressionAst', 'PipelineChainAst')
    }, $true))
    Assert-True ($unsupportedNodes.Count -eq 0) ("PowerShell 7-only AST in " + $source.Name)
    $unsupportedTokens = @($tokens | Where-Object {
        $_.Kind.ToString() -in @('QuestionQuestion', 'QuestionQuestionEquals',
            'QuestionDot', 'QuestionLBracket')
    })
    Assert-True ($unsupportedTokens.Count -eq 0) ("PowerShell 7-only token in " + $source.Name)
}

Import-Module (Join-Path $ProjectRoot 'ComicsConverter.Core.psm1') -Force
$dependencies = Get-AccDependencies
Assert-True $dependencies.Ready ('Conversion dependencies: ' + ($dependencies.Missing -join ', '))
Assert-True (-not [string]::IsNullOrWhiteSpace($dependencies.Python.Path)) 'A usable Python must be selected'

$timeoutArguments = @($dependencies.Python.Arguments) + @('-c', 'import time; time.sleep(20)')
$timeoutClock = [Diagnostics.Stopwatch]::StartNew()
$timedOut = Invoke-AccProcess -FilePath $dependencies.Python.Path -ArgumentList $timeoutArguments -TimeoutSeconds 1
$timeoutClock.Stop()
Assert-True $timedOut.TimedOut 'A process exceeding its time limit must report timeout'
Assert-True ($timedOut.ExitCode -ne 0) 'The timed-out process must be stopped'
Assert-True ($timeoutClock.Elapsed.TotalSeconds -lt 10) 'A process timeout must return promptly'

# A child can retain inherited output pipes after its parent exits. Draining those
# pipes must still obey the time limit, including when stderr has not reached EOF.
$pipeArguments = @($dependencies.Python.Arguments) + @('-c',
    'import subprocess, sys; subprocess.Popen([sys.executable, "-c", "import time; time.sleep(6)"])')
$pipeClock = [Diagnostics.Stopwatch]::StartNew()
$pipeTimeout = Invoke-AccProcess -FilePath $dependencies.Python.Path -ArgumentList $pipeArguments -TimeoutSeconds 1
$pipeClock.Stop()
Assert-True $pipeTimeout.TimedOut 'Inherited child output pipes must not bypass the process timeout'
Assert-True ($pipeClock.Elapsed.TotalSeconds -lt 4) 'Output draining must return before the inherited pipe eventually closes'

$floodCode = @'
import sys, time
deadline = time.monotonic() + 5
while time.monotonic() < deadline:
    sys.stdout.write('x\n' * 1024)
    sys.stdout.flush()
'@
$floodArguments = @($dependencies.Python.Arguments) + @('-c', $floodCode)
$floodClock = [Diagnostics.Stopwatch]::StartNew()
$floodTimeout = Invoke-AccProcess -FilePath $dependencies.Python.Path -ArgumentList $floodArguments -TimeoutSeconds 1
$floodClock.Stop()
Assert-True $floodTimeout.TimedOut 'Continuous output must not bypass the process timeout'
Assert-True ($floodClock.Elapsed.TotalSeconds -lt 4) 'Reading continuous output must still return promptly at the deadline'

$work = Join-Path ([IO.Path]::GetTempPath()) ('acc-core-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
$batches = [Collections.Generic.List[object]]::new()
try {
    # Fixtures use the interpreter selected by production dependency discovery.
    $fixtureCode = @'
from pathlib import Path
from PIL import Image
import io, sys, zipfile
root = Path(sys.argv[1])
buf = io.BytesIO()
Image.new('RGB', (32, 32), (255, 0, 0)).save(buf, format='PNG')
data = buf.getvalue()
for name in ['comic [1] \u00e8.cbz', 'sub/comic2.cbz']:
    path = root / 'input' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('page [1].png', data)
for number in range(8):
    path = root / 'cancel' / ('comic%d.cbz' % number)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        for page in range(30):
            archive.writestr('%d.png' % page, data)
for folder in ['first', 'second']:
    path = root / 'conflict' / folder / 'comic.cbz'
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('1.png', data)
readonly_source = root / 'readonly' / 'comic.cbz'
readonly_source.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(readonly_source, 'w') as archive:
    archive.writestr('1.png', data)
'@
    $pythonArguments = @($dependencies.Python.Arguments) + @('-c', $fixtureCode, $work)
    & $dependencies.Python.Path @pythonArguments
    Assert-True ($LASTEXITCODE -eq 0) 'Fixture creation must succeed'

    $inputFolder = Join-Path $work 'input'
    $literalSource = Join-Path $inputFolder ('comic [1] ' + [char]0x00e8 + '.cbz')
    $files = @(Get-AccFiles -Paths @($inputFolder, $literalSource, $literalSource))
    Assert-True ($files.Count -eq 2) 'Folder input must recurse and deduplicate literal source paths'
    $filePaths = @($files | ForEach-Object {
        if ($_.PSObject.Properties['FullName']) { $_.FullName } else { [string]$_ }
    })
    Assert-True ($filePaths -contains $literalSource) 'Square bracket and Unicode paths must be preserved'

    $flat = @(Get-AccFiles -Paths @($inputFolder) -Recurse $false)
    Assert-True ($flat.Count -eq 1) 'Without recursion only the comics directly inside the folder are found'
    Assert-True ([IO.Path]::GetFileName([string]$flat[0]) -eq ('comic [1] ' + [char]0x00e8 + '.cbz')) 'The non-recursive result is the top-level comic'
    $explicit = @(Get-AccFiles -Paths @($literalSource) -Recurse $false)
    Assert-True ($explicit.Count -eq 1) 'An explicit file is accepted whatever the recursion setting'
    $flatBatch = Start-AccBatch -Paths @($inputFolder) -Recurse $false -OutputDirectory (Join-Path $work 'flat-output')
    try { Assert-True ($flatBatch.Total -eq 1) 'A non-recursive batch contains only the top-level comic' }
    finally { $batches.Add($flatBatch) }

    $conflicts = @(Get-AccFiles -Paths @((Join-Path $work 'conflict')))
    $conflictOutput = Join-Path $work 'conflict-output'
    $conflictBatch = $null
    $conflictRefused = $false
    try { $conflictBatch = Start-AccBatch -Paths $conflicts -OutputDirectory $conflictOutput }
    catch { $conflictRefused = $true }
    finally {
        if ($conflictBatch) {
            $batches.Add($conflictBatch)
            [void](Wait-TestBatch $conflictBatch)
            Close-AccBatch -Batch $conflictBatch
        }
    }
    Assert-True $conflictRefused 'Archives mapping to one PDF must be refused before work starts'
    Assert-True (-not (Test-Path -LiteralPath (Join-Path $conflictOutput 'comic.pdf'))) 'Refused collisions must not publish either PDF'

    $outputFolder = Join-Path $work 'output'
    $batch = Start-AccBatch -Paths $filePaths -MaxThreads 2 -OutputDirectory $outputFolder
    $batches.Add($batch)
    $completed = Wait-TestBatch $batch
    Assert-True $completed.Status.IsCompleted 'Batch must finish'
    Assert-True ($completed.Status.Total -eq 2) 'Batch must include both files'
    Assert-True ($completed.Status.Completed -eq 2) 'Both files must report completion'
    Assert-True ($completed.Status.Success -eq 2) 'Parallel workers must both succeed'
    $results = @($completed.Events | Where-Object { $_.Type -eq 'Result' })
    Assert-True ($results.Count -eq 2) 'Exactly one Result event must be delivered per file'
    Assert-True (@($completed.Events | Where-Object { $_.Type -eq 'Progress' }).Count -gt 0) 'Progress events must be delivered'
    Assert-True (@(Get-ChildItem -LiteralPath $outputFolder -Filter '*.pdf' -File).Count -eq 2) 'Both PDFs must use the selected output directory'
    Close-AccBatch -Batch $batch

    $repeatBatch = Start-AccBatch -Paths $filePaths -MaxThreads 2 -OutputDirectory $outputFolder
    $batches.Add($repeatBatch)
    $repeat = Wait-TestBatch $repeatBatch
    Assert-True ($repeat.Status.Skip -eq 2) 'Unchanged sources with validated PDFs must be skipped'
    Assert-True ($repeat.Status.Completed -eq 2) 'Skipped files must count as completed'
    Close-AccBatch -Batch $repeatBatch

    $maximumTimeoutBatch = Start-AccBatch -Paths $filePaths -MaxThreads 2 -OutputDirectory $outputFolder -TimeoutSeconds 86400
    $batches.Add($maximumTimeoutBatch)
    $maximumTimeout = Wait-TestBatch $maximumTimeoutBatch
    Assert-True ($maximumTimeout.Status.Skip -eq 2) 'The maximum supported timeout must remain valid for workers'
    Assert-True ($maximumTimeout.Status.Fail -eq 0) 'Timeout grace must not violate process parameter limits'
    Close-AccBatch -Batch $maximumTimeoutBatch

    $logFailureBatch = Start-AccBatch -Paths $filePaths -MaxThreads 2 -OutputDirectory $outputFolder
    $batches.Add($logFailureBatch)
    # Writing a log to a directory always fails, including on Windows and when
    # test permissions would otherwise allow writes to a read-only file.
    $logFailureBatch.LogFile = $work
    $logFailure = Wait-TestBatch $logFailureBatch
    Assert-True ($logFailure.Status.Completed -eq 2) 'Log errors must not prevent batch completion'
    Assert-True ($logFailure.Status.Skip -eq 2) 'Log errors must retain the original conversion status'
    $logResults = @($logFailure.Events | Where-Object { $_.Type -eq 'Result' })
    Assert-True ($logResults.Count -eq 2) 'Log errors must not lose final result events'
    Assert-True (-not [string]::IsNullOrWhiteSpace($logFailureBatch.LogWarning)) 'A failed log write must remain visible as a warning'
    Close-AccBatch -Batch $logFailureBatch

    # POSIX permissions provide a real no-write directory test. Windows folder
    # ReadOnly attributes do not deny writes; portable no-workspace validation is
    # covered separately in test_converter.py without altering Windows ACLs.
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        $readonlyFolder = Join-Path $work 'readonly'
        $readonlySource = Join-Path $readonlyFolder 'comic.cbz'
        $initialReadonlyBatch = Start-AccBatch -Paths @($readonlySource) -MaxThreads 1
        $batches.Add($initialReadonlyBatch)
        $initialReadonly = Wait-TestBatch $initialReadonlyBatch
        Assert-True ($initialReadonly.Status.Success -eq 1) 'The read-only library fixture must first have a verified PDF'
        Close-AccBatch -Batch $initialReadonlyBatch
        $permissionArguments = @($dependencies.Python.Arguments) + @('-c',
            'import os, sys; os.chmod(sys.argv[1], int(sys.argv[2], 8))', $readonlyFolder, '555')
        & $dependencies.Python.Path @permissionArguments
        Assert-True ($LASTEXITCODE -eq 0) 'Read-only directory permissions must be applied'
        try {
            $readonlyBatch = Start-AccBatch -Paths @($readonlySource) -MaxThreads 1
            $batches.Add($readonlyBatch)
            $readonly = Wait-TestBatch $readonlyBatch
            Assert-True ($readonly.Status.Skip -eq 1) 'An existing validated PDF in a read-only library must be skipped'
            Assert-True ($readonly.Status.Fail -eq 0) 'Skip validation must not attempt to create temporary files in the library'
            Close-AccBatch -Batch $readonlyBatch
        } finally {
            $restoreArguments = @($dependencies.Python.Arguments) + @('-c',
                'import os, sys; os.chmod(sys.argv[1], int(sys.argv[2], 8))', $readonlyFolder, '755')
            & $dependencies.Python.Path @restoreArguments
        }
    }

    $cancelPaths = @(Get-AccFiles -Paths @((Join-Path $work 'cancel')) | ForEach-Object {
        if ($_.PSObject.Properties['FullName']) { $_.FullName } else { [string]$_ }
    })
    $cancelBatch = Start-AccBatch -Paths $cancelPaths -MaxThreads 1
    $batches.Add($cancelBatch)
    Stop-AccBatch -Batch $cancelBatch
    $cancelled = Wait-TestBatch $cancelBatch
    Assert-True $cancelled.Status.IsCompleted 'Cancellation must stop running and queued work'
    Assert-True ($cancelled.Status.Completed -eq $cancelled.Status.Total) 'Cancellation must account for every input file'
    Assert-True ($cancelled.Status.Cancelled -gt 0) 'Stopping a batch must report cancelled files'
    $statusTotal = $cancelled.Status.Success + $cancelled.Status.Skip + $cancelled.Status.Fail + $cancelled.Status.Cancelled
    Assert-True ($statusTotal -eq $cancelled.Status.Total) 'Terminal status counts must sum to the batch total'
    $cancelResults = @($cancelled.Events | Where-Object { $_.Type -eq 'Result' })
    Assert-True ($cancelResults.Count -eq $cancelled.Status.Total) 'Cancellation must deliver one final event per file'
    Close-AccBatch -Batch $cancelBatch
} finally {
    foreach ($batch in $batches) {
        try {
            if (-not (Get-AccBatchStatus -Batch $batch).IsCompleted) {
                Stop-AccBatch -Batch $batch
                [void](Wait-TestBatch $batch)
            }
            Close-AccBatch -Batch $batch
        } catch { Write-Warning ('Test cleanup could not close its batch: ' + $_.Exception.Message) }
    }
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ("PASS: " + $script:Assertions + ' PowerShell assertions') -ForegroundColor Green
