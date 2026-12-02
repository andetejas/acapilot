<#
.SYNOPSIS
    Applies (or re-applies) the security settings and rulesets of andetejas/acapilot from your own computer.
.DESCRIPTION
    Needs the GitHub CLI signed in as the repository owner (gh auth login). Safe to run again: existing rulesets
    with the same name are updated, not duplicated. Use -DryRun to see the steps without changing anything.

    What it sets: description, homepage and topics; secret scanning and push protection; Dependabot alerts and
    security updates; private vulnerability reporting; approval for workflow runs from all outside contributors;
    read-only default workflow token; squash-only merges; and two rulesets:
      main protection : no deletion, no force push, linear history
      release tags    : v* tags cannot be moved or deleted (the release workflow may still create them)

    -Strict adds "pull request required" and the required status checks to the main ruleset, with the repository admin
    and the release deploy key allowed to bypass. Run scripts/setup-release-key.ps1 FIRST: the release workflow pushes
    its version commit straight to main, and without the deploy key that push would be blocked.
.EXAMPLE
    .\apply-settings.ps1 -DryRun
    .\apply-settings.ps1
#>
[CmdletBinding()]
param(
    [string]$Owner = 'andetejas',
    [string]$Name = 'acapilot',
    [switch]$Strict,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$Full = "$Owner/$Name"
$Description = 'A keyboard-driven terminal UI for Azure Container Apps: see every app, find why one is failing, read logs, restart safely.'
$Topics = @('azure', 'azure-container-apps', 'container-apps', 'terminal-ui', 'tui', 'textual', 'python', 'devops', 'sre', 'cli', 'k9s')
$Checks = @('hygiene', 'test (ubuntu-latest, 3.10)', 'test (ubuntu-latest, 3.13)', 'test (windows-latest, 3.12)', 'powershell', 'shellcheck', 'package')

function Say([string]$text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Warn([string]$text) { Write-Host "WARNING: $text" -ForegroundColor Yellow }
function Run([string]$what, [scriptblock]$block) {
    Say $what
    if ($DryRun) { Write-Host '    (dry run: skipped)'; return }
    try {
        & $block | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "exit code $LASTEXITCODE" }
    } catch { Warn "$what did not work ($_). Set it by hand in Settings." }
}
function Json($obj) { $obj | ConvertTo-Json -Depth 12 -Compress }
function Api([string]$method, [string]$path, $body) {
    if ($null -ne $body) { (Json $body) | & gh api -X $method $path --input - } else { & gh api -X $method $path }
}

if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { throw 'gh (GitHub CLI) was not found on PATH.' }
& gh auth status | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Run gh auth login first.' }

Run 'Description, homepage' { Api 'PATCH' "repos/$Full" @{ description = $Description; homepage = "https://github.com/$Full/releases/latest" } }
Run 'Topics' { Api 'PUT' "repos/$Full/topics" @{ names = $Topics } }
Run 'Squash merge only, delete merged branches, no wiki or projects' {
    Api 'PATCH' "repos/$Full" @{ allow_squash_merge = $true; allow_merge_commit = $false; allow_rebase_merge = $false
        delete_branch_on_merge = $true; has_wiki = $false; has_projects = $false }
}
Run 'Secret scanning and push protection' {
    Api 'PATCH' "repos/$Full" @{ security_and_analysis = @{
        secret_scanning = @{ status = 'enabled' }; secret_scanning_push_protection = @{ status = 'enabled' } } }
}
Run 'Dependabot alerts' { Api 'PUT' "repos/$Full/vulnerability-alerts" $null }
Run 'Dependabot security updates' { Api 'PUT' "repos/$Full/automated-security-fixes" $null }
Run 'Private vulnerability reporting' { Api 'PUT' "repos/$Full/private-vulnerability-reporting" $null }
Run 'Workflow token read-only; Actions cannot approve pull requests' {
    Api 'PUT' "repos/$Full/actions/permissions/workflow" @{ default_workflow_permissions = 'read'; can_approve_pull_request_reviews = $false }
}
Run 'Approval for workflow runs from all outside contributors' {
    Api 'PUT' "repos/$Full/actions/permissions/fork-pr-contributor-approval" @{ approval_policy = 'all_external_contributors' }
}

$mainRules = @(@{ type = 'deletion' }, @{ type = 'non_fast_forward' }, @{ type = 'required_linear_history' })
$bypass = @()
if ($Strict) {
    Warn 'Strict mode: make sure scripts/setup-release-key.ps1 was run, or the release commit push will be blocked.'
    $mainRules += @{ type = 'pull_request'; parameters = @{
        required_approving_review_count = 0; dismiss_stale_reviews_on_push = $true; require_code_owner_review = $false
        require_last_push_approval = $false; required_review_thread_resolution = $true; allowed_merge_methods = @('squash') } }
    $mainRules += @{ type = 'required_status_checks'; parameters = @{
        strict_required_status_checks_policy = $false
        required_status_checks = @($Checks | ForEach-Object { @{ context = $_ } }) } }
    # Repository admin (you) and the release deploy key (scripts/setup-release-key.ps1). The Actions token cannot
    # bypass a ruleset on a personal account, so the release job pushes with the deploy key instead.
    $bypass = @(@{ actor_id = 5; actor_type = 'RepositoryRole'; bypass_mode = 'always' },
                @{ actor_id = $null; actor_type = 'DeployKey'; bypass_mode = 'always' })
}
$rulesets = @(
    @{ name = 'main protection'; target = 'branch'; enforcement = 'active'
       conditions = @{ ref_name = @{ include = @('~DEFAULT_BRANCH'); exclude = @() } }
       bypass_actors = $bypass; rules = $mainRules },
    @{ name = 'release tags'; target = 'tag'; enforcement = 'active'
       conditions = @{ ref_name = @{ include = @('refs/tags/v*'); exclude = @() } }
       bypass_actors = @(); rules = @(@{ type = 'update' }, @{ type = 'deletion' }, @{ type = 'non_fast_forward' }) }
)
foreach ($rs in $rulesets) {
    Run "Ruleset '$($rs.name)'" {
        $list = (& gh api "repos/$Full/rulesets") | ConvertFrom-Json
        $existing = @($list | Where-Object { $_.name -eq $rs.name } | ForEach-Object { $_.id })[0]
        if ($existing) { Api 'PUT' "repos/$Full/rulesets/$existing" $rs } else { Api 'POST' "repos/$Full/rulesets" $rs }
    }
}

Write-Host ''
Write-Host 'Done. Check: Settings > Rules, Settings > Code security, Settings > Actions > General.' -ForegroundColor Green
Write-Host "Social preview image (Settings > General) can only be uploaded by hand."
