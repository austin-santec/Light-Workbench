param(
    [string]$DistributionPath = (Join-Path $PSScriptRoot "dist\LightWorkbench"),
    [string]$ReleaseDirectory = (Join-Path $PSScriptRoot "releases"),
    [switch]$Force,
    [string]$PythonExecutable,
    [string]$DatabaseNotice = ''
)

$ErrorActionPreference = "Stop"

$verification = & (Join-Path $PSScriptRoot "verify_release.ps1") `
    -DistributionPath $DistributionPath -PythonExecutable $PythonExecutable -PassThru
if ($LASTEXITCODE -ne 0) {
    throw "Release layout verification failed."
}

$versionMatch = Select-String `
    -LiteralPath (Join-Path $PSScriptRoot "config\app_info.py") `
    -Pattern 'APP_VERSION\s*=\s*["'']([^"'']+)["'']' `
    | Select-Object -First 1
if ($null -eq $versionMatch) {
    throw "APP_VERSION could not be read from config\app_info.py."
}

$version = $versionMatch.Matches[0].Groups[1].Value
$archiveName = "LightWorkbench-v$version.zip"
New-Item -ItemType Directory -Path $ReleaseDirectory -Force | Out-Null
$archivePath = Join-Path $ReleaseDirectory $archiveName
$bootstrapPath = Join-Path $ReleaseDirectory 'LightWorkbench-Installer.zip'

if ((Test-Path -LiteralPath $archivePath) -and -not $Force) {
    throw "Release archive already exists. Use -Force to replace it: $archivePath"
}
if ((Test-Path -LiteralPath $bootstrapPath) -and -not $Force) {
    throw 'Installer ZIP already exists. Use -Force to replace the release artifacts.'
}

if (Test-Path -LiteralPath $archivePath) {
    Remove-Item -LiteralPath $archivePath -Force
}

Compress-Archive `
    -LiteralPath $DistributionPath `
    -DestinationPath $archivePath `
    -CompressionLevel Optimal

Write-Host "Release archive created: $archivePath"

$manifestPath = Join-Path $ReleaseDirectory 'LightWorkbench-release.json'
& $verification.PythonExecutable -B (Join-Path $PSScriptRoot 'tools\release_metadata.py') `
    release --distribution $DistributionPath --archive $archivePath --output $manifestPath `
    "--database-notice=$DatabaseNotice"
if ($LASTEXITCODE -ne 0) { throw 'Release metadata generation failed.' }

# The installer is portable bootstrap tooling, independent of Python/Qt.
& (Join-Path $PSScriptRoot 'package_updater.ps1') -OutputPath $bootstrapPath `
    -DistributionPath $DistributionPath -Force:$Force
Write-Host "Publish $archivePath as LightWorkbench.zip, then publish $manifestPath last."
Write-Host 'New stations also need LightWorkbench-Installer.zip; existing stations use their updater shortcut.'
