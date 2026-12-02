$ErrorActionPreference = 'Stop'

$toolsDir = "$(Split-Path -Parent $MyInvocation.MyCommand.Definition)"
$exePath  = Join-Path $toolsDir 'acapilot.exe'
$installDir = Join-Path $env:ProgramData 'acapilot'
$targetPath = Join-Path $installDir 'acapilot.exe'

if (-not (Test-Path $exePath)) {
    throw "acapilot.exe not found in ${toolsDir}; the package was built incorrectly."
}

New-Item -ItemType Directory -Force -Path $installDir | Out-Null
# This folder is on the machine PATH. ProgramData lets standard users create files in new subfolders, so without
# this a standard user could drop a DLL or exe here that an administrator later runs. Administrators and SYSTEM:
# full control; Users: read and run only (SIDs, so it works in every Windows language).
& icacls $installDir /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
if ($LASTEXITCODE -ne 0) { throw "icacls could not restrict $installDir (exit code $LASTEXITCODE)." }
Copy-Item -LiteralPath $exePath -Destination $targetPath -Force

$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$entries = @($machinePath -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $installDir.TrimEnd('\') })
if ($entries -notcontains $installDir) {
    [Environment]::SetEnvironmentVariable('Path', (($entries + $installDir) -join ';'), 'Machine')
}

Write-Host ""
Write-Host "ACA Pilot installed. Run 'acapilot' to start." -ForegroundColor Green
Write-Host "First run: make sure you're logged in with 'az login'. ACA Pilot uses your own Azure identity, not a shared service principal." -ForegroundColor Cyan
