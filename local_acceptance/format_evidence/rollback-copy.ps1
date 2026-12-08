$ErrorActionPreference = 'Stop'
$backup = Join-Path $PSScriptRoot 'accounts_config.original.py'
$destination = Join-Path $PSScriptRoot 'accounts_config.restored.py'
$originalHash = '1859D8980E972134B29C65524C54F194E8DA5C56CBED3DC85EA6F6F925367322'
if ((Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash -ne $originalHash) { throw 'Backup hash mismatch' }
if (-not (Test-Path -LiteralPath $destination)) { Copy-Item -LiteralPath $backup -Destination $destination }
$restored = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash
if ($restored -ne $originalHash) { throw 'Restored copy hash mismatch' }
"original=$originalHash restored=$restored byte_identical=True path=$destination"
