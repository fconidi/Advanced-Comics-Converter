#Requires -Version 5.1
Set-StrictMode -Version 2.0
$Script:AccVersion = '2.4.0'
$Script:ModulePath = $PSCommandPath
$Script:WorkerPath = Join-Path $PSScriptRoot 'comics_converter.py'

function Get-AccDataDirectory {
    $root = $env:LOCALAPPDATA
    if (-not $root) { $root = [IO.Path]::GetTempPath() }
    return Join-Path $root 'ACC-Windows'
}

function ConvertTo-AccArgument {
    param([AllowEmptyString()][string]$Value)
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Stop-AccProcess {
    param([Diagnostics.Process]$Process)
    if ($Process.HasExited) { return }
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
        & $taskkill /PID $Process.Id /T /F 2>&1 | Out-Null
    } else {
        $Process.Kill($true)
    }
    if (-not $Process.WaitForExit(5000)) { throw 'Unable to stop the conversion process' }
}

function Invoke-AccProcess {
    param(
        [Parameter(Mandatory=$true)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [ValidateRange(1,90000)][int]$TimeoutSeconds = 1800,
        [string]$CancelFile,
        [scriptblock]$OnLine
    )
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $FilePath
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = New-Object Text.UTF8Encoding($false)
    $info.StandardErrorEncoding = New-Object Text.UTF8Encoding($false)
    $info.EnvironmentVariables['PYTHONUTF8'] = '1'
    $info.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    if ($info.PSObject.Properties['ArgumentList']) {
        foreach ($argument in $ArgumentList) { $info.ArgumentList.Add($argument) }
    } else {
        $info.Arguments = ($ArgumentList | ForEach-Object { ConvertTo-AccArgument $_ }) -join ' '
    }
    $process = New-Object Diagnostics.Process
    $process.StartInfo = $info
    $capture = New-Object Text.StringBuilder
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $cancelled = $false
    $timedOut = $false
    $cancelStarted = -1
    $started = $false
    try {
        if (-not $process.Start()) { throw "Unable to start $FilePath" }
        $started = $true
        $stderrTask = $process.StandardError.ReadToEndAsync()
        $lineTask = $process.StandardOutput.ReadLineAsync()
        $stdoutDone = $false
        while (-not $process.HasExited -or -not $stdoutDone -or -not $stderrTask.IsCompleted) {
            $linesRead = 0
            while (-not $stdoutDone -and $lineTask.IsCompleted -and $linesRead -lt 128) {
                $line = $lineTask.GetAwaiter().GetResult()
                if ($null -eq $line) { $stdoutDone = $true; break }
                $remaining = 1048576 - $capture.Length
                if ($remaining -gt 0) {
                    [void]$capture.Append($line.Substring(0, [Math]::Min($line.Length, $remaining)))
                    if ($capture.Length -lt 1048576) { [void]$capture.AppendLine() }
                }
                if ($OnLine) { & $OnLine $line | Out-Null }
                $lineTask = $process.StandardOutput.ReadLineAsync()
                $linesRead++
            }
            if ($process.HasExited -and $stdoutDone -and $stderrTask.IsCompleted) { break }
            if ($CancelFile -and [IO.File]::Exists($CancelFile)) {
                $cancelled = $true
                if ($cancelStarted -lt 0) { $cancelStarted = $clock.Elapsed.TotalSeconds }
                if ($clock.Elapsed.TotalSeconds - $cancelStarted -ge 2) {
                    Stop-AccProcess $process
                    break
                }
            }
            if ($clock.Elapsed.TotalSeconds -ge $TimeoutSeconds) {
                $timedOut = $true
                Stop-AccProcess $process
                break
            }
            Start-Sleep -Milliseconds 50
        }
        $errorOutput = 'Output pipes did not close before cancellation or timeout'
        if ($stderrTask.IsCompleted) { $errorOutput = $stderrTask.GetAwaiter().GetResult() }
        return [pscustomobject]@{
            ExitCode = $process.ExitCode
            Output = $capture.ToString()
            Error = $errorOutput
            Cancelled = $cancelled
            TimedOut = $timedOut
        }
    } finally {
        if ($started -and -not $process.HasExited) { Stop-AccProcess $process }
        $process.Dispose()
        $clock.Stop()
    }
}

function Get-AccPythonCandidates {
    $bundledPython = Join-Path $PSScriptRoot 'runtime/python.exe'
    if (Test-Path -LiteralPath $bundledPython -PathType Leaf) {
        [pscustomobject]@{Path=$bundledPython; Arguments=@()}
    }
    $privatePython = Join-Path (Get-AccDataDirectory) 'venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $privatePython -PathType Leaf) {
        [pscustomobject]@{Path=$privatePython; Arguments=@()}
    }
    foreach ($name in @('python', 'py', 'python3')) {
        $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command) {
            $prefix = @()
            if ($name -eq 'py') { $prefix = @('-3') }
            [pscustomobject]@{Path=$command.Source; Arguments=$prefix}
        }
    }
    if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) {
        $roots = @($env:LOCALAPPDATA, $env:ProgramFiles, ${env:ProgramFiles(x86)}, ($env:SystemDrive + '\'))
        foreach ($root in $roots) {
            if (-not $root) { continue }
            foreach ($relative in @('Programs\Python', '')) {
                $directory = Join-Path $root $relative
                if (-not (Test-Path -LiteralPath $directory)) { continue }
                Get-ChildItem -LiteralPath $directory -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
                    Sort-Object Name -Descending | ForEach-Object {
                        $candidate = Join-Path $_.FullName 'python.exe'
                        if (Test-Path -LiteralPath $candidate) {
                            [pscustomobject]@{Path=$candidate; Arguments=@()}
                        }
                    }
            }
        }
    }
}

function Get-AccRarTool {
    $candidates = New-Object 'Collections.Generic.List[string]'
    $bundledRar = Join-Path $PSScriptRoot 'tools/7z.exe'
    if (Test-Path -LiteralPath $bundledRar -PathType Leaf) { $candidates.Add($bundledRar) }
    foreach ($name in @('unrar', '7z', '7zz')) {
        $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($command) { $candidates.Add($command.Source) }
    }
    foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if (-not $root) { continue }
        foreach ($relative in @('7-Zip\7z.exe', 'WinRAR\UnRAR.exe')) {
            $candidate = Join-Path $root $relative
            if (Test-Path -LiteralPath $candidate) { $candidates.Add($candidate) }
        }
    }
    foreach ($candidate in $candidates) {
        try {
            $arguments = @('i')
            if ([IO.Path]::GetFileName($candidate) -match 'unrar') { $arguments = @() }
            $check = Invoke-AccProcess $candidate $arguments -TimeoutSeconds 5
            if ($check.ExitCode -eq 0 -and -not $check.TimedOut -and -not $check.Cancelled -and $check.Output -match 'RAR') { return $candidate }
        } catch { continue }
    }
    return $null
}

