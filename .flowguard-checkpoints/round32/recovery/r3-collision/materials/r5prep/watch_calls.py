"""External coverage for candidate names. Counts entries and immediate callers, not durations."""
from pathlib import Path
import sys,json,collections
sys.path.insert(0,str(Path(__file__).parent))
import review
sys.path.pop(0)
sys.path.insert(0,str(Path.cwd()))
files={k:v for k,(_,v) in review.WATCH.items()}
files.update(static_check='flowguard/intent/flow.py',check_flow='flowguard/intent/flow.py',
             _legacy_agents='flowguard/intent/cli.py',_migration_entries='flowguard/intent/ledger.py',
             _member_migrations='flowguard/intent/ledger.py',_resolve_peer='flowguard/map/discover.py',
             analyze_paths='flowguard/intent/flow_paths.py',read_runs='flowguard/intent/cache.py',
             _retire_states='flowguard/map/requests.py',catalog_changes='flowguard/intent/sources.py')
calls={k:collections.Counter() for k in files}
names=set(files)
root=Path.cwd()
mon=sys.monitoring;tool=mon.COVERAGE_ID
mon.use_tool_id(tool,'entry counts')
def entry(code,offset):
    q=code.co_qualname
    if q not in names:return mon.DISABLE
    path=Path(code.co_filename)
    if q=='_resolve' and path==root/files['_resolve_peer']:q='_resolve_peer'
    if path!=root/files[q]:return mon.DISABLE
    f=sys._getframe(1)
    if f.f_code is code:f=f.f_back
    p=Path(f.f_code.co_filename)
    src=str(p.relative_to(root)) if p.is_relative_to(root) else '[host]'
    calls[q][src]+=1
mon.register_callback(tool,mon.events.PY_START,entry)
mon.set_events(tool,mon.events.PY_START)
try:
    import pytest
    status=pytest.main(sys.argv[2:])
finally:
    mon.set_events(tool,0);mon.free_tool_id(tool)
    Path(sys.argv[1]).write_text(json.dumps(calls,sort_keys=True,indent=1)+'\n')
raise SystemExit(status)
