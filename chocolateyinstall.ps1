$ErrorActionPreference = 'Stop'

$toolsDir = "$(Split-Path -Parent $MyInvocation.MyCommand.Definition)"
$exePath  = Join-Path $toolsDir 'acapilot.exe'

if (-not (Test-Path $exePath)) {
    throw "acapilot.exe not found in $toolsDir — the package was built incorrectly."
}

# acapilot.exe is a self-contained PyInstaller binary shipped directly in
# this package's tools\ folder (built + code-signed by the Azure Pipeline
# before packaging). Chocolatey automatically discovers and shims any .exe
# it finds in tools\, so no Install-BinFile / Install-ChocolateyPackage
# call is needed here — see:
# https://docs.chocolatey.org/en-us/create/create-packages/#3-any-application-files-to-include

Write-Host ""
Write-Host "ACA Pilot installed. Run 'acapilot' to start." -ForegroundColor Green
Write-Host "First run: make sure you're logged in with 'az login' — ACA Pilot uses your own Azure identity, not a shared service principal." -ForegroundColor Cyan
