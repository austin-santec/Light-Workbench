# Windows PowerShell 5.1. No Python, SQL access, hardware access or elevation.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Get-LwbDefaultRoot {
    return Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\LightWorkbench'
}

function Get-LwbFullPath([string]$Path) {
    if ($Path.Replace('/', '\') -notmatch '^([a-zA-Z]:\\|\\\\)') { throw 'An absolute path is required.' }
    return [IO.Path]::GetFullPath($Path).TrimEnd('\')
}

function Assert-LwbNoLinks([string]$Path) {
    $candidate = Get-LwbFullPath $Path
    while ($candidate) {
        if (Test-Path -LiteralPath $candidate) {
            $item = Get-Item -LiteralPath $candidate -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Linked/junction paths cannot be managed by the updater: $candidate"
            }
        }
        $candidate = [IO.Path]::GetDirectoryName($candidate)
    }
}

function Assert-LwbRoot([string]$Root) {
    $full = Get-LwbFullPath $Root
    if ($full.StartsWith('\\') -or $full.Length -lt 5 -or
        $full -eq [IO.Path]::GetPathRoot($full).TrimEnd('\')) {
        throw 'The installation must use a dedicated local folder.'
    }
    Assert-LwbNoLinks $full
    if (Test-Path -LiteralPath $full) {
        $marker = Join-Path $full '.lwb-install.json'
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            $record = Read-LwbJson $marker
            if ($record.application -ne 'Light Workbench' -or $record.schema_version -ne 1) {
                throw 'The installation ownership marker is invalid.'
            }
        } elseif (@(Get-ChildItem -LiteralPath $full -Force).Count -gt 0) {
            throw 'This nonempty folder is not managed by Light Workbench. Choose an empty folder.'
        }
    }
    return $full
}

function Get-LwbChild([string]$Root, [string]$Name) {
    $rootPath = Get-LwbFullPath $Root
    $child = [IO.Path]::GetFullPath((Join-Path $rootPath $Name))
    if (-not $child.StartsWith($rootPath + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'A managed path escaped the installation folder.'
    }
    Assert-LwbNoLinks $child
    return $child
}

function Remove-LwbOwnedPath([string]$Root, [string]$Name) {
    if ($Name -notmatch '^(Application|Previous|Work-[a-f0-9]{32})$') {
        throw 'Refusing cleanup of an unmanaged name.'
    }
    $path = Get-LwbChild $Root $Name
    if (Test-Path -LiteralPath $path) {
        # Check every descendant before recursive deletion, not after following a junction.
        $pending = [Collections.Generic.Stack[string]]::new()
        $pending.Push($path)
        while ($pending.Count) {
            $directory = $pending.Pop()
            foreach ($item in Get-ChildItem -LiteralPath $directory -Force) {
                if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                    throw "Refusing cleanup through a linked file or folder: $($item.FullName)"
                }
                if ($item.PSIsContainer) { $pending.Push($item.FullName) }
            }
        }
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}

function Read-LwbJson([string]$Path) {
    return Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Write-LwbJson([string]$Path, $Value) {
    Assert-LwbNoLinks $Path
    $temporary = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($temporary, ($Value | ConvertTo-Json -Depth 8),
            [Text.UTF8Encoding]::new($false))
        if (Test-Path -LiteralPath $Path) {
            [IO.File]::Replace($temporary, $Path, [NullString]::Value)
        } else { [IO.File]::Move($temporary, $Path) }
    } finally {
        if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    }
}

function Assert-LwbIdentity($Record) {
    if ($Record.schema_version -ne 1 -or $Record.application -ne 'Light Workbench' -or
        $Record.version -notmatch '^\d+\.\d+\.\d+(\.\d+)?$' -or
        $Record.build_id -notmatch '^[a-zA-Z0-9._-]{1,100}$' -or
        [int]$Record.required_schema_version -lt 1) {
        throw 'Unsupported or incomplete release identity.'
    }
}

function Get-LwbRelease([string]$SourceDirectory) {
    if (-not (Test-Path -LiteralPath $SourceDirectory -PathType Container)) {
        throw 'The release folder is unavailable. Check the network connection and release-folder path.'
    }
    $path = Join-Path $SourceDirectory 'LightWorkbench-release.json'
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw 'Release information is missing. Ask the publisher to upload LightWorkbench-release.json beside LightWorkbench.zip.'
    }
    $record = Read-LwbJson $path
    Assert-LwbIdentity $record
    if ($record.archive_name -cne 'LightWorkbench.zip' -or
        $record.archive_sha256 -notmatch '^[a-fA-F0-9]{64}$' -or
        [long]$record.archive_size_bytes -le 0) { throw 'Invalid release archive metadata.' }
    [void][DateTimeOffset]::Parse($record.released_at_utc)
    return $record
}

function Assert-LwbSourcesSeparate([string]$Root, [string]$SourceDirectory) {
    $source = Get-LwbFullPath $SourceDirectory
    if ($source.Equals($Root, [StringComparison]::OrdinalIgnoreCase) -or
        $source.StartsWith($Root + '\', [StringComparison]::OrdinalIgnoreCase) -or
        $Root.StartsWith($source + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The publication folder and managed installation must be separate.'
    }
}

function Get-LwbUpdateOffer([string]$Root, [string]$SourceDirectory) {
    $Root = Assert-LwbRoot $Root
    # Restore an interrupted switch before any network dependency is consulted.
    if (Test-Path -LiteralPath (Get-LwbChild $Root 'update-transaction.json')) {
        Invoke-LwbRecovery $Root
    }
    Assert-LwbSourcesSeparate $Root $SourceDirectory
    $available = Get-LwbRelease $SourceDirectory
    $installed = $null
    $installedPath = Get-LwbChild $Root 'Application\installed-release.json'
    if (Test-Path -LiteralPath $installedPath) {
        $installed = Read-LwbJson $installedPath
        Assert-LwbIdentity $installed
    }
    $same = $null -ne $installed -and $installed.build_id -eq $available.build_id -and
        $installed.archive_sha256 -eq $available.archive_sha256 -and
        (Test-Path -LiteralPath (Get-LwbChild $Root 'Application\LightWorkbench.exe')) -and
        -not (Test-Path -LiteralPath (Get-LwbChild $Root 'update-transaction.json'))
    if ($null -ne $installed -and [version]$available.version -lt [version]$installed.version) {
        throw 'The server release is older than the installed version. Ask the publisher to review it.'
    }
    return [pscustomobject]@{ Installed = $installed; Available = $available; UpToDate = $same }
}

function Assert-LwbApplicationClosed {
    if (@(Get-Process -Name LightWorkbench -ErrorAction Ignore).Count -gt 0) {
        throw 'Close every Light Workbench window normally, then try again. Active tests will not be terminated.'
    }
}

function New-LwbUpdateMutex([string]$Root) {
    $digest = [Security.Cryptography.SHA256]::Create()
    try { $lockName = [BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($Root.ToLowerInvariant()))).Replace('-', '') }
    finally { $digest.Dispose() }
    return [Threading.Mutex]::new($false, ('Local\LightWorkbenchUpdater-' + $lockName))
}

function Invoke-LwbRecovery([string]$Root, [string]$DesktopDirectory = [Environment]::GetFolderPath('Desktop')) {
    $Root = Assert-LwbRoot $Root
    $mutex = New-LwbUpdateMutex $Root
    $locked = $false
    try {
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw 'Another updater is already running for this installation.' }
        Assert-LwbApplicationClosed
        Restore-LwbTransaction $Root $DesktopDirectory
    } finally {
        if ($locked) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Write-LwbUpdateLog([string]$Root, [string]$Message) {
    try {
        $path = Get-LwbChild $Root 'Updater\updater.log'
        [IO.File]::AppendAllText($path, ([DateTime]::UtcNow.ToString('o') + ' ' +
            $Message.Replace("`r", ' ').Replace("`n", ' ') + [Environment]::NewLine))
    } catch { Write-Verbose 'Updater log unavailable; installation result is reported by the UI.' }
}

function Assert-LwbArchivePath([string]$Name) {
    $normalized = $Name.Replace('/', '\').TrimEnd('\')
    if (-not $normalized -or $normalized.StartsWith('\')) { throw 'Unsafe archive path.' }
    foreach ($part in $normalized.Split('\')) {
        if (-not $part -or $part -in @('.', '..') -or $part.EndsWith('.') -or
            $part.EndsWith(' ') -or $part.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
            $part -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)') {
            throw "Unsafe archive path: $Name"
        }
    }
    return $normalized
}

function Expand-LwbArchive([string]$ArchivePath, [string]$Destination) {
    $archive = [IO.Compression.ZipFile]::OpenRead($ArchivePath)
    try {
        $paths = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        [long]$total = 0
        foreach ($entry in $archive.Entries) {
            $relative = Assert-LwbArchivePath $entry.FullName
            if (-not $paths.Add($relative)) { throw 'Duplicate archive paths are not allowed.' }
            $unixType = ($entry.ExternalAttributes -shr 16) -band 0xF000
            if ($unixType -eq 0xA000 -or ($entry.ExternalAttributes -band 0x400)) {
                throw 'Linked archive entries are not supported.'
            }
            $total += $entry.Length
        }
        $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Destination))
        if ($drive.AvailableFreeSpace -lt ($total + 10MB)) { throw 'Not enough free disk space to extract the release.' }
        [void][IO.Directory]::CreateDirectory($Destination)
        foreach ($entry in $archive.Entries) {
            $relative = Assert-LwbArchivePath $entry.FullName
            $target = [IO.Path]::GetFullPath((Join-Path $Destination $relative))
            if (-not $target.StartsWith($Destination.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
                throw 'An archive entry escaped staging.'
            }
            if ($entry.FullName.EndsWith('/') -or $entry.FullName.EndsWith('\')) {
                [void][IO.Directory]::CreateDirectory($target)
                continue
            }
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
            $inputStream = $entry.Open()
            try {
                $outputStream = [IO.File]::Open($target, [IO.FileMode]::CreateNew)
                try { $inputStream.CopyTo($outputStream) } finally { $outputStream.Dispose() }
            } finally { $inputStream.Dispose() }
            if ((Get-Item -LiteralPath $target).Length -ne $entry.Length) { throw 'Extracted file length mismatch.' }
        }
    } finally { $archive.Dispose() }
}

function Assert-LwbPayload([string]$Payload, $Release) {
    Assert-LwbNoLinks $Payload
    $build = Read-LwbJson (Join-Path $Payload 'release-build.json')
    Assert-LwbIdentity $build
    foreach ($field in @('version', 'build_id', 'required_schema_version')) {
        if ($build.$field -ne $Release.$field) { throw "Build/release metadata mismatch: $field" }
    }
    $expected = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($file in $build.files) {
        $relative = Assert-LwbArchivePath $file.path
        if ($relative -ieq 'release-build.json' -or $relative -ieq 'installed-release.json' -or
            -not $expected.Add($relative) -or $file.sha256 -notmatch '^[a-fA-F0-9]{64}$') {
            throw 'Invalid build file inventory.'
        }
        $path = Join-Path $Payload $relative
        Assert-LwbNoLinks $path
        if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or
            (Get-Item -LiteralPath $path).Length -ne [long]$file.size_bytes -or
            (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ine $file.sha256) {
            throw "Release file verification failed: $relative"
        }
        if ([IO.Path]::GetFileName($relative) -in @('VCRUNTIME140.dll', 'MSVCP140.dll', 'MSVCP140_1.dll')) {
            throw 'Unsupported application-local Visual C++ runtime in release.'
        }
    }
    $actual = @(Get-ChildItem -LiteralPath $Payload -Recurse -File -Force |
        Where-Object { $_.FullName -ne (Join-Path $Payload 'release-build.json') })
    if ($actual.Count -ne $expected.Count) { throw 'Release contains unexpected files.' }
    $required = @('LightWorkbench.exe', 'README_INSTALL.txt', 'Check Dependencies.cmd',
        'ILM_READING_GUIDE.html', '_internal\OP815M.dll', 'Updater\Updater.Core.ps1',
        'Updater\Update-LightWorkbench.ps1', 'Install or Update Light Workbench.cmd')
    foreach ($name in $required) {
        if (-not $expected.Contains($name)) { throw "Required release file is missing: $name" }
    }
    foreach ($name in @(
        'OSX-150 Single Mode COC Template 2 (45max).xlsx', 'OSX-150 Single Mode COC Template 1 (48max).xlsx',
        'OSX-100 Single Mode COC Template 2 (45max).xlsx', 'OSX-100 Single Mode COC Template 1 (48max).xlsx',
        'OSX-100 Multi Mode COC Template 2 (45max).xlsx', 'OSX-100 Multi Mode COC Template 1 (48max).xlsx')) {
        if (-not $expected.Contains('_internal\Templates\' + $name)) { throw "Required COC template is missing: $name" }
    }
    if (@($build.files | Where-Object { $_.path -match '^_internal/infrastructure/database/sql_migrations/\d+_.+\.sql$' }).Count -lt 1) {
        throw 'Packaged SQL migrations are missing.'
    }
}

function Set-LwbShortcuts([string]$Root, [string]$DesktopDirectory) {
    $shell = New-Object -ComObject WScript.Shell
    try {
        $app = $shell.CreateShortcut((Join-Path $DesktopDirectory 'Light Workbench.lnk'))
        $app.TargetPath = Get-LwbChild $Root 'Application\LightWorkbench.exe'
        $app.WorkingDirectory = Get-LwbChild $Root 'Application'
        $app.IconLocation = $app.TargetPath + ',0'
        $app.Save()
        $update = $shell.CreateShortcut((Join-Path $DesktopDirectory 'Update Light Workbench.lnk'))
        $update.TargetPath = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $update.Arguments = '-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "' +
            (Get-LwbChild $Root 'Updater\Update-LightWorkbench.ps1') + '" -InstallRoot "' + $Root + '"'
        $update.WorkingDirectory = $Root
        $update.Save()
    } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
}

function Save-LwbShortcutBackup([string]$Work, [string]$DesktopDirectory) {
    $files = @{}
    foreach ($name in @('Light Workbench.lnk', 'Update Light Workbench.lnk')) {
        $path = Join-Path $DesktopDirectory $name
        $files[$name] = $null
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $files[$name] = [Convert]::ToBase64String([IO.File]::ReadAllBytes($path))
        }
    }
    Write-LwbJson (Join-Path $Work 'shortcut-backup.json') @{
        desktop_directory = Get-LwbFullPath $DesktopDirectory; files = $files
    }
}

function Restore-LwbTransaction([string]$Root, [string]$DesktopDirectory = [Environment]::GetFolderPath('Desktop')) {
    $journalPath = Get-LwbChild $Root 'update-transaction.json'
    if (-not (Test-Path -LiteralPath $journalPath)) { return }
    $journal = Read-LwbJson $journalPath
    if ($journal.schema_version -ne 1 -or $journal.work_name -notmatch '^Work-[a-f0-9]{32}$' -or
        $journal.phase -notin @('prepared', 'old_moved', 'new_installed', 'committed')) {
        throw 'Unrecognized recovery record; existing files were retained for review.'
    }
    if ($journal.had_application -isnot [bool] -or
        $journal.new_build_id -notmatch '^[a-zA-Z0-9._-]{1,100}$') {
        throw 'Unrecognized recovery identity; existing files were retained for review.'
    }
    $application = Get-LwbChild $Root 'Application'
    $previous = Get-LwbChild $Root 'Previous'
    $backupPath = Get-LwbChild $Root ($journal.work_name + '\shortcut-backup.json')
    $backup = $null
    if ($journal.phase -ne 'committed' -and (Test-Path -LiteralPath $backupPath)) {
        $backup = Read-LwbJson $backupPath
        if ($backup.desktop_directory -ine (Get-LwbFullPath $DesktopDirectory)) {
            throw 'Desktop location changed since the interrupted update; recovery files were retained.'
        }
    }
    if ($journal.phase -eq 'committed') {
        if (-not (Test-Path -LiteralPath (Join-Path $application 'LightWorkbench.exe'))) {
            throw 'Committed installation is missing; retain files for administrator review.'
        }
        if ((Read-LwbJson (Join-Path $application 'release-build.json')).build_id -ne $journal.new_build_id) {
            throw 'Committed installation identity differs; recovery files were retained.'
        }
    } elseif ($journal.had_application -and (Test-Path -LiteralPath $previous)) {
        if (Test-Path -LiteralPath $application) {
            $build = Read-LwbJson (Join-Path $application 'release-build.json')
            if ($build.build_id -ne $journal.new_build_id) { throw 'Unexpected installation during recovery; files retained.' }
            Remove-LwbOwnedPath $Root 'Application'
        }
        [IO.Directory]::Move($previous, $application)
    } elseif (-not $journal.had_application) {
        if (Test-Path -LiteralPath $application) {
            $build = Read-LwbJson (Join-Path $application 'release-build.json')
            if ($build.build_id -ne $journal.new_build_id) { throw 'Unexpected first installation during recovery.' }
            Remove-LwbOwnedPath $Root 'Application'
        }
    } elseif (-not (Test-Path -LiteralPath $application)) {
        throw 'Previous installation could not be located; all recovery files were retained.'
    } else {
        $build = Read-LwbJson (Join-Path $application 'release-build.json')
        if ($build.build_id -ne $journal.old_build_id) { throw 'Unexpected recovery identity; files retained.' }
    }
    if ($null -ne $backup) {
        foreach ($name in @('Light Workbench.lnk', 'Update Light Workbench.lnk')) {
            $target = Join-Path $DesktopDirectory $name
            $encoded = $backup.files.$name
            if ($null -ne $encoded) { [IO.File]::WriteAllBytes($target, [Convert]::FromBase64String($encoded)) }
            elseif (Test-Path -LiteralPath $target -PathType Leaf) { Remove-Item -LiteralPath $target -Force }
        }
    }
    Remove-LwbOwnedPath $Root $journal.work_name
    Remove-Item -LiteralPath $journalPath -Force
}

function Invoke-LwbUpdate {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$SourceDirectory,
        [string]$ExpectedArchiveHash,
        [string]$UpdaterDirectory = $PSScriptRoot,
        [string]$DesktopDirectory = [Environment]::GetFolderPath('Desktop'),
        $ProgressQueue
    )
    $Root = Assert-LwbRoot $Root
    Assert-LwbSourcesSeparate $Root $SourceDirectory
    $mutex = New-LwbUpdateMutex $Root
    $locked = $false
    $workName = ''
    try {
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw 'Another updater is already running for this installation.' }
        Assert-LwbApplicationClosed
        [void][IO.Directory]::CreateDirectory($Root)
        $marker = Get-LwbChild $Root '.lwb-install.json'
        if (-not (Test-Path -LiteralPath $marker)) {
            Write-LwbJson $marker @{ application = 'Light Workbench'; schema_version = 1 }
        }
        Restore-LwbTransaction $Root $DesktopDirectory
        foreach ($orphan in @(Get-ChildItem -LiteralPath $Root -Directory -Filter 'Work-*')) {
            if ($orphan.Name -match '^Work-[a-f0-9]{32}$') { Remove-LwbOwnedPath $Root $orphan.Name }
        }
        $updater = Get-LwbChild $Root 'Updater'
        [void][IO.Directory]::CreateDirectory($updater)
        foreach ($name in @('Updater.Core.ps1', 'Update-LightWorkbench.ps1')) {
            $target = Get-LwbChild $Root ('Updater\' + $name)
            if (-not (Test-Path -LiteralPath $target)) {
                Copy-Item -LiteralPath (Join-Path $UpdaterDirectory $name) -Destination $target
            }
        }
        Write-LwbUpdateLog $Root 'Installation/update requested.'
        $offer = Get-LwbUpdateOffer $Root $SourceDirectory
        $release = $offer.Available
        if ($ExpectedArchiveHash -and $ExpectedArchiveHash -ine $release.archive_sha256) {
            throw 'The published release changed after checking. Check again before installing.'
        }
        Write-LwbJson (Get-LwbChild $Root 'Updater\settings.json') @{ source_directory = $SourceDirectory }
        if ($offer.UpToDate) {
            Set-LwbShortcuts $Root $DesktopDirectory
            return [pscustomobject]@{ Status = 'up_to_date'; Version = $release.version; BuildId = $release.build_id }
        }
        $workName = 'Work-' + [guid]::NewGuid().ToString('N')
        $work = Get-LwbChild $Root $workName
        [void][IO.Directory]::CreateDirectory($work)
        if ($null -ne $ProgressQueue) { $ProgressQueue.Enqueue('Copying release from the server...') }
        $archivePath = Join-Path $work 'LightWorkbench.zip'
        $sourceArchive = Join-Path $SourceDirectory $release.archive_name
        $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Root))
        if ($drive.AvailableFreeSpace -lt ([long]$release.archive_size_bytes + 10MB)) { throw 'Not enough disk space to copy the release.' }
        Copy-Item -LiteralPath $sourceArchive -Destination $archivePath
        if ($null -ne $ProgressQueue) { $ProgressQueue.Enqueue('Checking release checksum...') }
        if ((Get-Item -LiteralPath $archivePath).Length -ne [long]$release.archive_size_bytes -or
            (Get-FileHash -LiteralPath $archivePath -Algorithm SHA256).Hash -ine $release.archive_sha256) {
            throw 'Release ZIP is incomplete or does not match its checksum. Existing application was retained.'
        }
        $latest = Get-LwbRelease $SourceDirectory
        if ($latest.build_id -ne $release.build_id -or $latest.archive_sha256 -ine $release.archive_sha256) {
            throw 'The server publication changed during the download. Retry after publication finishes.'
        }
        if ($null -ne $ProgressQueue) { $ProgressQueue.Enqueue('Extracting and verifying application files...') }
        $extracted = Join-Path $work 'Extracted'
        Expand-LwbArchive $archivePath $extracted
        $payload = $extracted
        if (Test-Path -LiteralPath (Join-Path $extracted 'LightWorkbench') -PathType Container) {
            if (@(Get-ChildItem -LiteralPath $extracted -Force).Count -ne 1) { throw 'Unexpected ZIP root layout.' }
            $payload = Join-Path $extracted 'LightWorkbench'
        }
        Assert-LwbPayload $payload $release
        Write-LwbJson (Join-Path $payload 'installed-release.json') $release
        Assert-LwbApplicationClosed
        Save-LwbShortcutBackup $work $DesktopDirectory
        if ($null -ne $ProgressQueue) { $ProgressQueue.Enqueue('Installing verified update...') }
        $application = Get-LwbChild $Root 'Application'
        $previous = Get-LwbChild $Root 'Previous'
        $hadApplication = Test-Path -LiteralPath $application
        $oldId = ''
        if ($hadApplication) {
            $oldBuild = Read-LwbJson (Join-Path $application 'release-build.json')
            Assert-LwbIdentity $oldBuild
            $oldId = $oldBuild.build_id
        }
        if (Test-Path -LiteralPath $previous) {
            Assert-LwbIdentity (Read-LwbJson (Join-Path $previous 'release-build.json'))
            Remove-LwbOwnedPath $Root 'Previous'
        }
        $journal = @{ schema_version = 1; phase = 'prepared'; work_name = $workName;
            had_application = [bool]$hadApplication; old_build_id = $oldId; new_build_id = $release.build_id }
        $journalPath = Get-LwbChild $Root 'update-transaction.json'
        Write-LwbJson $journalPath $journal
        if ($hadApplication) { [IO.Directory]::Move($application, $previous) }
        $journal.phase = 'old_moved'
        Write-LwbJson $journalPath $journal
        [IO.Directory]::Move($payload, $application)
        $journal.phase = 'new_installed'
        Write-LwbJson $journalPath $journal
        if ($null -ne $ProgressQueue) { $ProgressQueue.Enqueue('Updating desktop shortcuts...') }
        Set-LwbShortcuts $Root $DesktopDirectory
        $journal.phase = 'committed'
        Write-LwbJson $journalPath $journal
        Restore-LwbTransaction $Root $DesktopDirectory
        Write-LwbUpdateLog $Root ("Installed $($release.version) / $($release.build_id).")
        return [pscustomobject]@{ Status = 'installed'; Version = $release.version; BuildId = $release.build_id }
    } catch {
        $original = $_
        if ($locked) { Write-LwbUpdateLog $Root ('Failed: ' + $original.Exception.Message) }
        try {
            if ($locked -and (Test-Path -LiteralPath (Join-Path $Root '.lwb-install.json'))) {
                Restore-LwbTransaction $Root $DesktopDirectory
            }
        } catch {
            throw "Update failed: $($original.Exception.Message) Recovery also needs attention: $($_.Exception.Message). Files were retained in $Root."
        }
        throw $original
    } finally {
        try {
            if ($workName -and -not (Test-Path -LiteralPath (Join-Path $Root 'update-transaction.json'))) {
                Remove-LwbOwnedPath $Root $workName
            }
        } finally {
            if ($locked) { $mutex.ReleaseMutex() }
            $mutex.Dispose()
        }
    }
}
