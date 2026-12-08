$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$record = Join-Path $PSScriptRoot 'verification-record.txt'
'Verification record - delivery format diagnostics only' | Set-Content -LiteralPath $record -Encoding utf8
function Log([string]$text) { Add-Content -LiteralPath $record -Value $text -Encoding utf8 }
function Run([string]$program, [string[]]$argv, [int]$wanted) {
    Log "> $program $($argv -join ' ')"
    $ErrorActionPreference = 'Continue'
    $output = @(& $program @argv 2>&1)
    $exit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    foreach ($entry in $output) {
        $stream = if ($entry -is [System.Management.Automation.ErrorRecord]) { 'stderr' } else { 'stdout' }
        Log "${stream}: $entry"
    }
    Log "exit=$exit expected=$wanted"
    if ($exit -ne $wanted) { throw "Unexpected exit: $exit" }
}
Log 'PARENT_PATH=<not supplied>; PARENT_SHA256=<not supplied>; NEXT_REVISION=<not supplied>; CANDIDATE_PATH=<not supplied>'
$source = Get-Item -LiteralPath '..\accounts.txt'
$before = (Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256).Hash
Log "Source absolute=$($source.FullName); relative=accounts.txt; bytes=$($source.Length); SHA-256 before=$before; raw data not logged"
Run 'python' @('-B','main.py','audit','../accounts.txt') 2
Run 'python' @('-B','main.py','audit','sample-accounts.txt') 0
Run 'python' @('-B','-m','unittest','-v','test_delivery_format','test_acceptance') 0
Run 'powershell' @('-NoProfile','-File',(Join-Path $PSScriptRoot 'rollback-copy.ps1')) 0
$after = (Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256).Hash
Log "Source SHA-256 after=$after; byte_identical=$($before -eq $after)"
if ($before -ne $after) { throw 'Input changed during test' }
Log 'Judgement: delivery shapes diagnosed without materializing credentials. Real login and authorization: NOT RUN. No live configuration changed.'
foreach ($name in @('accounts_config.py','test_delivery_format.py','format_evidence/accounts_config.original.py','format_evidence/accounts_config.restored.py','format_evidence/rollback-copy.ps1','format_evidence/verify.ps1','format_evidence/change.diff')) {
    $item = Get-Item -LiteralPath $name
    $first = Get-Content -LiteralPath $item.FullName -Encoding utf8 -TotalCount 1
    $hash = (Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash
    Log "artifact=local_acceptance/$name; bytes=$($item.Length); SHA-256=$hash; first line=$first"
}
$item = Get-Item -LiteralPath $record
$first = Get-Content -LiteralPath $record -Encoding utf8 -TotalCount 1
$hash = (Get-FileHash -LiteralPath $record -Algorithm SHA256).Hash
"artifact=$record; bytes=$($item.Length); SHA-256=$hash; first line=$first"
Get-Content -LiteralPath $record -Encoding utf8 | Select-String 'DELIVERY_SHAPE|Ran [0-9]+ tests|byte_identical|^stderr: OK$'
