"""The 4.3 interfaces: the last run's lines in the cache, `show --last`, `show rules` over
the catalog, the new finding fields and the session's comparison commit on the engine."""
from tests.intent_engine._cli_fixture import report_slot
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import re
from shutil import copyfile
import time

import pytest

from flowguard import __version__
from flowguard.intent import cache, cli, sources
from flowguard.intent.config import load_config
from flowguard.intent.engine import Engine
from flowguard.intent.health import Issue
from flowguard.intent.loader import load
from flowguard.intent.signals import Line
from flowguard.map import common
from tests.intent_engine.test_plugin import run
from tests.intent_engine import _cli_fixture
from tests.intent_engine.test_static_check import _commit, _git, _static, _write


def test_the_last_run_round_trips_through_the_cache_meta_and_is_none_before_any_run(tmp_path):
    cfg = load_config(tmp_path)
    assert report_slot(cfg) is None                     # no cache at all
    cfg.cache.mkdir(parents=True)
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, 'task_baseline', json.dumps({'commit': '0' * 40}))
    assert report_slot(cfg) is None                     # a cache without the key
    payload = dict(scope='repo', version='6.1.0', stamp=1.5, run='check --static', baseline='abc', baseline_kind='task',
                   title='FlowGuard 4.2 (since abc)', seconds=0.25, pytest=None,
                   lines=[asdict(Line('red', 'pair:A>B', 'm:f', 'together A: caf\u00e9.py:f writes A', 'also write B',
                                      ('caf\u00e9.py:f',), ('detail',)))], ignored=2, compared=[])
    with cache.task_writer(cfg) as con:
        cache.save_last(con, payload)
    assert report_slot(cfg) == json.loads(json.dumps(payload))
    with cache.task_writer(cfg) as con:
        cache.save_last(con, dict(payload, lines=[]))       # the next run replaces it
    assert report_slot(cfg)['lines'] == []


def test_7_0_receipt_and_task_db_are_read_without_inventing_tests(tmp_path, capsys):
    fixtures = Path(__file__).parent / 'fixtures'
    cfg = load_config(tmp_path)
    cfg.cache.mkdir(parents=True)
    copyfile(fixtures / 'task_7_0.sqlite', cfg.cache / 'task.sqlite')
    exact = json.loads((fixtures / 'receipt_7_0.json').read_bytes())
    saved = report_slot(cfg)
    assert saved == exact and 'tests' not in saved
    assert cache.saved_pytest_tests(saved) is None
    assert cli.show_last(cfg) == 0
    shown = capsys.readouterr().out.splitlines()
    assert 'tests not recorded by FlowGuard 7.0' in shown
    assert exact['title'] in shown and report_slot(cfg) == exact


def test_saved_test_evidence_is_required_only_for_applicable_finished_receipts(tmp_path, capsys):
    cfg = load_config(tmp_path)
    newer = dict(_slot(cache.REPO, 10.0, run='pytest'), version='8.0.0')
    cache.keep_last(cfg, newer)
    assert report_slot(cfg) == newer
    with pytest.raises(ValueError, match='saved pytest run by FlowGuard 8.0.0 is missing its test outcomes'):
        cli.show_last(cfg)
    assert not capsys.readouterr().out

    unknown = dict(selection_known=False, collection_errors=[],
                   items={'tests/test_probe.py::test_setup': dict(selected=None, phases=dict(setup='passed'))})
    written = dict(newer, tests=unknown)
    cache.keep_last(cfg, written)
    assert cache.saved_pytest_tests(report_slot(cfg)) == unknown
    assert cli.show_last(cfg) == 0
    assert 'tests not recorded' not in capsys.readouterr().out
    cache.keep_last(cfg, dict(newer, tests=dict(unknown, items='not a table')))
    with pytest.raises(ValueError, match='saved pytest run has invalid test outcomes'):
        cli.show_last(cfg)

    cache.keep_last(cfg, dict(newer, run='check --static'))
    cache.keep_last(cfg, started=(cache.PARTIAL, 30.0, 'pytest', 0))
    assert cache.saved_pytest_tests(report_slot(cfg, cache.PARTIAL)) is None
    assert cli.show_last(cfg) == 0
    shown = capsys.readouterr().out
    assert 'did not report' in shown and 'test outcomes' not in shown


def test_show_last_keeps_the_standing_backlog_as_saved_and_names_each_undisplayed_issue(tmp_path, capsys):
    from flowguard.intent import signals

    cfg = load_config(tmp_path)
    displayed = Line('known', 'known.choice', text='known catalog entry', detail=('finding: labels:Seen',))
    backlog = signals.standing_backlog([('labels:Seen', 'label Seen'), ('columns:Unseen', 'missing columns Order')],
                                       {'total': 4, 'broad': 1, 'substitute': 1, 'empty': 2})
    lines = [displayed, backlog]
    title = signals.title(lines, baseline='a' * 40, kind='task', seconds=0.25)
    payload = signals.last_run(lines, 0, scope='repo', run='check --static', stamp=1.5, baseline='a' * 40,
                               kind='task', title=title, seconds=0.25)
    cache.keep_last(cfg, payload)
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    shown = capsys.readouterr().out.splitlines()
    assert shown[1] == title and '0 red, 1 known' in title
    assert shown[2:4] == ['known: known catalog entry', '    finding: labels:Seen']
    assert shown[4].startswith('before: standing backlog: 1 open structure issue (missing columns Order), '
                               '4 unreviewed legacy fallbacks (1 broad except, 1 substitute return, 2 empty body)')
    assert shown[5:] == ['    columns:Unseen: missing columns Order']


def test_show_last_keeps_the_receipt_when_the_brief_map_is_unreadable(tmp_path, capsys):
    from flowguard.intent import signals

    cfg = load_config(tmp_path)
    payload = signals.last_run([], 0, scope='repo', run='check --static', stamp=1.5, baseline='a' * 40,
                               kind='task', title='Saved static check', seconds=0.25)
    cache.keep_last(cfg, payload)
    (cfg.cache / 'map.sqlite').write_bytes(b'This map is not SQLite.')
    assert cli.show_last(cfg) == 0
    shown = capsys.readouterr().out
    assert 'Saved static check' in shown and 'saved structure summary could not be read' in shown, shown


def test_show_last_prints_every_line_and_the_catalog_queries_read_the_catalog_and_leave_every_other_show_alone(tmp_path, capsys):
    root = str(tmp_path)
    assert cli.main(['--root', root, 'show', '--last']) == 0
    assert capsys.readouterr().out == 'FlowGuard: no last run recorded\n'
    cfg = load_config(tmp_path)
    cfg.cache.mkdir(parents=True)
    lines = [Line('red', 'pair:A>B', 'm:f', 'together A: src/deep/a.py:f writes A without B', 'also write B in f', ('src/deep/a.py:f',),
                  ('JS/TS calls resolved by name',)),
             *(Line('not compared', f'not compared:{name}', '', name, 'not a failure', (), ('uses attribute close',)) for name in 'NM')]
    with cache.task_writer(cfg) as con:
        cache.save_last(con, dict(scope='repo', version='6.1.0', stamp=1.0, run='pytest', baseline='a' * 40, baseline_kind='task',
                                  seconds=0.5, pytest=dict(exit=1, failed=2, errors=1, stopped=''),
                                  title='FlowGuard 4.2 (since aaaaaaa): 1 red, 2 not compared; 0.5 s',
                                  lines=[asdict(line) for line in lines], ignored=2,
                                  compared=['K0 (knobs.py:2): 2 inputs compared, none differs']))
    assert cli.main(['--root', root, 'show', '--last']) == 0
    # No budget and no shortening: every line, its paths in full, its detail indented under it.
    assert capsys.readouterr().out.splitlines() == [
        f'FlowGuard 6.1.0 last run: pytest at {time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1.0))}',
        'pytest: exit 1, 2 failed, 1 error',         # pytest's own outcome: the first line counts agreements
        'FlowGuard 4.2 (since aaaaaaa): 1 red, 2 not compared; 0.5 s',
        'red: together A: src/deep/a.py:f writes A without B -> also write B in f', '    JS/TS calls resolved by name',
        '    at src/deep/a.py:f',
        '    finding pair:A>B',          # the name known add takes; a line that is no finding has none
        'not compared: N -> not a failure', '    uses attribute close', 'not compared: M -> not a failure', '    uses attribute close',
        'ignored: 2 (act = "ignore")',
        'compared, unchanged:', '    K0 (knobs.py:2): 2 inputs compared, none differs']
    assert cli.main(['--root', root, 'show', '--last', 'NAME']) == 2
    assert 'show --last takes no NAME' in capsys.readouterr().err
    # A run in which no entry ignored anything says nothing of ignoring.
    with cache.task_writer(cfg) as con:
        cache.save_last(con, dict(report_slot(cfg), ignored=0, compared=[]))
    assert cli.main(['--root', root, 'show', '--last']) == 0
    shown = capsys.readouterr().out.splitlines()
    assert shown[1:] == ['pytest: exit 1, 2 failed, 1 error', 'FlowGuard 4.2 (since aaaaaaa): 1 red, 2 not compared; 0.5 s',
                         'red: together A: src/deep/a.py:f writes A without B -> also write B in f', '    JS/TS calls resolved by name',
                         '    at src/deep/a.py:f',
                         '    finding pair:A>B', 'not compared: N -> not a failure', '    uses attribute close', 'not compared: M -> not a failure',
                         '    uses attribute close'], shown
    (tmp_path / '.flowguard').mkdir(exist_ok=True)
    (tmp_path / '.flowguard/known.toml').write_text('[known.x]\n', encoding='utf-8')
    # An entry without its keys is an input problem: show lists it and fails; a name the catalog lacks fails too.
    assert cli.main(['--root', root, 'show', 'rules']) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[0] == 'FlowGuard rules: 0 in .flowguard/rules.toml, 0 known in .flowguard/known.toml, 1 input problems', out
    assert 'input known-entry:known.x: .flowguard/known.toml:known.x missing sites; missing why; missing act -> ' in out, out
    for query, file in (('rule.english-skill', 'rules'), ('known.percent-scale', 'known')):
        assert cli.main(['--root', root, 'show', query]) == 1
        assert capsys.readouterr().out == f'{query} is not in .flowguard/{file}.toml: python -m flowguard show rules lists every entry\n'
    (tmp_path / '.flowguard/rules.toml').write_text('[rule.x]\n', encoding='utf-8')
    assert cli.main(['--root', root, 'show', 'rule.x']) == 1
    assert 'input rules-entry:rule.x: .flowguard/rules.toml:rule.x missing text; missing source -> ' in capsys.readouterr().out
    # Any other query still needs a name and finds rules, functions and words as before.
    assert cli.main(['--root', root, 'show']) == 2
    assert 'show needs a rule, function, request id or words' in capsys.readouterr().err


