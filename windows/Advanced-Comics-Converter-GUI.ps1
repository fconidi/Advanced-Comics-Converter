#Requires -Version 5.1
param([string[]]$InputFiles, [switch]$CheckOnly, [switch]$SmokeTest, [string]$Language = 'Auto')
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Localization.psm1') -Force
$Script:Language = Get-AccLanguage -Language $Language
$Script:Text = Get-AccTranslations -Language $Script:Language
Import-Module (Join-Path $PSScriptRoot 'ComicsConverter.Core.psm1') -Force
if ($CheckOnly) { Get-AccDependencies | ConvertTo-Json -Depth 5; return }
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw $Script:Text.WindowsRequired }
if ([Threading.Thread]::CurrentThread.ApartmentState -ne 'STA') { throw 'Avvia con powershell.exe -STA -ExecutionPolicy Bypass -File .\Advanced-Comics-Converter-GUI.ps1' }
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$Script:UI = @{Batch=$null; Rows=@{}; ClosePending=$false; LastLog=$null; Busy=$false}
$Script:Stages = @{Checking=$Script:Text.Checking; Preparing=$Script:Text.Preparing; CreatingPDF=$Script:Text.CreatingPDF; Verifying=$Script:Text.Verifying}

function Show-AccError {
    param([string]$Message)
    [void][Windows.Forms.MessageBox]::Show($Script:UI.Form, $Message, 'ACC-Windows', 'OK', 'Error')
}

function New-AccButton {
    param([string]$Text, [int]$Width=140)
    $button = [Windows.Forms.Button]::new()
    $button.Text = $Text; $button.Size = [Drawing.Size]::new($Width, 34)
    $button.Margin = [Windows.Forms.Padding]::new(0, 4, 8, 4)
    $button.AccessibleName = $Text.Replace('&', '')
    return $button
}

function Update-AccControls {
    foreach ($control in $Script:UI.EditControls) { $control.Enabled = -not $Script:UI.Busy }
    $Script:UI.Start.Enabled = (-not $Script:UI.Busy -and $Script:UI.Rows.Count -gt 0)
    $Script:UI.Cancel.Enabled = $Script:UI.Busy
    $Script:UI.Retry.Enabled = (-not $Script:UI.Busy -and @($Script:UI.Rows.Values | Where-Object { $_.Tag.Status -in @('FAIL','CANCELLED') }).Count -gt 0)
    $Script:UI.Log.Enabled = [bool]$Script:UI.LastLog
    $Script:UI.Count.Text = $Script:Text.ComicCount -f $Script:UI.Rows.Count
}

function Add-AccGuiFiles {
    param([string[]]$Paths)
    if ($Script:UI.Busy) { return }
    try {
        $files = @(Get-AccFiles -Paths $Paths -Recurse ([bool]$Script:UI.Recursive.Checked))
        foreach ($file in $files) {
            if ($Script:UI.Rows.ContainsKey($file)) { continue }
            $row = [Windows.Forms.ListViewItem]::new([IO.Path]::GetFileName($file))
            [void]$row.SubItems.Add($Script:Text.Waiting); [void]$row.SubItems.Add('-')
            [void]$row.SubItems.Add([IO.Path]::GetDirectoryName($file))
            $row.Tag = @{Path=$file; Status='WAITING'; Output=$null; Message=''}
            $Script:UI.Rows[$file] = $row; [void]$Script:UI.List.Items.Add($row)
        }
        $Script:UI.Status.Text = $Script:Text.ReadyOptions
        if (-not $files.Count) { $Script:UI.Status.Text = $Script:Text.NoFiles }
        Update-AccControls
    } catch { Show-AccError $_.Exception.Message }
}

function Start-AccGuiConversion {
    param([switch]$Retry)
    if ($Script:UI.Busy) { return }
    $rows = @($Script:UI.Rows.Values)
    if ($Retry) { $rows = @($rows | Where-Object { $_.Tag.Status -in @('FAIL','CANCELLED') }) }
    if (-not $rows.Count) { return }
    try {
        $paths = @($rows | ForEach-Object { $_.Tag.Path })
        $Script:UI.Batch = Start-AccBatch -Paths $paths -MaxThreads ([int]$Script:UI.Threads.Value) -OutputDirectory $Script:UI.Output.Text -Force:$Script:UI.Force.Checked -TimeoutSeconds ([int]$Script:UI.Timeout.Value * 60)
        foreach ($row in $rows) {
            $row.Tag.Status = 'WAITING'; $row.Tag.Message = ''
            $row.SubItems[1].Text = $Script:Text.Waiting; $row.SubItems[2].Text = '-'
            $row.ForeColor = [Drawing.SystemColors]::WindowText
        }
        $Script:UI.Busy = $true; $Script:UI.LastLog = $Script:UI.Batch.LogFile
        $Script:UI.Progress.Value = 0
        $Script:UI.Status.Text = $Script:Text.Started -f $Script:UI.Batch.Threads
        Update-AccControls; $Script:UI.Timer.Start()
    } catch { Show-AccError $_.Exception.Message }
}

