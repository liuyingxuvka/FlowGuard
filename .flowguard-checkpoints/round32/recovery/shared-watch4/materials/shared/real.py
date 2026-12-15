import sys, tempfile, traceback
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from tests.intent_engine.test_shared_observer import test_handler_reach_keeps_the_other_tools_actual_events as t
failed=0
for scope in ('global','local'):
    for event in ('PY_START','PY_RETURN','PY_RESUME','INSTRUCTION','LINE','late','temporary','dynamic'):
        with tempfile.TemporaryDirectory() as temp:
            try:t(Path(temp),scope,event)
            except Exception as e:
                failed+=1
                print(scope,event,type(e).__name__,traceback.extract_tb(e.__traceback__)[-1].line)
print(f'{16-failed} passed, {failed} failed')
raise SystemExit(int(bool(failed)))
