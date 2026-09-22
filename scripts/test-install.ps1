<#
.SYNOPSIS
    Smoke-test the release zip on a Windows machine with Chocolatey (used by CI): extract it, run install.ps1
    unattended into a temporary package folder, and check that the installed acapilot reports the version
    and that Chocolatey finds the package in the folder.
#>
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$OutputDirectory = 'artifacts'
)

$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$zip = Join-Path (Join-Path $root $OutputDirectory) "acapilot-$Version-windows.zip"
$work = Join-Path ([IO.Path]::GetTempPath()) "acapilot-install-test-$Version"
$packages = Join-Path $work 'packages with space'
Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $work 'zip')

foreach ($name in "acapilot.$Version.nupkg", 'install.ps1', 'INSTALL.txt') {
    if (-not (Test-Path -LiteralPath (Join-Path $work "zip\$name"))) { throw "$name is missing from the release zip" }
}

& (Join-Path $work 'zip\install.ps1') -PackageDir $packages -Yes
if ($LASTEXITCODE) { throw "install.ps1 failed with exit code $LASTEXITCODE" }

$exe = Join-Path $env:ProgramData 'acapilot\acapilot.exe'
$actual = (& $exe --version).Trim()
if ($actual -notmatch [regex]::Escape($Version)) { throw "Installed acapilot reports '$actual', expected $Version" }

$found = (& choco search acapilot --exact --limit-output --source "$packages") -join "`n"
if ($found -notmatch "acapilot\|$([regex]::Escape($Version))") { throw "choco cannot find $Version in $packages ($found)" }

$config = Get-Content -Raw -LiteralPath (Join-Path $HOME '.acapilot\config.toml')
if ($config -notmatch [regex]::Escape("update_source = '$packages'")) { throw "update_source was not written: $config" }

Write-Host "Install smoke test passed: $actual from '$packages'" -ForegroundColor Green