function Update-AccGuiBatch {
    if (-not $Script:UI.Batch -or -not $Script:UI.Busy) { return }
    foreach ($event in @(Receive-AccBatch $Script:UI.Batch)) {
        $row = $Script:UI.Rows[$event.File]
        if ($event.Type -eq 'Progress') {
            $row.SubItems[1].Text = $Script:Stages[$event.Stage]
            if ($event.Total -gt 0) { $row.SubItems[2].Text = "$($event.Completed) / $($event.Total)" }
        } else {
            $message = Get-AccResultMessage -Result $event -Texts $Script:Text
            $row.Tag.Status = $event.Status; $row.Tag.Output = $event.Output; $row.Tag.Message = $message
            $row.ToolTipText = $message; $row.SubItems[2].Text = [string]$event.Pages
            switch ($event.Status) {
                'SUCCESS' { $row.SubItems[1].Text = $Script:Text.Converted; $row.ForeColor = [Drawing.Color]::DarkGreen }
                'SKIP' { $row.SubItems[1].Text = $Script:Text.Skipped; $row.ForeColor = [Drawing.Color]::DimGray }
                'FAIL' { $row.SubItems[1].Text = $Script:Text.Failed; $row.ForeColor = [Drawing.Color]::Firebrick }
                'CANCELLED' { $row.SubItems[1].Text = $Script:Text.Cancelled; $row.ForeColor = [Drawing.Color]::DarkGoldenrod }
            }
        }
    }
    $state = Get-AccBatchStatus $Script:UI.Batch
    $Script:UI.Progress.Value = [int](100 * $state.Completed / $state.Total)
    $Script:UI.Status.Text = ($Script:Text.Completed -f $state.Completed, $state.Total) + ' | ' + ($Script:Text.Summary -f $state.Success, $state.Skip, $state.Fail, $state.Cancelled)
    if ($state.IsCompleted) {
        $Script:UI.Timer.Stop(); Close-AccBatch $Script:UI.Batch
        if ($Script:UI.Batch.LogWarning) { $Script:UI.Details.Text = $Script:Text.LogWarning -f $Script:UI.Batch.LogWarning }
        $Script:UI.Busy = $false; Update-AccControls
        [void]$Script:UI.Start.Focus()
        if ($Script:UI.ClosePending) { $Script:UI.Form.Close() }
    }
}

