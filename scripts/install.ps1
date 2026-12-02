<#
.SYNOPSIS
    Install or upgrade acapilot from the release zip, and set up the package folder used for updates.

.DESCRIPTION
    The release zip contains this script and acapilot.<version>.nupkg. The script:
      1. asks where to keep acapilot packages (default C:\packages\acapilot, a network share works too),
      2. copies the package there,
      3. registers that folder as a Chocolatey source named "acapilot-local",
      4. installs or upgrades acapilot from it with Chocolatey,
      5. writes update_source to ~\.acapilot\config.toml so acapilot's U key checks the same folder.
    Next time, run the script from the new release zip, or drop the new .nupkg into the folder and press U.

    Without Chocolatey, or without administrator rights (for example on Azure Virtual Desktop), it offers a
    portable install for the current user only into %LOCALAPPDATA%\Programs\acapilot: no admin needed, the folder
    is added to the user PATH. Portable copies are upgraded by running install.ps1 -Portable from the next zip.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1
.EXAMPLE
    .\install.ps1 -PackageDir \\fileserver\tools\acapilot -Yes
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Portable    # this user only, no admin rights
#>
[CmdletBinding()]
param(
    # Where acapilot packages are kept. Asked for when not given.
    [string]$PackageDir,
    # Use defaults and do not ask questions.
    [switch]$Yes,
    # Install the exe without Chocolatey (no automatic upgrades).
    [switch]$Portable,
    # Chocolatey source name to register.
    [string]$SourceName = 'acapilot-local',
    # Leave the package folder's permissions as they are (by default only administrators may change it).
    [switch]$KeepFolderPermissions
)

