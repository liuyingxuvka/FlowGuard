"""Synthetic receipt exchange, incomplete rows, changed input, and ordinary enabled checks."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parent))
from proof import token,seal,confirm

with TemporaryDirectory() as tmp:
    parent=Path(tmp)
    plan=parent/'plan.json'
    plan.write_text('{}')
    os.environ['APPROVED_RUN']=token(plan)
    root=parent/'A'
    for arm in ('bare','reference','candidate'):
        p=root/arm
        p.mkdir(parents=True)
        for name in ('backend','frontend'):
            for ext in ('.cases','.python'):
                (p/(name+ext)).write_text(arm)
        for name in ('backend','frontend','install-backend','install-frontend','verify-python','verify-python3'):
            (p/(name+'.out')).write_text(arm)
            (p/(name+'.status')).write_text('0\n')
            (p/(name+'.receipt')).write_text('child_exit=0\nreaped_descendants=0\nfully_drained=True\n')
        seal(p)
    confirm(root)
    for target in [plan,p/'frontend.cases',p/'backend.status',p/'backend.receipt',p/'frontend.python',p/'backend.out',p/'verified']:
        before=target.read_bytes()
        target.write_bytes((root/'reference/verified').read_bytes() if target.name=='verified' else b'9')
        try:confirm(root)
        except (AssertionError,ValueError):pass
        else:raise AssertionError('Changed receipt accepted')
        target.write_bytes(before)
        confirm(root)
    print("Seven changed evidence controls rejected, all original checks matched.")

