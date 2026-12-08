"""The observation and replay costs follow changed source, with fresh test contexts."""

import json

import pytest

from flowguard.intent.runtime import Runtime
from tests.intent_engine.test_hook_source import _git
from tests.intent_engine.test_plugin import run


def project(root, source, tests):
    (root / 'app').mkdir()
    (root / 'app/__init__.py').touch()
    (root / 'app/model.py').write_text(source)
    (root / 'test_model.py').write_text('from app import model\n\n' + tests)
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath=["."]\n')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n')
    (root / 'conftest.py').write_text('''import ast
import json
from pathlib import Path
from flowguard.intent import runtime, sites

counts = {"compiles": [], "hooks": [], "model_scopes": 0}
compile_hook, intercept, scope = sites._recompile, sites.intercepted, runtime._scope

def traced_compile(function, *args, **kwargs):
    if function.__module__ == "app.model":
        counts["compiles"].append(function.__qualname__)
    return compile_hook(function, *args, **kwargs)

def traced_intercept(function, *args, **kwargs):
    if function.__module__ == "app.model":
        counts["hooks"].append(function.__qualname__)
    return intercept(function, *args, **kwargs)

def traced_scope(tree, *args, **kwargs):
    if any(isinstance(node, ast.FunctionDef) and node.name == "f0" for node in tree.body):
        counts["model_scopes"] += 1
    return scope(tree, *args, **kwargs)

sites._recompile, sites.intercepted, runtime._scope = traced_compile, traced_intercept, traced_scope

def pytest_sessionfinish(session):
    Path("counts.json").write_text(json.dumps(counts))
''')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'baseline')
    return root / 'app/model.py'


@pytest.mark.parametrize('changed_answers', [0, 10])
def test_observation_compiles_each_point_and_seals_each_source_version_once(tmp_path, changed_answers):
    # Each function is an agreement of its own (`same F<i>`): 7.0 observes and compares agreements only.
    functions, tests = 24, 12
    baseline = ''.join(f'# flowguard: same F{i}\ndef f{i}(x):\n    return x + {i}\n' for i in range(functions))
    suite = 'import pytest\n\n@pytest.mark.parametrize("x", range(%d))\ndef test_values(x):\n' % tests
    suite += ''.join(f'    assert model.f{i}(x) == x + {i + (i < changed_answers)}\n' for i in range(functions))
    path = project(tmp_path, baseline, suite)
    path.write_text(''.join(f'# flowguard: same F{i}\ndef f{i}(x):\n    return x + {i} + {int(i < changed_answers)}\n'
                            for i in range(functions)))
    result = run(tmp_path)
    assert result.returncode == 0 and f'{tests} passed' in result.stdout, result.stdout + result.stderr
    block = next(line for line in result.stdout.splitlines() if line.startswith('FlowGuard '))
    assert (f'{changed_answers} changed' in block) == bool(changed_answers), result.stdout
    counts = json.loads((tmp_path / 'counts.json').read_text())
    assert sorted(counts['compiles']) == sorted(f'f{i}' for i in range(functions)), counts
    assert counts['model_scopes'] == 2, counts


def test_only_anchored_methods_are_hooked(tmp_path):
    baseline = 'class Container:\n' + ''.join(f'    def m{i}(self): return {i}\n' for i in range(20))
    baseline += '    # flowguard: same MEASURE\n    def measure(self, x): return x + 1\n'
    suite = 'def test_values():\n    assert model.Container().m0() == 0\n    assert model.Container().measure(0) == 1\n'
    path = project(tmp_path, baseline, suite)
    path.write_text(baseline.replace('return ', 'return 0 + '))
    result = run(tmp_path)
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    counts = json.loads((tmp_path / 'counts.json').read_text())
    assert counts['hooks'] == ['Container.measure'], counts
    # The marked method keeps its own refusal; the twenty edited methods without an agreement are no points (7.0):
    # no `a method or nested function` line, nothing named.
    block = result.stdout.splitlines()
    block = block[next(at for at, line in enumerate(block) if line.startswith('FlowGuard ')) + 1:]
    assert block == ['not compared: Container.measure (model.py:23) (a method: its receiver is not JSON data) '
                     '-> not a failure'], result.stdout
    assert 'a method or nested function' not in result.stdout, result.stdout


def test_repeated_replays_get_fresh_literals_and_distinguish_source_versions(tmp_path):
    runtime = Runtime(tmp_path, previous={})
    file, module = 'app/model.py', 'app.model'
    source = '''VALUES = [0]
def count():
    VALUES[0] += 1
    return VALUES[0]
'''
    for text, value in [(source, 1), (source.replace('[0]\ndef', '[5]\ndef'), 6), (source, 1)]:
        for historical in (True, False):
            assert runtime.evaluate_sealed(file, module, text, 'count', [], {}, historical=historical) == \
                {'status': 'ok', 'value': value}
