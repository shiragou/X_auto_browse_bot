$ErrorActionPreference='Stop'
Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.before' -File | ForEach-Object {
    $out = [IO.Path]::ChangeExtension($_.FullName, '.restored')
    Copy-Item -LiteralPath $_.FullName -Destination $out -Force
    $a=(Get-FileHash -LiteralPath $_.FullName).Hash
    $b=(Get-FileHash -LiteralPath $out).Hash
    if($a -ne $b){throw 'Rollback copy mismatch'}
    "$($_.Name): byte_identical=True; SHA-256=$a"
}