def test_the_leads_only_show_last_kept_are_gone_since_5_0(tmp_path):
    """5.0 removed the leads 4.3 kept for `show --last` under `deprecated leads (5.0)`: an old value still spelled
    elsewhere, a function whose old body an unchanged function still has, a label spelled a new way. A change that
    made each of them gives no line, keeps no list of them, and show --last has no such section."""
    _commit(tmp_path, {'limits.py': 'GRACE_DAYS = 14\n', 'reminders.py': 'def remind(days):\n    return days > 14\n',
                       'fees.py': 'def late_fee(days, rate):\n    return (days - 3) * rate if days > 3 else 0\n',
                       'legacy.py': 'def late_charge(days, rate):\n    return (days - 3) * rate if days > 3 else 0\n',
                       'labels.py': "def home(kind):\n    return kind == 'My Organization'\n"})
    _write(tmp_path, {'limits.py': 'GRACE_DAYS = 21\n', 'fees.py': 'def late_fee(days, rate):\n    return (days - 5) * rate if days > 5 else 0\n',
                      'view.py': "def title(kind):\n    return 'My organization' if kind else ''\n"})
    code, text = _static(tmp_path)
    assert code == 0 and _cli_fixture.block(text)[1:] == [], text
    last = report_slot(load_config(tmp_path), cache.STATIC)
    assert sorted(last) == ['baseline', 'baseline_kind', 'compared', 'ignored', 'lines', 'pytest', 'run', 'scope', 'seconds',
                            'stamp', 'timing', 'title', 'version'], last
    shown = _cli_fixture.last(tmp_path).splitlines()
    # the static run's own time line: the agreement coverage, the copy peer impact (U3 e)) and the task baseline
    # metadata it measured apart from the rest (no agreement was touched)
    assert shown[1] == last['title'] and re.fullmatch(
        r'time: agreement coverage \d+\.\d s, copy peer impact \d+\.\d s, task baseline metadata \d+\.\d s, '
        r'static \d+\.\d s', shown[2]), shown
    assert shown[3:] == [f'task start recorded now at HEAD {last["baseline"][:7]} (none was recorded)'], shown


def test_without_a_catalog_file_show_rules_and_rule_names_find_what_they_found_before(tmp_path, capsys):
    _commit(tmp_path, {'app/__init__.py': '', 'app/pricing.py': """
        class Rules:
            def apply(self, x):
                return x

        def rules():
            return Rules()
    """, 'db/schema.sql': 'CREATE TABLE rule (id INTEGER PRIMARY KEY, name TEXT);\n', 'app/store.py': """
        def rename(con):
            con.execute("UPDATE rule SET name = 'x' WHERE id = 1")
    """})
    root = str(tmp_path)
    assert cli.main(['--root', root, 'show', 'rules']) == 0
    out = capsys.readouterr().out
    assert 'rules app/pricing.py:' in out and 'FlowGuard: no' not in out, out
    assert cli.main(['--root', root, 'show', 'rule.name']) == 0
    out = capsys.readouterr().out
    assert 'app/store.py:2 rename (sql:update)' in out and 'FlowGuard: no' not in out, out
    # A catalog file present: these names are the catalog's.
    (tmp_path / '.flowguard/rules.toml').write_text('[rule.name]\n', encoding='utf-8')
    assert cli.main(['--root', root, 'show', 'rule.name']) == 1
    out = capsys.readouterr().out
    assert 'input rules-entry:rule.name: ' in out and 'app/store.py' not in out, out


def test_the_catalog_is_empty_without_its_files_and_reads_them_when_present(tmp_path):
    cfg = load_config(tmp_path)
    assert sources.catalog(cfg) == sources.Catalog() == sources.Catalog({}, {}, [])
    assert sources.catalog_files(cfg) == []
    (tmp_path / '.flowguard').mkdir()
    (tmp_path / '.flowguard/rules.toml').write_text('[rule.x]\ntext = "x"\n', encoding='utf-8')
    assert sources.catalog_files(cfg) == ['.flowguard/rules.toml']
    found = sources.catalog(cfg)
    assert found.rules == {} and [issue.name for issue in found.issues] == ['rules-entry:rule.x'], found


def test_the_new_finding_fields_default_to_nothing_and_the_engine_has_no_baseline_of_its_own(tmp_path):
    issue = Issue('pair:A>B', 2, 'pair A', 'text', 'step')
    assert (issue.family, issue.subject, issue.parts, issue.fresh, issue.detail) == ('', '', (), frozenset(), ())
    assert sources.Known('k', ('a.py:f',), 'why', 'leave').nodes == frozenset()
    assert Engine(load(load_config(tmp_path))).baseline is None


def test_the_pytest_session_gives_the_engine_its_comparison_commit(tmp_path):
    _commit(tmp_path, {'tests/test_engine_baseline.py': '''
        import subprocess

        def test_engine_baseline(request):
            state = request.config._flowguard_intent
            head = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
            assert len(head) == 40 and state.engine.baseline == state.observations.runtime.baseline == head
    '''})
    result = run(tmp_path, 'tests/test_engine_baseline.py')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr


def test_every_pytest_run_that_prints_a_block_keeps_it_for_show_last(tmp_path):
    """A run that selects no test keeps its own block and leaves the full run visible below it."""
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '''
        # flowguard: same LIMIT
        def chart(days: int) -> bool:
            return days <= 3
        # flowguard: same LIMIT
        def calendar(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import chart, calendar
        def test_limit():
            assert chart(1) and calendar(1)
    ''')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 4', 1))
    red = _run(tmp_path)
    assert red.returncode == 1 and block(red)[1].startswith('red: same LIMIT'), red.stdout
    nothing = _run(tmp_path, '-k', 'nothing_matches')
    assert nothing.returncode == 5, nothing.stdout + nothing.stderr
    shown = last(tmp_path).splitlines()
    assert shown[0].startswith(f'FlowGuard {__version__} last run: partial pytest at '), shown
    assert shown[1] == 'pytest: exit 5, 0 failed', shown
    untimed = lambda title: title.rpartition('; ')[0]
    assert untimed(shown[2]) == untimed(block(nothing)[0]), (shown, nothing.stdout)
    # the partial run did not compare the LIMIT copies it touched, and says so, with its place and finding below
    assert block(nothing)[1:] == [
        'tests: no test ran; 1 deselected (-k nothing_matches) not run -> run the full suite before reporting the tests as passed',
        'not checked in this run: same LIMIT (policy.py:2) -> check the other copies by hand']
    assert shown[3:7] == [*block(nothing)[1:], '    at policy.py:2', '    finding same:LIMIT'], shown
    assert shown[7].startswith('time: '), shown
    assert shown[8].startswith(f'FlowGuard {__version__} last run: pytest at '), shown
    assert [line for line in shown if line.startswith('red: ')] == [block(red)[1]], shown


