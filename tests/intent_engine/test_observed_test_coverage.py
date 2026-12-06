"""Last-run diagnostics distinguish observed calls from untested edits."""
import time

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from tests._pure_helpers import git, write
from tests.intent_engine._cli_fixture import last, main
from tests.intent_engine.test_session_finish import _pytest


def project(root, files):
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n')
    write(root, '.gitignore', '.flowguard/cache/\n__pycache__/\n')
    for name, text in files.items():
        write(root, name, text)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'previous project')


def test_uncalled_changes_are_reported_for_the_selected_tests(tmp_path):
    project(tmp_path, {
        'calc.py': 'def live(x): return x + 1\ndef uncalled(x): return x * 2\n',
        'tests/test_calc.py': '''\
from calc import live, uncalled

def test_live():
    assert live(2) == 4

def test_other():
    assert uncalled(2) == 6
''',
    })
    write(tmp_path, 'calc.py', 'def live(x): return x + 2\ndef uncalled(x): return x * 3\n')
    result = _pytest(tmp_path, '-k', 'test_live')
    assert result.returncode == 0, result.stdout + result.stderr
    block = [line for line in result.stdout.splitlines() if line.startswith('not compared:')]
    assert block == ['not compared: uncalled (calc.py:2) (changed, ran in 0 tests) -> run their tests or check these edits']
    saved = last(tmp_path)
    assert 'not compared: uncalled (calc.py:2)' in saved
    assert 'ran in 0 tests' in saved
    assert 'changed: live (calc.py:1)' in saved
    result = _pytest(tmp_path)
    assert result.returncode == 0
    assert 'ran in 0 tests' not in result.stdout


