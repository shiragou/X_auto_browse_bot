$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$record=Join-Path $PSScriptRoot 'verification-record.txt'
'Verification record - offline delivery shape audit' | Set-Content -LiteralPath $record -Encoding utf8
function Row($line){Add-Content -LiteralPath $record -Value $line -Encoding utf8}
function Run($exe,[string[]]$argsList,$expected){
    Row "> $exe $($argsList -join ' ')"
    $ErrorActionPreference='Continue'
    $output=@(& $exe @argsList 2>&1)
    $code=$LASTEXITCODE
    foreach($item in $output){$stream=if($item -is [System.Management.Automation.ErrorRecord]){'stderr'}else{'stdout'}; Row "${stream}: $item"}
    Row "exit=$code expected=$expected"
    if($code -ne $expected){throw 'Unexpected exit status'}
}
Row 'PARENT_PATH=<not supplied>; PARENT_SHA256=<not supplied>; NEXT_REVISION=<not supplied>; CANDIDATE_PATH=<not supplied>'
$source=Get-Item -LiteralPath '..\accounts.txt'
$before=(Get-FileHash -LiteralPath $source.FullName).Hash
Row "Source=$($source.FullName); bytes=$($source.Length); SHA-256 before=$before"
Run python @('-B','main.py','audit','../accounts.txt') 2
Run python @('-B','main.py','audit','sample-accounts.txt') 0
Run python @('-B','-m','unittest','-v','test_delivery_format','test_acceptance') 0
Run powershell @('-NoProfile','-File',(Join-Path $PSScriptRoot 'rollback-copy.ps1')) 0
$after=(Get-FileHash -LiteralPath $source.FullName).Hash
Row "Source SHA-256 after=$after identical=$($before -eq $after)"
if($before -ne $after){throw 'Source changed'}
$diff=Join-Path $PSScriptRoot 'change.diff'
'' | Set-Content -LiteralPath $diff -Encoding utf8
foreach($name in 'accounts_config.py','test_delivery_format.py','README.md') {
    $argsForGit=@('diff','--no-index','--ignore-cr-at-eol','--',('shape_evidence/'+$name+'.before'),$name)
    Row "> git $($argsForGit -join ' ') [stdout: shape_evidence/change.diff]"
    $ErrorActionPreference='Continue'
    $output=@(& git @argsForGit 2>&1)
    $code=$LASTEXITCODE
    $ErrorActionPreference='Stop'
    foreach($item in $output){if($item -is [System.Management.Automation.ErrorRecord]){Row "stderr: $item"}else{Add-Content -LiteralPath $diff -Value $item -Encoding utf8}}
    Row "exit=$code"
    if($code -ne 1){throw 'Expected diff'}
}
Row 'Judgment: structural diagnosis PASS; field roles and authentication NOT VERIFIED. No external credential submissions.'
$files=@(Get-Item -LiteralPath 'accounts_config.py','test_delivery_format.py','README.md')+@(Get-ChildItem -LiteralPath $PSScriptRoot -File | Where-Object FullName -NE $record)
foreach($file in $files){$first=Get-Content -LiteralPath $file.FullName -TotalCount 1 -Encoding utf8; $hash=(Get-FileHash -LiteralPath $file.FullName).Hash; $rel=$file.FullName.Substring((Get-Location).Path.Length+1); Row "artifact=local_acceptance/$rel; bytes=$($file.Length); SHA-256=$hash; first line=$first"}
$first=Get-Content -LiteralPath $record -TotalCount 1 -Encoding utf8
$item=Get-Item -LiteralPath $record
"$($item.FullName) bytes=$($item.Length) SHA-256=$((Get-FileHash -LiteralPath $record).Hash) first line=$first"
Get-Content -LiteralPath $record -Encoding utf8 | Select-String 'accepted|Ran [0-9]+ tests|artifact=local_acceptance/accounts_config.py|Source SHA-256 after|identical=True'
