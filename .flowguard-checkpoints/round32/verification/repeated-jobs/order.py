from pathlib import Path
from hashlib import sha256
import json, subprocess, sys

worker=Path(sys.argv[1])/'flowguard/adapters/vitest/sealed.mjs'
assert sha256(worker.read_bytes()).hexdigest()==json.loads(Path('measured.json').read_bytes())['sealed']
jobs=[dict(source='function first(input) {return Object.keys(input)[0]}',fn='first',args=[entry])
      for entry in ({'south':2,'north':1},{'north':1,'south':2})]
assert len({json.dumps(job,sort_keys=True) for job in jobs})==1
assert len({json.dumps(job) for job in jobs})==2
run=subprocess.run(['node',str(worker)],input=json.dumps(jobs),capture_output=True,text=True,check=True)
answers=json.loads(run.stdout)
assert answers==[{'value':'south'},{'value':'north'}],answers
print('Two distinct results from the real worker. Sorted input keys would lose one.')