function Initialize-AccGui {
    $form = [Windows.Forms.Form]::new(); $Script:UI.Form = $form
    $form.Text = 'Advanced Comics Converter 2.4.0'
    $form.Size = [Drawing.Size]::new(1000, 760); $form.MinimumSize = [Drawing.Size]::new(850, 650)
    $form.StartPosition = 'CenterScreen'; $form.Font = [Drawing.Font]::new('Segoe UI', 9)
    $form.AutoScaleMode = 'Dpi'; $form.BackColor = [Drawing.SystemColors]::Window
    $form.Padding = [Windows.Forms.Padding]::new(16)
    $layout = [Windows.Forms.TableLayoutPanel]::new()
    $layout.Dock = 'Fill'; $layout.ColumnCount = 1; $layout.RowCount = 9
    foreach ($height in @(64, 88, 44, 80)) { [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Absolute', $height)) }
    [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Percent', 100))
    foreach ($height in @(52, 24, 40, 48)) { [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Absolute', $height)) }
    $form.Controls.Add($layout)
    $header = [Windows.Forms.Panel]::new(); $header.Dock = 'Fill'
    $title = [Windows.Forms.Label]::new(); $title.Text = 'Advanced Comics Converter'
    $title.Dock = 'Top'; $title.Height = 32; $title.Font = [Drawing.Font]::new('Segoe UI', 17, [Drawing.FontStyle]::Bold)
    $subtitle = [Windows.Forms.Label]::new()
    $subtitle.Text = $Script:Text.Subtitle
    $subtitle.Dock = 'Bottom'; $subtitle.Height = 24
    $header.Controls.Add($title); $header.Controls.Add($subtitle); $layout.Controls.Add($header, 0, 0)
    $drop = [Windows.Forms.Panel]::new(); $drop.Dock = 'Fill'; $drop.BorderStyle = 'FixedSingle'
    $drop.BackColor = [Drawing.Color]::AliceBlue; $drop.AllowDrop = $true
    $dropLabel = [Windows.Forms.Label]::new()
    $dropLabel.Text = $Script:Text.DropText.Replace("`n", "`r`n")
    $dropLabel.Dock = 'Fill'; $dropLabel.TextAlign = 'MiddleCenter'; $dropLabel.AllowDrop = $true
    $dropLabel.AccessibleName = $Script:Text.DropAccessible
    $drop.Controls.Add($dropLabel); $layout.Controls.Add($drop, 0, 1)
    foreach ($target in @($drop, $dropLabel)) {
        $target.Add_DragEnter({
            param($sender, $e)
            if (-not $Script:UI.Busy -and $e.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) { $e.Effect = 'Copy' }
            else { $e.Effect = 'None' }
        })
        $target.Add_DragOver({
            param($sender, $e)
            if (-not $Script:UI.Busy -and $e.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) { $e.Effect = 'Copy' }
            else { $e.Effect = 'None' }
        })
        $target.Add_DragDrop({
            param($sender, $e)
            if ($e.Data.GetDataPresent([Windows.Forms.DataFormats]::FileDrop)) { Add-AccGuiFiles @($e.Data.GetData([Windows.Forms.DataFormats]::FileDrop)) }
        })
    }
    $toolbar = [Windows.Forms.FlowLayoutPanel]::new(); $toolbar.Dock = 'Fill'; $toolbar.WrapContents = $false
    $addFiles = New-AccButton $Script:Text.AddFiles; $addFolder = New-AccButton $Script:Text.AddFolder
    $remove = New-AccButton $Script:Text.Remove 155; $clear = New-AccButton $Script:Text.Clear 130
    $count = [Windows.Forms.Label]::new(); $count.AutoSize = $true; $count.Margin = [Windows.Forms.Padding]::new(8, 12, 0, 0)
    $Script:UI.Count = $count
    $toolbar.Controls.AddRange(@($addFiles, $addFolder, $remove, $clear, $count)); $layout.Controls.Add($toolbar, 0, 2)
    $addFiles.Add_Click({
        $dialog = [Windows.Forms.OpenFileDialog]::new(); $dialog.Filter = $Script:Text.ComicFilter; $dialog.Multiselect = $true
        try { if ($dialog.ShowDialog($Script:UI.Form) -eq 'OK') { Add-AccGuiFiles $dialog.FileNames } }
        finally { $dialog.Dispose() }
    })
    $addFolder.Add_Click({
        $dialog = [Windows.Forms.FolderBrowserDialog]::new()
        try { if ($dialog.ShowDialog($Script:UI.Form) -eq 'OK') { Add-AccGuiFiles @($dialog.SelectedPath) } }
        finally { $dialog.Dispose() }
    })
    $remove.Add_Click({
        foreach ($row in @($Script:UI.List.SelectedItems)) { $Script:UI.Rows.Remove($row.Tag.Path); $Script:UI.List.Items.Remove($row) }
        Update-AccControls
    })
    $clear.Add_Click({ $Script:UI.Rows.Clear(); $Script:UI.List.Items.Clear(); Update-AccControls })
    $options = [Windows.Forms.TableLayoutPanel]::new(); $options.Dock = 'Fill'; $options.ColumnCount = 3; $options.RowCount = 2
    [void]$options.ColumnStyles.Add([Windows.Forms.ColumnStyle]::new('Absolute', 140))
    [void]$options.ColumnStyles.Add([Windows.Forms.ColumnStyle]::new('Percent', 100))
    [void]$options.ColumnStyles.Add([Windows.Forms.ColumnStyle]::new('Absolute', 110))
    $outputLabel = [Windows.Forms.Label]::new(); $outputLabel.Text = $Script:Text.OutputLabel; $outputLabel.AutoSize = $true
    $outputLabel.Margin = [Windows.Forms.Padding]::new(0, 8, 0, 0)
    $output = [Windows.Forms.TextBox]::new(); $output.Dock = 'Fill'
    $output.AccessibleName = $Script:Text.OutputAccessible
    $outputButton = New-AccButton $Script:Text.Browse 100; $outputButton.Height = 28; $outputButton.Margin = [Windows.Forms.Padding]::new(4, 0, 0, 0)
    $options.Controls.Add($outputLabel, 0, 0); $options.Controls.Add($output, 1, 0); $options.Controls.Add($outputButton, 2, 0)
    $Script:UI.Output = $output
    $outputButton.Add_Click({
        $dialog = [Windows.Forms.FolderBrowserDialog]::new()
        try { if ($dialog.ShowDialog($Script:UI.Form) -eq 'OK') { $Script:UI.Output.Text = $dialog.SelectedPath } }
        finally { $dialog.Dispose() }
    })
    $flow = [Windows.Forms.FlowLayoutPanel]::new(); $flow.Dock = 'Fill'; $flow.WrapContents = $false
    $threadsLabel = [Windows.Forms.Label]::new(); $threadsLabel.Text = $Script:Text.Threads; $threadsLabel.AutoSize = $true
    $threadsLabel.Margin = [Windows.Forms.Padding]::new(0, 8, 8, 0)
    $threads = [Windows.Forms.NumericUpDown]::new(); $threads.Minimum = 0; $threads.Maximum = 64; $threads.Width = 52
    $threads.AccessibleName = $Script:Text.ThreadsAccessible
    $recursive = [Windows.Forms.CheckBox]::new(); $recursive.Text = $Script:Text.Recursive; $recursive.AutoSize = $true
    $recursive.Checked = $true; $recursive.Margin = [Windows.Forms.Padding]::new(16, 5, 0, 0)
    $recursive.AccessibleName = $Script:Text.RecursiveHint
    $Script:UI.Tips = [Windows.Forms.ToolTip]::new(); $Script:UI.Tips.SetToolTip($recursive, $Script:Text.RecursiveHint)
    $force = [Windows.Forms.CheckBox]::new(); $force.Text = $Script:Text.Force; $force.AutoSize = $true
    $force.Margin = [Windows.Forms.Padding]::new(16, 5, 16, 0)
    $timeoutLabel = [Windows.Forms.Label]::new(); $timeoutLabel.Text = $Script:Text.Timeout; $timeoutLabel.AutoSize = $true
    $timeoutLabel.Margin = [Windows.Forms.Padding]::new(0, 8, 8, 0)
    $timeout = [Windows.Forms.NumericUpDown]::new(); $timeout.Minimum = 1; $timeout.Maximum = 1440; $timeout.Value = 30; $timeout.Width = 60
    $timeout.AccessibleName = $Script:Text.TimeoutAccessible
    $flow.Controls.AddRange(@($threadsLabel, $threads, $recursive, $force, $timeoutLabel, $timeout))
    $options.Controls.Add($flow, 0, 1); $options.SetColumnSpan($flow, 3); $layout.Controls.Add($options, 0, 3)
    $Script:UI.Threads = $threads; $Script:UI.Recursive = $recursive; $Script:UI.Force = $force; $Script:UI.Timeout = $timeout
    $list = [Windows.Forms.ListView]::new(); $list.Dock = 'Fill'; $list.View = 'Details'; $list.FullRowSelect = $true
    $list.MultiSelect = $true; $list.HideSelection = $false; $list.ShowItemToolTips = $true
    $list.AccessibleName = $Script:Text.ListAccessible
    [void]$list.Columns.Add($Script:Text.Comic, 240); [void]$list.Columns.Add($Script:Text.Status, 150)
    [void]$list.Columns.Add($Script:Text.Pages, 90); [void]$list.Columns.Add($Script:Text.Path, 400)
    $Script:UI.List = $list; $layout.Controls.Add($list, 0, 4)
    $details = [Windows.Forms.TextBox]::new(); $details.Dock = 'Fill'; $details.Multiline = $true; $details.ReadOnly = $true
    $details.ScrollBars = 'Vertical'; $details.AccessibleName = $Script:Text.DetailsAccessible
    $details.Text = $Script:Text.DetailsHint
    $Script:UI.Details = $details; $layout.Controls.Add($details, 0, 5)
    $list.Add_SelectedIndexChanged({
        if ($Script:UI.List.SelectedItems.Count -gt 0) {
            $data = $Script:UI.List.SelectedItems[0].Tag
            $Script:UI.Details.Text = $data.Path + [Environment]::NewLine + $data.Message
        }
    })
    $list.Add_DoubleClick({
        if ($Script:UI.List.SelectedItems.Count -eq 1) {
            $data = $Script:UI.List.SelectedItems[0].Tag
            if ($data.Status -in @('SUCCESS','SKIP') -and (Test-Path -LiteralPath $data.Output)) { Start-Process -FilePath $data.Output }
        }
    })
    $progress = [Windows.Forms.ProgressBar]::new(); $progress.Dock = 'Fill'; $progress.AccessibleName = $Script:Text.ProgressAccessible
    $Script:UI.Progress = $progress; $layout.Controls.Add($progress, 0, 6)
    $status = [Windows.Forms.Label]::new(); $status.Dock = 'Fill'; $status.TextAlign = 'MiddleLeft'
    $status.Text = $Script:Text.ReadyAdd
    $Script:UI.Status = $status; $layout.Controls.Add($status, 0, 7)
    $actions = [Windows.Forms.FlowLayoutPanel]::new(); $actions.Dock = 'Fill'; $actions.WrapContents = $false
    $start = New-AccButton $Script:Text.Convert 160; $start.BackColor = [Drawing.Color]::FromArgb(28, 66, 92)
    $start.ForeColor = [Drawing.Color]::White; $start.FlatStyle = 'Flat'; $start.Font = [Drawing.Font]::new('Segoe UI', 10, [Drawing.FontStyle]::Bold)
    $cancel = New-AccButton $Script:Text.Cancel 120; $retry = New-AccButton $Script:Text.Retry 175; $log = New-AccButton $Script:Text.OpenLog 140
    $Script:UI.Start = $start; $Script:UI.Cancel = $cancel; $Script:UI.Retry = $retry; $Script:UI.Log = $log
    $actions.Controls.AddRange(@($start, $cancel, $retry, $log)); $layout.Controls.Add($actions, 0, 8)
    $start.Add_Click({ Start-AccGuiConversion }); $retry.Add_Click({ Start-AccGuiConversion -Retry })
    $cancel.Add_Click({ Stop-AccBatch $Script:UI.Batch; $Script:UI.Cancel.Enabled = $false; $Script:UI.Status.Text = $Script:Text.Cancelling })
    $log.Add_Click({ if ($Script:UI.LastLog) { Start-Process -FilePath $Script:UI.LastLog } })
    $Script:UI.EditControls = @($addFiles, $addFolder, $remove, $clear, $output, $outputButton, $threads, $recursive, $force, $timeout, $drop)
    $timer = [Windows.Forms.Timer]::new(); $timer.Interval = 150
    $timer.Add_Tick({
        try { Update-AccGuiBatch }
        catch { $Script:UI.Status.Text = $_.Exception.Message; Stop-AccBatch $Script:UI.Batch }
    })
    $Script:UI.Timer = $timer
    $form.Add_FormClosing({
        param($sender, $e)
        if ($Script:UI.Busy) {
            $e.Cancel = $true; $Script:UI.ClosePending = $true; Stop-AccBatch $Script:UI.Batch
            $Script:UI.Status.Text = $Script:Text.Closing
        }
    })
    $form.Add_FormClosed({ $Script:UI.Timer.Stop(); $Script:UI.Timer.Dispose() })
    Update-AccControls
}

Initialize-AccGui
if ($SmokeTest) {
    try {
        [pscustomobject]@{
            Version='2.4.0'; Language=$Script:Language; ConvertText=$Script:UI.Start.Text
            OutputLabel=$Script:Text.OutputLabel; ReadyText=$Script:UI.Status.Text
            Resizable=($Script:UI.Form.FormBorderStyle -eq 'Sizable')
            RecursiveDefault=([bool]$Script:UI.Recursive.Checked)
            ProgressBar=($Script:UI.Progress -is [Windows.Forms.ProgressBar])
            CancelButton=($Script:UI.Cancel -is [Windows.Forms.Button])
            RetryButton=($Script:UI.Retry -is [Windows.Forms.Button])
        } | ConvertTo-Json
    } finally { $Script:UI.Timer.Dispose(); $Script:UI.Form.Dispose() }
    return
}
if ($InputFiles) { Add-AccGuiFiles $InputFiles }
try { [void]$Script:UI.Form.ShowDialog() }
finally { $Script:UI.Form.Dispose() }
