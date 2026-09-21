param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$')]
    [string]$Version,
    [string]$Executable = 'dist\acapilot.exe',
    [string]$OutputDirectory = 'artifacts'
)

$ErrorActionPreference = 'Stop'

$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$exe = Join-Path $root $Executable
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Executable not found: $exe"
}

$staging = Join-Path $root '.nuget-staging'
$tools = Join-Path $staging 'tools'
$output = Join-Path $root $OutputDirectory
Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $tools, $output | Out-Null
Copy-Item -LiteralPath $exe -Destination (Join-Path $tools 'acapilot.exe')
New-Item -ItemType File -Force -Path (Join-Path $tools 'acapilot.exe.ignore') | Out-Null
Copy-Item -LiteralPath (Join-Path $root 'chocolateyinstall.ps1') `
    -Destination (Join-Path $tools 'chocolateyInstall.ps1')
Copy-Item -LiteralPath (Join-Path $root 'chocolateyuninstall.ps1') `
    -Destination (Join-Path $tools 'chocolateyUninstall.ps1')

[xml]$spec = Get-Content -Raw (Join-Path $root 'acapilot.nuspec')
$spec.package.metadata.version = $Version
$spec.Save((Join-Path $staging 'acapilot.nuspec'))

nuget pack (Join-Path $staging 'acapilot.nuspec') `
    -OutputDirectory $output `
    -NoPackageAnalysis `
    -NonInteractive
if ($LASTEXITCODE -ne 0) {
    throw "NuGet pack failed with exit code $LASTEXITCODE"
}

Write-Host "Created $output\acapilot.$Version.nupkg"
