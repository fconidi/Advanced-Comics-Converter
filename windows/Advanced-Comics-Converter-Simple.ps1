#Requires -Version 5.1
param(
    [string]$Path,
    [ValidateRange(0,64)][int]$MaxThreads=0,
    [string]$OutputDirectory,
    [switch]$Force,
    [switch]$NoPause,
    [ValidateRange(1,86400)][int]$TimeoutSeconds=1800,
    [long]$MaxArchiveBytes=10737418240,
    [long]$MaxImagePixels=40000000,
    [string]$Language = 'Auto',
    [switch]$NoRecursive
)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Localization.psm1') -Force
$text = Get-AccTranslations -Language $Language
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1') -Force
$batch = $null
$exitCode = 1
try {
    if (-not $Path) {
        Add-Type -AssemblyName System.Windows.Forms
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = $text.SelectFolder
        try {
            if ($dialog.ShowDialog() -ne 'OK') { throw [OperationCanceledException]::new($text.SelectionCancelled) }
            $Path = $dialog.SelectedPath
        } finally { $dialog.Dispose() }
    }
    $batch = Start-AccBatch -Paths @($Path) -MaxThreads $MaxThreads -OutputDirectory $OutputDirectory -Force:$Force -TimeoutSeconds $TimeoutSeconds -MaxArchiveBytes $MaxArchiveBytes -MaxImagePixels $MaxImagePixels -Recurse (-not $NoRecursive)
    Write-Host ('ACC-Windows 2.4.0 - ' + ($text.BatchInfo -f $batch.Total, $batch.Threads))
    do {
        foreach ($event in @(Receive-AccBatch $batch)) {
            if ($event.Type -eq 'Result') {
                $color = 'Green'
                if ($event.Status -eq 'FAIL') { $color = 'Red' }
                if ($event.Status -in @('SKIP','CANCELLED')) { $color = 'Yellow' }
                $message = Get-AccResultMessage -Result $event -Texts $text
                Write-Host "[$($event.Status)] $($event.File): $message" -ForegroundColor $color
            }
        }
        $status = Get-AccBatchStatus $batch
        Write-Progress -Activity $text.ConversionActivity -Status "$($status.Completed) / $($status.Total)" -PercentComplete ([int](100 * $status.Completed / $status.Total))
        if (-not $status.IsCompleted) { Start-Sleep -Milliseconds 150 }
    } until ($status.IsCompleted)
    Write-Progress -Activity $text.ConversionActivity -Completed
    Write-Host ($text.Summary -f $status.Success, $status.Skip, $status.Fail, $status.Cancelled)
    Write-Host "Log: $($batch.LogFile)"
    $exitCode = 0
    if ($status.Cancelled -gt 0) { $exitCode = 2 }
    if ($status.Fail -gt 0) { $exitCode = 1 }
} catch {
    if ($_.Exception -is [OperationCanceledException]) { $exitCode = 2 }
    Write-Host $_.Exception.Message -ForegroundColor Red
} finally {
    if ($batch) {
        if (-not (Get-AccBatchStatus $batch).IsCompleted) {
            Stop-AccBatch $batch
            do {
                Receive-AccBatch $batch | Out-Null
                if (-not (Get-AccBatchStatus $batch).IsCompleted) { Start-Sleep -Milliseconds 100 }
            } until ((Get-AccBatchStatus $batch).IsCompleted)
        }
        Close-AccBatch $batch
    }
    if (-not $NoPause -and [Environment]::UserInteractive) { [void](Read-Host $text.PressEnter) }
}
exit $exitCode
