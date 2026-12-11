import json
import os
from pathlib import Path
import subprocess

root = Path('fixture').resolve()
cases = {
    'full': ('fees.test.mjs',),
    'named': ('fees.test.mjs', '-t', '01 fixture passes'),
    'no-name': ('fees.test.mjs', '-t', 'no case matches'),
    'no-file': ('nothing-matching.test.mjs',),
    'bail': ('fees.test.mjs', '--bail=1'),
    'broken-import': ('broken.test.mjs',),
}
runs = {}
for name, args in cases.items():
    out = root.parent / (name + '.jsonl')
    run = subprocess.run(['node', './node_modules/vitest/vitest.mjs', 'run', *args],
                         cwd=root, capture_output=True, text=True, check=False,
                         env=dict(os.environ, FG32_VITEST_OUTCOMES=str(out)))
    events = [json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()]
    runs[name] = dict(exit=run.returncode, events=events)
    assert events[0]['type'] == 'start' and events[-1]['type'] == 'end', (name, events)
    if name != 'no-file':
        assert events[1]['type'] == 'global-setup', (name, events)

assert runs['named']['exit'] == 0
assert runs['full']['exit'] == runs['bail']['exit'] == runs['broken-import']['exit'] == 1
assert runs['no-file']['exit'] != 0
assert [event['type'] for event in runs['no-file']['events']] == ['start', 'end']
assert runs['no-file']['events'][0]['files'] == []
assert runs['no-name']['events'][0]['files'] == ['fees.test.mjs']
assert runs['broken-import']['events'][-1]['modules'][0]['cases'] == []
assert runs['broken-import']['events'][-1]['modules'][0]['errors'] > 0
assert runs['bail']['events'][-1]['reason'] == 'interrupted'
Path('outcomes.json').write_text(json.dumps(runs, indent=2, sort_keys=True) + '\n', encoding='utf-8')
print(f'{len(runs)} native Vitest controls verified')
