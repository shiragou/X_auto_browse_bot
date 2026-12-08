from pathlib import Path
import difflib
root=Path(__file__).resolve().parents[1]
evidence=Path(__file__).resolve().parent
modified=['accounts_config.py','persistence.py','main.py','README.md']
created=['live_browser.py','test_live_flow.py','test_live_browser_integration.py']
chunks=[]
for name in modified:
 old=(evidence/'original'/name).read_text(encoding='utf-8').splitlines(True)
 new=(root/name).read_text(encoding='utf-8').splitlines(True)
 chunks.extend(difflib.unified_diff(old,new,fromfile='a/'+name,tofile='b/'+name))
for name in created:
 new=(root/name).read_text(encoding='utf-8').splitlines(True)
 chunks.extend(difflib.unified_diff([],new,fromfile='/dev/null',tofile='b/'+name))
(evidence/'changes.diff').write_text(''.join(chunks).replace('\r\n','\n'),encoding='utf-8')

