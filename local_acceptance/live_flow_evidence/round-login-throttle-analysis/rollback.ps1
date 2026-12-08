param(
    [Parameter(Mandatory=$true)][string]$TargetRoot,
    [string]$EvidenceRoot = $PSScriptRoot
)
$ErrorActionPreference = 'Stop'
$target = (Resolve-Path -LiteralPath $TargetRoot).Path
$evidence = (Resolve-Path -LiteralPath $EvidenceRoot).Path
$map = [ordered]@{
    'live_browser.py.before' = 'live_browser.py'
    'persistence.py.before' = 'persistence.py'
    'main.py.before' = 'main.py'
    'README.md.before' = 'README.md'
    'test_live_browser_integration.py.before' = 'test_live_browser_integration.py'
    'test_live_flow.py.before' = 'test_live_flow.py'
    'browser_executor.py.before-drission' = 'browser_executor.py'
    'auth_fixture.py.before-drission' = 'auth_fixture.py'
    'page_tasks.py.before-drission' = 'page_tasks.py'
    'requirements.txt.before-drission' = 'requirements.txt'
}
foreach ($entry in $map.GetEnumerator()) {
    Copy-Item -LiteralPath (Join-Path $evidence $entry.Key) `
        -Destination (Join-Path $target $entry.Value) -Force
}
$newFile = Join-Path $target 'browser_runtime.py'
if ([IO.File]::Exists($newFile)) { [IO.File]::Delete($newFile) }
Write-Output "rollback_target=$target"