def test_the_terminal_junit_and_show_last_give_one_run_the_same_first_line(tmp_path):
    """One time per run: FlowGuard's own work in the session, taken once after all of it (here a slow write of the
    session's readings, which a conftest of the project injects), in the block, junit's flowguard::session case and
    the run kept for show --last alike."""
    import xml.etree.ElementTree as ET
    from tests.intent_engine.test_default_runtime_signals import _project, _run
    from tests.intent_engine._cli_fixture import block, last
    policy = _project(tmp_path, '''
        # flowguard: same LIMIT
        def chart(days: int) -> bool:
            return days <= 3
        # flowguard: same LIMIT
        def calendar(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import chart, calendar
        def test_limit():
            assert chart(1) and calendar(1)
    ''')
    (tmp_path / 'tests/conftest.py').write_text('''
import time
from flowguard.intent import plugin
_readings = plugin._save_readings
def _slow(con, state):
    time.sleep(0.4)
    _readings(con, state)
plugin._save_readings = _slow
''', encoding='utf-8')
    policy.write_text(policy.read_text().replace('return days <= 3', 'return days <= 4', 1))
    result = _run(tmp_path, f'--junitxml={tmp_path / "junit.xml"}')
    assert result.returncode == 1, result.stdout + result.stderr
    title = block(result)[0]
    failures = [failure.text for failure in ET.parse(tmp_path / 'junit.xml').iter('failure')]
    assert [text.splitlines()[0] for text in failures] == [title], (failures, title)
    shown = last(tmp_path).splitlines()
    assert shown[1:3] == ['pytest: exit 1 (FlowGuard red; 0 tests failed)', title], (shown, title)
    assert float(title.rpartition('; ')[2].removesuffix(' s')) >= 0.4, title


def _slot(scope, stamp, lines=(), *, run='vitest', baseline='a' * 40, started=None):
    """A last run as `signals.last_run` keeps it, of slot `scope`, its lines given as Line fields."""
    payload = dict(scope=scope, version='6.1.0', stamp=stamp, run=run, baseline=baseline, baseline_kind='task', seconds=0.5,
                   title=f'FlowGuard 6.1 (since aaaaaaa): {sum(line[0] == "red" for line in lines)} red; 0.5 s', pytest=None,
                   lines=[asdict(Line(*line)) for line in lines], ignored=0, compared=[])
    return dict(payload, started=started) if started else payload


def test_last_groups_only_shared_reasons_in_a_long_index_unless_full():
    def gap(name, places, *reasons):
        return ('not compared', name, '', name, 'inspect', places, reasons)

    saved = _slot('repo', 1.0, [
        gap('FIRST', ('a.py:1',), 'local detail', 'cross-file'),
        gap('SECOND', ('b.py:2',), 'another detail', 'cross-file'),
        gap('THIRD', (), 'unknown location'),
    ], run='pytest')
    short = cli._run_lines(saved)
    full = cli._run_lines(saved, full=True)
    heading = 'not compared by reason:'
    assert short[:short.index(heading)] == full[:full.index(heading)]
    assert short[short.index(heading) + 1:] == ['    2: cross-file (a.py:1, b.py:2)']
    assert '    1: local detail (a.py:1)' in full and '    0: unknown location ()' in full
    assert '    another detail' in short and '    unknown location' in short
    local = ('one', 'two', 'three')
    brief = _slot('repo', 1.0, [gap('FILE', ('a.py:1',), *local)], run='pytest')
    lines = cli._run_lines(brief)
    assert lines == cli._run_lines(brief, full=True)
    assert heading in lines and all(f'    1: {reason} (a.py:1)' in lines for reason in local)
    longer = _slot('repo', 1.0, [gap('FILE', ('a.py:1',), *local, 'four')], run='pytest')
    lines = cli._run_lines(longer)
    assert heading not in lines and '    at a.py:1' in lines
    assert all('    ' + reason in lines for reason in (*local, 'four'))
    assert '    1: four (a.py:1)' in cli._run_lines(longer, full=True)


def test_saved_copy_group_touches_keep_real_values_and_locations_without_the_storage_key(tmp_path, capsys):
    left, right, spare = 'src/a|b.py:f', 'src/c.py:g', 'src/d.py:h'
    member = f'{left}|{right};{left}|{spare}'
    raw_touch = f'this change edits {member.partition(":")[2]}'
    user_text = 'the recorded value was left | right'
    lines = [('before', 'same:BILL', member, f'same BILL: {left} returns "left | right"', 'check the copies',
              (left, right, spare), (raw_touch, user_text)),
             ('before', 'same:ONE', 'src/one.py:write', 'same ONE: a single location record', 'check its rules',
              ('src/one.py:write',), ('this change edits write',))]
    cfg = load_config(tmp_path)
    cache.keep_last(cfg, _slot('repo', 10.0, lines, run='pytest'))
    original = report_slot(cfg)

    for flags in ([], ['--full']):
        assert cli.main(['--root', str(tmp_path), 'show', '--last', *flags]) == 0
        output = capsys.readouterr().out.splitlines()
        assert raw_touch not in '\n'.join(output), output
        assert '    this change touches a file in this agreement' in output, output
        assert '    finding same:BILL' in output and '    this change edits write' in output, output
        assert '    ' + user_text in output and f'same BILL: {left} returns "left | right"' in '\n'.join(output), output
        assert all(f'    at {place}' in output for place in (left, right, spare)), output
        assert report_slot(cfg) == original


RED = ('red', 'same:WEB_LIMIT', 'web/src/a.ts:over', 'same WEB_LIMIT: on x=3: web/src/a.ts:over returns False, web/src/b.ts:enough '
       'returns True', 'decide which copy is right, then make the other agree', ('web/src/a.ts:over', 'web/src/b.ts:enough'))


def _package(root, folder):
    (root / folder).mkdir(parents=True, exist_ok=True)
    (root / folder / 'vitest.config.mjs').write_text('export default {};\n', encoding='utf-8')


def test_each_vitest_package_keeps_its_own_last_run_and_another_packages_pass_never_covers_its_red(tmp_path, capsys):
    """PTWF-3b: 5.0 kept one last run, which the next run replaced, so a red of web/ followed by a pass of api/ left the
    brief silent and `show --last` named neither package. pytest, check and check --static share the `repo` slot; each
    vitest package has its own, `show --last` prints every slot newest first with the full version, and the brief
    counts every slot's reds by the run that left them."""
    for folder in ('web', 'api'):
        _package(tmp_path, folder)
    cfg = load_config(tmp_path)
    cfg.cache.mkdir(parents=True)
    with cache.task_writer(cfg) as con:
        cache.save_last(con, _slot('vitest:web', 10.0, [RED]))
        cache.save_last(con, _slot('vitest:api', 20.0))
        cache.save_last(con, _slot('repo', 5.0, run='check --static'))
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['vitest:api', 'vitest:web', 'repo']
    assert report_slot(cfg)['run'] == 'check --static' and report_slot(cfg, 'vitest:web')['lines'][0]['kind'] == 'red'
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    at = lambda stamp: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stamp))
    assert capsys.readouterr().out.splitlines() == [
        f'FlowGuard 6.1.0 last run: vitest api/ at {at(20.0)}', 'FlowGuard 6.1 (since aaaaaaa): 0 red; 0.5 s',
        f'FlowGuard 6.1.0 last run: vitest web/ at {at(10.0)}', 'FlowGuard 6.1 (since aaaaaaa): 1 red; 0.5 s',
        'red: ' + RED[3] + ' -> ' + RED[4], *('    at ' + place for place in RED[5]), '    finding same:WEB_LIMIT',
        f'FlowGuard 6.1.0 last run: check --static at {at(5.0)}', 'FlowGuard 6.1 (since aaaaaaa): 0 red; 0.5 s']
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == '1 red in the last run of web/: python -m flowguard show --last'
    # a red in the repo slot too: both runs are named, newest first
    with cache.task_writer(cfg) as con:
        cache.save_last(con, _slot('repo', 30.0, [('red', 'pair:A>B', 'm:f', 'together A: m.py:f writes A', 'also write B',
                                                   ('m.py:f',))], run='check --static'))
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == ('2 red in the last runs of check --static and web/: '
                                                        'python -m flowguard show --last')
    # a package whose config is gone is no longer read: its slot is dropped
    (tmp_path / 'web/vitest.config.mjs').unlink()
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['repo', 'vitest:api']
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == '1 red in the last run: python -m flowguard show --last'


def test_a_vitest_run_that_never_reported_says_so_above_its_packages_earlier_lines(tmp_path, capsys):
    """PTW-V2-2: the preparation notes the run's start in its package's slot and the report replaces the note, so a run
    killed before it reports (an outer `timeout`) says it did not report, above the lines of the package's run before;
    5.0 showed the static test's lines from inside the killed run as a finished `check --static` with 0 red."""
    _package(tmp_path, 'web')
    _package(tmp_path, 'api')
    cfg = load_config(tmp_path)
    cache.keep_last(cfg, _slot('vitest:web', 10.0, [RED]))
    cache.keep_last(cfg, started=('vitest:web', 15.0, 'vitest', len(common.LOCK_WAITS)))
    cache.keep_last(cfg, started=('vitest:api', 12.0, 'vitest', len(common.LOCK_WAITS)))         # api has no earlier run
    assert 'plan' not in report_slot(cfg, 'vitest:web')
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    at = lambda stamp: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stamp))
    assert capsys.readouterr().out.splitlines() == [
        f'FlowGuard 6.1.0 last run: vitest web/ at {at(10.0)}',
        f'a vitest run of web/ started at {at(15.0)} did not report; the lines below are from the run at {at(10.0)}',
        'FlowGuard 6.1 (since aaaaaaa): 1 red; 0.5 s', 'red: ' + RED[3] + ' -> ' + RED[4],
        *('    at ' + place for place in RED[5]), '    finding same:WEB_LIMIT',
        f'FlowGuard {__version__}: a vitest run of api/ started at {at(12.0)} did not report; no earlier run of api/ is recorded']
    assert cli.screen(cfg) == 0      # the package's last reported reds still stand
    assert capsys.readouterr().out.splitlines()[-1] == '1 red in the last run of web/: python -m flowguard show --last'
    cache.keep_last(cfg, _slot('vitest:web', 20.0))           # the next run of web/ reports: the note is gone
    assert 'started' not in report_slot(cfg, 'vitest:web')
    assert cli.screen(cfg) == 0 and len(capsys.readouterr().out.splitlines()) == 1


