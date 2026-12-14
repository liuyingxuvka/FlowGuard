from tests.intent_engine.test_not_heavier import reference_project, sequence, test_pytest_reads_and_cache_growth_stay_within_reference as gate,BASELINE
import tempfile,pathlib,sys
from flowguard.intent import cache
from flowguard.intent.config import load_config
import json
with tempfile.TemporaryDirectory() as n:
 p=pathlib.Path(n)
 d=reference_project(p,'intent')
 results=sequence(d,p,'intent')
 for step in ('pytest warm','pytest cold'):
  for stats in (BASELINE['intent'][step],results[step]):
   print(sys.version_info.minor,step,stats['project_reads'],stats['receipts']['last_lines'],stats.get('files',{}).get('project',{}))
 obj=cache.read_last(load_config(d))
 print('Last payload',list(obj.keys()),obj.get('untested_edits'))
 print('compact',len(json.dumps(obj,separators=(',',':'),ensure_ascii=False).encode()))
 gate(results,p)
 print('PASS')