def test_real_pytest_separates_changed_coverage_from_unverified_agreement_and_unobserved_code(tmp_path):
    source = '''\
class Opaque:
    def __init__(self, value):
        self.value = value

async def awaited(value):
    return value + 1

async def only_created():
    return 1

def opaque_result(value):
    return Opaque(value + 1)

def opaque_argument(handle):
    return handle.value + 1

def buffered(value):
    return bytes([value + 1])

def native_binding(value):
    with open(__file__, encoding='utf-8') as source:
        return value + 1 if source.readline() else 0

# flowguard: same FEE ref
def reference(value):
    return value + 1

# flowguard: same FEE
def preview(value):
    return value + 1

def orphan_edit(value):
    return value + 1
'''
    project(tmp_path, {
        'policy.py': source,
        'unloaded.py': 'def unseen(): return 1\n',
        'tests/test_policy.py': '''\
import asyncio
import policy

def test_native():
    assert asyncio.run(policy.awaited(2)) == 4
    assert policy.opaque_result(2).value == 4
    assert policy.opaque_argument(policy.Opaque(2)) == 4
    assert policy.buffered(2) == bytes([4])
    assert policy.native_binding(2) == 4
    policy.only_created().close()

def test_repeat():
    assert asyncio.run(policy.awaited(2)) == 4
    assert policy.opaque_result(2).value == 4
''',
    })
    write(tmp_path, 'policy.py', source.replace('+ 1', '+ 2').replace('return 1\n', 'return 2\n'))
    write(tmp_path, 'unloaded.py', 'def unseen(): return 2\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    activity, = [line for line in result.stdout.splitlines() if line.startswith('not compared: ')]
    sections = activity.split(' | ')
    review, = [section for section in sections if section.endswith('(unverified agreements or checks)')]
    assert 'FEE' in review and 'policy.py:' in review
    zero, = [section for section in sections if section.endswith('(changed, ran in 0 tests)')]
    assert 'orphan_edit (policy.py:32)' in zero and 'only_created' not in zero and 'unseen' not in zero
    background, = [section for section in sections if section.startswith('5 functions ran in project tests')]
    assert sections.index(review) < sections.index(zero) < sections.index(background)
    assert activity.endswith('-> python -m flowguard show --last'), activity

    saved = cache.read_last(load_config(tmp_path))
    refused = {line['function']: signals.not_compared_details(line['detail']) for line in saved['lines'] if line['function']
               and line['kind'] == 'not compared'}
    for symbol in ('only_created', 'unseen'):
        detail, = [detail for key, detail in refused.items() if key.endswith(':' + symbol)]
        assert detail[0] == 'unknown'
    for symbol, count in (('awaited', 2), ('opaque_result', 2), ('opaque_argument', 1), ('buffered', 1), ('native_binding', 1)):
        detail, = [detail for key, detail in refused.items() if key.endswith(':' + symbol)]
        assert detail[:2] == ('project_tests', count)
    shown = last(tmp_path)
    assert shown.index('not compared: FEE') < shown.index('not compared: awaited')
    assert shown.index('not compared: orphan_edit') < shown.index('not compared: awaited')
    assert 'ran in 2 tests' in shown and 'ran in 1 test' in shown


def test_comparison_sample_cap_is_not_exact_ordinary_test_coverage(tmp_path):
    project(tmp_path, {
        'policy.py': 'def call(value): return bytes([value])\n',
        'tests/test_policy.py': '''\
from policy import call

def test_first():
    for value in range(20):
        assert call(value) == bytes([value + 1])

def test_after_sample_cap():
    assert call(20) == bytes([21])
''',
    })
    write(tmp_path, 'policy.py', 'def call(value): return bytes([value + 1])\n')
    result = _pytest(tmp_path)
    assert result.returncode == 0 and '2 passed' in result.stdout, result.stdout + result.stderr
    assert 'ran in project tests' not in result.stdout and 'ran in 0 tests' not in result.stdout
    saved = cache.read_last(load_config(tmp_path))
    line, = [line for line in saved['lines'] if line['function'] == 'policy:call']
    assert signals.not_compared_details(line['detail'])[:2] == ('unknown', None)


def test_calling_a_rebound_function_does_not_cover_the_original_edit(tmp_path):
    original = 'def original(value): return bytes([value])\n'
    alias = 'def replacement(value): return bytes([value + 2])\noriginal = replacement\n'
    project(tmp_path, {
        'policy.py': original + alias,
        'tests/test_policy.py': 'from policy import replacement\n'
                                'def test_actual(): assert replacement(2) == bytes([4])\n',
    })
    write(tmp_path, 'policy.py', original.replace('[value]', '[value + 1]') + alias)
    result = _pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'ran in project tests' not in result.stdout and 'ran in 0 tests' not in result.stdout
    saved = cache.read_last(load_config(tmp_path))
    line, = [line for line in saved['lines'] if line['function'] == 'policy:original']
    assert signals.not_compared_details(line['detail'])[:2] == ('unknown', None)
    assert 'policy:original' not in saved.get('function_tests', {})


def test_real_rule_grey_is_reviewed_for_full_or_touched_runs(tmp_path):
    original = '# flowguard: same LIMIT\ndef limit(days): return days <= 3\n'
    project(tmp_path, {
        'policy.py': original,
        'tests/test_plain.py': 'def test_plain(): assert 1 + 1 == 2\n',
        'tests/test_flowguard_intent.py': 'def test_flowguard_intent(request):\n'
                                          '    from flowguard.intent.plugin import sentinel\n'
                                          '    sentinel(request.config)\n',
        'tests/intent/limit.py': '''\
from flowguard.intent import rule, row

@rule('LIMIT_RULE', decides='limit', fields={'days': int}, anchor='LIMIT', source='assumed: a sample threshold')
def LIMIT_RULE(days):
    return days <= 3

LIMIT_RULE.rows(row(days=4, expect=False, why='the next day is refused'))
''',
    })

    def run(*options):
        result = _pytest(tmp_path, *options)
        assert result.returncode == 0, result.stdout + result.stderr
        return [line for line in result.stdout.splitlines()
                if '(unverified agreements or checks)' in line and 'LIMIT_RULE' in line]

    complete, = run()
    assert 'limit.py:' in complete
    assert not run('-k', 'LIMIT_RULE')
    write(tmp_path, 'policy.py', original.replace('<= 3', '< 4'))
    touched, = run('-k', 'LIMIT_RULE')
    assert 'limit.py:' in touched


def test_full_last_run_lists_tests_where_a_refused_method_ran(tmp_path, capsys):
    original = '''\
class Store:
    # flowguard: same ACTIVE
    def active(self):
        return 2
'''
    project(tmp_path, {
        'jobs.py': original,
        'tests/test_jobs.py': 'from jobs import Store\ndef test_jobs(): assert Store().active() == 3\n',
    })
    write(tmp_path, 'jobs.py', original.replace('return 2', 'return 3'))
    result = _pytest(tmp_path)
    assert result.returncode == 0
    assert 'test_jobs.py::test_jobs' not in last(tmp_path)
    assert main(['show', '--last', '--full'], cwd=tmp_path) == 0
    full = capsys.readouterr().out
    assert 'ran in 1 test: tests/test_jobs.py::test_jobs' in full
    assert 'FlowGuard did not read its assertions' in full


def test_show_same_lists_current_copy_refusals_and_clears_after_comparison(tmp_path, capsys):
    ref = '# flowguard: same LABEL ref\ndef words(text):\n    return text.strip()\n'
    copy = '# flowguard: same LABEL\ndef preview(text):\n    return text.strip()\n'
    project(tmp_path, {
        'labels.py': ref + '\n' + copy,
        'tests/test_labels.py': 'from labels import words, preview\ndef test_both():\n'
                               '    assert words(" hi ") == preview(" hi ") == "hi"\n',
    })
    edited = 'def decorate(text):\n    try:\n        return text.strip()\n    except AttributeError:\n        raise\n\n'
    write(tmp_path, 'labels.py', edited + ref + '\n' + copy.replace('text.strip()', 'decorate(text)'))
    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert 'copies not compared in the last run:' in output
    assert 'labels.py:' in output and 'preview' in output and 'holds a try statement' in output

    cfg = load_config(tmp_path)
    with cache.task_writer(cfg) as connection:
        cache.stamp_start(connection, cache.PARTIAL, time.time(), 'pytest', ())
    saved = last(tmp_path).splitlines()
    receipts = [line for line in saved if 'did not report' in line or 'last run:' in line]
    assert len(receipts) == 2 and 'did not report' in receipts[0], saved
    assert 'last run: pytest at ' in receipts[1]
    assert any('holds a try statement' in line for line in saved)
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert capsys.readouterr().out == output

    write(tmp_path, 'labels.py', ref + '\n' + copy.replace('text.strip()', 'text.strip(" ")'))
    assert _pytest(tmp_path, '-k', 'test_both').returncode == 0
    saved = last(tmp_path)
    assert 'last run: partial pytest at ' in saved and 'did not report' not in saved
    assert 'holds a try statement' in saved
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out

    assert _pytest(tmp_path).returncode == 0
    assert main(['show', 'LABEL'], cwd=tmp_path) == 0
    assert 'copies not compared in the last run:' not in capsys.readouterr().out