function Get-AccDependencies {
    param([switch]$RequireRar, [switch]$PythonOnly)
    $python = $null
    $details = $null
    $missing = @('Python >= 3.11')
    foreach ($candidate in @(Get-AccPythonCandidates)) {
        try {
            if ($PythonOnly) {
                $arguments = @($candidate.Arguments) + @('-c', 'import sys; print(sys.executable); sys.exit(0 if sys.version_info >= (3,11) else 1)')
            } else {
                $arguments = @($candidate.Arguments) + @($Script:WorkerPath, '--check-dependencies')
                if ($RequireRar) { $arguments += '--require-rar' }
            }
            $check = Invoke-AccProcess -FilePath $candidate.Path -ArgumentList $arguments -TimeoutSeconds 15
            if ($check.TimedOut -or $check.Cancelled) { continue }
            if ($PythonOnly -and $check.ExitCode -eq 0) {
                $python = [pscustomobject]@{Path=$check.Output.Trim(); Arguments=@()}
                $missing = @()
                break
            }
            if (-not $PythonOnly -and $check.Output.Trim()) {
                $data = $check.Output.Trim() | ConvertFrom-Json -ErrorAction Stop
                if (-not $python) { $python = $candidate; $details = $data; $missing = @($data.Missing) }
                if ($data.Ready -and $check.ExitCode -eq 0) {
                    $python = [pscustomobject]@{Path=$data.Python; Arguments=@()}
                    $details = $data
                    $missing = @()
                    break
                }
            }
        } catch { continue }
    }
    $rar = Get-AccRarTool
    if ($RequireRar -and -not $rar) { $missing += '7-Zip or unrar (required for CBR)' }
    return [pscustomobject]@{Ready=($missing.Count -eq 0); Python=$python; RarTool=$rar; Missing=$missing; Details=$details}
}

