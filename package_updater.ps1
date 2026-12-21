param(
    [string]$OutputPath = (Join-Path $PSScriptRoot 'releases\LightWorkbench-Installer.zip'),
    [string]$DistributionPath,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$outputFull = [IO.Path]::GetFullPath($OutputPath)
if ([IO.Path]::GetExtension($outputFull) -ine '.zip') { throw 'Installer output must be a ZIP file.' }
if ((Test-Path -LiteralPath $outputFull) -and -not $Force) {
    throw 'Installer ZIP exists. Use -Force to replace it.'
}
$sourceRoot = $PSScriptRoot
$updaterRoot = Join-Path $PSScriptRoot 'tools\updater'
if ($DistributionPath) {
    $sourceRoot = [IO.Path]::GetFullPath($DistributionPath)
    $updaterRoot = Join-Path $sourceRoot 'Updater'
}
$sources = @{
    'Install or Update Light Workbench.cmd' = Join-Path $sourceRoot 'Install or Update Light Workbench.cmd'
    'Updater/Updater.Core.ps1' = Join-Path $updaterRoot 'Updater.Core.ps1'
    'Updater/Update-LightWorkbench.ps1' = Join-Path $updaterRoot 'Update-LightWorkbench.ps1'
}
foreach ($name in $sources.Keys) {
    if (-not (Test-Path -LiteralPath $sources[$name] -PathType Leaf)) { throw "Missing installer file: $name" }
    if ($name.EndsWith('.ps1')) {
        $tokens = $null
        $parseErrors = $null
        [void][Management.Automation.Language.Parser]::ParseFile($sources[$name], [ref]$tokens, [ref]$parseErrors)
        if ($parseErrors.Count) { throw "Installer script has syntax errors: $name" }
    }
}
[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($outputFull))
$temporary = $outputFull + '.' + [guid]::NewGuid().ToString('N') + '.partial'
try {
    $zip = [IO.Compression.ZipFile]::Open($temporary, 'Create')
    try {
        foreach ($name in $sources.Keys) {
            [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $sources[$name], $name, 'Optimal')
        }
    } finally { $zip.Dispose() }
    if (Test-Path -LiteralPath $outputFull) {
        [IO.File]::Replace($temporary, $outputFull, [NullString]::Value)
    } else { [IO.File]::Move($temporary, $outputFull) }
} finally {
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
}
Write-Host "Installer created: $outputFull"
