"""Explicit deterministic M4 import; never verifies or activates rules."""
import json
from rule_store import STORE

if __name__=='__main__':
    print(json.dumps({'published':STORE.build(),'summary':STORE.bundle()['summary'],'cloud_calls':0},ensure_ascii=False,indent=2))
