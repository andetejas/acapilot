$ErrorActionPreference = 'Stop'

$installDir = Join-Path $env:ProgramData 'acapilot'
$machinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
if ($machinePath) {
    $entries = @($machinePath -split ';' | Where-Object {
        $_ -and $_.TrimEnd('\') -ne $installDir.TrimEnd('\')
    })
    [Environment]::SetEnvironmentVariable('Path', ($entries -join ';'), 'Machine')
}

if (Test-Path -LiteralPath $installDir) {
    Remove-Item -LiteralPath $installDir -Recurse -Force
}

Write-Host "ACA Pilot files and PATH entry removed." -ForegroundColor Green
