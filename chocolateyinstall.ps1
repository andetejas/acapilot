$ErrorActionPreference = 'Stop'

$toolsDir = "$(Split-Path -Parent $MyInvocation.MyCommand.Definition)"
$exePath  = Join-Path $toolsDir 'acapilot.exe'
$installDir = Join-Path $env:ProgramData 'acapilot'
$targetPath = Join-Path $installDir 'acapilot.exe'

if (-not (Test-Path $exePath)) {
    throw "acapilot.exe not found in $toolsDir — the package was built incorrectly."
}

New-Item -ItemType Directory -Force -Path $installDir | Out-Null
Copy-Item -LiteralPath $exePath -Destination $targetPath -Force

$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$entries = @($machinePath -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $installDir.TrimEnd('\') })
if ($entries -notcontains $installDir) {
    [Environment]::SetEnvironmentVariable('Path', (($entries + $installDir) -join ';'), 'Machine')
}

Write-Host ""
Write-Host "ACA Pilot installed. Run 'acapilot' to start." -ForegroundColor Green
Write-Host "First run: make sure you're logged in with 'az login' — ACA Pilot uses your own Azure identity, not a shared service principal." -ForegroundColor Cyan
