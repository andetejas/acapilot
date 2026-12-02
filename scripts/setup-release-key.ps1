<#
.SYNOPSIS
    Creates an SSH deploy key for the release job and stores it as the RELEASE_DEPLOY_KEY secret.
.DESCRIPTION
    Run it on your own computer with the GitHub CLI signed in as the repository owner (gh auth login) and OpenSSH
    available (ssh-keygen). It makes a fresh key pair in a temporary folder, adds the public half to the repository as
    a deploy key WITH write access, stores the private half as the Actions secret RELEASE_DEPLOY_KEY, and deletes both
    files. Afterwards run scripts/apply-settings.ps1 -Strict to require pull requests and checks on main while still
    allowing the release commit (the deploy key is a bypass actor). Re-running replaces the key.
.EXAMPLE
    .\scripts\setup-release-key.ps1 -DryRun
    .\scripts\setup-release-key.ps1
#>
[CmdletBinding()]
param(
    [string]$Owner = 'andetejas',
    [string]$Name = 'acapilot',
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$Full = "$Owner/$Name"
$Title = 'acapilot release job'

foreach ($tool in 'gh', 'ssh-keygen') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool was not found on PATH." }
}
& gh auth status | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Run gh auth login first.' }
if ($DryRun) {
    Write-Host "Dry run: would create a key, add it as deploy key '$Title' (write access) to $Full, set the secret RELEASE_DEPLOY_KEY, delete the local key files."
    return
}

$dir = Join-Path ([IO.Path]::GetTempPath()) ("acapilot-key-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $dir | Out-Null
try {
    $key = Join-Path $dir 'release_key'
    & ssh-keygen -q -t ed25519 -C 'acapilot-release' -f $key -N '""'
    if ($LASTEXITCODE -ne 0) { throw 'ssh-keygen failed.' }

    $old = & gh api "repos/$Full/keys" | ConvertFrom-Json | Where-Object { $_.title -eq $Title }
    foreach ($k in @($old)) { if ($k) { & gh api -X DELETE "repos/$Full/keys/$($k.id)" | Out-Null } }

    $pub = (Get-Content -Raw "$key.pub").Trim()
    @{ title = $Title; key = $pub; read_only = $false } | ConvertTo-Json -Compress | & gh api -X POST "repos/$Full/keys" --input - | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not add the deploy key.' }

    Get-Content -Raw $key | & gh secret set RELEASE_DEPLOY_KEY -R $Full
    if ($LASTEXITCODE -ne 0) { throw 'Could not set the secret.' }
    Write-Host 'Done: deploy key added and RELEASE_DEPLOY_KEY stored. Next: .\scripts\apply-settings.ps1 -Strict' -ForegroundColor Green
} finally {
    Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue   # the private key must not stay on disk
}
