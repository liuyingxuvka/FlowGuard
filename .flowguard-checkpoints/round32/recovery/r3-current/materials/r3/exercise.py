from pathlib import Path
import sys, tempfile
sys.path.insert(0,str(Path.cwd()))
import pytest
from tests.intent_engine.test_cache_connection_lifecycle import test_deferred_read_closes_real_connection_on_return_and_query_error as case
failed=0
for mode in ('current','absent','7.x','null','empty','list','incomplete'):
    for malformed in (False,True):
        with tempfile.TemporaryDirectory() as d,pytest.MonkeyPatch.context() as mp:
            try:case(Path(d),mp,malformed,mode)
            except Exception as error:
                print(mode,malformed,type(error).__name__)
                failed+=1
print(14-failed,'passed',failed,'failed')
raise SystemExit(int(bool(failed)))
