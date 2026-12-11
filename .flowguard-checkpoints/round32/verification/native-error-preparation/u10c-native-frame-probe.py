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
import pytest

PACKAGE = Path(flowguard.__file__).resolve().parent

def store(info, phase):
    if info is None:
        return
    frames = traceback.extract_tb(info.value.__traceback__)
    final = frames[-1]
    data = {
        'phase': phase,
        'last_is_package': Path(final.filename).resolve().is_relative_to(PACKAGE),
        'last_file': Path(final.filename).name,
        'last_function': final.name,
        'package_occurs': any(Path(frame.filename).resolve().is_relative_to(PACKAGE) for frame in frames),
        'exception': type(info.value).__name__,
    }
    with open('frames.jsonl', 'a', encoding='utf-8') as file:
        file.write(json.dumps(data) + '\\n')

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    yield
    store(call.excinfo, call.when)

@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    result = yield
    report = result.get_result()
    if report.failed:
        store(getattr(getattr(report, 'call', None), 'excinfo', None), 'collect')
"""
PKG = 'from flowguard.intent.signals import title\n'
USER_CODE = """
class ThisProject:
    @property
    def name(self):
        raise AssertionError('artificial project error')
"""
CALL_PACKAGE = "title([object()], baseline=None, kind='HEAD', seconds=0)"
CALL_USER = "title([ThisProject()], baseline=None, kind='HEAD', seconds=0)"
TESTS = {
    'call-package': (PKG + 'def test_example():\n    ' + CALL_PACKAGE + '\n', 1, 'call', True),
    'call-project': (PKG + USER_CODE + '\ndef test_example():\n    ' + CALL_USER + '\n', 1, 'call', False),
    'collect-package': (PKG + CALL_PACKAGE + '\n', 2, 'collect', True),
    'collect-project': (PKG + USER_CODE + '\n' + CALL_USER + '\n', 2, 'collect', False),
    'setup-package': (PKG + 'import pytest\n\n@pytest.fixture(autouse=True)\ndef prepare():\n    ' +
                      CALL_PACKAGE + '\n\ndef test_example():\n    pass\n', 1, 'setup', True),
}
summary = {}
for name, (body, status, phase, package) in TESTS.items():
    case = root / name
    case.mkdir()
    (case / 'tests').mkdir()
    (case / 'tests/test_case.py').write_text(body)
    (case / 'conftest.py').write_text(HOOK)
    (case / 'pyproject.toml').write_text('[tool.pytest.ini_options]\ntestpaths=["tests"]\n')
    cmd = [sys.executable, '-m', 'pytest', '-q', '-p', 'flowguard.intent.plugin']
    result = subprocess.run(cmd, cwd=case, capture_output=True, env={
        **os.environ, 'PYTHONNOUSERSITE': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
    }, check=False)
    (case / 'native.log').write_bytes(result.stdout + result.stderr)
    record = [json.loads(row) for row in (case/'frames.jsonl').read_text().splitlines()]
    assert result.returncode == status and len(record) == 1
    assert record[0]['phase'] == phase and record[0]['last_is_package'] == package and record[0]['package_occurs']
    summary[name] = {'exit': status, **record[0]}
(root/'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
print(f'{len(summary)} native traceback controls passed')
