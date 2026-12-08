param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$target = (Resolve-Path -LiteralPath $Destination).Path
$copy = Join-Path $PSScriptRoot 'rollback-check'
if ($target -ne $root -and $target -ne $copy) { throw 'Unexpected rollback target' }
foreach ($name in @('accounts_config.py','main.py','test_delivery_format.py','README.md')) {
    $original = Join-Path $PSScriptRoot "original\$name"
    $destinationFile = Join-Path $target $name
    Copy-Item -LiteralPath $original -Destination $destinationFile -Force
    $sourceHash = (Get-FileHash -LiteralPath $original).Hash
    $resultHash = (Get-FileHash -LiteralPath $destinationFile).Hash
    Write-Output "restored=$name; original_SHA256=$sourceHash; restored_SHA256=$resultHash; byte_identical=$($sourceHash -eq $resultHash)"
    if ($sourceHash -ne $resultHash) { throw "Rollback mismatch: $name" }
}
