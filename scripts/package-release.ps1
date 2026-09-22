<#
.SYNOPSIS
    Build the release zip: acapilot-<version>-windows.zip with the .nupkg, install.ps1 and INSTALL.txt,
    plus a .sha256 file. Run after package-nuget.ps1.
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$')]
    [string]$Version,
    [string]$OutputDirectory = 'artifacts'
)

$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
$output = Join-Path $root $OutputDirectory
$nupkg = Join-Path $output "acapilot.$Version.nupkg"
if (-not (Test-Path -LiteralPath $nupkg -PathType Leaf)) { throw "Package not found: $nupkg (run package-nuget.ps1 first)" }

$staging = Join-Path $root '.release-staging'
Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $staging | Out-Null
Copy-Item -LiteralPath $nupkg -Destination $staging
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'install.ps1') -Destination $staging

$readme = @"
acapilot $Version for Windows
==============================

1. Extract this zip (right-click > Extract All).
2. In the extracted folder, open PowerShell and run:

       powershell -ExecutionPolicy Bypass -File .\install.ps1

3. When asked, choose where to keep acapilot packages. Press Enter for C:\packages\acapilot,
   or give a shared folder such as \\fileserver\tools\acapilot so your team upgrades from one place.
   Approve the administrator (UAC) prompt.

The installer copies the package into that folder, registers it with Chocolatey as source
"acapilot-local", installs acapilot, and tells acapilot to look there for new versions.

Upgrading later: put the next acapilot.X.Y.Z.nupkg into the same folder and press U in acapilot,
or run install.ps1 from the next release zip.

No Chocolatey? The installer offers a portable install into %LOCALAPPDATA%\Programs\acapilot.
Portable copies are upgraded by running install.ps1 from the next release zip.

Verify the download: compare the SHA-256 of the zip with acapilot-$Version-windows.zip.sha256
       Get-FileHash .\acapilot-$Version-windows.zip -Algorithm SHA256
"@
[IO.File]::WriteAllText((Join-Path $staging 'INSTALL.txt'), ($readme -replace "`r?`n", "`r`n"),
    (New-Object Text.UTF8Encoding $false))

$zip = Join-Path $output "acapilot-$Version-windows.zip"
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $staging '*') -DestinationPath $zip -CompressionLevel Optimal
Remove-Item -LiteralPath $staging -Recurse -Force

$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText("$zip.sha256", "$hash  acapilot-$Version-windows.zip`n", (New-Object Text.UTF8Encoding $false))
Write-Host "Created $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB)"
Write-Host "SHA-256 $hash"
