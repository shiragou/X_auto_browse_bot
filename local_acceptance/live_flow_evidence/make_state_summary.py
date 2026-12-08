from pathlib import Path
import json
import sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from accounts_config import load_delivery_accounts
from persistence import session_state, state_db
account=load_delivery_accounts(root.parent/'accounts.txt')[0]
with state_db(root/'live-runtime'/'live-state.sqlite') as db:
 state=session_state(db,account.account_id)
summary={'account_id':account.account_id,'state':state['state'],'retry_at':state['retry_at'],
         'profile_bound':bool(state['profile_path']),'last_error':state['last_error']}
(Path(__file__).resolve().parent/'live-state-summary.json').write_text(
 json.dumps(summary,sort_keys=True,indent=2),encoding='utf-8')