def test_a_vitest_partial_is_visible_until_its_own_packages_full_run_covers_it(tmp_path, capsys):
    for folder in ('web', 'api'):
        _package(tmp_path, folder)
    cfg = load_config(tmp_path)
    cache.keep_last(cfg, _slot('vitest:web', 10.0))
    cache.keep_last(cfg, _slot('vitest-partial:web', 20.0, [RED]))
    cache.keep_last(cfg, _slot('vitest-partial:api', 25.0))
    cache.keep_last(cfg, _slot('vitest:api', 30.0))
    cache.keep_last(cfg, _slot('repo', 40.0, run='check'))
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['repo', 'vitest:api', 'vitest-partial:web', 'vitest:web']
    assert cli.show_last(cfg) == 0
    headings = [line.rpartition(' at ')[0] for line in capsys.readouterr().out.splitlines() if ' last run: ' in line]
    assert headings == ['FlowGuard 6.1.0 last run: check', 'FlowGuard 6.1.0 last run: vitest api/',
                        'FlowGuard 6.1.0 last run: partial vitest web/', 'FlowGuard 6.1.0 last run: vitest web/']
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == ('1 red in the last run of partial vitest web/: '
                                                      'python -m flowguard show --last')

    cache.keep_last(cfg, _slot('vitest:web', 20.0))
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['repo', 'vitest:api', 'vitest:web']
    cache.keep_last(cfg, _slot('vitest-partial:web', 50.0, [RED]))
    (tmp_path / 'web/vitest.config.mjs').unlink()
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['repo', 'vitest:api']


def test_vitest_reports_clear_only_their_own_start_and_lease_of_a_shared_plan(tmp_path, monkeypatch):
    _package(tmp_path, 'web')
    cfg = load_config(tmp_path)
    full, partial = 'vitest:web', 'vitest-partial:web'
    plan = tmp_path / 'plan-active.json'
    monkeypatch.setattr(cache, 'LEASE_SECONDS', 10**12)
    monkeypatch.setattr(common, 'LOCK_WAITS', [(tmp_path / 'cached-map', 1.0)])
    cache.keep_last(cfg, _slot(full, 10.0, [RED]))
    cache.keep_last(cfg, started=(full, 30.0, 'vitest', 0), plan=plan)
    cache.keep_last(cfg, started=(full, 20.0, 'vitest', 1), plan=plan)
    cache.keep_last(cfg, started=(full, 25.0, 'vitest', 1), plan=plan)
    assert cache.start_waits(cfg, full, started=20.0) == ()
    assert cache.start_waits(cfg, full, started=30.0) == (('cached-map', 1.0),)

    cache.keep_last(cfg, _slot(partial, 40.0), release=plan, release_started=20.0)
    assert report_slot(cfg, full)['started'] == 30.0
    assert report_slot(cfg, full)['lines'][0]['kind'] == 'red'
    assert report_slot(cfg, partial)['stamp'] == 40.0
    cache.keep_last(cfg, _slot(full, 41.0), release=plan, release_started=25.0)
    assert report_slot(cfg, full)['started'] == 30.0 and report_slot(cfg, partial) is None
    with cache.task_reader(cfg.cache / 'task.sqlite') as con:
        assert cache._plan_leases(con) == [[plan.name, 30.0]]

    cache.keep_last(cfg, _slot(partial, 42.0), release=plan, release_started=30.0)
    assert report_slot(cfg, full) == _slot(full, 41.0)
    assert report_slot(cfg, partial) == _slot(partial, 42.0)
    with cache.task_reader(cfg.cache / 'task.sqlite') as con:
        assert cache._plan_leases(con) == []


def test_legacy_vitest_partial_reports_clear_an_unambiguous_start_only_note(tmp_path, monkeypatch):
    cfg = load_config(tmp_path)
    plan = tmp_path / 'plan-active.json'
    monkeypatch.setattr(cache, 'LEASE_SECONDS', 10**12)
    since = len(common.LOCK_WAITS)
    cache.keep_last(cfg, started=('vitest:.', 10.0, 'vitest', since), plan=plan)
    cache.keep_last(cfg, started=('vitest:.', 20.0, 'vitest', since), plan=plan)

    cache.keep_last(cfg, _slot('vitest-partial:.', 30.0), release=plan)
    pending = report_slot(cfg, 'vitest:.')
    assert pending['stamp'] is None and pending['started'] == 20.0
    cache.keep_last(cfg, _slot('vitest-partial:.', 40.0), release=plan)
    assert cache.read_runs(cfg) == [_slot('vitest-partial:.', 40.0)]


def test_old_map_last_run_is_not_read_as_a_current_task_receipt(tmp_path, capsys):
    """The old format's one last_lines row can stay on disk until rebuilding, but is never read."""
    from flowguard.structure.store import connect
    _package(tmp_path, 'web')
    cfg = load_config(tmp_path)
    old = {key: value for key, value in _slot('repo', 1.0, [RED], run='pytest').items()
           if key not in ('scope', 'version', 'pytest')}
    with closing(connect(cfg.cache / 'map.sqlite')) as con, con:
        con.execute("UPDATE meta SET v='flowguard-map-1' WHERE k='format'")
        cache.put_meta(con, 'last_lines', json.dumps(old))
    assert cache.read_runs(cfg) == []
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    assert capsys.readouterr().out == 'FlowGuard: no last run recorded\n'
    cache.keep_last(cfg, _slot('vitest:web', 2.0))
    assert [run['scope'] for run in cache.read_runs(cfg)] == ['vitest:web']


def _hand(root):
    """PEMEL Studio's hand shape: tests/test_a.py fails, tests/test_b.py passes."""
    _commit(root, {'app/__init__.py': '', 'app/core.py': 'def f(x):\n    return x + 1\n',
                   'tests/test_a.py': 'from app.core import f\n\ndef test_x():\n    assert f(1) == 3\n',
                   'tests/test_b.py': 'from app.core import f\n\ndef test_b():\n    assert f(1) == 2\n',
                   'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n'})


def test_a_failed_test_the_last_run_did_not_select_is_counted_as_such_and_show_last_lists_it(tmp_path, capsys):
    """PEMEL17-14: after `pytest` (test_a failed), `pytest tests/test_b.py`, a commit and new-task, 5.0's brief said
    `1 still red: python -m flowguard show --last`, and show --last printed only the last run, `0 red`: no route
    listed the failure, and an ordinary failed test was called red. The brief counts earlier failures without
    rerunning them; show --last lists each with its outcome, when it ran and
    whether the last pytest run selected it; a run of the test that passes clears it."""
    _hand(tmp_path)
    assert run(tmp_path).returncode == 1
    assert run(tmp_path, 'tests/test_b.py').returncode == 0
    _commit(tmp_path, {'notes.txt': 'x\n'})
    assert cli.main(['--root', str(tmp_path), 'new-task']) == 0
    brief = capsys.readouterr().out.splitlines()
    assert brief[-1] == '1 earlier failure not rerun', brief
    assert not any('red' in line for line in brief[1:]), brief
    shown = _cli_fixture.last(tmp_path).splitlines()
    readings = cache.read(load_config(tmp_path))
    when = lambda stamp: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stamp))
    assert shown[:2] == [f'FlowGuard {__version__} last run: partial pytest at {when(readings["attempt"]["stamp"])} (tests/test_b.py)',
                         'pytest: exit 0, 0 failed'], shown
    assert shown[-2:] == ['tests that failed when last run and have not run since (the brief counts these):',
                          f'    tests/test_a.py::test_x: failed (call) at {when(readings["tests"]["tests/test_a.py::test_x"]["stamp"])}; '
                          f'not selected by the last pytest run, at {when(readings["attempt"]["stamp"])}'], shown
    assert run(tmp_path, 'tests/test_a.py').returncode == 1            # selected, failed again
    assert _cli_fixture.last(tmp_path).splitlines()[-1].endswith('; the last pytest run selected it')
    (tmp_path / 'tests/test_a.py').write_text('from app.core import f\n\ndef test_x():\n    assert f(1) == 2\n', encoding='utf-8')
    assert run(tmp_path, 'tests/test_a.py').returncode == 0
    assert cli.screen(load_config(tmp_path)) == 0 and len(capsys.readouterr().out.splitlines()) == 1
    assert 'tests that failed' not in _cli_fixture.last(tmp_path)


