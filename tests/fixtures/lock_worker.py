#!/usr/bin/env python3
"""One machine of a race, a process of its own: lock_worker.py <clone> <name>. Each line it reads is
{"acquire": issue} or {"release": handle}; it answers each with one line. Whoever owns the issue
"spawns" a worker: one line in <clone>/spawned."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lock_case import PROJECT_ID, forge, lock, new_id  # noqa: E402

root, name = Path(sys.argv[1]), sys.argv[2]
locks = lock.Locks(forge, lock.Remote(cwd=root / '.git', who=(name, f'{name}@noreply.example.com'), pace=0), root / '.git/super-board/locks',
                   account={'project_id': PROJECT_ID, 'bot_id': 71, 'worker_id': new_id()},
                   settings=SimpleNamespace(enabled=True, heartbeat_seconds=120, stale_after_seconds=600))
locks.watch = lambda handle: None
for line in sys.stdin:
    order = json.loads(line)
    try:
        if 'acquire' in order:
            handle = locks.acquire(locks.issue(order['acquire']), run_id=new_id(), stage='build', owner_pid=os.getpid())
            saved = json.loads(Path(handle).read_text())
            with (root / 'spawned').open('a') as spawned:
                print(handle, file=spawned)
            said = {'state': 'OWNED', 'handle': handle, 'oid': saved['oid'], 'claim_id': saved['claim']['claim_id']}
        else:
            said = locks.release(order['release'])
    except forge.ForgeError as error:
        said = {**error.data, 'owner': (error.data.get('claim') or {}).get('claim_id'), 'message': str(error)}
    print(json.dumps(said), flush=True)
