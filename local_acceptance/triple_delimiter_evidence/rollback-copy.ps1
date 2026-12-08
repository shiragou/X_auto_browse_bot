$ErrorActionPreference='Stop'
foreach($n in @('accounts_config.py','test_delivery_format.py','README.md')){
    $original=Join-Path $PSScriptRoot "$n.before"
    $restored=Join-Path $PSScriptRoot "$n.restored"
    Copy-Item -LiteralPath $original -Destination $restored -Force
    $a=(Get-FileHash -LiteralPath $original).Hash
    $b=(Get-FileHash -LiteralPath $restored).Hash
    "$n original=$a restored=$b byte_identical=$($a -eq $b)"
    if($a -ne $b){throw 'Copy rollback checksum mismatch'}
}