def test_show_last_carries_pytests_own_outcome_beside_the_agreement_counts(tmp_path):
    """PEMEL17-12: after `pytest -x` show --last said `0 red` with no exit status, failed count or early stop."""
    _hand(tmp_path)
    (tmp_path / 'tests/test_c.py').write_text('import pytest\n\n@pytest.fixture\ndef broken():\n    raise OSError("no display")\n\n'
                                              'def test_c(broken):\n    pass\n', encoding='utf-8')
    assert run(tmp_path, '-x', '-p', 'no:randomly').returncode == 1
    assert _cli_fixture.last(tmp_path).splitlines()[1] == 'pytest: exit 1, 1 failed, stopped early (-x)'
    assert run(tmp_path).returncode == 1
    assert _cli_fixture.last(tmp_path).splitlines()[1] == 'pytest: exit 1, 1 failed, 1 error'
    assert run(tmp_path, '--maxfail=2').returncode == 1
    assert _cli_fixture.last(tmp_path).splitlines()[1] == 'pytest: exit 1, 1 failed, 1 error, stopped early (--maxfail=2)'


def _window(root, *, expect='False', days=4):
    """PEMEL Studio's afternoon shape (PEMELPM-9 to 12): rule WINDOW (days <= 3) bound to app/orders.py:accept, one
    literal row, an ordinary test of accept and one that reads no project code."""
    _commit(root, {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["src"]\n\n[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        'policy.txt': 'At most three days.\n', 'src/app/__init__.py': '',
        'src/app/orders.py': f'# flowguard: same ACCEPT ref\ndef accept(days: int) -> bool:\n    return days <= {days}\n',
        'tests/test_orders.py': 'from app.orders import accept\n\n\ndef test_accept():\n    assert accept(2)\n',
        'tests/test_other.py': 'def test_other():\n    assert 1 + 1 == 2\n',
        'tests/test_flowguard_intent.py': 'def test_flowguard_intent(request):\n    from flowguard.intent.plugin import sentinel\n'
                                          '    sentinel(request.config)\n',
        'tests/intent/window.py': f'''
            from flowguard.intent import rule, row

            EXPECTED = False


            @rule("WINDOW", decides="acceptance window", fields={{"days": int}},
                  source='doc policy.txt "At most three days."', anchor="ACCEPT")
            def WINDOW(days):
                return days <= 3


            WINDOW.rows(row(days=4, expect={expect}, why="the fourth day was incorrectly accepted"))
        '''})


def _tail(root, capsys):
    """The brief's lines after its first, as new-task prints them after the last commit."""
    capsys.readouterr()
    assert cli.screen(load_config(root)) in (0, 1)
    return [line for line in capsys.readouterr().out.splitlines()[1:]
            if not line.startswith('task start recorded now at HEAD ')]


def _at(root):
    stamp = cache.read(load_config(root))['collection']['stamp']
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stamp))


def test_a_load_error_counts_once_and_a_fixed_file_leaves_no_red_after_the_next_complete_collection(tmp_path, capsys):
    # PEMELPM-9: the static scan's `load tests/intent/window.py:12: ...` and the load row's `load: ...` were two reds
    # (5.0.1 `2 still red`), and the `::load` row stayed red after the file loaded: no green run cleared it.
    _window(tmp_path, expect='EXPECTED', days=3)
    assert _tail(tmp_path, capsys) == ['1 red in the intent files now: python -m flowguard show --last']
    assert run(tmp_path).returncode == 1
    assert _tail(tmp_path, capsys) == ['1 red in the last run: python -m flowguard show --last']
    assert _cli_fixture.last(tmp_path).splitlines()[-2:] == [
        f'red in the intent results of the complete collection at {_at(tmp_path)} (the brief counts these):',
        '    load tests/intent/window.py:12: row expect must be a literal']
    _commit(tmp_path, {'tests/intent/window.py': (tmp_path / 'tests/intent/window.py').read_text().replace(
        'expect=EXPECTED', 'expect=False')}, 'literal row')
    assert run(tmp_path).returncode == 0
    tail = _tail(tmp_path, capsys)
    # no agreement function changed: 7.0 observes no other
    assert len(tail) == 1 and re.fullmatch(r'the last run covered 0 changed agreement functions in 0 files in \d+\.\d s',
                                           tail[0]), tail


def test_a_moved_home_leaves_no_red_of_its_old_target(tmp_path, capsys):
    # PEMELPM-10: after `git mv` of the rule's home and a fix, a green full run left the old home's two red items:
    # 5.0.1 said `3 still red` and `show WINDOW` printed `app.orders.accept: 1 of 6 cells disagree ...`.
    _window(tmp_path)
    assert run(tmp_path).returncode == 1
    assert _tail(tmp_path, capsys) == ['2 red in the last run: python -m flowguard show --last']
    _git(tmp_path, 'mv', 'src/app/orders.py', 'src/app/policy.py')
    _commit(tmp_path, {'src/app/policy.py': '# flowguard: same ACCEPT ref\ndef accept(days: int) -> bool:\n    return days <= 3\n',
                       'tests/test_orders.py': 'from app.policy import accept\n\n\ndef test_accept():\n    assert accept(2)\n'},
            'move the window')
    assert run(tmp_path).returncode == 0
    tail = _tail(tmp_path, capsys)
    # the moved home, `same ACCEPT`
    assert len(tail) == 1 and re.fullmatch(r'the last run covered 1 changed agreement function in 1 file in \d+\.\d s',
                                           tail[0]), tail
    capsys.readouterr()
    assert cli.main(['--root', str(tmp_path), 'show', 'WINDOW']) == 0
    shown = capsys.readouterr().out
    assert 'app.orders.accept' not in shown and 'app.policy:accept' in shown, shown


def test_a_run_that_selects_no_intent_item_keeps_the_count_and_says_whose_results_it_counts(tmp_path, capsys):
    # PEMELPM-11 and 12: `pytest tests/test_other.py` added `collection incomplete` as a red (3 became 4), and the
    # candidate called the intent results' reds `4 red in the last run` although that run's block said `0 red`.
    _window(tmp_path)
    assert run(tmp_path).returncode == 1
    assert run(tmp_path, 'tests/test_other.py').returncode == 0
    at = _at(tmp_path)
    assert _tail(tmp_path, capsys) == [f'2 red in the intent results (complete collection at {at}): python -m flowguard show --last']
    shown = _cli_fixture.last(tmp_path).splitlines()
    assert shown[3].startswith('time: '), shown
    assert any(line.startswith(f'FlowGuard {__version__} last run: pytest at ') for line in shown[3:]), shown
    recorded = cache.task_baseline(load_config(tmp_path))[0][:7]
    assert any(line.startswith('task started at ') and line.endswith(f'HEAD {recorded}') for line in shown), shown
    assert all('task start recorded now' not in line for line in shown), shown
    assert shown[-4:] == [
        f'the last pytest run selected 0 of 3 intent items; the intent results are those of the complete collection at {at}',
        f'red in the intent results of the complete collection at {at} (the brief counts these):',
        '    WINDOW: app.orders.accept: 1 of 6 cells disagree; smallest days=4 -> rule False, code True',
        '    WINDOW: app.orders.accept: 1 of 1 rows disagree; smallest days=4 -> rule False, code True (row L12)'], shown
    assert shown[2].endswith(': 0 red; partial run (1 test selected); ' + shown[2].rpartition('; ')[2]), shown


def _save_not_compared_receipt(cfg, lines, **run):
    payload = dict(scope=cache.REPO, version='6.1.0', stamp=1.0, run='pytest', baseline='a' * 40,
                   baseline_kind='task', title='FlowGuard 6.0: 0 red', seconds=0.1, pytest=None,
                   lines=[asdict(line) for line in lines], ignored=0, compared=[])
    payload.update(run)
    with cache.task_writer(cfg) as con:
        cache.save_last(con, payload)
    return json.loads(json.dumps(payload))


def test_a_new_unreported_pytest_does_not_make_an_older_gap_look_current(tmp_path, capsys):
    _write(tmp_path, {'app.py': '\n\ndef load(): return 1\n', 'other.py': 'def load(): return 2\n'})
    cfg = load_config(tmp_path)
    gap = ('not compared', 'not compared:READ', 'app:load', 'READ', 'inspect inputs',
           ('app.py:1',), ('unsupported return',))
    other = ('not compared', 'not compared:OTHER', 'app:load', 'OTHER', 'inspect inputs',
             ('old.py:1',), ('wrong file',))
    cache.keep_last(cfg, _slot(cache.REPO, 10, [gap, other], run='pytest'))
    cache.keep_last(cfg, started=(cache.PARTIAL, 20, 'pytest', 0))
    assert cli.show(cfg, 'app.py', full=True) == 0
    result = capsys.readouterr().out
    assert 'newer run did not report' in result, result
    assert 'unsupported return' in result and 'wrong file' not in result
    assert cli.show(cfg, 'app.py:load', full=True) == 0
    shown = capsys.readouterr().out
    assert 'unsupported return' in shown and 'at app.py:1' in shown, shown
    assert 'wrong file' not in shown and 'ran in 0 tests' not in shown
    assert cli.show(cfg, 'other.py:load', full=True) == 0
    assert 'unsupported return' not in capsys.readouterr().out


