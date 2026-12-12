from pathlib import Path
import json
import os
import re
import subprocess
import sys
import tempfile


work = Path(sys.argv[1])
verification = work / 'r4-validation'
reference = work / 'reference-7.0.0/venv311/bin/python'
candidate = work / 'venv/bin/python'
starting_source = verification / 'starting-source'
fixture = Path(tempfile.mkdtemp(prefix='budget-', dir=verification))
config = fixture / 'pyproject.toml'
config.write_text('[tool.flowguard]\nscreen_lines = 30\n', encoding='utf-8')
(fixture / 'orders.py').write_text('\n'.join(
    f'# flowguard: sensor CASE_{index}\ndef case_{index}(days: int):\n    return days <= {index + 2}\n'
    for index in range(7)), encoding='utf-8')


def git(*args):
    subprocess.run(['git', '-C', str(fixture), *args], check=True, capture_output=True)


git('init', '-q', '-b', 'main')
git('config', 'user.name', 'Synthetic option control')
git('config', 'user.email', 'fixture@example.invalid')
git('add', 'pyproject.toml', 'orders.py')
git('commit', '-qm', 'Synthetic ordinary report baseline')


def run(interpreter, option, label, *, source=None):
    config.write_text('[tool.flowguard]\nscreen_lines = 30\n' + (f'check_lines = {option}\n' if option else ''),
                      encoding='utf-8')
    environment = {key: value for key, value in os.environ.items() if not key.startswith('FLOWGUARD_') and key != 'PYTHONPATH'}
    if source is not None:
        environment['PYTHONPATH'] = str(source)
        origin = subprocess.check_output([str(interpreter), '-c', 'import flowguard; print(flowguard.__file__)'],
                                         cwd=fixture, text=True, env=environment).strip()
        assert Path(origin).is_relative_to(source), origin
    result = subprocess.run([str(interpreter), '-m', 'flowguard', 'check', '--static'], cwd=fixture,
                            capture_output=True, text=True, env=environment)
    text = result.stdout + result.stderr
    (fixture / (label + '.out')).write_text(text, encoding='utf-8')
    matches = re.findall(r'^FlowGuard [^\n]+: (\d+) red\b', text, re.M)
    assert result.returncode == 1 and len(matches) == 1, text
    red = [line for line in text.splitlines() if line.startswith('red: ')]
    return {'shown': red, 'reported_reds': int(matches[0]), 'exit': result.returncode}


observed = {f'reference-{option or "default"}': run(reference, option, f'reference-{option or "default"}')
            for option in (None, 1, 20)}
assert observed['reference-default'] == observed['reference-1'] == observed['reference-20'], observed
assert observed['reference-default']['reported_reds'] == 7, observed
for option in (None, 1, 20):
    key = f'start-{option or "default"}'
    observed[key] = run(candidate, option, key, source=starting_source)
assert observed['start-default'] == observed['start-1'] == observed['start-20'], observed
observed['candidate-default'] = run(candidate, None, 'candidate-default')
assert observed['candidate-default'] == observed['start-default'], observed
assert observed['candidate-default']['reported_reds'] == 7, observed
shown = observed['candidate-default']['shown']
assert len(shown) == 6 and shown[-1].startswith('red: +2 more ('), observed
for option in (1, 20):
    key = f'candidate-{option}'
    observed[key] = run(candidate, option, key)
    assert observed[key]['reported_reds'] == 1 and len(observed[key]['shown']) == 1, observed
    assert 'unknown key check_lines was removed in 8.0' in observed[key]['shown'][0], observed
assert observed['candidate-1'] == observed['candidate-20'], observed
(verification / 'budget-observed.json').write_text(json.dumps(observed, indent=2) + '\n', encoding='utf-8')
print({label: (result['reported_reds'], len(result['shown'])) for label, result in observed.items()})
