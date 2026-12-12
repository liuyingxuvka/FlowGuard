from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
import time

source, vitest, work = map(Path, sys.argv[1:4])
work.mkdir()
project = work / 'project'
project.mkdir()
(project / 'node_modules').mkdir()
(project / 'node_modules/vitest').symlink_to(vitest, target_is_directory=True)
(project / 'tests').mkdir()
(project / 'src').mkdir()
(project / 'src/fee.js').write_text('// flowguard: same AMOUNT ref\nexport function fee(x) { return x + 1; }\n')
(project / 'package.json').write_text(json.dumps({'name': 'package-receipt-overlap', 'version': '1.0.0', 'private': True,
    'type': 'module', 'scripts': {'test': 'vitest run'}, 'devDependencies': {'vitest': '4.1.11'}}))
(project / '.gitignore').write_text('node_modules/\n.flowguard/cache/\n.vite-cache/\n')
case = '''import { test, expect } from 'vitest'
import { fee } from '../src/fee.js'
import { existsSync, watch, writeFileSync } from 'node:fs'
import { dirname, basename } from 'node:path'

test('a native case for ${NAME}', async () => {
  const gate = process.env.FG_SYNTHETIC_GATE;
  if (gate) {
    writeFileSync(`${gate}.ready`, 'ready');
    await new Promise((resolve) => {
      const finish = () => { watcher.close(); resolve(); };
      const watcher = watch(dirname(gate), (_event, name) => {
        if (name === basename(gate) && existsSync(gate)) finish();
      });
      if (existsSync(gate)) finish();
    });
  }
  expect(fee(1)).toBe(2);
}, 120000)
'''
for name in ('older', 'newer'):
    (project / f'tests/{name}.test.mjs').write_text(case.replace('${NAME}', name))
env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(source), PYTHONNOUSERSITE='1',
           FLOWGUARD_PYTHON=sys.executable, TMPDIR=str(work), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
           GIT_AUTHOR_NAME='Synthetic', GIT_AUTHOR_EMAIL='synthetic@example.invalid',
           GIT_COMMITTER_NAME='Synthetic', GIT_COMMITTER_EMAIL='synthetic@example.invalid')


def command(*args):
    result = subprocess.run(args, cwd=project, env=env, text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result.stdout


command('git', 'init', '-q')
command(sys.executable, '-m', 'flowguard', 'init')
(project / 'vitest.config.mjs').write_text('''import { defineConfig } from 'vitest/config'
import flowguard from './flowguard.vitest.mjs'
export default defineConfig({ cacheDir: './.vite-cache', plugins: [flowguard()], test: { maxWorkers: 2 } });
''')
command('git', 'add', '-A')
command('git', 'commit', '-qm', 'Seed ordinary test overlap controls')
command(sys.executable, '-m', 'flowguard', 'new-task')
owner = command(sys.executable, '-c', 'import flowguard; print(flowguard.__file__)').strip()
assert Path(owner).is_relative_to(source), (owner, source)
runner = ('node', './node_modules/vitest/vitest.mjs', 'run', '--reporter=json')
seed = json.loads(command(*runner))
assert seed['success']


def metadata():
    database = (project / '.flowguard/cache/task.sqlite').resolve()
    with sqlite3.connect(f'{database.as_uri()}?mode=ro', uri=True) as con:
        raw = dict(con.execute("SELECT k,v FROM meta WHERE k = 'vitest_leases' OR k LIKE 'last_lines:vitest%'"))
    leases = json.loads(raw.pop('vitest_leases', '[]'))
    return leases, raw


def ready(process, marker):
    for _ in range(1200):
        if marker.is_file():
            return
        assert process.poll() is None, 'Vitest exited before the synchronization marker'
        time.sleep(0.1)
    raise AssertionError('Vitest did not reach its explicit synchronization marker')


def start(name):
    gate = work / f'{name}.release'
    output = work / f'{name}.stdout'
    error = work / f'{name}.stderr'
    with output.open('w') as stdout, error.open('w') as stderr:
        process = subprocess.Popen((*runner, f'tests/{name}.test.mjs'), cwd=project, env=dict(env, FG_SYNTHETIC_GATE=str(gate)),
                                   text=True, stdout=stdout, stderr=stderr)
    ready(process, gate.with_suffix(gate.suffix + '.ready'))
    return process, gate, output


def finish(state):
    process, gate, output = state
    gate.write_text('release')
    assert process.wait(timeout=90) == 0
    data = json.loads(output.read_text())
    assert data['success']
    assert data['numPassedTests'] == 1


seed_leases, complete = metadata()
assert not seed_leases and len(complete) == 1
old = start('older')
one, pending_one = metadata()
assert len(one) == 1
new = start('newer')
both, pending_both = metadata()
assert len(both) == 2 and one[0] in both
[second] = [lease for lease in both if lease != one[0]]
finish(new)
left, after_new = metadata()
assert len(left) == 1
finish(old)
empty, after_old = metadata()
assert not empty
summary = {
    'same_prepared_plan': one[0][0] == second[0],
    'after_newer_finishes_lease_for_older_stays': left == one,
    'after_newer_finishes_lease_for_newer_stays': left == [second],
    'after_both_finish_no_leases': not empty,
    'seed_complete_raw_preserved_after_newer': all(after_new.get(k) == v for k, v in complete.items()),
    'seed_complete_raw_preserved_after_both': all(after_old.get(k) == v for k, v in complete.items()),
    'partial_scopes_after_newer': [key for key in after_new if 'partial' in key],
    'partial_scopes_after_both': [key for key in after_old if 'partial' in key],
    'seed_slot_count': len(complete),
    'both_native_filtered_cases_passed': True,
}
assert summary['same_prepared_plan'] and summary['after_newer_finishes_lease_for_older_stays'], summary
assert summary['after_both_finish_no_leases'] and summary['both_native_filtered_cases_passed'], summary
assert summary['seed_complete_raw_preserved_after_newer'] and summary['seed_complete_raw_preserved_after_both'], summary
assert len(summary['partial_scopes_after_newer']) == len(summary['partial_scopes_after_both']) == 1, summary
for raw in after_old.values():
    assert not json.loads(raw).get('started'), summary
print(json.dumps(summary, indent=2))
