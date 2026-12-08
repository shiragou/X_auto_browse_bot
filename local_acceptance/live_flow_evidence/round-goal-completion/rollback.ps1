param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$backup = $PSScriptRoot
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
$files = @('live_browser.py','persistence.py','main.py','test_live_browser_integration.py','test_live_flow.py','README.md')
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $backup ($file + '.before')) -Destination (Join-Path $Destination $file) -Force
}
