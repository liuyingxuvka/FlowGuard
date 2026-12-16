from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from flowguard.intent import plugin
from flowguard.map.common import quiet_broken_pipe
import os,sys
from collections import defaultdict
import flowguard
assert Path(flowguard.__file__).resolve().is_relative_to(Path.cwd())
with TemporaryDirectory() as d:
    p = Path(d).resolve()
    paths=[p/'test_a.py',p/'test_b.py']
    for f in paths:f.write_text('def test_a(): pass\n')
    class Hooks:
        def __getattr__(self,name):return SimpleNamespace(get_hookimpls=lambda:[])
    config=SimpleNamespace(pluginmanager=SimpleNamespace(hook=Hooks()),getoption=lambda k,x:x)
    given=[(x,[]) for x in paths]
    obj=SimpleNamespace(config=config,_initial_parts=given)
    def collect():return plugin._check_collection_targets(obj,paths)
    assert collect()==[(p,[])], 'real selected set'
    with patch.object(os,'scandir',side_effect=PermissionError('read denied')) as denied:
        assert collect() is given
        denied.assert_called_once_with(p)
    (p/'test_extra.py').write_text('def test_more(): pass\n')
    assert collect() is given
    (p/'test_extra.py').unlink()
    assert collect()==[(p,[])]
def break_inside():
    raise BrokenPipeError('internal observation')
try: quiet_broken_pipe(break_inside)()
except BrokenPipeError as exc:assert str(exc)=='internal observation'
else:raise AssertionError('an internal error was lost')
print('normal=2 denied=1 extra_file=1 internal_failure=1')

