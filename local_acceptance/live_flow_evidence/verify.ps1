$ErrorActionPreference = 'Stop'
$evidence = $PSScriptRoot
$project = Split-Path -Parent $evidence
Set-Location -LiteralPath $project
$record = Join-Path $evidence 'verification-record.txt'
$accounts = (Resolve-Path -LiteralPath '..\accounts.txt').Path
$before = (Get-FileHash -LiteralPath $accounts).Hash
'Live login and automatic browsing verification record' | Set-Content -LiteralPath $record -Encoding utf8
function Add-Row([string]$line) { Add-Content -LiteralPath $record -Value $line -Encoding utf8 }
function Trace([string]$label, [string]$exe, [string[]]$arguments, [int[]]$allowed) {
    Add-Row "> $label"
    $ErrorActionPreference = 'Continue'
    $output = @(& $exe @arguments 2>&1)
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    foreach ($item in $output) {
        $stream = if ($item -is [System.Management.Automation.ErrorRecord]) { 'stderr' } else { 'stdout' }
        Add-Row "${stream}: $item"
    }
    Add-Row "exit: $code"
    if ($allowed -notcontains $code) { throw "Unexpected exit ${code}: $label" }
}
function Artifact([string]$role, [string]$path, [string]$relative) {
    $item = Get-Item -LiteralPath $path
    $first = Get-Content -LiteralPath $item.FullName -TotalCount 1 -Encoding utf8
    $sha = (Get-FileHash -LiteralPath $item.FullName).Hash
    Add-Row "artifact=$role; file=$($item.Name); path=$($item.FullName); relative=$relative; bytes=$($item.Length); SHA256=$sha; first_line=$first"
}
Add-Row 'PARENT_PATH=<not supplied>; PARENT_SHA256=<not supplied>; NEXT_REVISION=<not supplied>; CANDIDATE_PATH=<not supplied>'
Add-Row 'Scope: local_acceptance source and tests modified; accounts.txt read-only; live-runtime contains only profile/state binding.'
Add-Row 'Preflight: CodeGraph unavailable because the project is not indexed; git status exit=128 because the workspace is not a Git repository.'
Add-Row 'Observed live-page evidence: X root showed normal account forms; account confirmation requested username; later the page displayed LOGIN_THROTTLED. No password or token value is stored in this record.'
Add-Row 'Prior real attempt: status FAILED at knowledge check before password; later attempt displayed temporary login limitation. Login success and live automatic browsing are NOT VERIFIED.'
Add-Row 'Prior failures retained: persistence edit exit=1 (nested-quote SyntaxError); first integration test exit=1 (missing bundled headless shell, corrected to installed Chrome); help command exit=1 (invalid heredoc); first state-summary exit=1 (module path); first verification-script creation exit=1 (nested here-string parser error); second verification run exit=1 (PowerShell variable delimiter error, corrected).'
Add-Row "accounts_path=$accounts; bytes=$((Get-Item -LiteralPath $accounts).Length); before_SHA256=$before"
Trace 'python -B -m py_compile accounts_config.py persistence.py live_browser.py main.py test_live_flow.py test_live_browser_integration.py' 'python' @('-B','-m','py_compile','accounts_config.py','persistence.py','live_browser.py','main.py','test_live_flow.py','test_live_browser_integration.py') @(0)
Trace 'python -B -m unittest -v test_live_browser_integration test_live_flow test_delivery_format test_acceptance' 'python' @('-B','-m','unittest','-v','test_live_browser_integration','test_live_flow','test_delivery_format','test_acceptance') @(0)
Trace 'python -B main.py audit --structure-only ../accounts.txt' 'python' @('-B','main.py','audit','--structure-only','../accounts.txt') @(0)
Trace 'python -B main.py live ../accounts.txt' 'python' @('-B','main.py','live','../accounts.txt') @(10)
Trace 'python -B main.py live --help' 'python' @('-B','main.py','live','--help') @(0)
Trace 'python -B live_flow_evidence/make_state_summary.py' 'python' @('-B','live_flow_evidence/make_state_summary.py') @(0)
Trace 'python -B live_flow_evidence/secret_scan.py' 'python' @('-B','live_flow_evidence/secret_scan.py') @(0)
$modified = @('accounts_config.py','persistence.py','main.py','README.md')
$created = @('live_browser.py','test_live_flow.py','test_live_browser_integration.py')
$check = Join-Path $evidence 'rollback-check'
if (Test-Path -LiteralPath $check) {
    $resolved = [IO.Path]::GetFullPath($check)
    if (-not $resolved.StartsWith([IO.Path]::GetFullPath($evidence), [StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe check path' }
    Get-ChildItem -LiteralPath $check -File | Remove-Item -Force
} else { New-Item -ItemType Directory -Path $check | Out-Null }
foreach ($name in $modified + $created) { Copy-Item -LiteralPath $name -Destination (Join-Path $check $name) -Force }
Trace 'powershell -NoProfile -File rollback.ps1 -Destination rollback-check' 'powershell' @('-NoProfile','-File',(Join-Path $evidence 'rollback.ps1'),'-Destination',$check) @(0)
foreach ($name in $modified) {
    $expected = (Get-FileHash -LiteralPath (Join-Path $evidence "original\$name")).Hash
    $actual = (Get-FileHash -LiteralPath (Join-Path $check $name)).Hash
    Add-Row "rollback_compare=$name; original_SHA256=$expected; restored_SHA256=$actual; byte_identical=$($expected -eq $actual)"
    if ($expected -ne $actual) { throw "Rollback verification failed: $name" }
}
foreach ($name in $created) {
    $absent = -not (Test-Path -LiteralPath (Join-Path $check $name))
    Add-Row "rollback_created=$name; absent=$absent"
    if (-not $absent) { throw "Rollback did not remove $name" }
}
Get-ChildItem -LiteralPath $check -File | Remove-Item -Force
Remove-Item -LiteralPath $check
$after = (Get-FileHash -LiteralPath $accounts).Hash
Add-Row "accounts_after_SHA256=$after; unchanged=$($before -eq $after)"
if ($before -ne $after) { throw 'accounts.txt changed' }
Add-Row 'JUDGEMENT: PASS parsing, persistence, browser-form state machine, 2fa.live fixture flow, browse trigger, cooldown recovery, and regressions. REAL RESULT: LOGIN_THROTTLED; live login/browsing not completed.'
foreach ($name in $modified + $created) { Artifact 'deliverable' (Join-Path $project $name) "local_acceptance/$name" }
foreach ($name in @('changes.diff','rollback.ps1','make_diff.py','make_state_summary.py','secret_scan.py','live-state-summary.json','verify.ps1')) { Artifact 'evidence' (Join-Path $evidence $name) "local_acceptance/live_flow_evidence/$name" }
Add-Row 'verification-record self-hash is reported after disk read-back and is not embedded in itself.'
$first = Get-Content -LiteralPath $record -TotalCount 1 -Encoding utf8
$item = Get-Item -LiteralPath $record
$sha = (Get-FileHash -LiteralPath $record).Hash
Write-Output "path=$record; bytes=$($item.Length); SHA256=$sha; first_line=$first"
Get-Content -LiteralPath $record -Encoding utf8 | Select-String 'Ran [0-9]+ tests|secret_leaks=|LOGIN_COOLDOWN|byte_identical=True|JUDGEMENT|accounts_after'

