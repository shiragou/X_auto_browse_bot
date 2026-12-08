$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$record = Join-Path $PSScriptRoot 'verification-record.txt'
$source = (Resolve-Path -LiteralPath '..\accounts.txt').Path
$files = @('accounts_config.py','main.py','test_delivery_format.py','README.md')
$before = (Get-FileHash -LiteralPath $source).Hash
'Six-field account structure verification - no live login' | Set-Content -LiteralPath $record -Encoding utf8
function Add-Row([string]$line) { Add-Content -LiteralPath $record -Value $line -Encoding utf8 }
function Trace([string]$label, [string]$exe, [string[]]$arguments, [int]$expected) {
    Add-Row "> $label"
    $ErrorActionPreference = 'Continue'
    $output = @(& $exe @arguments 2>&1)
    $code = $LASTEXITCODE
    foreach ($item in $output) {
        $stream = if ($item -is [System.Management.Automation.ErrorRecord]) { 'stderr' } else { 'stdout' }
        Add-Row "${stream}: $item"
    }
    Add-Row "exit: $code"
    if ($expected -ne $code) { throw "Unexpected exit $code ($label)" }
}
function Artifact([string]$role, [string]$path, [string]$relative) {
    $item = Get-Item -LiteralPath $path
    $first = Get-Content -LiteralPath $item.FullName -TotalCount 1 -Encoding utf8
    $sha = (Get-FileHash -LiteralPath $item.FullName).Hash
    Add-Row "artifact=$role; path=$($item.FullName); relative=$relative; bytes=$($item.Length); SHA256=$sha; first=$first"
}
Add-Row 'PARENT_PATH=<not supplied>; PARENT_SHA256=<not supplied>; NEXT_REVISION=<not supplied>; CANDIDATE_PATH=<not supplied>'
Add-Row 'Baseline inspection: CodeGraph unavailable (index not initialized); git status exit=128 (not a Git repository); previous audit exit=2 with one structurally valid row not imported.'
Add-Row 'Prior verification attempt: tests passed; script exit=1 while writing diff (PowerShell could not bind AppendAllLines to Object[]); corrected with string[] and rerun.'
Add-Row "accounts path=$source; bytes=$((Get-Item -LiteralPath $source).Length); before_SHA256=$before; expected_baseline=A87150A4F76A93621F7DA5676F2C99543649E1B6F552C1A714DD38EF41FE988B"
Trace 'python -B main.py audit --structure-only ../accounts.txt' 'python' @('-B','main.py','audit','--structure-only','../accounts.txt') 0
Trace 'python -B main.py audit ../accounts.txt' 'python' @('-B','main.py','audit','../accounts.txt') 2
Trace 'python -B -m unittest -v test_delivery_format test_acceptance' 'python' @('-B','-m','unittest','-v','test_delivery_format','test_acceptance') 0
$patch = Join-Path $PSScriptRoot 'changes.diff'
[IO.File]::WriteAllText($patch, '')
foreach ($name in $files) {
    $old = "six_field_audit_evidence/original/$name"
    Add-Row "> git diff --no-index --no-color -- $old $name"
    $diff = @(& git diff --no-index --no-color -- $old $name)
    $code = $LASTEXITCODE
    Add-Row "exit: $code; stdout captured in changes.diff; expected=1 (changed)"
    if ($code -ne 1) { throw 'Expected a changed file' }
    [IO.File]::AppendAllLines($patch, [string[]]$diff)
    Artifact 'original' (Join-Path $root $old) "local_acceptance/$old"
    Artifact 'modified' (Join-Path $root $name) "local_acceptance/$name"
}
$check = Join-Path $PSScriptRoot 'rollback-check'
New-Item -ItemType Directory -Path $check -Force | Out-Null
foreach ($name in $files) { Copy-Item -LiteralPath $name -Destination (Join-Path $check $name) -Force }
$rollback = Join-Path $PSScriptRoot 'rollback.ps1'
Trace 'powershell -NoProfile -File rollback.ps1 -Destination rollback-check' 'powershell' @('-NoProfile','-File',$rollback,'-Destination',$check) 0
foreach ($name in $files) { Remove-Item -LiteralPath (Join-Path $check $name) }
Remove-Item -LiteralPath $check
$after = (Get-FileHash -LiteralPath $source).Hash
Add-Row "accounts after_SHA256=$after; unchanged=$($before -eq $after)"
if ($before -ne $after) { throw 'Account file changed during verification' }
Add-Row 'JUDGEMENT: PASS local six-field structure audit and regressions. Live X login and submission to third-party factor services: NOT RUN.'
foreach ($name in @('changes.diff','rollback.ps1','verify.ps1')) {
    Artifact 'evidence' (Join-Path $PSScriptRoot $name) "local_acceptance/six_field_audit_evidence/$name"
}
$first = Get-Content -LiteralPath $record -TotalCount 1 -Encoding utf8
$item = Get-Item -LiteralPath $record
$sha = (Get-FileHash -LiteralPath $record).Hash
Write-Output "path=$record; bytes=$($item.Length); SHA256=$sha; first=$first"
Get-Content -LiteralPath $record -Encoding utf8 | Select-String 'stdout: \{|Ran [0-9]+ tests|byte_identical=True|JUDGEMENT|accounts after'
