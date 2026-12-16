"""Grey is "unverified", never "passed" (design 4.3).

- A grey intent item has its own pytest outcome: `U` with -q, `UNVERIFIED` with -v, `N unverified` in the
  summary; the exit status does not change, and no warning, skip or xfail is involved.
- A changed function that can no longer be compared in the sealed environment is `not compared` with its
  reason, never a failure (design 4.5, 6.4).
- `check --all`: a grey rule that quotes the owner's words fails; nothing exempts it (the `[unverified]` section of
  `.flowguard/ledger.toml` that did was removed in 5.0 and is a red input line of its own).
"""
from pathlib import Path
import subprocess
import sys
import textwrap

from flowguard.intent import ledger
import re

from tests.intent_engine._cli_fixture import block, display_text, last, unchecked

SOURCE = str(Path(__file__).resolve().parents[2])
REASON = '这个判断现在会写审计文件，回放会被拦住；它由 test_standing 的断言守住，不再回放比较'
UNVERIFIED_SECTION = ("red: ledger.toml: [unverified] was removed in 5.0 -> delete the section; nothing replaces it: restore each "
                      "rule's observability so it is checked again")


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                           *arguments], check=True, capture_output=True, text=True, timeout=60).stdout


def _project(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n.pytest_cache/\n', encoding='utf-8')
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n'
                                         'addopts = "-p flowguard.intent.plugin"\n', encoding='utf-8')
    (root / 'tests/test_flowguard_intent.py').write_text(
        'def test_flowguard_intent(request):\n    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n', encoding='utf-8')
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'baseline')
    return root


def _pytest(root, *options, env=None):
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))'
    result = subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '-p', 'no:cacheprovider', *options],
                            cwd=root, capture_output=True, text=True, timeout=180, env=env)
    return result, display_text(result)


def _cli(root, *arguments):
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); from flowguard.__main__ import main; raise SystemExit(main(sys.argv[1:]))'
    result = subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '--root', str(root), *arguments],
                            cwd=root, capture_output=True, text=True, timeout=300)
    return result, display_text(result)


ASSUMED = {
    'policy.py': '''
        # flowguard: same LIMIT
        def limit(days: int) -> bool:
            return days <= 3
    ''',
    'tests/test_policy.py': '''
        from policy import limit
        def test_limit():
            assert limit(2) is True
    ''',
    'tests/intent/limit.py': '''
        from flowguard.intent import rule, row
        @rule("LIMIT_RULE", decides="limit", fields={"days": int}, source="assumed: at most three days", anchor="LIMIT")
        def LIMIT_RULE(days):
            return days <= 3
        LIMIT_RULE.rows(row(days=4, expect=False, why="the fourth day stays refused"))
    ''',
}


def test_a_grey_intent_item_is_unverified_even_with_warnings_as_errors(tmp_path):
    root = _project(tmp_path / 'p', ASSUMED)
    quiet, text = _pytest(root, '-q', '-W', 'error')
    assert quiet.returncode == 0, text
    progress = text.splitlines()[0]
    assert 'U' in progress and 'F' not in progress and 's' not in progress.lower().replace('u', ''), text
    assert '1 unverified' in text and 'warning' not in text.lower() and 'skipped' not in text and 'xfail' not in text, text
    verbose, text = _pytest(root, '-v', '-W', 'error')
    assert verbose.returncode == 0, text
    line = next(line for line in text.splitlines() if 'LIMIT_RULE[rules]' in line)
    assert 'UNVERIFIED' in line and 'PASSED' not in line, line
    assert all('PASSED' in line for line in text.splitlines() if '::' in line and 'LIMIT_RULE[rules]' not in line
               and line.startswith('tests/')), text


