param([Parameter(Mandatory)][string]$Workspace, [string]$ReportPath)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\tools\updater\Updater.Core.ps1')
$Workspace = [IO.Path]::GetFullPath($Workspace)
if (-not (Test-Path -LiteralPath $Workspace -PathType Container)) { throw 'Temporary test workspace required.' }
$script:cases = @()
$script:fixtureId = 0
$originalShortcuts = ${function:Set-LwbShortcuts}
$realClosedCheck = ${function:Assert-LwbApplicationClosed}
function script:Assert-LwbApplicationClosed { }
$originalClosed = ${function:Assert-LwbApplicationClosed}

function Assert-Test($Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}

function Expect-Failure([scriptblock]$Action, [string]$Pattern) {
    try { & $Action } catch {
        if ($_.Exception.Message -notmatch $Pattern) { throw "Unexpected failure: $($_.Exception.Message) (wanted $Pattern)" }
        return
    }
    throw "Expected a failure matching $Pattern"
}

function New-Fixture {
    $script:fixtureId++
    $parent = Join-Path $Workspace ('Case-' + $script:fixtureId)
    $payload = Join-Path $parent 'bundle\LightWorkbench'
    $source = Join-Path $parent 'publication'
    $root = Join-Path $parent 'installation'
    $desktop = Join-Path $parent 'desktop'
    [void][IO.Directory]::CreateDirectory($payload)
    [void][IO.Directory]::CreateDirectory($source)
    [void][IO.Directory]::CreateDirectory($desktop)
    $names = @('LightWorkbench.exe', 'README_INSTALL.txt', 'Check Dependencies.cmd',
        'ILM_READING_GUIDE.html', '_internal\OP815M.dll', '_internal\python311.dll',
        '_internal\infrastructure\database\sql_migrations\0008_test.sql',
        'Updater\Updater.Core.ps1', 'Updater\Update-LightWorkbench.ps1',
        'Install or Update Light Workbench.cmd')
    foreach ($template in @(
        'OSX-150 Single Mode COC Template 2 (45max) (1310only).xlsx',
        'OSX-150 Single Mode COC Template 2 (45max) (1550only).xlsx',
        'OSX-150 Single Mode COC Template 2 (45max).xlsx', 'OSX-150 Single Mode COC Template 1 (48max).xlsx',
        'OSX-100 Single Mode COC Template 2 (45max).xlsx', 'OSX-100 Single Mode COC Template 1 (48max).xlsx',
        'OSX-100 Multi Mode COC Template 2 (45max).xlsx', 'OSX-100 Multi Mode COC Template 1 (48max).xlsx')) {
        $names += '_internal\Templates\' + $template
    }
    foreach ($name in $names) {
        $path = Join-Path $payload $name
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
        [IO.File]::WriteAllText($path, ('Synthetic fixture only: ' + $name))
    }
    $build = [pscustomobject]@{ schema_version = 1; application = 'Light Workbench'; version = '1.36.0';
        build_id = [guid]::NewGuid().ToString('N'); required_schema_version = 8; files = @() }
    $fixture = [pscustomobject]@{ Parent = $parent; Payload = $payload; Source = $source;
        Root = $root; Desktop = $desktop; Build = $build }
    Publish-Fixture $fixture
    return $fixture
}