function Get-AccFiles {
    param([Parameter(Mandatory=$true)][string[]]$Paths, [bool]$Recurse = $true)
    $seen = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($path in $Paths) {
        if (-not (Test-Path -LiteralPath $path)) { throw "Path not found: $path" }
        $item = Get-Item -LiteralPath $path -ErrorAction Stop
        $items = @($item)
        if ($item.PSIsContainer) {
            # Recurse: the folder and everything below it; otherwise only the comics directly inside it.
            $items = @(Get-ChildItem -LiteralPath $item.FullName -Recurse:$Recurse -File -ErrorAction Stop)
        }
        foreach ($file in $items) {
            if ($file.Extension.ToLowerInvariant() -in @('.cbz', '.cbr') -and $seen.Add($file.FullName)) {
                $file.FullName
            }
        }
    }
}

function Invoke-AccComic {
    param($Path, $Output, $Python, $RarTool, $Force, $CancelFile, $TimeoutSeconds, $Queue, $MaxArchiveBytes, $MaxImagePixels)
    $workspace = Join-Path ([IO.Path]::GetDirectoryName($Output)) ('.acc-job-' + [guid]::NewGuid().ToString('N'))
    $captured = @{Result=$null}
    try {
        if ([IO.File]::Exists($CancelFile)) { throw [OperationCanceledException]::new('Conversion cancelled') }
        $arguments = @($Python.Arguments) + @($Script:WorkerPath, 'convert', '--input', $Path,
            '--output', $Output, '--cancel-file', $CancelFile, '--workspace', $workspace,
            '--timeout-seconds', [string]$TimeoutSeconds, '--max-archive-bytes', [string]$MaxArchiveBytes,
            '--max-image-pixels', [string]$MaxImagePixels)
        if ($Force) { $arguments += '--force' }
        if ($RarTool) { $arguments += @('--rar-tool', $RarTool) }
        $onLine = {
            param($line)
            $event = $line | ConvertFrom-Json -ErrorAction Stop
            $event | Add-Member -NotePropertyName File -NotePropertyValue $Path
            if ($event.Type -eq 'Result') { $captured.Result = $event }
            else { $Queue.Enqueue($event) }
        }.GetNewClosure()
        $execution = Invoke-AccProcess -FilePath $Python.Path -ArgumentList $arguments -CancelFile $CancelFile -TimeoutSeconds ($TimeoutSeconds + 5) -OnLine $onLine
        if ($captured.Result -and -not $execution.TimedOut) {
            if ($execution.ExitCode -eq 0 -or $captured.Result.Status -in @('FAIL','CANCELLED')) {
                return $captured.Result
            }
        }
        if ($execution.Cancelled) { throw [OperationCanceledException]::new('Conversion cancelled') }
        if ($execution.TimedOut) { throw "Timeout after $TimeoutSeconds seconds" }
        throw "Worker failed (exit $($execution.ExitCode)): $($execution.Error) $($execution.Output)"
    } catch {
        $status = 'FAIL'
        if ($_.Exception -is [OperationCanceledException]) { $status = 'CANCELLED' }
        return [pscustomobject]@{Type='Result'; File=$Path; Status=$status; Pages=0; Output=$Output; Message=$_.Exception.Message}
    } finally {
        if (Test-Path -LiteralPath $workspace) { Remove-Item -LiteralPath $workspace -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

function Start-AccBatch {
    param(
        [Parameter(Mandatory=$true)][string[]]$Paths,
        [ValidateRange(0,64)][int]$MaxThreads=0,
        [switch]$Force,
        [string]$OutputDirectory,
        [ValidateRange(1,86400)][int]$TimeoutSeconds=1800,
        [long]$MaxArchiveBytes=10737418240,
        [long]$MaxImagePixels=40000000,
        [bool]$Recurse = $true
    )
    $files = @(Get-AccFiles -Paths $Paths -Recurse $Recurse)
    if (-not $files.Count) { throw 'No CBZ or CBR files found' }
    $dependencies = Get-AccDependencies -RequireRar:([bool]($files | Where-Object { [IO.Path]::GetExtension($_) -eq '.cbr' }))
    if (-not $dependencies.Ready) { throw ('Missing dependencies: ' + ($dependencies.Missing -join '; ')) }
    if ($MaxThreads -eq 0) {
        # External decoders also use CPU and RAM; cap automatic archive concurrency.
        $MaxThreads = [math]::Min(4, [math]::Max(1, [math]::Floor([Environment]::ProcessorCount * 0.8)))
    }
    $threads = [math]::Min($MaxThreads, $files.Count)
    $outputs = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    $tasks = @()
    foreach ($file in $files) {
        $output = [IO.Path]::ChangeExtension($file, '.pdf')
        if ($OutputDirectory) {
            $output = Join-Path ([IO.Path]::GetFullPath($OutputDirectory)) ([IO.Path]::GetFileNameWithoutExtension($file) + '.pdf')
        }
        if (-not $outputs.Add($output)) { throw "Conflicting PDF destination: $output. Select these archives in separate batches or choose different output names." }
        $tasks += [pscustomobject]@{Path=$file; Output=$output}
    }
    $data = Get-AccDataDirectory
    $session = Join-Path (Join-Path $data 'Sessions') ([guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($session)
    $logDir = Join-Path $data 'Logs'
    [void][IO.Directory]::CreateDirectory($logDir)
    $log = Join-Path $logDir ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [IO.Path]::GetFileName($session) + '.log')
    [IO.File]::WriteAllText($log, "ACC-Windows $Script:AccVersion`r`n", (New-Object Text.UTF8Encoding($false)))
    $pool = [runspacefactory]::CreateRunspacePool(1, $threads)
    $pool.Open()
    $batch = [pscustomobject]@{
        Queue = New-Object 'Collections.Concurrent.ConcurrentQueue[object]'
        Jobs = New-Object 'Collections.Generic.List[object]'
        Results = New-Object 'Collections.Generic.List[object]'
        Pool=$pool; Session=$session; CancelFile=(Join-Path $session 'cancel'); LogFile=$log
        Total=$tasks.Count; Completed=0; Success=0; Skip=0; Fail=0; Cancelled=0; Closed=$false; Threads=$threads; LogWarning=''
    }
    try {
        foreach ($task in $tasks) {
            $worker = [powershell]::Create()
            [void]$worker.AddScript({
                param($module, $path, $output, $python, $rar, $force, $cancel, $timeout, $queue, $archiveBytes, $pixels)
                Import-Module $module -Force -ErrorAction Stop
                Invoke-AccComic $path $output $python $rar $force $cancel $timeout $queue $archiveBytes $pixels
            }).AddArgument($Script:ModulePath).AddArgument($task.Path).AddArgument($task.Output).AddArgument($dependencies.Python).AddArgument($dependencies.RarTool).AddArgument([bool]$Force).AddArgument($batch.CancelFile).AddArgument($TimeoutSeconds).AddArgument($batch.Queue).AddArgument($MaxArchiveBytes).AddArgument($MaxImagePixels)
            $worker.RunspacePool = $pool
            $batch.Jobs.Add([pscustomobject]@{Worker=$worker; Handle=$worker.BeginInvoke(); File=$task.Path; Output=$task.Output; Collected=$false})
        }
        return $batch
    } catch {
        Stop-AccBatch $batch
        foreach ($job in $batch.Jobs) { $job.Worker.Stop(); $job.Worker.Dispose() }
        $pool.Dispose()
        Remove-Item -LiteralPath $session -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Receive-AccBatch {
    param([Parameter(Mandatory=$true)]$Batch)
    foreach ($job in $Batch.Jobs) {
        if ($job.Collected -or -not $job.Handle.IsCompleted) { continue }
        try {
            $result = @($job.Worker.EndInvoke($job.Handle))
            if ($result.Count -ne 1 -or $result[0].Status -notin @('SUCCESS','SKIP','FAIL','CANCELLED')) {
                throw ('Worker returned no valid result: ' + ($job.Worker.Streams.Error -join '; '))
            }
            $Batch.Queue.Enqueue($result[0])
        } catch {
            $Batch.Queue.Enqueue([pscustomobject]@{Type='Result'; File=$job.File; Output=$job.Output; Status='FAIL'; Pages=0; Message=$_.Exception.Message})
        } finally {
            $job.Collected = $true
            $job.Worker.Dispose()
        }
    }
    $event = $null
    while ($Batch.Queue.TryDequeue([ref]$event)) {
        if ($event.Type -eq 'Result') {
            $Batch.Completed++
            switch ($event.Status) {
                'SUCCESS' { $Batch.Success++ }
                'SKIP' { $Batch.Skip++ }
                'FAIL' { $Batch.Fail++ }
                'CANCELLED' { $Batch.Cancelled++ }
            }
            $Batch.Results.Add($event)
        }
        try {
            [IO.File]::AppendAllText($Batch.LogFile, ((Get-Date -Format 'o') + ' ' + ($event | ConvertTo-Json -Compress) + [Environment]::NewLine), (New-Object Text.UTF8Encoding($false)))
        } catch {
            if (-not $Batch.PSObject.Properties['LogWarning']) { $Batch | Add-Member -NotePropertyName LogWarning -NotePropertyValue '' }
            if (-not $Batch.LogWarning) { Write-Warning ('Cannot write conversion log: ' + $_.Exception.Message) }
            $Batch.LogWarning = $_.Exception.Message
        }
        $event
        $event = $null
    }
}

function Get-AccBatchStatus {
    param([Parameter(Mandatory=$true)]$Batch)
    return [pscustomobject]@{Total=$Batch.Total; Completed=$Batch.Completed; Success=$Batch.Success; Skip=$Batch.Skip; Fail=$Batch.Fail; Cancelled=$Batch.Cancelled; IsCompleted=($Batch.Completed -eq $Batch.Total)}
}

function Stop-AccBatch {
    param([Parameter(Mandatory=$true)]$Batch)
    if (-not $Batch.Closed) { [IO.File]::WriteAllText($Batch.CancelFile, 'cancel') }
}

function Close-AccBatch {
    param([Parameter(Mandatory=$true)]$Batch)
    if ($Batch.Closed) { return }
    if ($Batch.Completed -ne $Batch.Total) { throw 'Wait for batch completion before closing it' }
    $Batch.Pool.Close()
    $Batch.Pool.Dispose()
    Remove-Item -LiteralPath $Batch.Session -Recurse -Force -ErrorAction SilentlyContinue
    $Batch.Closed = $true
}

Export-ModuleMember -Function Get-AccDataDirectory, Get-AccPythonCandidates, Get-AccRarTool, Get-AccDependencies, Get-AccFiles, Invoke-AccProcess, Invoke-AccComic, Start-AccBatch, Receive-AccBatch, Get-AccBatchStatus, Stop-AccBatch, Close-AccBatch