def test_the_session_names_an_unverified_item_and_its_reason_with_an_ascii_colon(tmp_path):
    from tests.intent_engine._cli_fixture import last
    root = _project(tmp_path / 'p', ASSUMED)
    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and '1 unverified' in text, text
    # the item's not compared line, its reasons under it (show --last)
    shown = last(root).splitlines()
    start = shown.index('not compared: LIMIT_RULE[rules] -> not a failure')
    said = [line.strip() for line in shown[start + 1:] if line.startswith('    ')][:1]
    assert said and all(entry.isascii() for entry in shown[start:start + 2]), shown


def test_check_names_only_in_scope_unverified_cached_rules(tmp_path):
    root = _project(tmp_path / 'p', ASSUMED)
    checked, text = _cli(root, 'check', '--all')
    assert checked.returncode == 0 and 'LIMIT_RULE[rules] (limit.py:2)' in text, text
    assert 'unverified agreements or checks' in text, text
    shown = last(root)
    assert 'not compared: LIMIT_RULE[rules]' in shown and 'at tests/intent/limit.py:2' in shown, shown
    assert 'confirm against actual owner words' in shown and 'flowguard:not-compared:' not in shown, shown

    checked, text = _cli(root, 'check')
    assert checked.returncode == 0 and 'unverified agreements or checks' not in text, text

    _change(root, 'policy.py', 'days <= 3', 'days < 4')
    checked, text = _cli(root, 'check')
    assert checked.returncode == 0 and 'LIMIT_RULE[rules] (limit.py:2)' in text, text
    assert 'unverified agreements or checks' in text, text


def test_a_relative_citation_matches_the_document_path_changed_in_git(tmp_path):
    files = dict(ASSUMED)
    files['AGENTS.md'] = 'Use the saved threshold.\n'
    files['tests/intent/limit.py'] = files['tests/intent/limit.py'].replace(
        'source="assumed: at most three days"', 'source=\'doc ./AGENTS.md "Use the saved threshold."\'')
    root = _project(tmp_path / 'p', files)
    config = root / 'pyproject.toml'
    config.write_text(config.read_text(encoding='utf-8') + '\n[tool.flowguard]\nauthority_docs = ["*.md"]\n', encoding='utf-8')
    _git(root, 'commit', '-qam', 'record the document source before changing its bytes')
    (root / 'AGENTS.md').write_bytes(b'Use the saved threshold.\n\xff\x00\xfe')

    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and '1 unverified' in text, text
    assert 'not compared: LIMIT_RULE[rules] (limit.py:2)' in text, text
    saved = last(root)
    assert '    at AGENTS.md' in saved and 'no UTF-8 or UTF-16' in saved, saved