function Publish-Fixture($Fixture) {
    $Fixture.Build.files = @(Get-ChildItem -LiteralPath $Fixture.Payload -Recurse -File |
        Where-Object { $_.Name -ne 'release-build.json' } | ForEach-Object {
            [pscustomobject]@{ path = $_.FullName.Substring($Fixture.Payload.Length + 1).Replace('\', '/');
                size_bytes = $_.Length; sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash }
        })
    Write-LwbJson (Join-Path $Fixture.Payload 'release-build.json') $Fixture.Build
    $zip = Join-Path $Fixture.Source 'LightWorkbench.zip'
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    [IO.Compression.ZipFile]::CreateFromDirectory($Fixture.Payload, $zip, 'Optimal', $true)
    Refresh-FixtureRelease $Fixture
}

function Refresh-FixtureRelease($Fixture) {
    $zip = Join-Path $Fixture.Source 'LightWorkbench.zip'
    Write-LwbJson (Join-Path $Fixture.Source 'LightWorkbench-release.json') @{
        schema_version = 1; application = 'Light Workbench'; version = $Fixture.Build.version;
        build_id = $Fixture.Build.build_id; required_schema_version = 8;
        archive_name = 'LightWorkbench.zip'; archive_size_bytes = (Get-Item -LiteralPath $zip).Length;
        archive_sha256 = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash;
        released_at_utc = [DateTime]::UtcNow.ToString('o'); database_notice = ''
    }
}

function Install-Fixture($Fixture) {
    return Invoke-LwbUpdate -Root $Fixture.Root -SourceDirectory $Fixture.Source `
        -UpdaterDirectory (Join-Path $PSScriptRoot '..\tools\updater') -DesktopDirectory $Fixture.Desktop
}

function Next-FixtureBuild($Fixture) {
    $Fixture.Build.build_id = [guid]::NewGuid().ToString('N')
    [IO.File]::WriteAllText((Join-Path $Fixture.Payload 'LightWorkbench.exe'), $Fixture.Build.build_id)
    Publish-Fixture $Fixture
}

function Run-Case([string]$Name, [scriptblock]$Action) {
    try {
        & $Action
        $script:cases += $Name
    } catch { throw "Case '$Name' failed: $($_.Exception.Message)`n$($_.ScriptStackTrace)" }
    finally {
        Set-Item Function:script:Set-LwbShortcuts $originalShortcuts
        Set-Item Function:script:Assert-LwbApplicationClosed $originalClosed
    }
}

Run-Case 'first install and real temporary desktop shortcuts' {
    $f = New-Fixture
    $hashBefore = (Get-FileHash -LiteralPath (Join-Path $f.Source 'LightWorkbench.zip')).Hash
    $queue = [Collections.Concurrent.ConcurrentQueue[string]]::new()
    $result = Invoke-LwbUpdate -Root $f.Root -SourceDirectory $f.Source -DesktopDirectory $f.Desktop `
        -UpdaterDirectory (Join-Path $PSScriptRoot '..\tools\updater') -ProgressQueue $queue
    Assert-Test ($result.Status -eq 'installed') 'Install did not complete'
    Assert-Test ($queue.Count -ge 4) 'Progress was not reported'
    $shell = New-Object -ComObject WScript.Shell
    try {
        $shortcut = $shell.CreateShortcut((Join-Path $f.Desktop 'Light Workbench.lnk'))
        Assert-Test ($shortcut.TargetPath -eq (Join-Path $f.Root 'Application\LightWorkbench.exe')) 'Incorrect application shortcut'
        $updater = $shell.CreateShortcut((Join-Path $f.Desktop 'Update Light Workbench.lnk'))
        Assert-Test ($updater.Arguments.Contains('Updater\Update-LightWorkbench.ps1')) 'Incorrect updater shortcut'
    } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
    Assert-Test ((Get-FileHash -LiteralPath (Join-Path $f.Source 'LightWorkbench.zip')).Hash -eq $hashBefore) 'Publication was modified'
    Assert-Test (@(Get-ChildItem -LiteralPath $f.Root -Directory -Filter Work-*).Count -eq 0) 'Temporary download retained'
}

Run-Case 'same version different build replaces whole folder and retains one previous' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $oldId = $f.Build.build_id
    [IO.File]::WriteAllText((Join-Path $f.Root 'Application\obsolete.dll'), 'old')
    Next-FixtureBuild $f
    [void](Install-Fixture $f)
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Application\obsolete.dll'))) 'Stale file survived'
    Assert-Test ((Read-LwbJson (Join-Path $f.Root 'Previous\release-build.json')).build_id -eq $oldId) 'Previous not retained'
    Next-FixtureBuild $f
    [void](Install-Fixture $f)
    Assert-Test (@(Get-ChildItem -LiteralPath $f.Root -Directory -Filter Previous).Count -eq 1) 'Backup count differs'
}

Run-Case 'damaged current metadata does not discard the existing backup' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    Next-FixtureBuild $f
    [void](Install-Fixture $f)
    $backupId = (Read-LwbJson (Join-Path $f.Root 'Previous\release-build.json')).build_id
    Remove-Item -LiteralPath (Join-Path $f.Root 'Application\release-build.json')
    Next-FixtureBuild $f
    Expect-Failure { Install-Fixture $f } 'cannot find|does not exist'
    Assert-Test ((Read-LwbJson (Join-Path $f.Root 'Previous\release-build.json')).build_id -eq $backupId) 'Existing backup discarded'
}

Run-Case 'up to date repairs shortcuts and preserves settings logs and legacy copies' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $canary = Join-Path $f.Parent 'legacy-and-user-data.txt'
    [IO.File]::WriteAllText($canary, 'database settings; logs; COCs; old manual install')
    $before = (Get-FileHash -LiteralPath $canary).Hash
    Remove-Item -LiteralPath (Join-Path $f.Desktop 'Light Workbench.lnk')
    $result = Install-Fixture $f
    Assert-Test ($result.Status -eq 'up_to_date') 'Build was not recognized'
    Assert-Test ((Get-FileHash -LiteralPath $canary).Hash -eq $before) 'Unrelated data modified'
    Assert-Test (Test-Path -LiteralPath (Join-Path $f.Desktop 'Light Workbench.lnk')) 'Shortcut not repaired'
}

Run-Case 'missing share retains existing application' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    Expect-Failure { Invoke-LwbUpdate -Root $f.Root -SourceDirectory (Join-Path $f.Parent 'missing') } 'unavailable'
    Assert-Test (Test-Path -LiteralPath (Join-Path $f.Root 'Application\LightWorkbench.exe')) 'Installed application lost'
}

Run-Case 'corrupt ZIP never switches installed application' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    Next-FixtureBuild $f
    [IO.File]::AppendAllText((Join-Path $f.Source 'LightWorkbench.zip'), 'corrupt')
    Expect-Failure { Install-Fixture $f } 'checksum'
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Previous'))) 'Switch began before verification'
}

Run-Case 'changed publication after operator confirmation rejected' {
    $f = New-Fixture
    Expect-Failure { Invoke-LwbUpdate -Root $f.Root -SourceDirectory $f.Source -ExpectedArchiveHash ('0' * 64) } 'changed after checking'
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Application'))) 'Unexpected install'
}

Run-Case 'unknown occupied installation folder is preserved' {
    $f = New-Fixture
    [void][IO.Directory]::CreateDirectory($f.Root)
    [IO.File]::WriteAllText((Join-Path $f.Root 'important.txt'), 'preserve')
    Expect-Failure { Install-Fixture $f } 'not managed'
    Assert-Test ([IO.File]::ReadAllText((Join-Path $f.Root 'important.txt')) -eq 'preserve') 'Unmanaged content modified'
}

Run-Case 'running application is never terminated' {
    $f = New-Fixture
    function script:Assert-LwbApplicationClosed { throw 'Close every Light Workbench window normally' }
    Expect-Failure { Install-Fixture $f } 'Close every'
    Assert-Test (-not (Test-Path -LiteralPath $f.Root)) 'Installation modified while application active'
}

Run-Case 'real process guard recognizes a running application using a fake process list' {
    function script:Get-Process { param($Name, $ErrorAction) [pscustomobject]@{ ProcessName = 'LightWorkbench' } }
    try { Expect-Failure { & $realClosedCheck } 'Close every Light Workbench' }
    finally { Remove-Item Function:script:Get-Process }
}

Run-Case 'second running check protects activation' {
    $f = New-Fixture
    $script:closedChecks = 0
    function script:Assert-LwbApplicationClosed {
        $script:closedChecks++
        if ($script:closedChecks -eq 2) { throw 'Application opened while staging' }
    }
    Expect-Failure { Install-Fixture $f } 'opened while staging'
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Application'))) 'Activation was not guarded'
}

Run-Case 'shortcut failure rolls back update' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $oldId = $f.Build.build_id
    Next-FixtureBuild $f
    function script:Set-LwbShortcuts { throw 'Simulated shortcut failure' }
    Expect-Failure { Install-Fixture $f } 'shortcut failure'
    Assert-Test ((Read-LwbJson (Join-Path $f.Root 'Application\release-build.json')).build_id -eq $oldId) 'Previous installation not restored'
}

Run-Case 'first-install failure removes provisional application' {
    $f = New-Fixture
    function script:Set-LwbShortcuts { throw 'Simulated shortcut failure' }
    Expect-Failure { Install-Fixture $f } 'shortcut failure'
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Application'))) 'Failed first installation activated'
}

Run-Case 'interrupted folder swap recovered even with share unavailable' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $oldId = $f.Build.build_id
    $workName = 'Work-' + [guid]::NewGuid().ToString('N')
    [void][IO.Directory]::CreateDirectory((Join-Path $f.Root $workName))
    [IO.Directory]::Move((Join-Path $f.Root 'Application'), (Join-Path $f.Root 'Previous'))
    Write-LwbJson (Join-Path $f.Root 'update-transaction.json') @{
        schema_version = 1; phase = 'prepared'; had_application = $true;
        work_name = $workName; new_build_id = 'new'; old_build_id = $oldId
    }
    Expect-Failure { Get-LwbUpdateOffer $f.Root (Join-Path $f.Parent 'offline') } 'unavailable'
    Assert-Test ((Read-LwbJson (Join-Path $f.Root 'Application\release-build.json')).build_id -eq $oldId) 'Offline recovery failed'
    Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'update-transaction.json'))) 'Recovery record retained'
}

Run-Case 'unsafe recovery paths rejected without deleting unrelated files' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    Write-LwbJson (Join-Path $f.Root 'update-transaction.json') @{
        schema_version = 1; phase = 'prepared'; had_application = $true; work_name = '..\outside'
    }
    Expect-Failure { Get-LwbUpdateOffer $f.Root $f.Source } 'Unrecognized recovery'
    Assert-Test (Test-Path -LiteralPath (Join-Path $f.Root 'Application\LightWorkbench.exe')) 'Application deleted'
}

Run-Case 'archive traversal absolute paths ADS and reserved aliases rejected' {
    foreach ($name in @('../escape.txt', '/absolute.txt', 'C:/escape.txt', 'file:stream', 'CON.txt', 'dir/../x', 'trailing.')) {
        $f = New-Fixture
        $zip = [IO.Compression.ZipFile]::Open((Join-Path $f.Source 'LightWorkbench.zip'), 'Update')
        try { [void]$zip.CreateEntry($name) } finally { $zip.Dispose() }
        Refresh-FixtureRelease $f
        Expect-Failure { Install-Fixture $f } 'Unsafe archive path'
        Assert-Test (-not (Test-Path -LiteralPath (Join-Path $f.Root 'Application'))) 'Unsafe archive installed'
    }
}

Run-Case 'missing required template rejected despite matching payload inventory' {
    $f = New-Fixture
    Remove-Item -LiteralPath (Join-Path $f.Payload '_internal\Templates\OSX-100 Multi Mode COC Template 1 (48max).xlsx')
    Publish-Fixture $f
    Expect-Failure { Install-Fixture $f } 'Required COC template'
}

Run-Case 'payload hash mismatch rejected before activation' {
    $f = New-Fixture
    $zip = [IO.Compression.ZipFile]::Open((Join-Path $f.Source 'LightWorkbench.zip'), 'Update')
    try {
        $entry = $zip.Entries | Where-Object { $_.FullName.Replace('\', '/') -eq 'LightWorkbench/LightWorkbench.exe' }
        $entry.Delete()
        $entry = $zip.CreateEntry('LightWorkbench/LightWorkbench.exe')
        $stream = [IO.StreamWriter]::new($entry.Open())
        try { $stream.Write('modified payload') } finally { $stream.Dispose() }
    } finally { $zip.Dispose() }
    Refresh-FixtureRelease $f
    Expect-Failure { Install-Fixture $f } 'file verification'
}

Run-Case 'reparse point cleanup refused and target preserved' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $outside = Join-Path $f.Parent 'outside'
    [void][IO.Directory]::CreateDirectory($outside)
    [IO.File]::WriteAllText((Join-Path $outside 'keep.txt'), 'keep')
    $workName = 'Work-' + [guid]::NewGuid().ToString('N')
    $work = Join-Path $f.Root $workName
    [void][IO.Directory]::CreateDirectory($work)
    $link = Join-Path $work 'link'
    [void](New-Item -ItemType Junction -Path $link -Target $outside)
    Expect-Failure { Remove-LwbOwnedPath $f.Root $workName } 'linked'
    Assert-Test (Test-Path -LiteralPath (Join-Path $outside 'keep.txt')) 'Junction target modified'
    [IO.Directory]::Delete($link)
}

Run-Case 'drive root and nested publication paths rejected' {
    $f = New-Fixture
    Expect-Failure { Assert-LwbRoot ([IO.Path]::GetPathRoot($f.Root)) } 'dedicated local'
    Expect-Failure { Invoke-LwbUpdate -Root $f.Root -SourceDirectory (Join-Path $f.Root 'publication') } 'must be separate'
}

Run-Case 'background runspace installation requires no GUI thread work' {
    $f = New-Fixture
    $worker = [PowerShell]::Create()
    try {
        [void]$worker.AddScript({ param($Core, $Root, $Source, $Desktop, $Updater)
            . $Core
            function Assert-LwbApplicationClosed { }
            Invoke-LwbUpdate -Root $Root -SourceDirectory $Source -DesktopDirectory $Desktop -UpdaterDirectory $Updater
        }).AddArgument((Join-Path $PSScriptRoot '..\tools\updater\Updater.Core.ps1')).
            AddArgument($f.Root).AddArgument($f.Source).AddArgument($f.Desktop).
            AddArgument((Join-Path $PSScriptRoot '..\tools\updater'))
        $task = $worker.BeginInvoke()
        $results = @($worker.EndInvoke($task))
        Assert-Test ($results.Count -eq 1 -and $results[0].Status -eq 'installed') 'Background installation failed'
    } finally { $worker.Dispose() }
}

Run-Case 'a second updater cannot acquire the installation lock' {
    $f = New-Fixture
    $ready = [Threading.ManualResetEvent]::new($false)
    $release = [Threading.ManualResetEvent]::new($false)
    $worker = [PowerShell]::Create()
    try {
        [void]$worker.AddScript({ param($Core, $Root, $Ready, $Release)
            . $Core
            $mutex = New-LwbUpdateMutex $Root
            try {
                [void]$mutex.WaitOne()
                [void]$Ready.Set()
                [void]$Release.WaitOne(10000)
                $mutex.ReleaseMutex()
            } finally { $mutex.Dispose() }
        }).AddArgument((Join-Path $PSScriptRoot '..\tools\updater\Updater.Core.ps1')).
            AddArgument($f.Root).AddArgument($ready).AddArgument($release)
        $task = $worker.BeginInvoke()
        Assert-Test ($ready.WaitOne(5000)) 'Lock worker did not start'
        Expect-Failure { Install-Fixture $f } 'Another updater'
    } finally {
        [void]$release.Set()
        if ($null -ne $task) { [void]$worker.EndInvoke($task) }
        $worker.Dispose(); $ready.Dispose(); $release.Dispose()
    }
}

Run-Case 'interrupted activation restores old binary and desktop shortcuts' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    $oldId = $f.Build.build_id
    $shortcut = Join-Path $f.Desktop 'Light Workbench.lnk'
    $oldShortcutHash = (Get-FileHash -LiteralPath $shortcut).Hash
    $workName = 'Work-' + [guid]::NewGuid().ToString('N')
    $work = Join-Path $f.Root $workName
    [void][IO.Directory]::CreateDirectory($work)
    Save-LwbShortcutBackup $work $f.Desktop
    [IO.Directory]::Move((Join-Path $f.Root 'Application'), (Join-Path $f.Root 'Previous'))
    Next-FixtureBuild $f
    Copy-Item -LiteralPath $f.Payload -Destination (Join-Path $f.Root 'Application') -Recurse
    [IO.File]::WriteAllText($shortcut, 'interrupted shortcut replacement')
    Write-LwbJson (Join-Path $f.Root 'update-transaction.json') @{
        schema_version = 1; phase = 'new_installed'; had_application = $true;
        work_name = $workName; new_build_id = $f.Build.build_id; old_build_id = $oldId
    }
    Invoke-LwbRecovery $f.Root $f.Desktop
    Assert-Test ((Read-LwbJson (Join-Path $f.Root 'Application\release-build.json')).build_id -eq $oldId) 'Old binary not restored'
    Assert-Test ((Get-FileHash -LiteralPath $shortcut).Hash -eq $oldShortcutHash) 'Old shortcut not restored'
}

Run-Case 'locked application files preserve old installation' {
    $f = New-Fixture
    [void](Install-Fixture $f)
    Next-FixtureBuild $f
    $handle = [IO.File]::Open((Join-Path $f.Root 'Application\LightWorkbench.exe'), 'Open', 'Read', 'None')
    try { Expect-Failure { Install-Fixture $f } 'being used|access.*denied|sharing' }
    finally { $handle.Dispose() }
    Assert-Test (Test-Path -LiteralPath (Join-Path $f.Root 'Application\LightWorkbench.exe')) 'Locked installation was lost'
}

Run-Case 'release packaging emits usable installer and matching sidecar' {
    $f = New-Fixture
    $repository = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    $python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311-32\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        $python = (Get-Command python.exe -ErrorAction Stop).Source
    }
    $migrationFolder = Join-Path $f.Payload '_internal\infrastructure\database\sql_migrations'
    foreach ($item in Get-ChildItem -LiteralPath $migrationFolder -File) { Remove-Item -LiteralPath $item.FullName }
    Copy-Item -LiteralPath (Join-Path $repository 'Install or Update Light Workbench.cmd') -Destination $f.Payload -Force
    foreach ($name in @('Updater.Core.ps1', 'Update-LightWorkbench.ps1')) {
        Copy-Item -LiteralPath (Join-Path $repository ('tools\updater\' + $name)) -Destination (Join-Path $f.Payload 'Updater') -Force
    }
    foreach ($item in Get-ChildItem -LiteralPath (Join-Path $repository 'infrastructure\database\sql_migrations') -File) {
        Copy-Item -LiteralPath $item.FullName -Destination $migrationFolder
    }
    & $python -B (Join-Path $repository 'tools\release_metadata.py') build --distribution $f.Payload | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Metadata subprocess failed' }
    $outputs = Join-Path $f.Parent 'packaged'
    & (Join-Path $repository 'package_release.ps1') -DistributionPath $f.Payload `
        -ReleaseDirectory $outputs -PythonExecutable $python -DatabaseNotice 'Test migration notice' 6>$null | Out-Null
    $build = Read-LwbJson (Join-Path $f.Payload 'release-build.json')
    $sidecar = Read-LwbJson (Join-Path $outputs 'LightWorkbench-release.json')
    $archive = Join-Path $outputs ('LightWorkbench-v' + $build.version + '.zip')
    Assert-Test ((Get-FileHash -LiteralPath $archive).Hash -ieq $sidecar.archive_sha256) 'Packaged ZIP checksum mismatch'
    Assert-Test ($sidecar.database_notice -eq 'Test migration notice') 'Migration notice lost'
    $bootstrap = [IO.Compression.ZipFile]::OpenRead((Join-Path $outputs 'LightWorkbench-Installer.zip'))
    try {
        Assert-Test ($bootstrap.Entries.Count -eq 3) 'Unexpected bootstrap archive layout'
        Assert-Test ($null -ne $bootstrap.GetEntry('Updater/Update-LightWorkbench.ps1')) 'Bootstrap UI missing'
    } finally { $bootstrap.Dispose() }
    Copy-Item -LiteralPath $archive -Destination (Join-Path $f.Source 'LightWorkbench.zip') -Force
    Copy-Item -LiteralPath (Join-Path $outputs 'LightWorkbench-release.json') -Destination $f.Source -Force
    [void](Install-Fixture $f)
}

$report = [pscustomobject]@{ passed = $script:cases; count = $script:cases.Count }
if ($ReportPath) { Write-LwbJson $ReportPath $report }
else { $report | ConvertTo-Json -Depth 3 }