def test_exact_function_and_report_scope_are_needed_for_saved_line_number(tmp_path, capsys):
    _write(tmp_path, {'app.py': 'def load(): return 1\n'})
    cfg = load_config(tmp_path)
    gap = ('not checked in this run', 'rule:LOAD', 'app:load', 'LOAD', 'run tests', ('app.py:12',))
    cache.keep_last(cfg, _slot(cache.REPO, 10, [gap], run='check'))
    assert cli.show(cfg, 'app.py:load', full=True) == 0
    shown = capsys.readouterr().out
    assert 'saved gap (check' in shown and 'at app.py:12' in shown, shown
    assert 'ran in 0 tests' not in shown
    assert cli.show(cfg, 'app.py:load') == 0
    assert 'saved gap' not in capsys.readouterr().out


def test_partial_web_gap_warns_only_about_its_own_packages_unreported_start(tmp_path, capsys):
    _write(tmp_path, {'shared.ts': 'export function read() { return 4 }\n'})
    cfg = load_config(tmp_path)
    for i, package in enumerate(('web', 'api')):
        _package(tmp_path, package)
        gap = ('not compared', 'not compared:READ', '', 'READ', 'inspect the input',
               ('shared.ts:read',), (f'gap in {package}',))
        cache.keep_last(cfg, _slot(f'vitest-partial:{package}', 4 + i, [gap]))
    cache.keep_last(cfg, started=('vitest:web', 20, 'vitest', 0))
    assert cli.show(cfg, 'shared.ts', full=True) == 0
    shown = capsys.readouterr().out
    first, second = shown.split('saved gap (partial vitest web/', 1)
    assert 'gap in api' in first and 'newer run did not report' not in first
    assert 'gap in web' in second and 'newer run did not report' in second


def test_an_observed_function_is_not_the_same_as_a_verified_agreement(tmp_path, capsys):
    _write(tmp_path, {'app.py': 'def load(): return 1\n'})
    cfg = load_config(tmp_path)
    gap = ('not checked in this run', 'rule:LOAD', 'app:load', 'LOAD', 'check input', ('app.py:load',))
    receipt = _slot(cache.REPO, 10, [gap], run='pytest')
    receipt['function_tests'] = {'app:load': ['tests/test_data.py::test_read']}
    cache.keep_last(cfg, receipt)
    assert cli.show(cfg, 'app.py', full=True) == 0
    shown = capsys.readouterr().out
    assert 'not checked in this run: LOAD' in shown and 'tests/test_data.py::test_read' in shown
    assert 'did not read its assertions' in shown and 'passed' not in shown


def test_unrelated_methods_do_not_give_a_top_level_function_their_gap_or_test_names(tmp_path, capsys):
    _write(tmp_path, {'app.py': 'def load(): pass\n\nclass Store:\n    def load(self): pass\n'})
    cfg = load_config(tmp_path)
    gap = ('not compared', 'not compared:READ', 'app:Store.load', 'READ', 'inspect inputs',
           ('app.py:Store.load',), ('missing method inputs',))
    receipt = _slot(cache.REPO, 10, [gap], run='pytest')
    receipt['function_tests'] = {'app:Store.load': ['tests/test_app.py::test_store']}
    cache.keep_last(cfg, receipt)
    for query in ('app.py:load', 'app.py:Missing.load'):
        assert cli.show(cfg, query, full=True) == 0
        shown = capsys.readouterr().out
        assert 'missing method inputs' not in shown and 'tests/test_app.py::test_store' not in shown, shown
    for query in ('app.py:Store.load', 'app.py:Store', 'app.py'):
        assert cli.show(cfg, query, full=True) == 0
        shown = capsys.readouterr().out
        assert 'missing method inputs' in shown and 'tests/test_app.py::test_store' in shown


def test_partial_web_report_can_postdate_another_start_still_pending(tmp_path, capsys):
    _write(tmp_path, {'shared.ts': 'export function read() { return 4 }\n'})
    cfg = load_config(tmp_path)
    _package(tmp_path, 'web')
    cache.keep_last(cfg, started=('vitest:web', 4, 'vitest', 0))
    gap = ('not compared', 'not compared:READ', '', 'READ', 'inspect the input',
           ('shared.ts:read',), ('missing test data',))
    cache.keep_last(cfg, _slot('vitest-partial:web', 5, [gap]))
    assert cli.show(cfg, 'shared.ts', full=True) == 0
    shown = capsys.readouterr().out
    assert 'a run did not report' in shown and 'newer run' not in shown, shown
    assert 'missing test data' in shown


def test_full_site_gap_reasons_stay_with_each_run_and_its_own_tests(tmp_path, capsys):
    _write(tmp_path, {'app.py': 'def load(): return 1\n', 'other.py': 'def load(): return 2\n'})
    cfg = load_config(tmp_path)
    def gap(place, reason):
        return ('not compared', 'not compared:LOAD', 'app:load', 'LOAD', 'inspect the input',
                (place,), (reason, 'flowguard:not-compared:review'))

    repo = _slot(cache.REPO, 10, [gap('app.py:load', 'no usable inputs')], run='pytest')
    repo['function_tests'] = {'app:load': ['tests/test_load.py::test_request[ok]']}
    partial = _slot(cache.PARTIAL, 15, [gap('app.py:load', 'incomplete calls')], run='pytest')
    for report in (repo, partial):
        cache.keep_last(cfg, report)
    cache.keep_last(cfg, started=(cache.PARTIAL, 20, 'pytest', 0))

    def view(query, *, full=False):
        assert cli.show(cfg, query, full=full) == 0
        return capsys.readouterr().out

    ordinary = view('app.py:load')
    assert ordinary.count('not compared (last run): LOAD') == 1
    assert all(s not in ordinary for s in ('no usable inputs', 'incomplete calls', 'test_request[ok]'))
    snapshot = cache.read_runs(cfg)
    for query in ('app.py:load', 'app.py'):
        shown = view(query, full=True)
        assert 'saved gap (partial pytest' in shown and 'saved gap (pytest' in shown, shown
        first, later = shown.split('saved gap (pytest', 1)
        assert 'incomplete calls' in first and 'newer run did not report' in first
        assert 'no usable inputs' not in first and 'test_request[ok]' not in first and 'ran in 0 tests' not in first
        assert 'no usable inputs' in later and 'incomplete calls' not in later
        assert 'tests/test_load.py::test_request[ok]' in later and 'did not read its assertions' in later
        assert 'flowguard:not-compared:' not in shown
    assert 'saved gap (' not in view('other.py:load', full=True)
    assert cache.read_runs(cfg) == snapshot
    cache.keep_last(cfg, _slot(cache.REPO, 25, run='pytest'))
    assert 'saved gap (' not in view('app.py:load', full=True)


def test_full_file_can_explain_unbound_lines_without_guessing_today_s_function(tmp_path, capsys):
    _write(tmp_path, {'app.py': 'def changed(): return 3\n', 'other.py': 'def changed(): return 4\n'})
    cfg = load_config(tmp_path)
    gap = ('not compared', 'not compared:READ', '', 'READ', 'inspect inputs', ('app.py:1',), ('indirect read',))
    missing = ('not checked in this run', 'not checked:LOAD', '', 'LOAD', 'run tests', ('app.py:1',), ('outside selection',))
    cache.keep_last(cfg, _slot(cache.REPO, 10, [gap, missing], run='check'))
    for query in ('app.py:changed', 'other.py'):
        assert cli.show(cfg, query, full=True) == 0
        assert 'indirect read' not in capsys.readouterr().out
    assert cli.show(cfg, 'app.py', full=True) == 0
    shown = capsys.readouterr().out
    assert 'indirect read' in shown and 'outside selection' in shown and 'at app.py:1' in shown
    assert 'ran in 0 tests' not in shown and 'passed' not in shown



def test_saved_web_gaps_with_same_title_do_not_borrow_another_package_s_evidence(tmp_path, capsys):
    _write(tmp_path, {'shared.ts': 'export function read() { return 4 }\n'})
    cfg = load_config(tmp_path)
    for i, package in enumerate(('web', 'api')):
        _package(tmp_path, package)
        gap = ('not compared', 'not compared:READ', '', 'READ', 'inspect the input',
               ('shared.ts:read',), (f'missing inputs in {package}',))
        cache.keep_last(cfg, _slot(f'vitest:{package}', 4 + i, [gap]))
    assert cli.show(cfg, 'shared.ts', full=True) == 0
    shown = capsys.readouterr().out
    assert 'saved gap (vitest api/' in shown, shown
    first, second = shown.split('saved gap (vitest web/', 1)
    assert 'missing inputs in api' in first and 'missing inputs in web' not in first
    assert 'missing inputs in web' in second and 'missing inputs in api' not in second
    assert 'ran in 0 tests' not in shown


