"""The public check route must use cached facts without changing their conclusion."""
from pathlib import Path
from contextlib import closing
import os
import sqlite3
import subprocess
import sys
import time

import pytest

from tests.intent_engine import _cli_fixture as cli_fixture

from flowguard.intent import cache, cli
from flowguard.structure import build
from test_cli import project
from tests.intent_engine._source_fixture import source_sessions


def git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), '-c', 'user.name=control', '-c', 'user.email=control@example.invalid',
                           *arguments], check=True, capture_output=True).stdout.decode().strip()


# Keep the existing import for other test modules; the shared launcher owns the spy.
calls = cli_fixture.calls

@pytest.mark.parametrize('wrong,expected', [(False, 0), (True, 1)])
def test_unchanged_check_runs_zero_rules_and_preserves_a_cached_red(tmp_path, monkeypatch, capsys, wrong, expected):
    _, cfg = project(tmp_path, wrong=wrong)
    cli.init(cfg)
    assert cli_fixture.check(cfg) == expected
    before = cache.read(cfg)
    capsys.readouterr()
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == expected
    assert observed == []
    after = cache.read(cfg)
    assert after['results'] == before['results']
    assert after['collection'] == before['collection']
    assert after['attempt'] == before['attempt'], 'reuse must not manufacture a new complete run'
    text = capsys.readouterr().out
    assert len(text.splitlines()) <= 10
    # the reused red keeps its line; green, the first line alone
    reds = [line for line in cli_fixture.block(text)[1:] if line.startswith('red: rule LIMIT: ')]
    assert len(reds) == 1 if wrong else cli_fixture.block(text)[1:] == [], text


def test_removing_the_last_rule_cannot_bypass_the_history_check(tmp_path, capsys):
    root, cfg = project(tmp_path)
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'rule to preserve')
    (cfg.intent / 'policy.py').unlink()
    assert cli_fixture.check(cfg) == 1
    for report in (capsys.readouterr().out, cli_fixture.last(root)):
        assert 'rule removed without' in report and 'LIMIT' in report, report
        assert 'restore the rule ID and its bindings' in report, report
        assert 'supersedes=' not in report and 'retired=' not in report, report


def test_partial_ordinary_pytest_preserves_complete_collection_without_false_red(tmp_path):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    assert cli_fixture.check(cfg) == 0
    before = cache.read(cfg)['collection']
    test = root / 'tests/test_platform.py'
    test.write_text('import pytest\n@pytest.mark.skipif(True, reason="other platform")\ndef test_platform(): assert True\n')
    result = subprocess.run([sys.executable, '-c',
        'import sys;sys.path.insert(0,sys.argv.pop(1));import pytest;raise SystemExit(pytest.main(sys.argv[1:]))',
        str(Path(cli.__file__).resolve().parents[2]), '-q', str(test)], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    data = cache.read(cfg)
    assert data['attempt']['sentinel'] is None and data['attempt']['collected'] == 0
    assert data['collection'] == before
    from flowguard.intent.loader import load
    issues, lines = cli._cache_findings(cfg, load(cfg), data)
    assert not [issue for issue in issues if issue.name == 'collection:intent'], issues


def test_a_new_corrected_row_attaches_real_old_code_proof_to_existing_result(tmp_path, capsys):
    root, cfg = project(tmp_path, wrong=True)
    intent = cfg.intent / 'policy.py'
    new = intent.read_text()
    intent.write_text('\n'.join(line for line in new.splitlines() if '.rows(' not in line) + '\n')
    cli.init(cfg)
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'previous code accepted the fourth day')
    baseline = git(root, 'rev-parse', 'HEAD')
    source = root / (root.name + '.py')
    source.write_text(source.read_text().replace('days <= 4', 'days <= 3'))
    intent.write_text(new)
    assert cli_fixture.check(cfg) == 0
    data = cache.read(cfg)
    proofs = [proof for result in data['results']['LIMIT']['items'].values() for proof in result.get('proven_rows', [])]
    assert len(proofs) == 1 and proofs[0]['status'] == 'proven'
    assert proofs[0]['homes'][0]['actual'] == 'True'
    assert proofs[0]['base'] == baseline, 'old-code proof must name the real previous commit'
    assert len(capsys.readouterr().out.splitlines()) <= 10


