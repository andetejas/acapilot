# Turn on the repository's git hooks for this clone (Windows PowerShell 5.1 or pwsh). Git for Windows runs the hooks.
$ErrorActionPreference = 'Stop'
Set-Location (& git rev-parse --show-toplevel)
& git config core.hooksPath .githooks
Write-Host 'Hooks enabled (core.hooksPath = .githooks).'