def test_last_run_puts_real_blind_spots_first_and_shows_observed_test_counts(tmp_path, capsys):
    cfg = load_config(tmp_path)
    functions = [Line('not compared', f'not compared:jobs:f{index}', f'jobs:f{index}', f'f{index} (src/jobs.py:{index})',
                      'not a failure', (f'src/jobs.py:{index}',),
                      ('is async; its calls are not recorded', 'flowguard:not-compared:tests=2'))
                 for index in range(1, 6)]
    scope = Line('not compared', 'not compared:scope', '', 'src/loaded.py', 'check the import path',
                 ('src/loaded.py',), ('loaded by path', 'flowguard:not-compared:scope'))
    hard = Line('not compared', 'not compared:calc:fee', 'calc:fee', 'FEE (src/calc.py:7)', 'test both copies',
                ('src/calc.py:7',), ('no verified shared inputs', 'flowguard:not-compared:review',
                                     'flowguard:not-compared:tests=1'))
    zero = Line('not compared', 'not compared:auth:orphan_edit', 'auth:orphan_edit', 'orphan_edit (src/auth.py:18)',
                'run its tests or check this edit', ('src/auth.py:18',), ('flowguard:not-compared:tests=0',))
    other = Line('changed', 'changed:a', 'm:a', 'A returned a new value', '', ('a.py:1',), ('the input stayed the same',))
    test_ids = [f'tests/test_jobs.py::test_{name}' for name in ('first', 'second')]
    saved = _save_not_compared_receipt(cfg, [functions[0], zero, other, *functions[1:], hard, scope],
                                       function_tests={line.function: test_ids for line in functions} |
                                                      {'calc:fee': ['tests/test_calc.py::test_fee']})

    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    default = capsys.readouterr().out
    headings = [line.partition(' -> ')[0] for line in default.splitlines() if not line.startswith(' ')]
    assert headings[2:7] == ['not compared: src/loaded.py', 'not compared: FEE (src/calc.py:7)',
                             'not compared: orphan_edit (src/auth.py:18)', 'not compared: f1 (src/jobs.py:1)',
                             'changed: A returned a new value'], default
    assert default.count('    ran in 2 tests\n') == 5
    assert '    ran in 1 test\n' in default and '    ran in 0 tests\n' in default
    assert all(test_id not in default for test_id in test_ids)
    assert 'flowguard:not-compared:' not in default
    assert 'is async; its inputs and results were not recorded for sealed replay' in default
    assert 'its calls are not recorded' not in default

    assert cli.main(['--root', str(tmp_path), 'show', '--last', '--full']) == 0
    full = capsys.readouterr().out
    assert f'ran in 2 tests: {", ".join(test_ids)}; FlowGuard did not read their assertions' in full
    assert 'ran in 1 test: tests/test_calc.py::test_fee; FlowGuard did not read its assertions' in full
    assert 'ran in 0 tests' in full and '+1' not in full
    assert report_slot(cfg) == saved


def test_last_run_reads_legacy_evidence_without_treating_missing_test_lists_as_zero(tmp_path, capsys):
    cfg = load_config(tmp_path)
    legacy = [Line('not compared', f'not compared:old:{name}', f'old:{name}', f'{name} (old.py:{line})',
                   'not a failure', (f'old.py:{line}',), (reason,))
              for name, line, reason in [('unknown', 1, 'is async'), ('known', 2, 'uses external data'),
                                         ('uncalled', 3, 'ran in no test of this run'), ('invalid', 4, 'is async')]]
    saved = _save_not_compared_receipt(cfg, legacy, function_tests={'old:unknown': [], 'old:known': ['tests/test_old.py::test_known'],
                                                                  'old:invalid': 'tests/test_old.py::test_invalid'})
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    shown = capsys.readouterr().out
    assert shown.index('not compared: uncalled') < shown.index('not compared: unknown') < shown.index('not compared: known')
    assert shown.count('ran in 0 tests') == 1 and shown.count('ran in 1 test') == 1
    assert 'ran in no test of this run' in shown and '::test_invalid' not in shown
    assert report_slot(cfg) == saved


def test_the_time_line_names_the_change_size_as_each_receipt_counted_it():
    """7.0 counts the changed agreement functions a run observed; a receipt written before 7.0, which counted every
    changed function its comparison observed, keeps its number and its words."""
    from flowguard.intent import run_report, signals

    phases = {'baseline runs': 1.25, 'sealed compare': 0.5}
    current = signals.run_timing(phases, jobs={'baseline runs': 2}, changed=1, files=1, observations={'app:fee': 0.25},
                                 hooked=0)
    assert run_report._timing_lines(json.loads(json.dumps(current))) == [
        'time: baseline runs 1.2 s (2 jobs) for 1 changed agreement function in 1 file (0 methods hooked), '
        'sealed compare 0.5 s for 1 changed agreement function in 1 file (0 methods hooked)',
        'slowest observations: app:fee 0.250 s']
    old = json.loads('{"phases": [{"name": "baseline runs", "seconds": 3.0}], "changed": 152, "files": 40, '
                     '"observations": []}')
    assert run_report._timing_lines(old) == ['time: baseline runs 3.0 s for 152 changed functions in 40 files']


def test_partial_pytest_names_an_edited_rule_home_its_tests_did_not_verify(tmp_path, capsys):
    _window(tmp_path, days=3)
    source = tmp_path / "src/app/orders.py"
    source.write_text(source.read_text(encoding="utf-8").replace("days <= 3", "days <= 4"), encoding="utf-8")
    code, text = _static(tmp_path)
    assert code == 0 and 'not checked in this run: rule WINDOW (' in text, text

    # Pytest has the resolved home even when the static reader cannot prove the anchor binding.
    declaration = tmp_path / 'tests/intent/window.py'
    source = declaration.read_text(encoding='utf-8').replace('anchor="ACCEPT"', 'anchor="".join(("AC", "CEPT"))')
    declaration.write_text(source, encoding='utf-8')
    # Other tests neither select WINDOW's intent items nor call its home, and no test imports its module. Every
    # selected test ran, so the run names the home by its agreement, ACCEPT, once, with its rule in the detail, as it
    # names a marked rule home whose module a test imported without calling it.
    result = run(tmp_path, 'tests/test_other.py')
    assert result.returncode == 0, result.stdout + result.stderr
    line, = [line for line in result.stdout.splitlines() if line.startswith('not checked in this run: ')]
    assert line == ('not checked in this run: ACCEPT (orders.py:2) not reached by the selected tests '
                    '-> run or add a test that calls it'), line
    capsys.readouterr()
    assert cli.main(['--root', str(tmp_path), 'show', '--last']) == 0
    shown = capsys.readouterr().out.splitlines()
    # The pytest run's receipt comes first; the check --static receipt after it keeps its own `rule WINDOW` line.
    # show --last spells the whole path the terminal shortens.
    later = [at for at in range(1, len(shown)) if ' last run: ' in shown[at]]
    own = shown[:later[0]] if later else shown
    saved = ('not checked in this run: ACCEPT (src/app/orders.py:2) not reached by the selected tests '
             '-> run or add a test that calls it')
    assert 'last run: partial pytest' in own[0] and [text for text in own if text.startswith('not checked in this run: ')] \
        == [saved], shown
    at = own.index(saved)
    assert own[at + 1:at + 4] == ['    the home of rule WINDOW', '    at src/app/orders.py:2', '    finding same:ACCEPT'], shown

    # Selecting a green rows item with no rows still does not compare the home: the same one line names it.
    declaration.write_text(source.partition('WINDOW.rows(')[0], encoding='utf-8')
    result = run(tmp_path, 'tests/intent', '-k', 'rows')
    assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
    assert [text for text in result.stdout.splitlines() if text.startswith('not checked in this run: ')] == [line], result.stdout
    declaration.write_text(source, encoding='utf-8')

    result = run(tmp_path)
    assert result.returncode == 1 and 'red: rule WINDOW' in result.stdout, result.stdout + result.stderr
    assert 'not checked in this run: ' not in result.stdout, result.stdout


def _catch_example(root):
    from flowguard.intent import ledger
    source = 'export function get() {try {work()} catch {return false} try {save()} catch {return 1}}'
    _write(root, {'.flowguard/ledger.toml': '# sample\n', 'web/app.ts': source, 'web/vitest.config.mjs': '',
                  'admin/app.ts': source, 'admin/vitest.config.mjs': ''})
    cfg = load_config(root)
    files = {}
    for package in ['web', 'admin']:
        path = root / package / 'app.ts'
        sites = [dict(key=f'{package}/app.ts:get:any', line=1, column=i + 1, id=f'{package}-{i}')
                 for i in [source.index('catch'), source.rindex('catch')]]
        files[path.as_posix()] = dict(points=[], reach=dict(safe=True, source=common.content_digest(path), sites=sites))
    data = dict(reach=dict(ledger=ledger.reach_digest(cfg), commit='d' * 40), files=files)
    tests = dict(total_files=2, selection_known=True, filters=[], end=None,
                 modules={task: dict(file=f'{task}.test.ts', cases={task: dict(name='same', name_match=None, state='passed')},
                                     project='', state='passed', errors=0) for task in ['first', 'second']})
    records = [dict(handler_tests=[task], handler_sites={site['id']: [task] if i == 0 else []
                                                        for i, site in enumerate(files[(root / 'web/app.ts').as_posix()]['reach']['sites'])})
               for task in tests['modules']]
    return cfg, data, tests, records


