from pathlib import Path
root=Path(__file__).resolve().parents[1]
row=next(x.strip() for x in (root.parent/'accounts.txt').read_text(encoding='utf-8-sig').splitlines() if x.strip() and not x.lstrip().startswith('#'))
secrets=row.split('---')
files=['accounts_config.py','persistence.py','live_browser.py','main.py','README.md','test_live_flow.py','test_live_browser_integration.py','live_flow_evidence/changes.diff','live_flow_evidence/live-state-summary.json']
leaks=[name for name in files if any(value and value in (root/name).read_text(encoding='utf-8') for value in secrets)]
print('secret_leaks='+str(len(leaks)))
raise SystemExit(bool(leaks))
