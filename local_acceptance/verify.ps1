$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$record = Join-Path $PSScriptRoot 'verification-record.txt'
$source = (Resolve-Path -LiteralPath '..\accounts.txt').Path
$expected = 'EF9E33CE3014B3552F3FB13ECD2E1D6208DC08B74649B7A350D7BA418EC30836'
$before = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
'Verification record - local fixture only' | Set-Content -LiteralPath $record -Encoding utf8
function Add-Row([string]$line) { Add-Content -LiteralPath $record -Value $line -Encoding utf8 }
function Invoke-Recorded([string[]]$arguments, [int[]]$allowed) {
    Add-Row ('> python ' + ($arguments -join ' '))
    $ErrorActionPreference = 'Continue'
    $output = @(& python @arguments 2>&1)
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    foreach ($item in $output) {
        $stream = if ($item -is [System.Management.Automation.ErrorRecord]) { 'stderr' } else { 'stdout' }
        Add-Row ("${stream}: $item")
    }
    Add-Row "exit: $code"
    if ($allowed -notcontains $code) { throw "Unexpected command exit code $code" }
}
Add-Row 'PARENT_PATH=<not supplied>; PARENT_SHA256=<not supplied>; NEXT_REVISION=<not supplied>; CANDIDATE_PATH=<not supplied>'
Add-Row 'Preflight: CodeGraph files unavailable (index not initialized); git status failed (not a Git repository); Chrome and Playwright 1.65.3 available.'
Add-Row "Source path=$source; bytes=$((Get-Item -LiteralPath $source).Length); original SHA-256=$expected; before=$before"
Invoke-Recorded @('-B','main.py','audit','sample-accounts.txt') @(0)
Invoke-Recorded @('-B','main.py','audit','../accounts.txt') @(0,2)
Invoke-Recorded @('-B','main.py','demo') @(0)
Invoke-Recorded @('-B','main.py','demo','--scenario','unknown') @(3)
Invoke-Recorded @('-B','main.py','demo','--scenario','interrupt','--day','4') @(4)
Invoke-Recorded @('-B','-m','unittest','-v','test_acceptance') @(0)
$after = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
Add-Row "Source after SHA-256=$after; unchanged during this run=$($before -eq $after); matches original=$($expected -eq $after)"
if ($before -ne $after) { throw 'Source changed during verification' }
Add-Row 'Live X / Microsoft login, controls, actions and service deployment: NOT RUN. No rollback of original necessary: original opened read-only.'
$known = @('README.md','accounts_config.py','auth_fixture.py','browser_executor.py','fixture.html','main.py','page_tasks.py','persistence.py','requirements.txt','sample-accounts.txt','scheduler.py','test_acceptance.py','verify.ps1')
foreach ($name in $known) {
    $item = Get-Item -LiteralPath (Join-Path $PSScriptRoot $name)
    $first = Get-Content -LiteralPath $item.FullName -TotalCount 1 -Encoding utf8
    $sha = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash
    Add-Row "artifact=local_acceptance/$name; bytes=$($item.Length); SHA-256=$sha; first line=$first"
}
Add-Row 'Verification record integrity and first line are read back separately; self-hash not embedded.'
$item = Get-Item -LiteralPath $record
$first = Get-Content -LiteralPath $record -TotalCount 1 -Encoding utf8
$sha = (Get-FileHash -LiteralPath $record -Algorithm SHA256).Hash
Write-Output "path=$record; relative=local_acceptance/verification-record.txt; bytes=$($item.Length); SHA-256=$sha; first line=$first"
Get-Content -LiteralPath $record -Encoding utf8 | Select-String 'stdout: \{|Ran [0-9]+ tests|^stderr: OK$|Source after'