@pytest.mark.parametrize('condition', ['complete', 'missing', 'unknown', 'other', 'partial', 'late', 'failed-write',
                                        'ended', 'changed', 'ledger', 'skipped', 'unloaded', 'invalid', 'stale-call',
                                        'old-worker', 'dynamic-skip', 'only-skipped-hit'])
def test_catch_reach_requires_matching_plans_and_complete_native_workers(tmp_path, condition):
    from flowguard.intent import vitest
    cfg, data, tests, records = _catch_example(tmp_path)
    problems = []
    if condition == 'missing':
        records.pop()
    elif condition == 'unknown':
        tests['total_files'] = None
    elif condition == 'other':
        tests = None
    elif condition == 'partial':
        tests['filters'] = ['file']
    elif condition == 'late':
        records[0]['handler_tests'] = ['second']
    elif condition == 'failed-write':
        problems.append('write failed')
    elif condition == 'ended':
        tests['end'] = dict(reason='interrupted', unhandled_errors=0)
    elif condition == 'changed':
        (tmp_path / 'web/app.ts').write_text('export const x = 1;')
    elif condition == 'ledger':
        (tmp_path / '.flowguard/ledger.toml').write_text('# different')
    elif condition == 'skipped':
        tests['modules']['second']['cases']['second']['state'] = 'skipped'
        records.pop()
    elif condition == 'unloaded':
        for item in records:
            item['handler_sites'] = {}
    elif condition == 'invalid':
        records[0]['handler_sites'] = {'bogus': ['first']}
    elif condition == 'old-worker':
        records.append(dict(handler_tests=['second'], handler_sites={}))
    elif condition in ('dynamic-skip', 'only-skipped-hit'):
        tests['modules']['second']['cases']['second']['state'] = 'skipped'
        if condition == 'only-skipped-hit':
            records[0]['handler_sites'][next(iter(records[0]['handler_sites']))] = []
    elif condition == 'stale-call':
        records[0]['handler_sites'][next(iter(records[0]['handler_sites']))] = ['unrelated']
    reach = vitest._catch_reach(cfg, data, records, tests, vitest._test_report(tests), tmp_path / 'web', problems)
    if condition not in ('complete', 'skipped', 'unloaded', 'dynamic-skip', 'only-skipped-hit'):
        assert reach is None
        return
    assert reach['commit'] == 'd' * 40 and set(reach['sources']) == {'web/app.ts'}
    a, b = reach['sites']
    assert a[:2] == b[:2] == ['web/app.ts:get:any', 1] and a[2] < b[2]
    if condition != 'complete' and condition != 'unloaded':
        assert reach['skipped'] == 1
    if condition == 'unloaded':
        assert a[-1] is b[-1] is None
    elif condition == 'only-skipped-hit':
        assert a[-1] is None and b[-1] == []
    else:
        assert a[-1] == ['first.test.ts::same'] + (['second.test.ts::same'] if condition == 'complete' else [])
        assert b[-1] == []


def test_vitest_catch_report_preserves_full_test_names_on_demand(tmp_path, capsys):
    from flowguard.intent import vitest
    cfg, data, tests, records = _catch_example(tmp_path)
    reach = vitest._catch_reach(cfg, data, records, tests, vitest._test_report(tests), tmp_path / 'web', [])
    names = [f'test-{i}.test.ts::accepts input' for i in range(5)]
    reach['sites'][0][-1] = names
    scope = 'vitest:web'
    cache.keep_last(cfg, dict(_slot(scope, 10.0), handler_reach=reach),
                    release=tmp_path / 'plan.json', release_started=9.0)
    for full in (False, True):
        assert cli.show_last(cfg, full=full) == 0
        text = capsys.readouterr().out
        assert 'not reached: web/app.ts:' in text
        assert ', '.join(names[:3]) in text
        assert ('(+2 more; show --last --full)' in text) != full
        assert (', '.join(names) in text) == full
    assert report_slot(cfg, scope)['handler_reach'] == reach


def test_catch_reports_keep_the_last_complete_observation_in_its_package(tmp_path, capsys):
    from flowguard.intent import ledger, vitest
    cfg, data, tests, records = _catch_example(tmp_path)
    plan = tmp_path / 'plan.json'
    scope = 'vitest:web'
    reach = vitest._catch_reach(cfg, data, records, tests, vitest._test_report(tests), tmp_path / 'web', [])
    cache.keep_last(cfg, dict(_slot(scope, 10.0), handler_reach=reach), release=plan, release_started=9.0)
    cache.keep_last(cfg, _slot('vitest:admin', 11.0), release=plan, release_started=10.0)
    cache.keep_last(cfg, _slot(scope, 12.0), release=plan, release_started=11.0)
    assert report_slot(cfg, 'vitest:admin').get('handler_reach') is None
    assert report_slot(cfg, scope)['handler_reach'] == reach
    assert cli.show_last(cfg) == 0
    details = capsys.readouterr().out
    assert 'Vitest handler reach' in details and 'web/app.ts:' in details and 'admin/app.ts:' not in details
    assert '1 reached, 1 not reached' in details and 'dddddddddddd' in details
    (tmp_path / 'web/app.ts').write_text('export const code = 1;')
    assert 'not reached: web/app.ts:' not in '\n'.join(ledger.handler_report(cfg, runs=cache.read_runs(cfg)))
    (tmp_path / 'web/vitest.config.mjs').unlink()
    assert not ledger.handler_report(cfg)


@pytest.mark.parametrize('name', ['same', 'line\nbreak', 'name\u00a0with space', 'emoji 👩‍💻'])
def test_catch_reach_identifies_just_one_of_two_identically_named_tests(tmp_path, name):
    from flowguard.intent import vitest
    cfg, data, tests, records = _catch_example(tmp_path)
    module = tests['modules']['first']
    module['cases']['first']['name'] = name
    module['cases']['twin'] = dict(module['cases']['first'])
    records[0]['handler_tests'].append('twin')
    problems = []
    reach = vitest._catch_reach(cfg, data, records, tests, vitest._test_report(tests), tmp_path / 'web', problems)
    assert not problems and reach, problems
    label, other = reach['sites'][0][-1]
    assert label.startswith('first.test.ts::') and label.endswith(' [first]') and label.isprintable()
    assert other == 'second.test.ts::same'


def test_damaged_package_cannot_hide_other_catch_observations(tmp_path):
    from flowguard.intent import ledger, vitest
    cfg, data, tests, records = _catch_example(tmp_path)
    tests['modules']['second']['cases']['second']['state'] = 'skipped'
    evidence = vitest._catch_reach(cfg, data, records[:1], tests, vitest._test_report(tests), tmp_path / 'web', [])
    plan = tmp_path / 'plan.json'
    for package, result in [('admin', dict(evidence, sites=[False])), ('web', evidence)]:
        cache.keep_last(cfg, dict(_slot('vitest:' + package, 9.0), handler_reach=result), release=plan, release_started=8.0)
    for runs in [None, cache.read_runs(cfg)]:
        text = ' '.join(ledger.handler_report(cfg, runs=runs))
        assert '(admin): unknown; invalid handler observation row' in text
        assert '(web): 1 reached, 1 not reached' in text
        assert '1 skipped or excluded' in text and 'matching sources only' in text


def test_recover_a_hidden_verdict_using_only_the_installed_project_instruction(tmp_path, capsys):
    from tests.intent_engine.test_default_runtime_signals import _project, _run

    policy = _project(tmp_path, '''
        # flowguard: same WINDOW ref
        def quote(days: int) -> bool:
            return days <= 3
        # flowguard: same WINDOW
        def export(days: int) -> bool:
            return days <= 3
    ''', '''
        from policy import quote, export
        def test_boundary():
            assert not quote(4) and export(1)
    ''')
    assert cli.init(load_config(tmp_path)) == 0
    instruction = next(line for line in (tmp_path / 'AGENTS.md').read_text(encoding='utf-8').splitlines()
                       if line.startswith('2. '))
    start, boundary = policy.read_text(encoding='utf-8').rsplit('<= 3', 1)
    policy.write_text(start + '<= 4' + boundary, encoding='utf-8')
    run = _run(tmp_path)
    assert run.returncode == 1 and 'red: same WINDOW' in run.stdout, run.stdout + run.stderr
    title = _cli_fixture.block(run)[0]
    visible = run.stdout.splitlines()[0]
    assert title not in visible and 'red: same WINDOW' not in visible
    command = re.search(r'when the output was cut, read it with `python -m flowguard ([^`]+)`', instruction)
    assert command, instruction
    capsys.readouterr()
    assert _cli_fixture.main(command[1].split(), cwd=tmp_path) == 0
    shown = capsys.readouterr().out
    assert title in shown.splitlines(), shown
    assert 'red: same WINDOW' in shown and 'days=4' in shown, shown
