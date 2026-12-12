from pathlib import Path
import json
import os
import subprocess
import sys

root = Path(sys.argv[1])
HOOK = """import json
from pathlib import Path
import traceback

import flowguard

PACKAGE = Path(flowguard.__file__).resolve().parent

def append(record):
    with Path('events.jsonl').open('a', encoding='utf-8') as file:
        file.write(json.dumps(record) + '\\n')

def pytest_internalerror(excrepr, excinfo):
    frame = traceback.extract_tb(excinfo.value.__traceback__)[-1]
    append({'event': 'internalerror', 'package_origin': Path(frame.filename).resolve().is_relative_to(PACKAGE),
            'error': type(excinfo.value).__name__, 'frame_file': Path(frame.filename).name})

def pytest_sessionfinish(session, exitstatus):
    append({'event': 'sessionfinish', 'exit': int(exitstatus)})
"""
FAIL_PACKAGE = "    from flowguard.intent.signals import title\n    title([object()], baseline=None, kind='HEAD', seconds=0)\n"
FAIL_PROJECT = "    raise RuntimeError('synthetic project hook error')\n"
scenarios = (
    ('collection-package', 'def pytest_collection_modifyitems(items):\n', FAIL_PACKAGE, True, True),
    ('collection-project', 'def pytest_collection_modifyitems(items):\n', FAIL_PROJECT, False, True),
    ('before-finish-package', 'def pytest_sessionstart(session):\n', FAIL_PACKAGE, True, False),
    ('before-finish-project', 'def pytest_sessionstart(session):\n', FAIL_PROJECT, False, False),
)
summary = {}
for label, trigger, failure, package, finish in scenarios:
    case = root / label
    case.mkdir()
    (case / 'tests').mkdir()
    (case / 'tests/test_case.py').write_text('def test_normal(): pass\n')
    (case / 'conftest.py').write_text(HOOK + '\n' + trigger + failure)
    (case / 'pyproject.toml').write_text('[tool.pytest.ini_options]\ntestpaths=["tests"]\n')
    command = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'flowguard.intent.plugin'],
        cwd=case, capture_output=True, env={**os.environ, 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}, check=False)
    (case/'native.log').write_bytes(command.stdout + command.stderr)
    events = [json.loads(row) for row in (case/'events.jsonl').read_text().splitlines()]
    assert command.returncode == 3 and 'INTERNALERROR' in (command.stdout + command.stderr).decode()
    assert events[0]['event'] == 'internalerror' and events[0]['package_origin'] is package
    assert events[1:] == ([{'event': 'sessionfinish', 'exit': 3}] if finish else []), events
    summary[label] = {'native_exit': command.returncode, 'events': events}
(root/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
print(f'{len(summary)} native INTERNALERROR sequences passed')
