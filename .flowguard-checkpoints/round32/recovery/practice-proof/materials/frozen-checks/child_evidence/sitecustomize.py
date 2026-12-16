"""External test observer used only for the special demonstration copies, never installed."""
import atexit
from pathlib import Path
import os
import json
import sys

def note_exit():
    dest=os.environ.get('OBSERVED_PYTHON')
    if not dest:
        return
    module=sys.modules.get('flowguard')
    target=str(Path(module.__file__).resolve()) if module is not None else None
    command=getattr(sys,'orig_argv',[])
    role='static' if command[1:]==['-m','flowguard','check','--static'] else 'probe' if any('import flowguard' in c or 'find_spec("flowguard")' in c for c in command) else 'other'
    row=dict(prefix=sys.prefix,executable=str(Path(sys.executable).absolute()),module=target,role=role)
    with Path(dest).open("a",encoding="utf-8") as writer:
        writer.write(json.dumps(row)+'\n')

atexit.register(note_exit)

