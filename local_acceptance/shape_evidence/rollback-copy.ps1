$ErrorActionPreference='Stop'
foreach($name in 'accounts_config.py','test_delivery_format.py','README.md') {
    $backup=Join-Path $PSScriptRoot ($name+'.before')
    $copy=Join-Path $PSScriptRoot ($name+'.restored')
    Copy-Item -LiteralPath $backup -Destination $copy -Force
    $old=(Get-FileHash -LiteralPath $backup).Hash
    $new=(Get-FileHash -LiteralPath $copy).Hash
    "$name backup=$old restored=$new identical=$($old -eq $new)"
    if($old -ne $new){throw 'Rollback copy mismatch'}
}
