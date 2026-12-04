#Requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$PayloadDirectory,
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PayloadDirectory 'ComicsConverter.Core.psm1') -Force
$dependencies = Get-AccDependencies -RequireRar
if (-not $dependencies.Ready) { throw ('Portable dependencies failed: ' + ($dependencies.Missing -join '; ')) }
if ($dependencies.Python.Path -ne (Join-Path $PayloadDirectory 'runtime/python.exe')) { throw 'The portable package must use its own Python' }
if ($dependencies.RarTool -ne (Join-Path $PayloadDirectory 'tools/7z.exe')) { throw 'The portable package must use its own RAR decoder' }

$work = Join-Path ([IO.Path]::GetTempPath()) ('acc-portable-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($work)
$batch = $null
try {
    $source = Join-Path $work ('comic [1] ' + [char]0x00e8 + '.cbr')
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'tests/fixtures/comic.cbr') -Destination $source
    $batch = Start-AccBatch -Paths @($source) -MaxThreads 1 -TimeoutSeconds 60
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        Receive-AccBatch $batch | Out-Null
        $status = Get-AccBatchStatus $batch
        if ($clock.Elapsed.TotalSeconds -gt 70) { throw 'Portable conversion did not finish' }
        if (-not $status.IsCompleted) { Start-Sleep -Milliseconds 50 }
    } until ($status.IsCompleted)
    if ($status.Success -ne 1) { throw ($batch.Results | ConvertTo-Json -Depth 5) }
    if ($batch.Results[0].Pages -ne 2) { throw 'Portable RAR5 conversion must preserve both pages' }
    $pdf = [IO.Path]::ChangeExtension($source, '.pdf')
    if (-not (Test-Path -LiteralPath $pdf)) { throw 'Portable conversion did not publish its PDF' }
    $probe = Invoke-AccProcess $dependencies.Python.Path @('-c', 'import pikepdf, sys; p=pikepdf.open(sys.argv[1]); assert len(p.pages)==2; print("verified"); p.close()', $pdf)
    if ($probe.ExitCode -ne 0 -or $probe.Output.Trim() -ne 'verified') { throw 'The generated portable PDF is not readable' }
    Write-Host 'PASS: portable Python, RAR decoder and two-page RAR5 conversion' -ForegroundColor Green
} finally {
    if ($batch) {
        if (-not (Get-AccBatchStatus $batch).IsCompleted) {
            Stop-AccBatch $batch
            do { Receive-AccBatch $batch | Out-Null; Start-Sleep -Milliseconds 50 } until ((Get-AccBatchStatus $batch).IsCompleted)
        }
        Close-AccBatch $batch
    }
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
