from pathlib import Path
import sys,tempfile
sys.path.insert(0,str(Path.cwd()))
from tests.intent_engine.test_shared_observer import test_instruction_conflict_stays_local_and_preserves_disjoint_reach as case
with tempfile.TemporaryDirectory() as d:
    case(Path(d))
print("ok")