@pytest.mark.parametrize('added', [1, 2])
def test_new_passing_rows_do_not_lock_check_against_its_own_map(tmp_path, capsys, added):
    """Old-code proofs run before check writes them; one new row or several never waits on itself."""
    root, cfg = project(tmp_path)
    cli.init(cfg)
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'committed rule with one literal row')
    intent = cfg.intent / 'policy.py'
    rows = [(2, 'second day accepted'), (1, 'first day accepted')][:added]
    intent.write_text(intent.read_text() + ''.join(
        f"LIMIT.rows(row(days={days},expect=True,why={why!r}))\n" for days, why in rows))
    started = time.perf_counter()
    status = cli_fixture.check(cfg)
    elapsed = time.perf_counter() - started
    text = capsys.readouterr()
    assert 'database is locked' not in text.out + text.err
    assert status == 0, text.out + text.err
    assert elapsed < 30, f'check waited {elapsed:.1f} s on its own SQLite lock'
    data = cache.read(cfg)
    assert data['attempt']['sentinel'] == 'ok'
    assert all(value['verdict'] == 'ok' for value in data['results']['LIMIT']['items'].values())


def test_changed_source_selects_ordinary_pytest_after_a_screen_consumed_the_map_delta(tmp_path, monkeypatch):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    test = root / 'tests/test_actual.py'
    test.write_text(f'from {root.name} import accept\ndef test_actual(): assert not accept(4)\n')
    assert cli_fixture.check(cfg) == 0
    assert cache.read(cfg)['tests']['tests/test_actual.py::test_actual']['outcome'] == 'passed'
    source = root / (root.name + '.py')
    timestamp = source.stat()
    source.write_text(source.read_text().replace('days <= 3', 'days <= 4'))
    # Reproduce the real same-size/same-timestamp bytecode collision deterministically.
    os.utime(source, ns=(timestamp.st_atime_ns, timestamp.st_mtime_ns))
    build(root).close()
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 1
    assert any('tests/test_actual.py::test_actual' in command or 'tests/test_actual.py' in command for command in observed)
    assert cache.read(cfg)['tests']['tests/test_actual.py::test_actual']['outcome'] == 'failed'


def test_static_transitive_helper_and_conftest_content_are_test_dependencies(tmp_path, monkeypatch):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    helper = root / 'test_helper.py'
    helper.write_text('def value(): return 3\n')
    conftest = root / 'tests/conftest.py'
    conftest.write_text((conftest.read_text() if conftest.exists() else '') + '\nimport pytest\nfrom test_helper import value\n@pytest.fixture\ndef supplied(): return value()\n')
    (root / 'tests/test_ordinary.py').write_text('def test_actual(supplied): assert supplied == 3\n')
    assert cli_fixture.check(cfg) == 0
    cached = cache.read(cfg)
    assert not cached['test_deps']['tests/test_ordinary.py']['unknown']
    assert not cached['deps']['LIMIT']['reasons']
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0
    assert observed == [], 'a closed unchanged fixture does not start another Session'
    reused = cache.read(cfg)
    for field in ('results', 'deps', 'attempt', 'collection', 'tests', 'test_deps', 'test_collection'):
        assert reused[field] == cached[field], f'reuse must not refresh {field}'
    # A new file changes the declared project-listing input even when its code
    # is unrelated. Recheck once; this is distinct from the unchanged case.
    (root / 'unrelated.py').write_text('UNRELATED = 123\n')
    assert cli_fixture.check(cfg) == 0
    assert len(observed) == 1 and '--flowguard-rules=LIMIT' in observed[0]
    observed.clear()
    helper.write_text('def value(): return 42\n')
    build(root).close()
    assert cli_fixture.check(cfg) == 1
    assert len(observed) == 1
    assert any('tests/test_ordinary.py' in command for command in observed)
    assert cache.read(cfg)['tests']['tests/test_ordinary.py::test_actual']['outcome'] == 'failed'


def test_unresolved_import_rechecks_shared_scope_in_one_session(tmp_path, monkeypatch, capsys):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    (root / 'tests/test_static.py').write_text('def test_static(): assert True\n')
    (root / 'tests/test_dynamic.py').write_text('import importlib\ndef test_dynamic(): assert importlib.import_module("json").loads("3") == 3\n')
    assert cli_fixture.check(cfg) == 0
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0
    assert len(observed) == 1
    assert 'tests/test_dynamic.py' in observed[0]
    assert 'tests/test_static.py' in observed[0], 'opaque input may affect another test in the shared Session'
    assert '--flowguard-rules=LIMIT' in observed[0]
    shown = capsys.readouterr().out
    assert 'selected all configured test files and intent checks' in shown
    assert 'tests/test_dynamic.py: unverified external' in cli_fixture.last(root)


