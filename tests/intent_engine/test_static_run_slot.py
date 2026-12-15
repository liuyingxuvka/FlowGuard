"""A standalone static check leaves the last full test run visible."""
from tests.intent_engine._cli_fixture import report_slot
from flowguard import __version__
from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from tests.intent_engine._cli_fixture import block, last
from tests.intent_engine.test_default_runtime_signals import _project, _run
from tests.intent_engine.test_last_run import RED, _slot
from tests.intent_engine.test_static_check import _static


def test_static_run_keeps_pytest_red_until_a_new_pytest_run_covers_it(tmp_path, capsys):
    source = _project(tmp_path, '''
        # flowguard: same FEE ref
        def fee(amount: int) -> int:
            return amount + 1

        # flowguard: same FEE
        def preview(amount: int) -> int:
            return amount + 1
    ''', '''
        from policy import fee, preview

        def test_fees():
            assert fee(10) > 0 and preview(10) > 0
    ''')
    assert cli.main(['--root', str(tmp_path), 'new-task']) == 0
    capsys.readouterr()
    original = source.read_text(encoding='utf-8')
    before, _, final = original.rpartition('amount + 1')
    source.write_text(before + 'amount + 2' + final, encoding='utf-8')
    rejected = _run(tmp_path)
    title, *findings = block(rejected)
    assert rejected.returncode == 1 and '1 passed' in rejected.stdout and '1 red' in title, rejected.stdout
    red, = [found for found in findings if found.startswith('red: same FEE')]

    status, static_out = _static(tmp_path)
    assert status == 0 and '0 red' in static_out, static_out
    shown = last(tmp_path).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: check --static at '), shown
    # the static run does not compare the FEE copies (they take a parameter): it names them, then its time line
    assert shown[2:5] == ['not checked in this run: same FEE (policy.py:6) -> check the other copies by hand',
                          '    at policy.py:6', '    finding same:FEE'] and shown[5].startswith('time: '), shown
    assert shown[6].startswith(f'FlowGuard {__version__} last run: pytest at '), shown
    assert shown[7:10] == ['pytest: exit 1 (FlowGuard red; 0 tests failed)', title, red], shown
    cfg = load_config(tmp_path)
    assert cli.screen(cfg) == 0
    assert '1 red in the last run of pytest: python -m flowguard show --last' in capsys.readouterr().out

    source.write_text(original, encoding='utf-8')
    covered = _run(tmp_path)
    assert covered.returncode == 0, covered.stdout + covered.stderr
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['repo']
    shown = last(tmp_path).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: pytest at '), shown
    assert shown[1:3] == ['pytest: exit 0, 0 failed', block(covered)[0]], shown
    assert not any('check --static at' in line or 'red: same FEE' in line for line in shown), shown


def test_static_run_keeps_the_pytest_comparison(tmp_path, capsys):
    source = _project(tmp_path, '# flowguard: same FEE\ndef fee(amount): return amount + 1\n', '''
        from policy import fee

        def test_fee():
            assert fee(10) > 0
    ''')
    assert cli.main(['--root', str(tmp_path), 'new-task']) == 0
    capsys.readouterr()
    source.write_text('# flowguard: same FEE\ndef fee(amount): return amount + 2\n', encoding='utf-8')
    observed = _run(tmp_path)
    title, *findings = block(observed)
    changed, = [found for found in findings if found.startswith('changed: fee')]
    assert observed.returncode == 0 and '(amount=10) was 11, now 12' in changed, observed.stdout
    assert _static(tmp_path)[0] == 0
    shown = last(tmp_path).splitlines()
    assert shown[2].startswith('time: ') and shown[3].startswith(f'FlowGuard {__version__} last run: pytest at '), shown
    assert shown[4:7] == ['pytest: exit 0, 0 failed', title, changed], shown


def test_static_only_run_has_the_same_full_view(tmp_path):
    _project(tmp_path, 'def fee(amount): return amount + 1\n', 'def test_fee(): pass\n')
    status, checked = _static(tmp_path)
    assert status == 0 and '0 red' in checked, checked
    cfg = load_config(tmp_path)
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['static']
    assert report_slot(cfg) is None
    assert report_slot(cfg, 'static')['run'] == 'check --static'
    heading, title, timed, recorded = last(tmp_path).splitlines()
    assert timed.startswith('time: agreement coverage '), timed
    assert recorded.startswith("task start recorded now at HEAD ")
    assert heading.startswith(f'FlowGuard {__version__} last run: check --static at '), heading
    assert title == checked.strip(), checked


def test_brief_counts_the_same_finding_once_across_visible_slots(tmp_path, capsys):
    cfg = load_config(tmp_path)
    other = (RED[0], RED[1], 'web/src/c.ts:over', *RED[3:])
    cache.keep_last(cfg, _slot('repo', 10.0, [RED, other], run='pytest'))
    cache.keep_last(cfg, _slot('static', 20.0, [RED], run='check --static'))
    assert cli.screen(cfg) == 0
    brief = capsys.readouterr().out
    assert '2 red in the last runs of check --static and pytest: python -m flowguard show --last' in brief, brief