STANDING = {
    'policy.py': '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
    ''',
    'tests/test_policy.py': '''
        from policy import standing
        def test_standing(tmp_path, monkeypatch):
            monkeypatch.chdir(tmp_path)
            assert standing(2) is True
    ''',
}


def test_a_new_write_is_not_compared_and_an_unverified_section_is_red_whatever_its_reason(tmp_path):
    root = _project(tmp_path / 'p', STANDING)
    policy = root / 'policy.py'
    policy.write_text(policy.read_text(encoding='utf-8').replace('    return days <= 3', '    open("audit.log", "a").close()\n    return days <= 3'), encoding='utf-8')
    result, text = _pytest(root, '-q')
    # The sealed environment refuses the write before it runs: not compared, with its reason, not a failure.
    assert result.returncode == 0 and '2 passed' in text and not re.search(r'^red: ', text, re.M), text
    assert block(result)[1:] == [STANDING_UNCHECKED], text
    assert not (root / 'audit.log').exists()
    # 5.0 removed the [unverified] section: a short reason and a real one are the same red input line, and the
    # function stays not compared.
    (root / ledger.LEDGER).parent.mkdir(exist_ok=True)
    for reason in ('"不再回放"', ledger._quote(REASON)):
        (root / ledger.LEDGER).write_text('[unverified]\nSTANDING = ' + reason + '\n', encoding='utf-8')
        listed, text = _pytest(root, '-q')
        assert listed.returncode == 1 and re.findall(r'^red: .*', text, re.M) == [UNVERIFIED_SECTION], text
        assert STANDING_UNCHECKED in block(listed)[1:], text


def test_a_grey_that_the_baseline_shares_is_not_a_lost_observation(tmp_path):
    files = dict(STANDING, **{'policy.py': textwrap.dedent(STANDING['policy.py']).replace(
        '    return days <= 3', '    open("audit.log", "a").close()\n    return days <= 3')})
    root = _project(tmp_path / 'p', files)
    policy = root / 'policy.py'
    policy.write_text(policy.read_text(encoding='utf-8').replace('days <= 3', 'days <= 4'), encoding='utf-8')
    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and not re.search(r'^red: ', text, re.M), text
    assert block(result)[1:] == [STANDING_UNCHECKED], text


def test_check_all_fails_a_grey_rule_quoting_the_owner_and_an_unverified_section_no_longer_exempts_it(tmp_path):
    files = {
        'policy.py': '''
            import json
            # flowguard: same LIMIT
            def limit(days: int) -> bool:
                return days <= json.loads("3")
        ''',
        'tests/test_policy.py': '''
            from policy import limit
            def test_limit():
                assert limit(2) is True
        ''',
        'tests/intent/limit.py': '''
            from flowguard.intent import rule, row
            @rule("LIMIT_RULE", decides="limit", fields={"days": int}, source="owner R1: 最多三天", anchor="LIMIT")
            def LIMIT_RULE(days):
                return days <= 3
            LIMIT_RULE.rows(row(days=4, expect=False, why="the fourth day stays refused"))
        ''',
    }
    root = _project(tmp_path / 'p', files)
    (tmp_path / 'owner.txt').write_text('宽限期最多三天，过了就不允许。\n', encoding='utf-8')
    stored, text = _cli(root, 'req', 'add', str(tmp_path / 'owner.txt'), '--id', 'R1')
    assert stored.returncode == 0, text
    (root / 'tests/intent/limit.py').write_text((root / 'tests/intent/limit.py').read_text(encoding='utf-8').replace(
        'owner R1: 最多三天', 'owner R1: 宽限期最多三天'), encoding='utf-8')
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'owner words')
    checked, text = _cli(root, 'check', '--all')
    assert checked.returncode == 1, text
    (line,) = [line for line in text.splitlines() if line.startswith('red: rule LIMIT_RULE:')]
    assert "cites original words from the owner (R1), but is now grey (unverified)" in line
    assert 'module initialization of json is not proved pure' in line
    assert line.endswith('-> restore observability so the rule is checked again')
    # the line names no way out, and neither does its detail in show --last: the grey reasons alone
    assert not [line for line in last(root).splitlines() if '[unverified]' in line], last(root)
    (root / ledger.LEDGER).parent.mkdir(exist_ok=True)
    (root / ledger.LEDGER).write_text('[unverified]\nLIMIT_RULE = ' + ledger._quote(
        '这个判断读 json 配置，模块导入证明不了纯；由 test_limit 和回归行守住') + '\n', encoding='utf-8')
    listed, text = _cli(root, 'check', '--all')
    # 5.0: the section exempts nothing; it is a red input line beside the rule's own
    assert listed.returncode == 1 and UNVERIFIED_SECTION in text.splitlines(), text
    assert any(line.startswith('red: rule LIMIT_RULE: cites original words from the owner (R1)') for line in text.splitlines()), text


def test_only_complete_transfers_leave_an_owner_web_rule_to_vitest(tmp_path):
    from flowguard.intent import cache, loader
    from flowguard.intent.cli import _owner_rules_unverified
    from flowguard.intent.config import load_config

    root = _project(tmp_path / 'p', {
        'web/size.ts': '// flowguard: same SIZE\nexport function fits(n: number) { return n < 5; }\n',
        'tests/intent/size.py': '''
            from flowguard.intent import rule
            @rule("SIZE_RULE", decides="size", fields={"n": int}, source="owner R1: fewer than five", anchor="SIZE")
            def fits(n):
                return n < 5
        ''',
    })
    words = tmp_path / 'owner.txt'
    words.write_text('fewer than five\n', encoding='utf-8')
    stored, text = _cli(root, 'req', 'add', str(words), '--id', 'R1')
    assert stored.returncode == 0, text
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'owner words')
    result, text = _cli(root, 'check', '--all')
    assert result.returncode == 0 and 'rule SIZE_RULE (size.ts:fits) -> check it by hand' in text, text
    cfg = load_config(root)
    model, data = loader.load(cfg), cache.read(cfg)
    items = data['results']['SIZE_RULE']['items']
    assert _owner_rules_unverified(cfg, data, model) == []
    saved = items.copy()
    items.clear()
    items.update((key, item) for key, item in saved.items() if item['kind'] == 'rules')
    assert len(items) == 1 and len(_owner_rules_unverified(cfg, data, model)) == 1
    items.update(saved)
    key = next(k for k, value in items.items() if value['kind'] == 'rows')
    for change in (dict(grey=['cannot read field']), dict(target='other.ts:fits'), dict(kind='cells')):
        items[key] = dict(saved[key], **change)
        assert len(_owner_rules_unverified(cfg, data, model)) == 1
    declaration = root / 'tests/intent/size.py'
    declaration.write_text(declaration.read_text(encoding='utf-8').replace('n < 5', 'n < 4'), encoding='utf-8')
    for result, text in (_pytest(root, '-q'), _cli(root, 'check', '--all')):
        assert result.returncode == 0, text
        notices = [line for line in text.splitlines() if line.startswith('not checked in this run:')]
        assert notices == ['not checked in this run: rule SIZE_RULE (size.ts:fits) -> check it by hand'], text


def test_an_unreadable_field_makes_an_owner_rule_unverified_even_if_rows_passed(tmp_path):
    from flowguard.intent.cli import _owner_rules_unverified
    from flowguard.intent.config import load_config
    cfg = load_config(tmp_path)
    rules = {'LIMIT': dict(source='owner R1: limit', decides='limit')}
    checked = dict(kind='cells', verdict='ok', grey=[])
    rows = dict(kind='rows', verdict='ok', grey=[])
    data = dict(summary=dict(rules=rules), results=dict(LIMIT=dict(items={'cells': checked, 'rows': rows})))
    assert _owner_rules_unverified(cfg, data) == []
    grey = dict(kind='cells', verdict='grey', grey=['field days could not be read'])
    data['results']['LIMIT']['items']['cells'] = grey
    issue, = _owner_rules_unverified(cfg, data)
    assert 'field days could not be read' in issue.text


# The options pytest-xdist 3 sets before any pytest_configure (xdist/plugin.py pytest_cmdline_main and
# xdist/remote.py): `dist` with `tx` on the controller, `workerinput` on a worker. The stand-in is the
# same interface without the package, so the refusal is exercised whether or not xdist is installed.
XDIST_STAND_IN = '''
import pytest

def pytest_addoption(parser):
    group = parser.getgroup('xdist stand-in')
    group._addoption('-n', '--numprocesses', dest='numprocesses', type=int, default=None)
    group.addoption('--dist', dest='dist', default='no')
    group.addoption('--tx', dest='tx', action='append', default=[])
    group.addoption('--as-worker', dest='as_worker', action='store_true', default=False)

@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    if config.option.numprocesses:
        if config.option.dist == 'no':
            config.option.dist = 'load'
        config.option.tx = ['popen'] * config.option.numprocesses
    if config.option.as_worker:
        config.workerinput = {'workerid': 'gw0'}
'''

REFUSED = 'FlowGuard judges a test session in one pytest process: pytest-xdist workers'
COPIES_RED = ('red: same STANDING: on days=4: policy.py:standing returns True, policy.py:preview returns False '
              '-> decide which copy is right, then make the other agree')
# the block names the function, not its agreement (5.1)
STANDING_UNCHECKED = 'not compared: standing (policy.py:2) (uses attribute close) -> not a failure'


def _summary(text):
    """pytest's own summary line (`N passed`): the line before the FlowGuard block."""
    lines = text.splitlines()
    return lines[next(index for index, line in enumerate(lines) if re.match(r'FlowGuard \d+\.\d+ \(', line)) - 1]


COPIES = {
    'policy.py': '''
        # flowguard: same STANDING
        def standing(days: int) -> bool:
            return days <= 3
        # flowguard: same STANDING
        def preview(days: int) -> bool:
            return days <= 3
    ''',
    'tests/test_policy.py': '''
        from policy import preview, standing
        def test_standing():
            assert standing(2) is True and preview(2) is True
    ''',
}


def _red_project(root):
    """A session red no failed test carries: one of two agreeing copies changes, so they disagree at 4."""
    root = _project(root, COPIES)
    policy = root / 'policy.py'
    policy.write_text(policy.read_text(encoding='utf-8').replace('    return days <= 3', '    return days <= 4', 1), encoding='utf-8')
    return root


def _ran(text):
    import re
    return re.search(r'\d+ (passed|failed|unverified)', text) is not None


def test_distributed_workers_are_refused_before_a_red_can_be_lost(tmp_path):
    import os
    root = _red_project(tmp_path / 'p')
    plugins = tmp_path / 'plugins'                       # outside the project: not project code
    plugins.mkdir()
    (plugins / 'xdist_stand_in.py').write_text(XDIST_STAND_IN, encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(plugins), os.environ.get('PYTHONPATH')])))
    stand_in = ('-q', '-p', 'no:xdist', '-p', 'xdist_stand_in')
    plain, text = _pytest(root, *stand_in, env=env)
    assert plain.returncode == 1 and COPIES_RED in block(plain), text
    for options in (['-n', '2'], ['--dist', 'load', '--tx', 'popen'], ['--as-worker']):
        refused, text = _pytest(root, *stand_in, *options, env=env)
        assert refused.returncode == 4 and REFUSED in text, (options, text)
        assert not _ran(text) and not re.search(r'^red: ', text, re.M), (options, text)
    for options in (['-n', '0'], ['--dist', 'load'], ['-n', '2', '--collect-only']):   # no worker starts
        single, text = _pytest(root, *stand_in, *options, env=env)
        assert REFUSED not in text, (options, text)
        assert single.returncode == (0 if '--collect-only' in options else 1), (options, text)
        assert '--collect-only' in options or COPIES_RED in block(single), (options, text)


def test_dash_n_two_never_ends_as_a_passed_run_with_or_without_xdist(tmp_path):
    # With pytest-xdist installed FlowGuard refuses the workers; without it pytest refuses `-n` itself.
    # Either way the session red cannot end as `2 passed` with exit 0.
    import importlib.util
    root = _red_project(tmp_path / 'p')
    result, text = _pytest(root, '-q', '-n', '2')
    assert result.returncode == 4 and not _ran(text), text
    if importlib.util.find_spec('xdist') is not None:
        assert REFUSED in text, text
    else:
        assert 'unrecognized arguments: -n' in text, text


def _junit(path):
    import xml.etree.ElementTree as ET
    suite = ET.parse(path).getroot().find('testsuite')
    cases = {case.get('classname') + '::' + case.get('name'): case for case in suite.iter('testcase')}
    properties = {name: {(item.get('name'), item.get('value')) for item in case.iter('property')} for name, case in cases.items()}
    return suite, cases, properties


def test_junit_xml_marks_a_grey_item_and_writes_a_session_red_as_a_failed_testcase(tmp_path):
    root = _project(tmp_path / 'grey', ASSUMED)
    result, text = _pytest(root, '-q', f'--junitxml={tmp_path / "grey.xml"}')
    assert result.returncode == 0 and '1 unverified' in text, text
    suite, cases, properties = _junit(tmp_path / 'grey.xml')
    assert suite.get('failures') == '0' and 'flowguard::session' not in cases, cases
    assert properties['tests.intent.limit::LIMIT_RULE[rules]'] == {('flowguard_outcome', 'unverified')}, properties
    assert all(not found for name, found in properties.items() if name != 'tests.intent.limit::LIMIT_RULE[rules]'), properties
    # A session red exits 1 although every test passed: the XML has the same failed verdict.
    root = _red_project(tmp_path / 'red')
    result, text = _pytest(root, '-q', f'--junitxml={tmp_path / "red.xml"}')
    assert result.returncode == 1 and '2 passed' in text and COPIES_RED in block(result), text
    suite, cases, properties = _junit(tmp_path / 'red.xml')
    assert suite.get('failures') == '1', cases
    failure = cases['flowguard::session'].find('failure')
    # The testcase carries the block: its first line, then the red.
    assert failure is not None and failure.get('message').splitlines()[1:] == [COPIES_RED], failure.get('message')
    assert 'days=4' in failure.text, failure.text
    assert all(case.find('failure') is None for name, case in cases.items() if name != 'flowguard::session'), cases


FLOW_DOCS = '''
    class Doc:
        def __init__(self):
            self.state = 'draft'

    # flowguard: event STORED
    def store(doc: Doc):
        doc.state = 'stored'

    # flowguard: event SHIPPED
    def ship(doc: Doc):
        doc.state = 'shipped'
'''


def _owner_flow(root, tmp_path, calls):
    files = {'docs_mod.py': FLOW_DOCS,
             'tests/test_docs.py': 'from docs_mod import Doc, store, ship\n\ndef test_cycle():\n    doc = Doc()\n'
                                   + ''.join(f'    {call}(doc)\n' for call in calls) + '    assert doc.state\n',
             'tests/intent/flows.py': '''
                 from flowguard.intent import flow, Node
                 ORDER = flow("STORE_THEN_SHIP", source="owner R1: 先存好再发出去", nodes=[Node("stored", "STORED", start=True),
                              Node("shipped", "SHIPPED", end=True)], edges=[("stored", "shipped")])
             '''}
    root = _project(root, files)
    (tmp_path / 'owner.txt').write_text('先存好再发出去，不能跳过存。\n', encoding='utf-8')
    stored, text = _cli(root, 'req', 'add', str(tmp_path / 'owner.txt'), '--id', 'R1')
    assert stored.returncode == 0, text
    _git(root, 'add', '.')
    _git(root, 'commit', '-qm', 'owner words')
    return root


def test_a_flow_item_shows_the_verdict_of_the_events_it_was_judged_on(tmp_path):
    green = _owner_flow(tmp_path / 'green', tmp_path, ['store', 'ship'])
    result, text = _pytest(green, '-v', f'--junitxml={tmp_path / "green.xml"}')
    line = next(line for line in text.splitlines() if 'STORE_THEN_SHIP[flow]' in line)
    assert result.returncode == 0 and 'PASSED' in line and 'UNVERIFIED' not in line, text
    assert 'unverified' not in _summary(text), text
    assert not any(_junit(tmp_path / 'green.xml')[2].values())
    red = _owner_flow(tmp_path / 'red', tmp_path, ['ship', 'store'])
    result, text = _pytest(red, '-v', f'--junitxml={tmp_path / "red.xml"}')
    line = next(line for line in text.splitlines() if 'STORE_THEN_SHIP[flow]' in line)
    assert result.returncode == 1 and 'FAILED' in line and 'UNVERIFIED' not in line, text
    assert '1 failed, 2 passed' in _summary(text), text
    suite, cases, properties = _junit(tmp_path / 'red.xml')
    # The red is the Flow test's own failure; the session adds no second testcase for it.
    assert suite.get('failures') == '1' and cases['tests.intent.flows::STORE_THEN_SHIP[flow]'].find('failure') is not None, cases


GATE = {
    'gate.py': '''
        class Answer:
            def __init__(self, ok):
                self.ok = ok
            def __bool__(self):
                return self.ok

        # flowguard: same GATE
        def gate(age: int):
            return age >= 18
    ''',
    'tests/test_gate.py': '''
        from gate import gate
        def test_gate():
            assert gate(30)
    ''',
}


def _change(root, name, old, new):
    path = root / name
    text = path.read_text(encoding='utf-8')
    assert old in text, (name, old)
    path.write_text(text.replace(old, new), encoding='utf-8')


def test_a_result_that_is_no_longer_json_is_not_compared(tmp_path):
    root = _project(tmp_path / 'opaque', GATE)
    _change(root, 'gate.py', '    return age >= 18', '    return Answer(age >= 18)')
    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and '2 passed' in text and not re.search(r'^red: ', text, re.M), text
    assert block(result)[1:] == ['not compared: gate (gate.py:8) (result: Answer is not JSON data) -> not a failure'], text
    # The baseline already returned the object: the same not-compared line, still no failure.
    shared = _project(tmp_path / 'shared', dict(GATE, **{'gate.py': textwrap.dedent(GATE['gate.py']).replace(
        '    return age >= 18', '    return Answer(age >= 18)')}))
    _change(shared, 'gate.py', 'age >= 18', 'age >= 21')
    result, text = _pytest(shared, '-q')
    assert result.returncode == 0 and not re.search(r'^red: ', text, re.M), text
    assert block(result)[1:] == ['not compared: gate (gate.py:8) (result: Answer is not JSON data) -> not a failure'], text


def test_a_call_that_became_a_generator_or_coroutine_is_not_compared(tmp_path):
    # The reason says what the function is: a plain `async def` is async, not a generator.
    for name, function, call, reason in (
            ('generator', '    yield age >= 18', 'next(gate(30))', 'is a generator; its calls are not recorded'),
            ('coroutine', None, '__import__("asyncio").run(gate(30))', 'is async; its calls are not recorded')):
        root = _project(tmp_path / name, GATE)
        if function:
            _change(root, 'gate.py', '    return age >= 18', function)
        else:
            _change(root, 'gate.py', 'def gate(age: int):', 'async def gate(age: int):')
        _change(root, 'tests/test_gate.py', 'assert gate(30)', 'assert ' + call)
        result, text = _pytest(root, '-q')
        assert result.returncode == 0 and '2 passed' in text and not re.search(r'^red: ', text, re.M), (name, text)
        assert _gate_not_compared(result, reason.partition(';')[0]), (name, text)
        assert reason in unchecked(root)['GATE (gate.py:8)'] and 'calibration' not in unchecked(root)['GATE (gate.py:8)'], (name, text)
    # A test that never enters the generator: the same not-compared line.
    root = _project(tmp_path / 'unentered', GATE)
    _change(root, 'gate.py', '    return age >= 18', '    yield age >= 18')
    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and 'observation lost' not in text, text
    assert _gate_not_compared(result, 'is a generator'), text
    assert 'is a generator; its calls are not recorded' in unchecked(root)['GATE (gate.py:8)'], text


def _gate_not_compared(result, reason):
    """The block says GATE was not compared, with the hook's `reason`, on its one not compared line (the function
    `gate` itself may be counted beside it, as Python 3.11 observes an unentered generator)."""
    lines = block(result)[1:]
    return (len(lines) == 1 and lines[0].startswith('not compared: ') and 'gate (gate.py:8)' in lines[0]
            and reason in lines[0] and lines[0].endswith(' -> not a failure'))


def test_a_changed_agreement_whose_replay_is_refused_is_listed_unverified(tmp_path):
    """The ordinary test calls `limit`, whose edit now writes a file. Unmarked, `limit` is no agreement: its test is
    the whole verdict and FlowGuard names nothing. Marked LIMIT, its side effect prevents sealed replay without losing
    the observation, and the replay writes nothing."""
    files = {
        'policy.py': '''
            def limit(days: int) -> bool:
                return days <= 3
        ''',
        'tests/test_policy.py': '''
            from policy import limit
            def test_limit(tmp_path, monkeypatch):
                monkeypatch.chdir(tmp_path)
                assert limit(2) is True
        ''',
    }
    plain = _project(tmp_path / 'plain', files)
    _change(plain, 'policy.py', '    return days <= 3', '    open("audit.log", "a").close()\n    return days <= 3')
    result, text = _pytest(plain, '-q')
    assert result.returncode == 0 and '2 passed' in text and 'observation lost' not in text, text
    assert block(result)[1:] == [], text
    saved, text = _cli(plain, 'show', '--last', '--full')
    assert saved.returncode == 0 and 'limit' not in text and 'not compared' not in text, text
    assert not (plain / 'audit.log').exists()

    marked = dict(files, **{'policy.py': '# flowguard: same LIMIT\n' + textwrap.dedent(files['policy.py']).lstrip()})
    root = _project(tmp_path / 'p', marked)
    _change(root, 'policy.py', '    return days <= 3', '    open("audit.log", "a").close()\n    return days <= 3')
    result, text = _pytest(root, '-q')
    assert result.returncode == 0 and '2 passed' in text and 'observation lost' not in text, text
    assert not re.search(r'^red: ', text, re.M), text
    assert block(result)[1:] == ['not compared: limit (policy.py:2) (uses attribute close) -> not a failure'], text
    saved, text = _cli(root, 'show', '--last', '--full')
    assert saved.returncode == 0, text
    lines = text.splitlines()
    start = lines.index('not compared: LIMIT (policy.py:2) -> not a failure')
    assert lines[start + 1:start + 4] == [
        '    uses attribute close',
        '    at policy.py:2',
        '    ran in 1 test: tests/test_policy.py::test_limit; FlowGuard did not read its assertions',
    ], text
    assert not (root / 'audit.log').exists()


def test_check_all_fails_a_grey_flow_quoting_the_owner(tmp_path):
    root = _owner_flow(tmp_path / 'p', tmp_path, [])       # no test stores or ships: the Flow stays grey
    checked, text = _cli(root, 'check', '--all')
    assert checked.returncode == 1, text
    assert any(line.startswith('red: rule STORE_THEN_SHIP: cites original words from the owner (R1), but is now grey (unverified): ')
               for line in text.splitlines()), text
    assert 'STORE_THEN_SHIP[flow] (flows.py:2)' in text and 'unverified agreements or checks' in text, text
    assert not [line for line in last(root).splitlines() if '[unverified]' in line], last(root)
    brief, text = _cli(root)
    # The brief (design 4.7) lists the rules of rules.toml, not an unfinished intent item: check --all lists that.
    assert brief.returncode == 0 and text.startswith('FlowGuard ') and 'STORE_THEN_SHIP' not in text, text
    (root / ledger.LEDGER).parent.mkdir(exist_ok=True)
    (root / ledger.LEDGER).write_text('[unverified]\nSTORE_THEN_SHIP = ' + ledger._quote(
        '测试还没有走到存和发这两步，顺序由 test_docs 之外的集成检查守住') + '\n', encoding='utf-8')
    listed, text = _cli(root, 'check', '--all')
    # 5.0: listing the Flow in the removed [unverified] section exempts nothing
    assert listed.returncode == 1 and UNVERIFIED_SECTION in text.splitlines(), text
    assert any(line.startswith('red: rule STORE_THEN_SHIP: cites original words from the owner (R1)') for line in text.splitlines()), text