$ErrorActionPreference = 'Stop'
$DefaultDir = 'C:\packages\acapilot'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Write-Step([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }

function Test-Admin {
    if (-not $IsWindows -and $PSVersionTable.PSEdition -eq 'Core') { return $true }
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-SafeFolder([string]$path) {
    # Same rule as acapilot's update_source: no quotes or shell characters, and not an option.
    return ($path -match '^[\w.:/\\@%+~=?&# -]+$') -and -not $path.StartsWith('-')
}

function Test-WindowsHost {
    # Windows PowerShell 5.1 has no $IsWindows (it only exists on Windows); PowerShell 7 sets it.
    return ($PSVersionTable.PSEdition -ne 'Core') -or [bool]$IsWindows
}

function Protect-Folder([string]$path) {
    # The package folder is a priority-1 Chocolatey source that administrators install from. If standard users
    # could write to it (the default for new folders under C:\), one of them could plant a package that an admin
    # later installs. Administrators and SYSTEM: full control; Users: read and run only. SIDs, so it works in
    # every Windows language. icacls exists only on Windows (the install test runs this script on Linux too).
    if (-not (Test-WindowsHost)) { return }
    if ($path -match '^\\\\') {
        Write-Host "Network share: make sure only administrators can write to $path (ask the share owner)." -ForegroundColor Yellow
        return
    }
    & icacls $path /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls could not restrict $path (exit code $LASTEXITCODE)." }
    Write-Host "Restricted ${path}: administrators can change it, other users can only read it."
}

function Get-Package {
    $packages = @(Get-ChildItem -LiteralPath $here -Filter 'acapilot.*.nupkg' -File)
    if (-not $packages) { throw "No acapilot.*.nupkg next to this script in $here. Extract the whole zip first." }
    $best = $packages | Sort-Object { [version]($_.BaseName -replace '^acapilot\.', '') } | Select-Object -Last 1
    return [pscustomobject]@{ File = $best; Version = ($best.BaseName -replace '^acapilot\.', '') }
}

function Read-PackageDir {
    $folder = Read-PackageDirRaw
    if (-not (Test-SafeFolder $folder)) {
        throw "The folder '$folder' contains characters acapilot cannot use (quotes, `$, ;, |, < or >). Choose another."
    }
    return $folder
}

function Read-PackageDirRaw {
    if ($PackageDir) { return $PackageDir.Trim().Trim('"').TrimEnd('\') }
    if ($Yes) { return $DefaultDir }
    Write-Host ''
    Write-Host 'Where should acapilot packages be stored?' -ForegroundColor Yellow
    Write-Host '  acapilot looks in this folder for new versions. A shared network folder lets a whole team'
    Write-Host '  upgrade from one place, for example \\fileserver\tools\acapilot.'
    $answer = Read-Host "Folder [$DefaultDir]"
    if ([string]::IsNullOrWhiteSpace($answer)) { return $DefaultDir }
    return $answer.Trim().Trim('"').TrimEnd('\')
}

function Set-UpdateSource([string]$folder) {
    # Write update_source into ~\.acapilot\config.toml, before any [table] so it stays a top-level key.
    $configDir = Join-Path $HOME '.acapilot'
    $config = Join-Path $configDir 'config.toml'
    New-Item -ItemType Directory -Force -Path $configDir | Out-Null
    $line = "update_source = '$folder'"
    $lines = @()
    if (Test-Path -LiteralPath $config) { $lines = @(Get-Content -LiteralPath $config) }
    $index = -1
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match '^\s*\[') { break }
        if ($lines[$i] -match '^\s*update_source\s*=') { $index = $i; break }
    }
    if ($index -ge 0) {
        $lines[$index] = $line
    } else {
        $table = [array]::FindIndex([string[]]$lines, [Predicate[string]]{ param($l) $l -match '^\s*\[' })
        if ($table -lt 0) { $lines += $line } else {
            $before = if ($table -gt 0) { $lines[0..($table - 1)] } else { @() }
            $lines = @($before) + $line + '' + $lines[$table..($lines.Count - 1)]
        }
    }
    # UTF-8 without a byte-order mark: Windows PowerShell's "-Encoding utf8" adds one, which TOML readers reject.
    [IO.File]::WriteAllLines($config, [string[]]$lines, (New-Object Text.UTF8Encoding $false))
    return $config
}

function Install-PortableExecutable([string]$source, [string]$destination) {
    $staged = Join-Path (Split-Path -Parent $destination) ('.acapilot-' + [guid]::NewGuid() + '.exe')
    $backup = $destination + '.' + [guid]::NewGuid() + '.bak'
    try {
        Copy-Item -LiteralPath $source -Destination $staged

        if (Test-Path -LiteralPath $destination) {
            try {
                # Replace atomically so a failed upgrade leaves the existing executable intact.
                [IO.File]::Replace($staged, $destination, $backup)
            } catch [IO.IOException] {
                throw "Windows could not replace '$destination'. Close acapilot if it is open, check write access, and rerun the installer. The existing copy was left intact. Details: $($_.Exception.Message)"
            }
        } else {
            [IO.File]::Move($staged, $destination)
        }
    } finally {
        Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    }
}

function Install-Portable($package) {
    $target = Join-Path (Join-Path $env:LOCALAPPDATA 'Programs') 'acapilot'
    Write-Step "Portable install into $target"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("acapilot-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Force -Path $tmp, $target | Out-Null
    try {
        # A .nupkg is a zip file; the executable is in its tools folder.
        $zip = Join-Path $tmp 'package.zip'
        Copy-Item -LiteralPath $package.File.FullName -Destination $zip
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
        Install-PortableExecutable (Join-Path (Join-Path $tmp 'tools') 'acapilot.exe') `
            (Join-Path $target 'acapilot.exe')
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (($userPath -split ';') -notcontains $target) {
        [Environment]::SetEnvironmentVariable('Path', (@($userPath, $target) | Where-Object { $_ }) -join ';', 'User')
        Write-Host "Added $target to your PATH. Open a new terminal to use it."
    }
    Write-Host ''
    Write-Host "acapilot $($package.Version) installed (portable)." -ForegroundColor Green
    Write-Host 'Portable copies do not upgrade themselves: run install.ps1 -Portable from the next release zip.'
    Write-Host "Open a new terminal, then run:  acapilot doctor"
}

# ---------------------------------------------------------------------------------------------------------------
$package = Get-Package
Write-Host "acapilot $($package.Version) installer" -ForegroundColor Green

$choco = Get-Command choco -ErrorAction SilentlyContinue
if ($Portable -or -not $choco) {
    if (-not $choco -and -not $Portable) {
        Write-Host 'Chocolatey (choco) was not found. With Chocolatey, acapilot can upgrade itself with the U key.'
        Write-Host 'Install it from https://chocolatey.org/install, then run this script again, or continue portable.'
        if (-not $Yes -and (Read-Host 'Continue with a portable install? [y/N]') -notmatch '^(y|yes)$') { exit 1 }
    }
    Install-Portable $package
    exit 0
}

if (-not (Test-Admin)) {
    # Without admin rights (common on Azure Virtual Desktop and locked-down laptops) the UAC prompt below would
    # fail, so offer the per-user install first.
    Write-Host 'You are not running as administrator. acapilot can be installed for your user only, without admin'
    Write-Host 'rights (upgrade later by running install.ps1 -Portable from the new zip).'
    $answer = if ($Yes) { 'p' } else { Read-Host 'Install for [P]this user only, or [A]sk for administrator rights (Chocolatey)? [P/a]' }
    if ($answer -notmatch '^(a|admin)$') {
        Install-Portable $package
        exit 0
    }
    # Chocolatey installs into ProgramData and edits the machine PATH, which needs an elevated window.
    Write-Step 'Administrator rights are needed; opening an elevated window (UAC prompt)...'
    $folder = Read-PackageDir
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$($MyInvocation.MyCommand.Path)`"",
                 '-PackageDir', "`"$folder`"", '-SourceName', $SourceName, '-Yes')
    if ($KeepFolderPermissions) { $argList += '-KeepFolderPermissions' }
    $process = Start-Process powershell -Verb RunAs -ArgumentList $argList -Wait -PassThru
    if ($process.ExitCode -eq 0) {
        # config.toml belongs to the person who ran the script, not the elevated account.
        Write-Host "Update folder saved to $(Set-UpdateSource $folder)"
    }
    exit $process.ExitCode
}

$folder = Read-PackageDir

Write-Step "Package folder: $folder"
New-Item -ItemType Directory -Force -Path $folder | Out-Null
if (-not $KeepFolderPermissions) { Protect-Folder $folder }
# Versions restarted at 0.1.0. Packages from the retired 0.5-0.9 builds, and the withdrawn 1.0.0, would look
# "newer" to Chocolatey, so move them into a subfolder (nothing is deleted) where they are no longer part of the source.
$retired = @(Get-ChildItem -LiteralPath $folder -Filter 'acapilot.*.nupkg' -File |
    Where-Object { $_.BaseName -match '^acapilot\.(0\.[5-9]\.\d+|1\.0\.0)$' })
if ($retired) {
    $archive = Join-Path $folder 'retired-0.9'
    New-Item -ItemType Directory -Force -Path $archive | Out-Null
    $retired | Move-Item -Destination $archive -Force
    Write-Host "Moved $($retired.Count) retired package(s) from before 0.1.0 into $archive"
}
$destination = [IO.Path]::GetFullPath((Join-Path $folder $package.File.Name))
if ($destination -ne $package.File.FullName) {
    Copy-Item -LiteralPath $package.File.FullName -Destination $destination -Force
}

Write-Step "Registering the folder as Chocolatey source '$SourceName'"
& $choco.Source source remove --name="$SourceName" --limit-output 2>$null | Out-Null
& $choco.Source source add --name="$SourceName" --source="$folder" --priority=1 --limit-output
if ($LASTEXITCODE -ne 0) { throw "choco source add failed (exit code $LASTEXITCODE)." }

Write-Step "Installing or upgrading acapilot $($package.Version)"
# --allow-downgrade: going from a retired 0.9.x build (or the withdrawn 1.0.0) to 0.1.x is a downgrade to Chocolatey.
& $choco.Source upgrade acapilot -y --source="$folder" --version="$($package.Version)" --allow-downgrade --no-progress
if ($LASTEXITCODE -ne 0) { throw "choco upgrade failed (exit code $LASTEXITCODE)." }

Write-Host "Update folder saved to $(Set-UpdateSource $folder)"
Write-Host ''
Write-Host "acapilot $($package.Version) is installed. Run 'acapilot' in a new terminal." -ForegroundColor Green
Write-Host "To upgrade later: put the new acapilot.X.Y.Z.nupkg in $folder and press U in acapilot,"
Write-Host 'or run install.ps1 from the new release zip.'
