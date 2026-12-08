param([Parameter(Mandatory=$true)][string]$Target)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
foreach ($name in @('live_browser.py','test_live_flow.py')) {
  $source = Join-Path $here ($name + '.reconstructed-before')
  $dest = Join-Path $Target $name
  Copy-Item -LiteralPath $source -Destination $dest -Force
}
Write-Output "rollback_ok=$Target"
