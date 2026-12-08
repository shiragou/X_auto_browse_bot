param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$evidence = $PSScriptRoot
$project = Split-Path -Parent $evidence
$target = [IO.Path]::GetFullPath($Destination)
$allowed = @([IO.Path]::GetFullPath($project), [IO.Path]::GetFullPath((Join-Path $evidence 'rollback-check')))
if ($allowed -notcontains $target) { throw 'Unexpected rollback target' }
$modified = @('accounts_config.py','persistence.py','main.py','README.md')
$created = @('live_browser.py','test_live_flow.py','test_live_browser_integration.py')
foreach ($name in $modified) {
    $source = Join-Path $evidence "original\$name"
    $destinationFile = Join-Path $target $name
    Copy-Item -LiteralPath $source -Destination $destinationFile -Force
    $sourceHash = (Get-FileHash -LiteralPath $source).Hash
    $restoredHash = (Get-FileHash -LiteralPath $destinationFile).Hash
    Write-Output "restored=$name; original_SHA256=$sourceHash; restored_SHA256=$restoredHash; byte_identical=$($sourceHash -eq $restoredHash)"
    if ($sourceHash -ne $restoredHash) { throw "Rollback mismatch: $name" }
}
foreach ($name in $created) {
    $path = Join-Path $target $name
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    Write-Output "removed_created=$name; absent=$(-not (Test-Path -LiteralPath $path))"
}

