"""FlowGuard 4.2.1 reads a project that has the two new files, .flowguard/rules.toml and .flowguard/known.toml,
without a red line (design 6.2): it reads neither file, and 4.3 adds no `[tool.flowguard]` key it would refuse."""
import ast
import io
import os
from pathlib import Path
import re
import site
import subprocess
import sys
import tarfile
import textwrap

ROOT = Path(__file__).resolve().parents[2]
RELEASE = 'ec55562d'             # the 4.2.1 release commit (CI checks out the whole history)


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, timeout=120).stdout


def _release_421(target):
    """The `flowguard` package of the 4.2.1 commit, unpacked into `target`."""
    with tarfile.open(fileobj=io.BytesIO(_git(ROOT, 'archive', '--format=tar', RELEASE, 'flowguard'))) as archive:
        archive.extractall(target, filter='data')
    assert (target / 'flowguard/__init__.py').read_text(encoding='utf-8').count('__version__ = "4.2.1"') == 1
    return target


def _run_421(release, project, code):
    """Run archived 4.2.1 code with its own pytest registration.

    `-I -S` isolates Python startup. Adding site-packages for dependencies still exposes installed pytest
    entry points, so disable their autoload. The archived init enables its plugin explicitly in addopts.
    `-X utf8` preserves the old red lines on Windows.
    """
    paths = [str(release), *site.getsitepackages()]
    boot = f'import sys; sys.path[:0] = {paths!r}; import flowguard; assert flowguard.__version__ == "4.2.1"; ' + code
    environment = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    return subprocess.run([sys.executable, '-I', '-S', '-X', 'utf8', '-c', boot], cwd=project, capture_output=True,
                          env=environment, text=True, encoding='utf-8', timeout=600)


FILES = {
    '.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n',
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    'shop/__init__.py': '',
    'shop/fees.py': '''
        WEEKS = 52


        def fee(days):
            return days * 2
    ''',
    'tests/test_fees.py': '''
        from shop.fees import fee


        def test_fee():
            assert fee(2) == 4
    ''',
}

CATALOG = {
    '.flowguard/rules.toml': '''
        [rule.fees]
        text = "A fee is two per day."
        source = 'R1 "Two per day."'
    ''',
    '.flowguard/known.toml': '''
        [known.weeks]
        sites = ["shop/fees.py:WEEKS"]
        why = "52 is not every ISO year's week count"
        act = "ask"
        ask = "Should a year have 53 weeks when ISO says so?"

        [known.broken]
        act = "later"
    ''',
}


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')


RED = re.compile(r'^(red|\u7ea2)', re.M)       # a red line as 4.3 and as 4.2.1 print it (4.2.1: U+7EA2, then a colon)


def test_flowguard_421_checks_a_project_with_rules_toml_and_known_toml_without_red(tmp_path):
    release = _release_421(tmp_path / 'release')
    project = tmp_path / 'project'
    _write(project, FILES)
    _git(project, 'init', '-q', '-b', 'main')
    initialized = _run_421(release, project, 'from flowguard.intent.cli import main; sys.exit(main(["init"]))')
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    _write(project, CATALOG)        # a valid rule and entry, and one 4.3 refuses: 4.2.1 reads neither file
    _git(project, 'add', '.')
    _git(project, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'baseline')
    (project / 'shop/fees.py').write_text('WEEKS = 52\n\n\ndef fee(days):\n    return 2 * days\n', encoding='utf-8')
    static = _run_421(release, project, 'from flowguard.intent.cli import main; sys.exit(main(["check", "--static"]))')
    assert static.returncode == 0 and not RED.search(static.stdout + static.stderr), static.stdout + static.stderr
    tests = _run_421(release, project, 'import pytest; sys.exit(pytest.main(["-q", "-p", "no:cacheprovider"]))')
    assert tests.returncode == 0 and '2 passed' in tests.stdout, tests.stdout + tests.stderr
    assert not RED.search(tests.stdout), tests.stdout


def test_the_red_pattern_matches_the_red_line_421_prints(tmp_path):
    """The check above can fail: a pair this change breaks is a red line under 4.2.1, and the pattern finds it."""
    release = _release_421(tmp_path / 'release')
    project = tmp_path / 'project'
    order = 'class Order:\n    total = 0\n    tax = 0\n\n\n# flowguard: owner Order.total with=Order.tax\n' \
            'def set_total(order):\n    order.total = 1\n    order.tax = 2\n'
    _write(project, {**FILES, 'shop/order.py': order})
    _git(project, 'init', '-q', '-b', 'main')
    assert _run_421(release, project, 'from flowguard.intent.cli import main; sys.exit(main(["init"]))').returncode == 0
    _write(project, CATALOG)
    _git(project, 'add', '.')
    _git(project, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'baseline')
    (project / 'shop/order.py').write_text(order + '\n\ndef only_total(order):\n    order.total = 3\n', encoding='utf-8')
    static = _run_421(release, project, 'from flowguard.intent.cli import main; sys.exit(main(["check", "--static"]))')
    assert static.returncode == 1 and RED.search(static.stdout + static.stderr), static.stdout + static.stderr


def _allowed(text):
    """The `[tool.flowguard]` keys `load_config` accepts, read from its source."""
    match = re.search(r"allowed = (\{[^}]*\})", text)
    return ast.literal_eval(match[1])


def test_flowguard_43_adds_no_configuration_key_that_421_refuses():
    from flowguard.intent.config import load_config
    from flowguard.structure.store import FLOWGUARD_KEYS
    old = _git(ROOT, 'show', f'{RELEASE}:flowguard/intent/config.py').decode('utf-8')
    now = (ROOT / 'flowguard/intent/config.py').read_text(encoding='utf-8')
    # 5.1 keeps the keys load_config accepts in the table of their TOML types, store.FLOWGUARD_KEYS
    assert 'allowed = set(FLOWGUARD_KEYS)' in now and load_config.__module__ == 'flowguard.intent.config'
    legacy = _allowed(old)
    assert legacy == {'roots', 'intent', 'exclude', 'authority_docs', 'screen_lines', 'check_lines',
                      'skip_policy', 'ledger', 'propagate', 'archives'}
    assert set(FLOWGUARD_KEYS) == legacy - {'check_lines'}