@pytest.mark.parametrize('variation', ['plain', 'other_test', 'custom_collector'])
def test_incremental_paths_group_only_complete_flat_directories(tmp_path, monkeypatch, variation):
    root, cfg = project(tmp_path)
    (root / 'tests/test_flowguard_intent.py').write_text(cli.SENTINEL)
    folder = root / 'tests/cases'
    folder.mkdir()
    shared = root / 'shared.py'
    shared.write_text('def value(): return 17\n')
    for label in ('first', 'second'):
        (folder / f'test_{label}.py').write_text(f'from shared import value\ndef test_{label}(): assert value() == 17\n')
    if variation == 'other_test':
        (folder / 'test_other.py').write_text('def test_other(): assert True\n')
    if variation == 'custom_collector':
        (root / 'conftest.py').write_text('def pytest_pycollect_makemodule(module_path, parent): return None\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    prior = cache.read(cfg)
    monkeypatch.setenv('FLOWGUARD_TIMING', '1')
    shared.write_text('def value(): return 111\n')
    launched = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 1
    native_output = (cfg.cache / 'check-output.txt').read_text(encoding='utf-8')
    assert len(launched) == 1
    assert all(f'tests/cases/test_{label}.py' in launched[0] for label in ('first', 'second'))
    assert ('FlowGuard pytest collection paths: 4 -> 3' in native_output) is (variation == 'plain'), native_output
    readings = cache.read(cfg)['tests']
    first, second = ('tests/cases/test_first.py::test_first', 'tests/cases/test_second.py::test_second')
    assert readings[first]['outcome'] == readings[second]['outcome'] == 'failed'
    assert native_output.index(first) < native_output.index(second)
    assert '2 failed, 1 passed' in native_output
    if variation == 'other_test':
        assert readings['tests/cases/test_other.py::test_other'] == prior['tests']['tests/cases/test_other.py::test_other']


def test_child_only_source_change_is_rechecked_without_global_footprints(tmp_path):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    child = root / 'worker.py'
    child.write_text('raise SystemExit(0)\n')
    # The retired child bootstrap no longer replaces standard timestamp-based module bytecode.
    # Execute the actual script path; its same-size/mtime change must still select this test.
    (root / 'tests/test_child.py').write_text('from subprocess import run as launch\nfrom pathlib import Path\nimport sys\ndef test_child(): assert launch([sys.executable, str(Path(__file__).resolve().parents[1] / "worker.py")]).returncode == 0\n')
    assert cli_fixture.check(cfg) == 0
    timestamp = child.stat()
    child.write_text('raise SystemExit(4)\n')
    os.utime(child, ns=(timestamp.st_atime_ns, timestamp.st_mtime_ns))
    build(root).close()
    assert cli_fixture.check(cfg) == 1
    assert cache.read(cfg)['tests']['tests/test_child.py::test_child']['outcome'] == 'failed'


def test_all_runs_real_pytest_even_without_intent(tmp_path):
    (tmp_path / 'pyproject.toml').write_text('[tool.flowguard]\n')
    (tmp_path / 'test_actual.py').write_text('def test_wrong(): assert False\n')
    from flowguard.intent.config import load_config
    assert cli_fixture.check(load_config(tmp_path), everything=True) == 1


def test_changed_dependency_rechecks_the_parent_in_one_real_pytest_session(tmp_path, monkeypatch, capsys):
    from test_composition import project as composed, CODE
    model, _, module = composed(tmp_path)
    cfg = model.cfg
    cli.init(cfg)
    assert cli_fixture.check(cfg) == 0
    capsys.readouterr()
    cached = cache.read(cfg)
    assert any(part.get('own_contract', {}).get('complete') for part in cached['results']['STANDING']['items'].values())
    source = cfg.root / (module + '.py')
    source.write_text(source.read_text().replace('if ended > 3:', 'if not ended <= 3:'))
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0
    assert len(observed) == 1
    # File-grained input identity includes the child's source for CHECKOUT too.
    # An old own_contract never cuts that changed dependency out of this Session.
    assert '--flowguard-rules=CHECKOUT,STANDING,STANDING_CHECKOUT' in observed[0]
    checked = cache.read(cfg)
    assert checked['attempt']['stamp'] > cached['attempt']['stamp']
    assert checked['results']['CHECKOUT']['items']
    assert capsys.readouterr().out == ''
    flows = list(checked['results']['STANDING_CHECKOUT']['items'].values())
    assert len(flows) == 1 and flows[0]['verdict'] == 'ok'
    assert flows[0]['finite']['exhausted'] and flows[0]['finite']['states'] == 3
    assert flows[0]['runtime']['observed_edges'] == [['case', 'standing'], ['standing', 'checkout']]
    assert flows[0]['runtime']['cases'] == 1 and flows[0]['runtime']['checked_relations'] == 2
    assert any('unexecuted source routes remain unverified' in note for note in flows[0]['info'])
    assert all(not checked['deps'][rule]['reasons'] for rule in ('CHECKOUT', 'STANDING', 'STANDING_CHECKOUT'))
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as connection:
        receipts = connection.execute("SELECT item,stamp FROM result WHERE rule IN ('CHECKOUT','STANDING') ORDER BY item").fetchall()
    assert receipts
    observed.clear()
    assert cli_fixture.check(cfg) == 0
    assert observed == [], 'the finite/runtime proof has closed inputs; rereading cannot fabricate a fresh run'
    reused = cache.read(cfg)
    assert reused['attempt'] == checked['attempt'] and reused['collection'] == checked['collection']
    for rule in ('CHECKOUT', 'STANDING', 'STANDING_CHECKOUT'):
        assert reused['results'][rule] == checked['results'][rule]
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as connection:
        assert connection.execute("SELECT item,stamp FROM result WHERE rule IN ('CHECKOUT','STANDING') ORDER BY item").fetchall() == receipts
    observed.clear()
    assert cli_fixture.check(cfg, everything=True) == 0
    assert len(observed) == 1 and not any(str(arg).startswith('--flowguard-rules=') for arg in observed[0])


    # Missing a direct reading is genuinely unverified; nested standing cannot
    # be silently relabelled as the model's declared direct caller.
    case = cfg.root / 'tests/test_case.py'
    original = case.read_text()
    missing = original.replace('    app.refusal(ended,suspended,owed)\n', '', 1)
    assert missing != original
    case.write_text(missing)
    observed.clear()
    assert cli_fixture.check(cfg) == 0 and len(observed) == 1
    uncertain = cache.read(cfg)
    assert uncertain['tests']['tests/test_case.py::test_case']['outcome'] == 'passed'
    unknown = list(uncertain['results']['STANDING_CHECKOUT']['items'].values())
    assert unknown and unknown[0]['verdict'] == 'grey' and not unknown[0]['red']
    assert any('declared direct caller edge' in reason for reason in unknown[0]['grey'])
    observed.clear()
    assert cli_fixture.check(cfg) == 0 and len(observed) == 1
    assert cache.read(cfg)['attempt']['stamp'] > uncertain['attempt']['stamp']

    # Both direct readings now exist, but their order is certainly forbidden.
    pair = '    app.refusal(ended,suspended,owed)\n    result=app.checkout(ended,suspended,owed,stock)\n'
    reverse = '    result=app.checkout(ended,suspended,owed,stock)\n    app.refusal(ended,suspended,owed)\n'
    assert pair in original
    case.write_text(original.replace(pair, reverse, 1))
    observed.clear()
    assert cli_fixture.check(cfg) == 1 and len(observed) == 1
    broken = cache.read(cfg)
    assert broken['tests']['tests/test_case.py::test_case']['outcome'] == 'passed'
    rejected = list(broken['results']['STANDING_CHECKOUT']['items'].values())
    assert rejected and rejected[0]['verdict'] == 'red'
    assert any('runtime path case -> checkout is not allowed' in reason for reason in rejected[0]['red'])

def test_the_scenario_test_body_runs_once_while_sealed_points_complete_its_flow(tmp_path, monkeypatch, capsys):
    # Design 4.5, 8: the lower contracts' other inputs are the scenario test's recorded calls evaluated sealed.
    # The test body itself runs exactly as often as pytest runs it: once in the one real pytest session.
    from test_composition import project as composed, git as commit
    model, _, _ = composed(tmp_path)
    cfg = model.cfg
    case = cfg.root / 'tests/test_case.py'
    first = '    app.refusal(ended,suspended,owed)\n'
    case.write_text(case.read_text().replace(first, "    with open(__file__ + '.runs', 'a') as log:\n"
                                                    "        log.write('run\\n')\n" + first, 1))
    commit(cfg.root, 'add', 'tests/test_case.py')
    commit(cfg.root, 'commit', '-qm', 'Count the scenario test body')
    cli.init(cfg)
    observed = calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0
    capsys.readouterr()
    assert len(observed) == 1
    assert (cfg.root / 'tests/test_case.py.runs').read_text() == 'run\n'
    results = cache.read(cfg)['results']
    flows = list(results['STANDING_CHECKOUT']['items'].values())
    assert len(flows) == 1 and flows[0]['verdict'] == 'ok', flows
    for rule in ('STANDING', 'CHECKOUT'):
        items = results[rule]['items'].values()
        assert items and all(part['verdict'] == 'ok' for part in items), (rule, items)
        assert any(part.get('own_contract', {}).get('complete') for part in items), (rule, items)


def test_flows_are_rechecked_even_without_any_decision_rules(tmp_path, capsys):
    from flowguard.intent.config import load_config
    from tests.intent_engine.test_unverified_outcome import _owner_flow

    root = _owner_flow(tmp_path / 'project', tmp_path, ['store', 'ship'])
    cfg = load_config(root)
    source = root / 'docs_mod.py'
    before = source.read_text() + '\n\ndef cycle(doc):\n    store(doc)\n    ship(doc)\n'
    source.write_text(before)
    (root / 'tests/test_docs.py').write_text(
        'from docs_mod import Doc, cycle\n\n'
        'def test_cycle():\n'
        '    doc = Doc()\n'
        '    cycle(doc)\n'
        '    assert doc.state\n')
    assert cli_fixture.check(cfg) == 0
    saved, = cache.read(cfg)['results']['STORE_THEN_SHIP']['items'].values()
    assert saved['verdict'] == 'ok', saved
    capsys.readouterr()

    source.write_text(before.replace('    store(doc)\n    ship(doc)\n', '    ship(doc)\n    store(doc)\n'))
    assert cli_fixture.check(cfg) == 1
    output = capsys.readouterr().out
    assert 'red: flow STORE_THEN_SHIP:' in output and 'runtime starts at shipped' in output, output


@pytest.mark.parametrize('changed', ['source', 'helper', 'test'])
def test_navigation_does_not_claim_an_ordinary_trace_is_a_current_reading(tmp_path, capsys, changed):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    helper = root / 'support.py'
    helper.write_text(f'from {root.name} import accept\ndef allowed(): return accept(2)\n')
    test = root / 'tests/test_actual.py'
    test.write_text('from support import allowed\ndef test_actual(): assert allowed()\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    capsys.readouterr()
    target = root.name + ':accept'
    assert cli.show(cfg, target) == 0
    current = capsys.readouterr().out
    assert 'inputs: last observed' not in current
    assert not cache.read(cfg)['traces']
    path = root / (root.name + '.py') if changed == 'source' else helper if changed == 'helper' else test
    path.write_text(path.read_text() + '\n# changed version\n')
    assert cli.show(cfg, target) == 0
    stale = capsys.readouterr().out
    assert 'inputs: last observed' not in stale
    assert not cache.read(cfg)['traces']


def test_direct_pytest_preserves_its_real_reading_and_show_leaves_no_footprint(tmp_path, capsys):
    root, cfg = project(tmp_path)
    cli.init(cfg)
    test = root / 'tests/test_actual.py'
    test.write_text(f'from {root.name} import accept\ndef test_actual(): assert accept(2)\n')
    assert cli_fixture.check(cfg, everything=True) == 0
    capsys.readouterr()
    nodeid = 'tests/test_actual.py::test_actual'
    before = cache.read(cfg)
    assert before['tests'][nodeid]['outcome'] == 'passed'
    assert not before['traces']
    result = subprocess.run([sys.executable, '-c',
        'import sys;sys.path.insert(0,sys.argv.pop(1));import pytest;raise SystemExit(pytest.main(sys.argv[1:]))',
        str(Path(cli.__file__).resolve().parents[2]), '-q', str(test)], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    after = cache.read(cfg)
    assert after['tests'][nodeid]['outcome'] == 'passed'
    assert after['tests'][nodeid]['stamp'] > before['tests'][nodeid]['stamp']
    assert not after['traces']
    assert cli.show(cfg, root.name + ':accept') == 0
    output = capsys.readouterr().out
    assert 'inputs: last observed' not in output
    assert not cache.read(cfg)['traces']
