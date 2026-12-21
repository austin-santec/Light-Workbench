param(
    [string]$InstallRoot,
    [string]$SourceDirectory
)

$ErrorActionPreference = 'Stop'
try {
    . (Join-Path $PSScriptRoot 'Updater.Core.ps1')
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [Windows.Forms.Application]::EnableVisualStyles()
    if (-not $InstallRoot) { $InstallRoot = Get-LwbDefaultRoot }
    $InstallRoot = Assert-LwbRoot $InstallRoot
    if (-not $SourceDirectory) {
        $settings = Get-LwbChild $InstallRoot 'Updater\settings.json'
        if (Test-Path -LiteralPath $settings) {
            $SourceDirectory = (Read-LwbJson $settings).source_directory
        } else {
            $SourceDirectory = "V:\Austin's Work\Light Workbench\database version"
        }
    }

    $script:offer = $null
    $script:worker = $null
    $script:pending = $null
    $script:operation = ''
    $script:queue = [Collections.Concurrent.ConcurrentQueue[string]]::new()
    $corePath = Join-Path $PSScriptRoot 'Updater.Core.ps1'
    $bootstrapPath = $PSScriptRoot

    $form = [Windows.Forms.Form]::new()
    $form.Text = 'Install or Update Light Workbench'
    $form.ClientSize = [Drawing.Size]::new(650, 410)
    $form.MinimumSize = [Drawing.Size]::new(580, 420)
    $form.StartPosition = 'CenterScreen'
    $form.Font = [Drawing.Font]::new('Segoe UI', 10)

    $layout = [Windows.Forms.TableLayoutPanel]::new()
    $layout.Dock = 'Fill'
    $layout.Padding = [Windows.Forms.Padding]::new(16)
    $layout.ColumnCount = 1
    $layout.RowCount = 6
    foreach ($height in @(28, 36, 100, 60)) {
        [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Absolute', $height))
    }
    [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Percent', 100))
    [void]$layout.RowStyles.Add([Windows.Forms.RowStyle]::new('Absolute', 45))
    $form.Controls.Add($layout)

    $sourceLabel = [Windows.Forms.Label]::new()
    $sourceLabel.Text = 'Release folder (mapped drive or UNC path):'
    $sourceLabel.Dock = 'Fill'
    $layout.Controls.Add($sourceLabel, 0, 0)
    $sourceBox = [Windows.Forms.TextBox]::new()
    $sourceBox.Text = $SourceDirectory
    $sourceBox.Dock = 'Fill'
    $layout.Controls.Add($sourceBox, 0, 1)
    $versions = [Windows.Forms.Label]::new()
    $versions.Text = "Installation: $InstallRoot`r`nChecking available release..."
    $versions.Dock = 'Fill'
    $versions.AutoEllipsis = $true
    $layout.Controls.Add($versions, 0, 2)
    $status = [Windows.Forms.Label]::new()
    $status.Dock = 'Fill'
    $status.Text = 'Ready to check.'
    $layout.Controls.Add($status, 0, 3)
    $history = [Windows.Forms.TextBox]::new()
    $history.Multiline = $true
    $history.ReadOnly = $true
    $history.ScrollBars = 'Vertical'
    $history.Dock = 'Fill'
    $layout.Controls.Add($history, 0, 4)
    $buttons = [Windows.Forms.FlowLayoutPanel]::new()
    $buttons.Dock = 'Fill'
    $buttons.WrapContents = $false
    $layout.Controls.Add($buttons, 0, 5)
    $check = [Windows.Forms.Button]::new()
    $check.Text = 'Check again'
    $check.AutoSize = $true
    $install = [Windows.Forms.Button]::new()
    $install.Text = 'Install'
    $install.AutoSize = $true
    $install.Enabled = $false
    $launch = [Windows.Forms.Button]::new()
    $launch.Text = 'Open Light Workbench'
    $launch.AutoSize = $true
    $launch.Enabled = Test-Path -LiteralPath (Get-LwbChild $InstallRoot 'Application\LightWorkbench.exe')
    $close = [Windows.Forms.Button]::new()
    $close.Text = 'Close'
    $close.AutoSize = $true
    $buttons.Controls.AddRange(@($check, $install, $launch, $close))

    function Start-UpdaterTask([string]$Operation) {
        if ($null -ne $script:pending) { return }
        $script:operation = $Operation
        $source = $sourceBox.Text.Trim()
        $hash = if ($null -ne $script:offer) { $script:offer.Available.archive_sha256 } else { '' }
        $check.Enabled = $false
        $install.Enabled = $false
        $launch.Enabled = $false
        $close.Enabled = $false
        $sourceBox.Enabled = $false
        $status.Text = if ($Operation -eq 'check') { 'Checking release information...' } else { 'Preparing update...' }
        try {
            $script:worker = [PowerShell]::Create()
            [void]$script:worker.AddScript({
            param($Core, $Task, $Root, $Source, $Hash, $Bootstrap, $Queue)
            $ErrorActionPreference = 'Stop'
            . $Core
            if ($Task -eq 'check') { Get-LwbUpdateOffer $Root $Source }
            else {
                Invoke-LwbUpdate -Root $Root -SourceDirectory $Source -ExpectedArchiveHash $Hash `
                    -UpdaterDirectory $Bootstrap -ProgressQueue $Queue
            }
        }).AddArgument($corePath).AddArgument($Operation).AddArgument($InstallRoot).
            AddArgument($source).AddArgument($hash).AddArgument($bootstrapPath).AddArgument($script:queue)
            $script:pending = $script:worker.BeginInvoke()
        } catch {
            if ($null -ne $script:worker) { $script:worker.Dispose() }
            $script:worker = $null
            $script:pending = $null
            $script:offer = $null
            $history.AppendText($_.Exception.Message + [Environment]::NewLine)
            $status.Text = 'The background operation could not start. Please retry.'
            $check.Enabled = $true
            $sourceBox.Enabled = $true
            $close.Enabled = $true
            $launch.Enabled = Test-Path -LiteralPath (Get-LwbChild $InstallRoot 'Application\LightWorkbench.exe')
        }
    }

    $timer = [Windows.Forms.Timer]::new()
    $timer.Interval = 150
    $timer.Add_Tick({
        $message = ''
        while ($script:queue.TryDequeue([ref]$message)) {
            $status.Text = $message
            $history.AppendText($message + [Environment]::NewLine)
        }
        if ($null -eq $script:pending -or -not $script:pending.IsCompleted) { return }
        try {
            $result = @($script:worker.EndInvoke($script:pending))
            if ($result.Count -ne 1) { throw 'The updater returned an unexpected result.' }
            if ($script:operation -eq 'check') {
                $script:offer = $result[0]
                $installedText = 'Not installed in the managed location'
                if ($null -ne $script:offer.Installed) {
                    $installedText = $script:offer.Installed.version + ' / ' + $script:offer.Installed.build_id
                }
                $available = $script:offer.Available
                $versions.Text = "Installed: $installedText`r`nAvailable: $($available.version) / $($available.build_id)`r`nInstallation: $InstallRoot"
                $status.Text = "Requires database schema $($available.required_schema_version). Database migrations are separate."
                if ($script:offer.UpToDate) {
                    $status.Text = 'Light Workbench is up to date.'
                    $install.Text = 'Repair shortcuts'
                } else { $install.Text = 'Install update' }
            } else {
                $status.Text = 'Light Workbench is ready. Desktop shortcuts have been updated.'
                $versions.Text = "Installed: $($result[0].Version) / $($result[0].BuildId)`r`nInstallation: $InstallRoot"
                $history.AppendText($status.Text + [Environment]::NewLine)
                $script:offer = $null
            }
        } catch {
            $status.Text = 'The operation could not be completed. See details below.'
            $history.AppendText($_.Exception.Message + [Environment]::NewLine)
            $script:offer = $null
        } finally {
            $script:worker.Dispose()
            $script:worker = $null
            $script:pending = $null
            $check.Enabled = $true
            $sourceBox.Enabled = $true
            $close.Enabled = $true
            $install.Enabled = $null -ne $script:offer
            $launch.Enabled = Test-Path -LiteralPath (Get-LwbChild $InstallRoot 'Application\LightWorkbench.exe')
        }
    })
    $check.Add_Click({ Start-UpdaterTask 'check' })
    $sourceBox.Add_TextChanged({ $script:offer = $null; $install.Enabled = $false })
    $install.Add_Click({
        if ($null -eq $script:offer) { return }
        $available = $script:offer.Available
        $text = "Install $($available.version) from the selected release folder?`r`n`r`nClose Light Workbench normally first. No active test will be terminated.`r`n`r`nDatabase schema $($available.required_schema_version) is required; this updater does not change the database."
        if ($available.database_notice) { $text += "`r`n`r`n" + $available.database_notice }
        if ([Windows.Forms.MessageBox]::Show($form, $text, 'Confirm installation', 'YesNo', 'Question') -eq 'Yes') {
            Start-UpdaterTask 'install'
        }
    })
    $launch.Add_Click({
        try {
            Start-Process -FilePath (Get-LwbChild $InstallRoot 'Application\LightWorkbench.exe') `
                -WorkingDirectory (Get-LwbChild $InstallRoot 'Application') -WindowStyle Normal
        } catch { $history.AppendText($_.Exception.Message + [Environment]::NewLine) }
    })
    $close.Add_Click({ $form.Close() })
    $form.Add_FormClosing({
        param($sender, $eventArgs)
        if ($null -ne $script:pending) {
            $eventArgs.Cancel = $true
            $status.Text = 'Please wait for the current operation to finish.'
        }
    })
    $form.Add_Shown({ Start-UpdaterTask 'check' })
    $timer.Start()
    try { [void]$form.ShowDialog() }
    finally { $timer.Dispose(); $form.Dispose() }
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Light Workbench updater', 'OK', 'Error')
    exit 1
}
