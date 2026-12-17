"""Task memory stays in existing SQLite; the brief never pretends a cache is fresh."""
from tests.intent_engine._cli_fixture import report_slot, single_test_outcome
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

import pytest

from flowguard import __version__
from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from flowguard.map.common import MapError
from flowguard.map.requests import store_request
from flowguard.structure import build


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def project(tmp_path, *, versioned=True, rules=1, source='assumed: unconfirmed requirement', quote=None):
    root = tmp_path / 'project'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["SPEC.txt"]\n')
    (root / 'SPEC.txt').write_text('The fourth day stays refused.\n')
    (root / 'app.py').write_text('def eligible(days: int): return days <= 3\n')
    folder = root / 'tests/intent'
    folder.mkdir(parents=True)
    code = 'from flowguard.intent import rule\n'
    for n in range(rules):
        code += f"@rule('R{n}',decides='limit{n}',fields={{'days':int}},source={source!r},quote={quote!r})\ndef rule{n}(days): return days <= 3\n"
    (folder / 'policy.py').write_text(code)
    (root / '.gitignore').write_text('.flowguard/cache/\n')
    if versioned:
        git(root, 'init', '--quiet')
        git(root, 'config', 'user.name', 'FlowGuard test fixture')
        git(root, 'config', 'user.email', 'flowguard-fixture@example.invalid')
        git(root, 'add', '.')
        git(root, 'commit', '--quiet', '-m', 'fixture baseline')
    return root, load_config(root)


VERSION = '.'.join(__version__.split('.')[:2])


def brief_head(baseline, note=''):
    """The brief's first line: the version, the baseline and its note (design 4.7)."""
    return (f'FlowGuard {VERSION} brief, baseline {baseline[:12]}'
            " (the change is this whole working tree's difference from it)" + (f'; {note}' if note else ''))


def rules_toml(root, rules):
    """`.flowguard/rules.toml` with these (id, text, source) rules."""
    (root / '.flowguard').mkdir(exist_ok=True)
    (root / '.flowguard/rules.toml').write_text(''.join(f'[rule.{identifier}]\ntext = "{text}"\nsource = \'{source}\'\n\n'
                                                       for identifier, text, source in rules), encoding='utf-8')


def result(cfg, *, rule='R0', verdict='red', messages=(), kind='rules'):
    cache.session_baseline(cfg, remember=True)
    path = cfg.cache / 'task.sqlite'
    with closing(sqlite3.connect(path)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS result(item TEXT PRIMARY KEY,rule TEXT,verdict TEXT,payload TEXT,stamp REAL)')
        payload = dict(kind=kind, verdict=verdict, red=list(messages), grey=[], info=[])
        con.execute('INSERT OR REPLACE INTO result VALUES(?,?,?,?,?)', ('item:'+rule,rule,verdict,json.dumps(payload),1.0))


def test_baseline_read_does_not_create_storage_and_start_records_actual_head(tmp_path):
    root, cfg = project(tmp_path)
    head = git(root, 'rev-parse', 'HEAD')
    assert len(head) == 40
    assert cache.session_baseline(cfg) == head
    assert not cfg.cache.exists()
    assert cache.session_baseline(cfg, remember=True) == head
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con:
        record = json.loads(con.execute("SELECT v FROM meta WHERE k='task_baseline'").fetchone()[0])
        assert record['commit'] == head and time.strptime(record['started'], '%Y-%m-%d %H:%M:%S UTC')
    (root / 'app.py').write_text('def eligible(days: int): return days <= 4\n')
    git(root,'add','app.py'); git(root,'commit','--quiet','-m','fixture change')
    assert cache.session_baseline(cfg) == head
    # A commit made during the task keeps the task's baseline; only new-task moves it to HEAD.
    assert cache.session_baseline(cfg, remember=True) == head
    now = git(root, 'rev-parse', 'HEAD')
    assert cache.remember_baseline(cfg, new_task=True) == (now, (
        f'baseline: new task from HEAD {now[:12]} (was {head[:12]}, 1 commit before HEAD: those changes are no longer '
        f'compared; compare them once with python -m pytest --flowguard-base {head[:12]})'))
    assert cache.session_baseline(cfg) == git(root,'rev-parse','HEAD') != head


def test_brief_keeps_the_task_baseline_across_commits_and_new_task_starts_the_next(tmp_path, capsys):
    root, cfg = project(tmp_path)
    start = git(root, 'rev-parse', 'HEAD')
    assert cli.screen(cfg) == 0 and f'baseline {start[:12]}' in capsys.readouterr().out
    for days in (4, 5):
        (root / 'app.py').write_text(f'def eligible(days: int): return days <= {days}\n')
        git(root, 'commit', '--quiet', '-am', f'fixture change {days}')
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    # The note says why the baseline is where it is, on the first line (design 4.7: the baseline is one line).
    assert lines == [brief_head(start, 'task start, 2 commits before HEAD; python -m flowguard new-task starts the '
                                'next task at HEAD for this working tree, and every agent working in it shares that start')], lines
    assert cache.session_baseline(cfg) == start             # what the task changed stays reported
    assert cli.main(['--root', str(root), 'new-task']) == 0
    head = git(root, 'rev-parse', 'HEAD')
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == brief_head(head, (
        f'new task from HEAD {head[:12]} (was {start[:12]}, 2 commits before HEAD: those changes are no longer '
        f'compared; compare them once with python -m pytest --flowguard-base {start[:12]})')), lines
    assert cache.session_baseline(cfg) == head
    # Run again at the same commit (after a loss of context), it replaces nothing.
    assert cli.main(['--root', str(root), 'new-task']) == 0
    assert capsys.readouterr().out.splitlines()[0] == brief_head(head, f'new task from HEAD {head[:12]}')
    # A recorded commit HEAD does not descend from (another branch, rewritten history) is not this task's start.
    git(root, 'checkout', '--quiet', '-b', 'other', start)
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == brief_head(start, f'recorded {head[:12]} is not an ancestor of HEAD; the task starts at HEAD'), lines
    assert cache.session_baseline(cfg) == start


def test_baseline_schema_is_compatible_with_first_and_warm_map_builds(tmp_path):
    root, cfg = project(tmp_path)
    baseline = cache.session_baseline(cfg, remember=True)
    for _ in range(2):
        with closing(build(root, workers=1)) as graph:
            assert graph.node('app:eligible') is not None
            assert graph.con.execute("SELECT v FROM meta WHERE k='task_baseline'").fetchone() is None
        with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con:
            assert json.loads(con.execute("SELECT v FROM meta WHERE k='task_baseline'").fetchone()[0])['commit'] == baseline
        assert cache.session_baseline(cfg) == baseline


def test_existing_current_task_cache_survives_baseline_recording(tmp_path):
    root, cfg = project(tmp_path)
    with cache.task_writer(cfg) as con:
        con.execute('CREATE TABLE earlier(value TEXT)')
        con.execute("INSERT INTO earlier VALUES('preserve')")
    assert cache.session_baseline(cfg) == git(root,'rev-parse','HEAD')
    cache.session_baseline(cfg, remember=True)
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con:
        assert con.execute('SELECT value FROM earlier').fetchall() == [('preserve',)]


@pytest.mark.parametrize('stored', ['broken json', '{"commit":"deadbeef"}', '[]'])
def test_invalid_stored_baseline_is_an_error_not_silent_head_fallback(tmp_path, stored):
    _, cfg = project(tmp_path)
    cache.session_baseline(cfg, remember=True)
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con, con:
        con.execute("UPDATE meta SET v=? WHERE k='task_baseline'", (stored,))
    with pytest.raises(MapError, match='task baseline could not be read'):
        cache.session_baseline(cfg)


def test_non_git_and_unborn_git_projects_do_not_get_an_invented_baseline(tmp_path):
    root, cfg = project(tmp_path, versioned=False)
    assert cache.session_baseline(cfg) is None
    assert cache.session_baseline(cfg, remember=True) is None
    assert not cfg.cache.exists()
    git(root,'init','--quiet')
    assert cache.session_baseline(cfg, remember=True) is None
    assert not cfg.cache.exists()


def test_brief_does_not_build_map_or_execute_project_and_records_session_start(tmp_path, monkeypatch, capsys):
    root, cfg = project(tmp_path)
    path = cfg.intent / 'policy.py'
    path.write_text('raise RuntimeError("must never execute the brief")\n'+path.read_text())
    rules_toml(root, [('limit', 'The fourth day stays refused.', 'doc SPEC.txt "The fourth day stays refused."')])
    def forbidden(*args, **kwargs):
        raise AssertionError('brief must not rebuild the map')
    monkeypatch.setattr(cli,'build',forbidden)
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    head = git(root, 'rev-parse', 'HEAD')
    assert lines == [brief_head(head), f'task start recorded now at HEAD {head[:7]} (none was recorded)',
                     'rule.limit (AI summary): The fourth day stays refused.'], lines
    assert cache.session_baseline(cfg) == git(root,'rev-parse','HEAD')


def test_red_overflow_is_counted_and_cached_green_is_not_claimed_current(tmp_path, capsys):
    _, cfg = project(tmp_path, rules=15)
    result(cfg, messages=[f'wrong case {n}' for n in range(20)])
    cli.screen(cfg)
    lines = capsys.readouterr().out.splitlines()
    # The brief names no intent rule: the intent results' reds are one count, with the command that lists them. No run
    # made them (5.1: the brief said `20 red in the last run` of results no run had recorded).
    assert lines[-1] == '20 red in the intent results: python -m flowguard show --last', lines
    assert 'No disagreement' not in '\n'.join(lines)
    result(cfg,verdict='ok')
    cli.screen(cfg)
    output = capsys.readouterr().out
    assert 'green' not in output and 'No disagreement' not in output


def test_load_failure_remains_visible_even_without_a_current_rule_id(tmp_path, capsys):
    _, cfg = project(tmp_path)
    result(cfg, rule='__load__',kind='load',messages=['Skipped: declaration missing'])
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == '1 red in the intent results: python -m flowguard show --last'


def test_only_the_rule_text_is_displayed_never_archive_words_and_archive_bytes_are_unchanged(tmp_path, capsys):
    phrase = 'The fourth day stays refused.'
    root, cfg = project(tmp_path, source='owner RSource',quote=phrase)
    raw = b'Unrelated private fixture preface.\r\n'+phrase.encode()+b'\nOther unrelated fixture discussion.\n'
    store_request(root,raw,identifier='RSource')
    rules_toml(root, [('fourth-day', 'A fourth day is refused.', f'RSource "{phrase}"')])
    git(root,'add','.flowguard'); git(root,'commit','--quiet','-m','fixture original words')
    result(cfg,messages=['days=4: expected False, actual True'])
    assert cli.screen(cfg) == 0
    output = capsys.readouterr().out
    assert 'rule.fourth-day (AI summary): A fourth day is refused.' in output and phrase not in output
    assert 'Unrelated private fixture preface' not in output and 'Other unrelated' not in output
    assert (root/'.flowguard/requests/RSource.md').read_bytes() == raw
    summary = cache.scan(cfg)
    assert summary['rules']['R0']['quote'] == phrase


def test_forged_phrase_is_not_printed_as_owner_source(tmp_path, capsys):
    root, cfg = project(tmp_path,source='owner RSource',quote='A phrase absent from the original.')
    store_request(root,b'The fourth day stays refused.\n',identifier='RSource')
    rules_toml(root, [('fourth-day', 'A fourth day is refused.', 'RSource "A phrase absent from the original."')])
    git(root,'add','.flowguard'); git(root,'commit','--quiet','-m','fixture original words')
    result(cfg,messages=['actual code violates the rule'])
    cli.screen(cfg)
    output = capsys.readouterr().out
    assert 'A phrase absent from the original.' not in output
    assert cli.show(cfg, 'rule.fourth-day') == 0
    assert '(does not hold: "A phrase absent from the original." is not in RSource -> quote the stored words exactly)' \
        in capsys.readouterr().out



def test_existing_cache_in_a_space_hash_and_unicode_path_is_read_normally(tmp_path, capsys):
    root, cfg = project(tmp_path)
    head = cache.session_baseline(cfg, remember=True)
    moved = root.rename(tmp_path / 'project # 空格')
    cfg = load_config(moved)
    assert cache.session_baseline(cfg) == head
    assert cli.screen(cfg) == 0
    assert head[:12] in capsys.readouterr().out


def test_brief_drops_failed_readings_of_folders_norecursedirs_keeps_pytest_out_of(tmp_path, capsys):
    root, cfg = project(tmp_path)
    cache.session_baseline(cfg, remember=True)
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS reading(test TEXT PRIMARY KEY, outcome TEXT, kind TEXT, reason TEXT, '
                    'phase TEXT, seconds REAL, stamp REAL)')
        for test in ('tests/legacy/test_old_binding.py', 'tests/test_current.py'):
            con.execute('INSERT INTO reading VALUES(?,?,?,?,?,?,?)', (test, 'failed', 'test', 'collection', 'collect', 0.0, 1.0))
    for test in ('tests/legacy/test_old_binding.py', 'tests/test_current.py'):
        (root / test).parent.mkdir(parents=True, exist_ok=True)
        (root / test).write_text('def test_value(): pass\n')
    cli.screen(cfg)
    output = capsys.readouterr().out
    # failed tests, never called red (5.0 said `2 still red`), the most recent named; same stamp: by their ids
    assert output.splitlines()[-1] == ('2 tests failed when last run and have not run since: tests/legacy/test_old_binding.py '
                                       'and 1 more: python -m flowguard show --last'), output
    # The legacy folder is added to pytest's own list: pytest no longer collects it, so its old failure is gone.
    (root / 'pyproject.toml').write_text((root / 'pyproject.toml').read_text()
                                         + '\n[tool.pytest.ini_options]\nnorecursedirs = [".*", "node_modules", "legacy"]\n')
    cli.screen(cfg)
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == '1 test failed when last run and has not run since: tests/test_current.py', output
    from flowguard.intent import deps
    scope = deps.test_scope(load_config(root))
    assert not scope('tests/legacy/test_old_binding.py') and scope('tests/test_current.py')


SOURCE = str(Path(__file__).resolve().parents[2])


def _run(root, *arguments, pytest_run=False):
    """`python -m flowguard ...` or, with `pytest_run`, ordinary pytest in `root`, this checkout first on the path."""
    from tests.intent_engine._cli_fixture import display_text
    call = ('import pytest; raise SystemExit(pytest.main(sys.argv[1:]))' if pytest_run else
            'from flowguard.__main__ import main; raise SystemExit(main(sys.argv[1:]))')
    options = ('-q', '-p', 'no:cacheprovider') if pytest_run else ('--root', str(root))
    result = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv.pop(1)); ' + call, SOURCE,
                             *options, *arguments], cwd=root, capture_output=True, text=True, timeout=180)
    return result.returncode, display_text(result)


def _plain(tmp_path):
    """A project as the README starts one: `flowguard init`, a commit, then ordinary pytest."""
    root = tmp_path / 'plain'
    root.mkdir()
    (root / 'pyproject.toml').write_text('[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n')
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 3\n')
    (root / 'tests').mkdir()
    (root / 'tests/test_app.py').write_text('from app import eligible\n\n\ndef test_limit():\n'
                                           '    assert eligible(3) in (True, False) and eligible(4) in (True, False)\n')
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n')
    git(root, 'init', '--quiet', '-b', 'main')
    git(root, 'config', 'user.name', 'FlowGuard test fixture')
    git(root, 'config', 'user.email', 'flowguard-fixture@example.invalid')
    code, text = _run(root, 'init')
    assert code == 0, text
    git(root, 'add', '.')
    git(root, 'commit', '--quiet', '-m', 'fixture baseline')
    return root, load_config(root)


def _reported_title(text, title, *, note=''):
    """The first FlowGuard line keeps the exact baseline and mandatory own timer: pytest, `check` and `check --static`
    print the 4.3 first line `FlowGuard M.m ({title}): N red...; T s`, `title` what it compared with."""
    headers = [line for line in text.splitlines() if re.match(r'FlowGuard \d+\.\d+ \(', line)]
    assert len(headers) == 1, text
    suffix = f'; {re.escape(note)}' if note else ''
    match = re.fullmatch(rf'FlowGuard {re.escape(VERSION)} \({re.escape(title)}\): \d+ red(, \d+ [a-z ?]+)*'
                         rf'{suffix}; ([0-9]+\.[0-9]) s', headers[0])
    assert match is not None, text
    seconds = float(match.group(2))
    assert math.isfinite(seconds) and seconds >= 0, text


def test_the_first_pytest_run_records_the_task_baseline_and_commits_during_the_task_keep_it(tmp_path):
    root, cfg = _plain(tmp_path)
    start = git(root, 'rev-parse', 'HEAD')
    code, text = _run(root, '--flowguard-base=HEAD', pytest_run=True)
    assert code == 0 and cache.task_baseline(cfg) == (start, 'HEAD'), text    # an explicit baseline records nothing
    _reported_title(text, f'since --flowguard-base {start[:7]}')
    code, text = _run(root, pytest_run=True)
    # Even an unchanged first run prints its baseline and own timer; HEAD is recorded.
    assert code == 0, text
    _reported_title(text, f'since {start[:7]}, recorded by this run')
    assert cache.task_baseline(cfg) == (start, 'task')
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 4\n')
    git(root, 'commit', '--quiet', '-am', 'fixture change committed during the task')
    code, text = _run(root, pytest_run=True)
    assert code == 0, text
    lines = text.splitlines()
    # not HEAD against HEAD; the commit since the start is named, with the next task's step
    _reported_title(text, f'since {start[:7]}, 1 commit before HEAD')
    assert ('changed: eligible (app.py:2): (days=4) was False, now True; 1/2 inputs differ -> if you meant it, say so') in lines, text
    assert cache.task_baseline(cfg) == (start, 'task')
    # The next task starts at HEAD: the committed change is no longer this task's.
    code, text = _run(root, 'new-task')
    assert code == 0, text
    head = git(root, 'rev-parse', 'HEAD')
    assert cache.task_baseline(cfg) == (head, 'task') and head != start
    code, text = _run(root, pytest_run=True)
    assert code == 0, text
    _reported_title(text, f'since {head[:7]}')
    # A fresh clone (an empty cache, as in CI) compares with its HEAD on its first run and changes nothing.
    clone = tmp_path / 'clone'
    subprocess.run(['git', 'clone', '--quiet', str(root), str(clone)], check=True, capture_output=True, timeout=60)
    assert cache.task_baseline(load_config(clone)) == (head, 'HEAD')
    code, text = _run(clone, pytest_run=True)
    assert code == 0, text
    _reported_title(text, f'since {head[:7]}, recorded by this run')
    assert cache.task_baseline(load_config(clone)) == (head, 'task')


def _folder(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def test_check_and_check_static_record_the_task_baseline_unless_base_names_one(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    head = git(root, 'rev-parse', 'HEAD')
    for command in (('check', '--static', '--base', 'HEAD'), ('check', '--base', 'HEAD')):
        code, text = _run(root, *command)
        assert code == 0 and cache.task_baseline(cfg) == (head, 'HEAD'), (command, text)     # --base records nothing
    code, text = _run(root, 'check', '--static')
    assert code == 0 and cache.task_baseline(cfg) == (head, 'task'), text
    root, cfg = project(_folder(tmp_path, 'second'), rules=0)
    code, text = _run(root, 'check')
    assert code == 0 and cache.task_baseline(cfg) == (git(root, 'rev-parse', 'HEAD'), 'task'), text
    # Without a commit there is no HEAD to record.
    root, cfg = project(_folder(tmp_path, 'unborn'), versioned=False, rules=0)
    git(root, 'init', '--quiet')
    code, text = _run(root, 'check', '--static')
    assert code == 0 and cache.task_baseline(cfg) == (None, None), text


def test_a_detached_head_or_a_collect_only_session_records_no_task_baseline(tmp_path):
    """A tag or an older commit checked out (a bisect step, a CI checkout) and IDE test discovery are no task's first
    run: recording there would make every later commit on the branch this task's change."""
    root, cfg = _plain(tmp_path)
    older = git(root, 'rev-parse', 'HEAD')
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 4\n')
    git(root, 'commit', '--quiet', '-am', 'fixture change on main')
    head = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '--quiet', '--detach', older)
    for arguments in ((), ('--collect-only',)):
        code, text = _run(root, *arguments, pytest_run=True)
        assert code == 0 and cache.task_baseline(cfg) == (older, 'HEAD'), (arguments, text)
    code, text = _run(root, 'check', '--static')
    assert code == 0 and cache.task_baseline(cfg) == (older, 'HEAD'), text
    git(root, 'checkout', '--quiet', 'main')
    code, text = _run(root, '--collect-only', pytest_run=True)
    assert code == 0 and cache.task_baseline(cfg) == (head, 'HEAD'), text        # discovery on the branch neither
    code, text = _run(root, pytest_run=True)
    assert code == 0 and cache.task_baseline(cfg) == (head, 'task'), text
    _reported_title(text, f'since {head[:7]}, recorded by this run')


def test_runs_on_a_commit_outside_the_task_never_move_its_baseline(tmp_path):
    """IDE test discovery, the tests or a check on a release branch or an older commit compare with the task start
    and leave it recorded: back on the task's branch its committed change is reported, against the task start."""
    root, cfg = _plain(tmp_path)
    older = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '--quiet', '-b', 'release')
    (root / 'RELEASE.txt').write_text('a release branch forked before the task\n')
    git(root, 'add', 'RELEASE.txt')
    git(root, 'commit', '--quiet', '-m', 'fixture release commit')
    git(root, 'checkout', '--quiet', 'main')
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 5\n')
    git(root, 'commit', '--quiet', '-am', 'fixture change of the previous task')
    code, text = _run(root, 'new-task')
    assert code == 0, text
    start = git(root, 'rev-parse', 'HEAD')
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 4\n')
    git(root, 'commit', '--quiet', '-am', 'fixture change committed during the task')

    def reported_against_the_task_start():
        code, text = _run(root, pytest_run=True)
        lines = text.splitlines()
        assert code == 0, text
        _reported_title(text, f'since {start[:7]}, 1 commit before HEAD')
        # Only 3 and 4 were really called: changing <=5 to <=4 changes neither result.
        assert not any(line.startswith('changed: ') for line in lines), text
        assert cache.task_baseline(cfg) == (start, 'task')

    reported_against_the_task_start()
    runs = {'release': [('--collect-only',), (), ('check', '--static'), ('check',)], older: [()]}
    for commit, arguments in runs.items():
        git(root, 'checkout', '--quiet', commit)        # the start is not an ancestor of HEAD here
        for argument in arguments:
            code, text = _run(root, *argument, pytest_run=argument[:1] != ('check',))
            assert code == 0 and cache.task_baseline(cfg) == (start, 'task'), (commit, argument, text)
        git(root, 'checkout', '--quiet', 'main')
        reported_against_the_task_start()
    # The brief moves it there and says why; the next task starts with new-task.
    git(root, 'checkout', '--quiet', 'release')
    code, text = _run(root)
    assert code == 0 and 'is not an ancestor of HEAD; the task starts at HEAD' in text, text
    assert cache.task_baseline(cfg) == (git(root, 'rev-parse', 'HEAD'), 'task')


def test_the_brief_on_a_detached_head_neither_moves_nor_records_the_task_baseline(tmp_path, capsys):
    """A tag or an older commit looked at during a task is no task's start; new-task stays the explicit way there."""
    root, cfg = project(tmp_path)
    branch, first = git(root, 'symbolic-ref', '--short', 'HEAD'), git(root, 'rev-parse', 'HEAD')

    def brief(**options):
        assert cli.screen(cfg, **options) == 0
        return capsys.readouterr().out.splitlines()[0].partition('; ')[2]

    detached = 'HEAD is detached, so the brief records nothing ({}); python -m flowguard new-task starts a task here'
    git(root, 'checkout', '--quiet', '--detach')
    assert brief() == detached.format('HEAD stands in') and cache.task_baseline(cfg) == (first, 'HEAD')
    assert brief(new_task=True) == f'new task from HEAD {first[:12]}' and cache.task_baseline(cfg) == (first, 'task')
    git(root, 'checkout', '--quiet', branch)
    for days in (4, 5):
        (root / 'app.py').write_text(f'def eligible(days: int): return days <= {days}\n')
        git(root, 'commit', '--quiet', '-am', f'fixture change {days}')
    start = git(root, 'rev-parse', 'HEAD~1')
    git(root, 'checkout', '--quiet', '--detach', 'HEAD~1')
    brief(new_task=True)                                    # the task starts at the first change
    git(root, 'checkout', '--quiet', '--detach', first)     # HEAD does not descend from the start here
    assert brief() == detached.format(f'the task baseline stays at {start[:12]}, which HEAD does not descend from'), start
    assert cache.task_baseline(cfg) == (start, 'task')
    git(root, 'checkout', '--quiet', '--detach', branch)
    assert brief() == detached.format(f'the task baseline stays at {start[:12]}, 1 commit before HEAD')
    git(root, 'checkout', '--quiet', branch)
    assert brief() == ('task start, 1 commit before HEAD; python -m flowguard new-task starts the next task at HEAD '
                       'for this working tree, and every agent working in it shares that start')
    assert cache.task_baseline(cfg) == (start, 'task')


_HANDLER = 'def parse(text):\n    try:\n        return int(text)\n    except ValueError:\n        return 0\n'


def _ledgered(tmp_path):
    """`_plain` with a fallback ledger, so a new handler is red in pytest, `check` and `check --static` alike."""
    root, cfg = _plain(tmp_path)
    code, text = _run(root, 'ledger', 'init')
    assert code == 0, text
    git(root, 'add', '.')
    git(root, 'commit', '--quiet', '-m', 'fixture ledger')
    return root, cfg


_RUNS = (((), True), (('check', '--static'), False), (('check',), False))


def test_an_explicit_base_named_by_a_ref_is_named_in_full_in_the_title(tmp_path):
    """`--base release/task-start` is named as it was given, never cut to seven characters like a commit id; check
    names it so also when its pytest batch (an intent rule runs) resolved it to its commit, as check --static does.
    pytest's --flowguard-base names that commit, shortened."""
    root, cfg = _plain(tmp_path)
    (root / 'tests/intent/limit.py').write_text(
        'from flowguard.intent import rule, row\n'
        '@rule("LIMIT_RULE", decides="limit", fields={"days": int}, source="assumed: at most three days", anchor="LIMIT")\n'
        'def LIMIT_RULE(days):\n    return days <= 3\n'
        'LIMIT_RULE.rows(row(days=4, expect=False, why="the fourth day stays refused"))\n')
    git(root, 'add', '.')
    git(root, 'commit', '--quiet', '-m', 'fixture rule')
    git(root, 'branch', 'release/task-start')
    head = git(root, 'rev-parse', 'HEAD')
    for arguments in (('check',), ('check', '--static')):
        code, text = _run(root, *arguments, '--base', 'release/task-start')
        assert code == 0, (arguments, text)
        _reported_title(text, 'since --base release/task-start')
    code, text = _run(root, '--flowguard-base=release/task-start', pytest_run=True)
    assert code == 0, text
    _reported_title(text, f'since --flowguard-base {head[:7]}')


def test_the_title_of_every_run_says_how_far_the_task_start_lies_before_head(tmp_path):
    """A task start that commits have moved past (an agent that never runs new-task, a 4.1 rules block) is named
    with its distance and the next task's step, so earlier tasks' changes are not taken for this one's."""
    root, cfg = _ledgered(tmp_path)
    start = git(root, 'rev-parse', 'HEAD')
    code, text = _run(root, 'check', '--static')
    assert code == 0 and cache.task_baseline(cfg) == (start, 'task'), text
    for days in (4, 5):
        (root / 'app.py').write_text(f'# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= {days}\n')
        git(root, 'commit', '--quiet', '-am', f'fixture task {days}')
    (root / 'parse.py').write_text(_HANDLER)
    for arguments, pytest_run in _RUNS:
        code, text = _run(root, *arguments, pytest_run=pytest_run)
        assert code == 1, (arguments, text)
        _reported_title(text, f'since {start[:7]}, 2 commits before HEAD',
                        note='no project tests run' if arguments == ('check',) else '')
    code, text = _run(root, 'new-task')
    head = git(root, 'rev-parse', 'HEAD')
    assert code == 0 and cache.task_baseline(cfg) == (head, 'task'), text
    for arguments, pytest_run in _RUNS:
        code, text = _run(root, *arguments, pytest_run=pytest_run)
        assert code == 1, (arguments, text)
        _reported_title(text, f'since {head[:7]}', note='no project tests run' if arguments == ('check',) else '')


def test_check_and_check_static_title_head_standing_in_on_a_detached_head_as_pytest_does(tmp_path):
    root, cfg = _ledgered(tmp_path)
    head = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '--quiet', '--detach')
    (root / 'parse.py').write_text(_HANDLER)
    for arguments, pytest_run in _RUNS:
        code, text = _run(root, *arguments, pytest_run=pytest_run)
        assert code == 1, (arguments, text)
        _reported_title(text, f'since HEAD {head[:7]}', note='no project tests run' if arguments == ('check',) else '')
        assert cache.task_baseline(cfg) == (head, 'HEAD'), arguments          # nothing recorded: HEAD stands in


def test_a_recorded_task_start_this_repository_lacks_is_named_and_compares_nothing(tmp_path):
    """A shallow clone, history rewritten and collected, or a cache another clone left: no run compares silently
    with nothing, nor stops on Git's error; the brief or new-task starts the task at HEAD."""
    from flowguard.intent import vitest
    root, cfg = _plain(tmp_path)
    code, text = _run(root, pytest_run=True)
    assert code == 0 and cache.task_baseline(cfg)[1] == 'task', text
    gone = 'b' * 40
    cache._record_baseline(cfg, gone)
    (root / 'app.py').write_text('# flowguard: same LIMIT\ndef eligible(days: int):\n    return days <= 4\n')
    for arguments, pytest_run in _RUNS:
        code, text = _run(root, *arguments, pytest_run=pytest_run)
        assert code == 0 and 'changed: ' not in text, (arguments, text)
        _reported_title(text, f'since {gone[:7]}, not in this repository: nothing compared; fetch the branch '
                              'containing it to keep this comparison, or run python -m flowguard new-task to start at HEAD',
                        note='no project tests run' if arguments == ('check',) else '')
        assert cache.task_baseline(cfg) == (gone, 'missing') and cache.session_baseline(cfg) is None, arguments
    prepared = vitest.prepare(root)
    seconds = prepared.pop('seconds')
    assert type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0
    assert prepared.pop('started') == report_slot(cfg, cache.vitest_scope(cfg, None))['started']
    # vitest says it as the other runs do (D12, D13): its plan names the missing start in the block's title and holds
    # nothing to compare with it
    plan = json.loads(Path(prepared.pop('plan')).read_text(encoding='utf-8'))
    assert prepared == dict(status='on', adapter=(vitest.ADAPTER / 'index.mjs').as_posix()), prepared
    assert (plan['baseline'], plan['baseline_kind'], plan['files'], plan['touched']) == (gone, 'missing', {}, []), plan
    code, text = _run(root)
    assert code == 0 and text.splitlines()[0].endswith(f'; recorded {gone[:12]} is not in this repository; the task starts at HEAD'), text
    head = git(root, 'rev-parse', 'HEAD')
    assert cache.task_baseline(cfg) == (head, 'task')
    code, text = _run(root, pytest_run=True)
    assert code == 0 and 'changed: eligible (app.py:2): (days=4) was False, now True; 1/2 inputs differ -> if you meant it, say so' in text, text
    _reported_title(text, f'since {head[:7]}')


def test_unreported_run_fact(tmp_path):
    root, cfg = _plain(tmp_path)
    assert _run(root, pytest_run=True)[0] == 0
    complete = report_slot(cfg)
    pending = complete['stamp'] + 1
    cache.keep_last(cfg, started=(cache.PARTIAL, pending, 'pytest', 0))
    status, brief = _run(root)
    assert status == 0
    expected = (f'the last pytest run (started {cli._when(pending)}) gave no result: killed or crashed before '
                "FlowGuard's verdict -> rerun it; python -m flowguard show --last")
    assert brief.splitlines().count(expected) == 1 and len(brief.splitlines()) <= cli.BRIEF_LINES, brief
    assert report_slot(cfg) == complete


def _fee_copies(tmp_path):
    root, cfg = _plain(tmp_path)
    (root / 'app.py').write_text('# flowguard: same LIMIT ref\ndef eligible(days: int):\n    return days <= 3\n')
    (root / 'peer.py').write_text('# flowguard: same LIMIT\ndef preview(days: int):\n    return days <= 3\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'matched limits')
    return root, cfg


def _edit_fee_drift(root):
    (root / 'peer.py').write_text('# flowguard: same LIMIT\ndef preview(days: int):\n    return days <= 4\n')


def test_missing_shallow_baseline_is_unverified_and_recoverable_without_resetting_task(tmp_path):
    root, cfg = _fee_copies(tmp_path)
    assert _run(root, 'new-task')[0] == 0
    before = git(root, 'rev-parse', 'HEAD')
    git(root, 'commit', '-qm', 'one later commit', '--allow-empty')
    clone = tmp_path / 'shallow'
    git(root, 'clone', '-q', '--depth', '1', root.as_uri(), str(clone))
    local = load_config(clone)
    local.cache.mkdir(parents=True)
    with (closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as original,
          closing(sqlite3.connect(local.cache / 'task.sqlite')) as restored):
        original.backup(restored)
    assert git(clone, 'rev-parse', '--is-shallow-repository') == 'true'
    assert cache.task_baseline(local) == (before, 'missing')

    for route in [('check',), ('check', '--static')]:
        code, text = _run(clone, *route)
        assert code == 0 and not any(line.startswith('red:') for line in text.splitlines()), text
        assert 'nothing compared' in text and 'git fetch --deepen 1' in text and 'new-task to start at HEAD' in text, text
        saved = cache.read_runs(local)
        code, text = _run(clone, *route, '--base', before)
        assert code == 2 and f'cannot resolve baseline {before!r}' in text and 'fatal:' in text, text
        assert 'git fetch --deepen 1' in text and cache.read_runs(local) == saved, text
    code, text = _run(clone, '--flowguard-base', before, pytest_run=True)
    assert code == 4 and f'cannot resolve baseline {before!r}' in text and 'git fetch --deepen 1' in text, text
    known = clone / '.flowguard/known.toml'
    known.write_text('[known.invalid]\nsites=["app.py:eligible"]\nwhy="Fixture current setting."\nact="wrong-action"\n')
    for route in [('check',), ('check', '--static')]:
        code, text = _run(clone, *route)
        reds = [line for line in text.splitlines() if line.startswith('red:')]
        assert code == 1 and len(reds) == 1 and reds[0].startswith('red: known.invalid:'), text
        assert 'nothing compared' in text and cache.task_baseline(local) == (before, 'missing'), text
    known.unlink()

    git(clone, 'fetch', '--deepen', '1')
    assert cache.task_baseline(local) == (before, 'task')
    code, text = _run(clone, 'show', '--last')
    assert code == 0 and 'nothing compared' in text and 'git fetch --deepen 1' in text, text
    _edit_fee_drift(clone)
    code, text = _run(clone, 'check')
    assert code == 1 and 'red: same LIMIT' in text and 'nothing compared' not in text, text
    assert cache.task_baseline(local) == (before, 'task')


def test_squash_keeps_an_available_old_baseline_until_new_task_and_can_recover_it_once(tmp_path):
    root, cfg = _fee_copies(tmp_path)
    git(root, 'switch', '-qc', 'feature')
    git(root, 'commit', '-qm', 'feature start', '--allow-empty')
    before = git(root, 'rev-parse', 'HEAD')
    assert _run(root, 'new-task')[0] == 0
    _edit_fee_drift(root)
    git(root, 'commit', '-qam', 'only offline preview changed')
    git(root, 'switch', '-q', 'main')
    git(root, 'merge', '--squash', 'feature')
    git(root, 'commit', '-qm', 'squash feature')
    head = git(root, 'rev-parse', 'HEAD')
    ancestry = subprocess.run(['git', 'merge-base', '--is-ancestor', before, head], cwd=root, capture_output=True)
    assert ancestry.returncode == 1 and cache.task_baseline(cfg) == (before, 'task')
    code, text = _run(root, 'check')
    assert code == 1 and 'red: same LIMIT' in text and 'history does not contain the task start' in text, text
    assert cache.task_baseline(cfg) == (before, 'task')
    code, text = _run(root, 'new-task')
    assert code == 0 and 'outside the available history of HEAD' in text, text
    assert f'python -m pytest --flowguard-base {before}' in text and cache.task_baseline(cfg) == (head, 'task'), text
    code, text = _run(root, 'check', '--base', before)
    assert code == 1 and 'red: same LIMIT' in text and cache.task_baseline(cfg) == (head, 'task'), text


def test_ledger_check_names_a_recorded_task_start_this_repository_lacks(tmp_path):
    """The missing task baseline prevents old/new comparison. The first ledger commit still verifies legacy keys."""
    from flowguard.intent import ledger
    root, cfg = _plain(tmp_path)
    (root / 'parse.py').write_text(_HANDLER)
    code, text = _run(root, 'ledger', 'init')
    assert code == 0, text
    git(root, 'add', '.')
    git(root, 'commit', '--quiet', '-m', 'fixture ledger')
    (cfg.cache / ledger.INIT_RECORD).unlink()
    gone = 'b' * 40
    cache._record_baseline(cfg, gone)
    title = f'FlowGuard(recorded task baseline {gone[:7]} is not in this repository: old/new comparison is off; first run python -m flowguard new-task)'
    code, text = _run(root, 'ledger', 'check')
    assert code == 0 and text.splitlines() == [
        title, 'FlowGuard fallback ledger: 1 entry (1 legacy), 1 code handler; 0 red, 0 unverified'], text
    (root / ledger.LEDGER).unlink()                 # whether the start had a ledger is not known either
    code, text = _run(root, 'ledger', 'check')
    assert code == 0 and text.splitlines()[0] == title and 'no .flowguard/ledger.toml' in text, text
    git(root, 'checkout', '--quiet', '--', ledger.LEDGER)
    assert _run(root, 'new-task')[0] == 0           # the task starts at the available HEAD
    code, text = _run(root, 'ledger', 'check')
    assert code == 0 and text.splitlines() == ['FlowGuard fallback ledger: 1 entry (1 legacy), 1 code handler; 0 red, 0 unverified'], text


def test_new_task_says_to_compare_the_dropped_commits_with_the_command_the_project_runs(tmp_path, capsys):
    # Round 22 F3: in a TS project (its tests run with npm, pytest finds no test of its own) new-task told the AI
    # to compare the commits it stops comparing with pytest, which runs nothing there; check --static does.
    root = tmp_path / 'web'
    files = {'package.json': '{"name": "web", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n',
             'src/limit.ts': 'export function limit(days: number) { return days <= 3; }\n', '.gitignore': '.flowguard/cache/\n',
             # init writes FlowGuard's own sentinel into every project; it is not a test of the project
             'tests/test_flowguard_intent.py': cli.SENTINEL}
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, 'init', '--quiet')
    git(root, 'add', '.')
    git(root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '--quiet', '-m', 'start')
    cfg = load_config(root)
    start = git(root, 'rev-parse', 'HEAD')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    (root / 'src/limit.ts').write_text('export function limit(days: number) { return days <= 4; }\n')
    git(root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '--quiet', '-am', 'change')
    capsys.readouterr()
    assert cli.main(['--root', str(root), 'new-task']) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith(
        f'compare them once with python -m flowguard check --static --base {start[:12]})')
    # A project that also has Python tests of its own runs pytest: the comparison stays pytest's.
    (root / 'tests/test_limit.py').write_text('def test_limit():\n    assert True\n')
    git(root, 'add', '.')
    git(root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '--quiet', '-m', 'python test')
    head = git(root, 'rev-parse', 'HEAD')
    assert cli.main(['--root', str(root), 'new-task']) == 0 and cache.session_baseline(cfg) == head
    git(root, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '--quiet', '--allow-empty', '-m', 'next')
    capsys.readouterr()
    assert cli.main(['--root', str(root), 'new-task']) == 0
    assert capsys.readouterr().out.splitlines()[0].endswith(f'compare them once with python -m pytest --flowguard-base {head[:12]})')


# ---- the 4.3 brief: rules.toml, known.toml and what the last run left (design 4.7, at most 8 lines) -------------

def _known(root, entries):
    (root / '.flowguard').mkdir(exist_ok=True)
    (root / '.flowguard/known.toml').write_text(''.join(
        f'[known.{identifier}]\nsites = ["app.py:eligible"]\nwhy = "{why}"\nact = "{act}"\n'
        + (f'ask = "{why}?"\n' if act == 'ask' else '') + (f'asked = "{asked}"\n' if asked else '') + '\n'
        for identifier, act, why, asked in entries), encoding='utf-8')


def test_the_brief_lists_the_first_rules_in_file_order_and_counts_the_rest(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [(f'r{n}', f'Rule number {n}.', 'doc SPEC.txt "The fourth day stays refused."') for n in range(6)])
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[2:] == ['rule.r0 (AI summary): Rule number 0.', 'rule.r1 (AI summary): Rule number 1.',
                         'rule.r2 (AI summary): Rule number 2.',
                         'rule.r3 (AI summary): Rule number 3; +2 more: python -m flowguard show rules'], lines


def test_the_brief_names_what_the_owner_must_decide_first_and_never_an_ignored_entry(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    _known(root, [('deferred', 'leave', 'a deferred matter', ''), ('asked', 'ask', 'an asked question', '2026-11-12'),
                  ('noise', 'ignore', 'a false structure finding', ''), ('wrong', 'fix', 'a clear error', ''),
                  ('open', 'ask', 'an open question', '')])
    (root / '.flowguard/known.toml').write_text((root / '.flowguard/known.toml').read_text().replace(
        'why = "a false structure finding"', 'why = "a false structure finding"\nfinding = "delete:Order"'), encoding='utf-8')
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    # ask (not asked yet), then ask (asked: still open), then fix, then leave; two at most, the rest counted. 4.3 put an
    # asked question last, and Planning Tool's brief then showed only deferred matters while four questions stood open.
    assert lines[2:] == ['known.open: open question for the owner: an open question?',
                         'known.asked: asked the owner on 2026-11-12, no answer yet: an asked question?; +2 more: '
                         'python -m flowguard show rules'], lines
    _known(root, [('deferred', 'leave', 'a deferred matter', ''), ('wrong', 'fix', 'a clear error', ''),
                  ('asked', 'ask', 'an asked question', '2026-11-12')])
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        'known.asked: asked the owner on 2026-11-12, no answer yet: an asked question?',
        'known.wrong: to fix when its code changes: a clear error; +1 more: python -m flowguard show rules']


def test_the_brief_stays_within_eight_lines_with_every_part_present(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=1)
    rules_toml(root, [(f'r{n}', f'Rule number {n}.', 'doc SPEC.txt "The fourth day stays refused."') for n in range(9)])
    _known(root, [(f'k{n}', 'ask', f'question {n}', '') for n in range(4)])
    (root / '.flowguard/rules.toml').write_text((root / '.flowguard/rules.toml').read_text() + '[rule.bad]\ntext = "x"\n',
                                                encoding='utf-8')
    result(cfg, messages=['days=4: expected False, actual True'])
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 8, lines
    assert [line.partition(': ')[0] for line in lines[1:5]] == [f'rule.r{n} (AI summary)' for n in range(4)]
    assert lines[4].endswith('; +6 more: python -m flowguard show rules (1 invalid)')
    assert lines[6].endswith('; +2 more: python -m flowguard show rules')
    assert lines[7] == ('1 red in the intent results: python -m flowguard show --last; 1 invalid entries in .flowguard/rules.toml or '
                        'known.toml: python -m flowguard show rules'), lines


def test_task_text_is_optional_private_and_validated_before_moving_the_baseline(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    source = 'doc SPEC.txt "The fourth day stays refused."'
    rules_toml(root, [('labels', 'Keep printed names.', source), ('shipping', '旧订单保留原有运费。', source)])
    task = '旧订单\n--root "anything" 运费 64b-draft-only'

    def start(*args, data=b''):
        result = subprocess.run([sys.executable, '-X', 'utf8', '-m', 'flowguard', 'new-task', *args],
                                cwd=root, input=data, capture_output=True, timeout=60)
        assert b'64b-draft-only' not in result.stdout + result.stderr
        return result.returncode, result.stdout.decode('utf-8'), result.stderr.decode('utf-8')

    head = git(root, 'rev-parse', 'HEAD')
    code, brief, error = start('-', data=task.encode())
    assert code == 0 and not error and 'rule.shipping (may apply) (AI summary)' in brief, (brief, error)
    assert brief.index('rule.shipping') < brief.index('rule.labels') and brief.count('rule.shipping') == 1
    assert all(b'64b-draft-only' not in p.read_bytes() for p in (root / '.flowguard').rglob('*') if p.is_file())
    assert not (root / '.flowguard/requests').exists()
    git(root, 'commit', '-qm', 'next', '--allow-empty')
    for malformed in ((task,), ('-', task), ('--' + task,)):
        code, _, error = start(*malformed)
        assert code == 2 and 'stdin' in error and cache.session_baseline(cfg) == head
    code, _, error = start('-', data=b'\xff')
    assert code == 2 and 'utf-8' in error.lower() and cache.session_baseline(cfg) == head
    code, plain, error = start(data=task.encode())
    assert code == 0 and not error and cache.session_baseline(cfg) == git(root, 'rev-parse', 'HEAD')
    assert 'may apply' not in plain and plain.index('rule.labels') < plain.index('rule.shipping')


def test_task_text_only_reorders_rule_slots_in_a_full_brief(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    source = 'doc SPEC.txt "The fourth day stays refused."'
    rules_toml(root, [('labels', 'Keep printed names.', source), ('rates', 'Preserve island shipping rates.', source)])
    _known(root, [('hold', 'ask', 'Which shelf?', ''), ('fee', 'ask', 'Which fee?', '')])
    (root / 'AGENTS.md').write_text(RULES_43, encoding='utf-8')
    options = dict(runs=(), structure=('Structure fact',), notices=('Task note',), records='1 review expired')
    args = (cfg, cache.read(cfg), git(root, 'rev-parse', 'HEAD'), '')
    plain = cli._brief(*args, **options)
    assert len(plain) == 8 and plain[2].startswith('rule.labels') and sum('known.' in s for s in plain) == 2
    assert cli._brief(*args, task='Move the orange tent', **options) == plain
    matched = cli._brief(*args, task='Change island shipping', **options)
    assert matched[2].startswith('rule.rates (may apply) (AI summary)') and '+1 more:' in matched[2]
    assert matched[:2] + matched[3:] == plain[:2] + plain[3:]


def test_brief_lists_only_the_numbers_that_differ_and_keeps_the_full_preview(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    agents = root / 'AGENTS.md'
    original = cli.PROJECT_RULES
    altered = original.replace('2. ', '2. Extra. ', 1).replace('6. ', '6. Extra. ', 1)
    agents.write_text(altered, encoding='utf-8')
    assert cli.screen(cfg) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == (
        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 2,6): '
        'python -m flowguard init rewrites it')
    assert cli.main(['--root', str(root), 'show', 'AGENTS.md']) == 0
    preview = capsys.readouterr().out.splitlines()
    assert [line for line in preview if line.startswith('rule ')] == ['rule 2 differs', 'rule 6 differs']
    assert agents.read_text(encoding='utf-8') == altered
    agents.write_text(original.replace('6. ', '6. Extra. ', 1), encoding='utf-8')
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        f'AGENTS.md holds a FlowGuard rules block that differs from the one FlowGuard {VERSION} writes: '
        'python -m flowguard init rewrites it; rule 6 differs')


def test_brief_layout_crowded_every_producer_fires(tmp_path, monkeypatch):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [(f'r{n}', f'Rule number {n}.', 'doc SPEC.txt "The fourth day stays refused."') for n in range(3)])
    _known(root, [('fee', 'ask', 'Which fee applies?', ''), ('hold', 'ask', 'When may we hold it?', '')])
    (root / 'AGENTS.md').write_text(RULES_43, encoding='utf-8')
    monkeypatch.setattr(cli, '_brief_selection', lambda *args: ('last selection', ()))
    head = git(root, 'rev-parse', 'HEAD')
    lines = cli._brief(cfg, cache.read(cfg), head, '', runs=(),
                       records='1 review expired',
                       structure=['structure one', 'structure two', 'structure three', 'structure four'])
    assert lines == [
        brief_head(head),
        'rule.r0 (AI summary): Rule number 0; +2 more: python -m flowguard show rules',
        'records: 1 review expired',
        'structure one',
        'structure two',
        'structure three',
        'structure four',
        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '
        'python -m flowguard init rewrites it; '
        '+3 more: 2 known (python -m flowguard show rules), 1 last-run fact (python -m flowguard show --last)',
    ]


def test_brief_never_drops_a_producer_silently(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [(f'r{n}', f'Rule number {n}.', 'doc SPEC.txt "The fourth day stays refused."') for n in range(3)])
    _known(root, [('ask', 'ask', 'Which fee applies?', '')])
    (root / 'AGENTS.md').write_text(RULES_43, encoding='utf-8')
    baseline, data = git(root, 'rev-parse', 'HEAD'), cache.read(cfg)
    # A full brief has just enough space for every producer. For each smaller budget, retain the reading order
    # and account for the omitted material with an existing command.
    for budget in range(1, 9):
        lines = cli._brief(cfg, data, baseline, '', runs=(), notices=('Task note',), records='1 review expired',
                           structure=('Structure fact',), budget=budget)
        assert len(lines) == budget, lines
        assert lines[0].startswith(brief_head(baseline)), lines
        rule_rows = [line for line in lines if line.startswith('rule.')]
        if budget == 1:
            assert '3 owner rules (python -m flowguard show rules)' in lines[0], lines
        else:
            assert rule_rows[0].startswith('rule.r0'), lines
            if len(rule_rows) < 3:
                assert f'+{3 - len(rule_rows)} more: python -m flowguard show rules' in rule_rows[-1], lines
        assert any('FlowGuard rules block that differs' in line for line in lines) == (budget >= 3), lines
        if budget < 3:
            assert '1 instruction (python -m flowguard show AGENTS.md)' in lines[-1], lines
        assert any(line.startswith('records: 1 review expired') for line in lines) == (budget >= 4), lines
        if budget < 4:
            assert '1 records note (python -m flowguard check --static --all)' in lines[-1], lines
        assert any(line.startswith('Task note') for line in lines) == (budget >= 5), lines
        if budget < 5:
            assert '; Task note' in lines[0], lines
        assert any(line.startswith('Structure fact') for line in lines) == (budget >= 6), lines
        if budget < 6:
            assert '1 structure note (python -m flowguard check --static --all)' in lines[-1], lines
        assert any(line.startswith('known.ask:') for line in lines) == (budget >= 7), lines
        if budget < 7:
            assert '1 known (python -m flowguard show rules)' in lines[-1], lines


def test_every_task_rules_reaching_agents_not_repeated(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [('fee', 'Rule for fee edits.', 'doc SPEC.txt "The fourth day stays refused."'),
                     ('always', 'Rule for every task.', 'doc SPEC.txt "The fourth day stays refused."')])
    path = root / '.flowguard/rules.toml'
    path.write_text(path.read_text(encoding='utf-8').replace('[rule.always]\n', '[rule.always]\nevery_task = true\n'),
                    encoding='utf-8')
    baseline, data = git(root, 'rev-parse', 'HEAD'), cache.read(cfg)
    lines = cli._brief(cfg, data, baseline, '', runs=())
    assert lines[1:3] == ['rule.always (every task, not in AGENTS.md yet) (AI summary): Rule for every task.',
                          'rule.fee (AI summary): Rule for fee edits.']
    assert lines[3].startswith("instructions:AGENTS.md: the owner's rules for every task differ"), lines
    lines = cli._brief(cfg, data, baseline, '', runs=(), budget=2)
    assert lines[1:] == ['rule.always (every task, not in AGENTS.md yet) (AI summary): Rule for every task; '
                         '+1 more: python -m flowguard show rules; '
                         '+1 more: 1 instruction (python -m flowguard check --static --all)']
    assert _run(root, 'docs')[0] == 0
    lines = cli._brief(cfg, data, baseline, '', runs=())
    assert lines[1:] == ['rule.fee (AI summary): Rule for fee edits; +1 more: python -m flowguard show rules']
    lines = cli._brief(cfg, data, baseline, '', runs=(), budget=2)
    assert lines[1:] == ['rule.fee (AI summary): Rule for fee edits; +1 more: python -m flowguard show rules']
    path.write_text('[rule.always]' + path.read_text(encoding='utf-8').partition('[rule.always]')[2], encoding='utf-8')
    lines = cli._brief(cfg, data, baseline, '', runs=())
    assert lines[1:] == ['1 owner rules: python -m flowguard show rules']


def test_owner_region_drift_is_brief_line_otherwise(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [('always', 'Rule for every task.', 'doc SPEC.txt "The fourth day stays refused."')])
    catalog = root / '.flowguard/rules.toml'
    catalog.write_bytes(catalog.read_bytes().replace(b'[rule.always]', b'[rule.always]\nevery_task = true'))
    assert _run(root, 'docs')[0] == 0
    agents = root / 'AGENTS.md'
    agents.write_bytes(agents.read_bytes().replace(b'- Rule for every task.', b'- Outdated instructions.'))
    git(root, 'add', 'AGENTS.md', '.flowguard/rules.toml')
    git(root, 'commit', '--quiet', '-m', 'historical stale instructions')
    code, text = _run(root, 'new-task')
    lines = text.splitlines()
    assert code == 0 and len(lines) <= 8, text
    assert [line for line in lines if line.startswith('instructions:')] == [
        "instructions:AGENTS.md: the owner's rules for every task differ from .flowguard/rules.toml"
        ' -> python -m flowguard docs rewrites them',
    ]
    assert any(line.startswith('rule.always (every task, not in AGENTS.md yet)') for line in lines), text

    assert _run(root, 'docs')[0] == 0
    code, text = _run(root, 'new-task')
    assert code == 0 and 'instructions:AGENTS.md' not in text and 'rule.always' not in text, text
    assert '1 owner rules: python -m flowguard show rules' in text, text


def test_a_stale_owner_region_does_not_repeat_a_rule_it_delivered_exactly(tmp_path):
    root, _ = project(tmp_path, rules=0)
    citation = 'doc SPEC.txt "The fourth day stays refused."'
    rules_toml(root, [('alpha', 'Retain the first decision.', citation),
                     ('beta', 'Keep the second decision.', citation)])
    catalog = root / '.flowguard/rules.toml'
    rules = catalog.read_bytes().replace(b'\ntext = ', b'\nevery_task = true\ntext = ')
    catalog.write_bytes(rules)
    assert _run(root, 'docs')[0] == 0
    catalog.write_bytes(rules.replace(b'Keep the second decision.', b'Review the second decision.'))
    code, text = _run(root, 'new-task')
    assert code == 0 and len(text.splitlines()) <= 8, text
    assert 'instructions:AGENTS.md: the owner' in text, text
    rows = [line for line in text.splitlines() if line.startswith('rule.')]
    assert len(rows) == 1 and rows[0].startswith('rule.beta (every task, not in AGENTS.md yet)'), text
    assert 'Review the second decision' in rows[0] and '+1 more: python -m flowguard show rules' in rows[0], text


def test_brief_keeps_long_every_task_rule_label(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    name = 'fee-' * 60 + 'cap'
    rules_toml(root, [(name, 'The same rate applies every time.', 'doc SPEC.txt "The fourth day stays refused."')])
    path = root / '.flowguard/rules.toml'
    path.write_text(path.read_text(encoding='utf-8') + 'every_task = true\n', encoding='utf-8')
    baseline = git(root, 'rev-parse', 'HEAD')
    [line] = [line for line in cli._brief(cfg, cache.read(cfg), baseline, '', runs=()) if line.startswith('rule.')]
    assert '... (every task, not in AGENTS.md yet) (AI summary):' in line
    assert line.endswith('(python -m flowguard show rules --full)') and len(line) <= cli.BRIEF_WIDTH


def test_brief_overflow_names_the_right_rules_file(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    (root / 'AGENTS.md').write_bytes(b'Bad \xe9 text\n')
    (root / 'CLAUDE.md').write_text(RULES_43, encoding='utf-8')
    assert cli.screen(cfg) == 0
    note = capsys.readouterr().out.splitlines()[-1]
    assert note.startswith('AGENTS.md is no UTF-8 or UTF-16 text:'), note
    assert note.endswith('(+1 more: python -m flowguard show CLAUDE.md)'), note
    baseline = git(root, 'rev-parse', 'HEAD')
    [heading] = cli._brief(cfg, cache.read(cfg), baseline, '', runs=(), budget=1)
    assert heading.endswith('+2 more: 2 instructions (python -m flowguard show AGENTS.md; '
                            'python -m flowguard show CLAUDE.md)'), heading

    # The named command shows the CLAUDE.md differences before the project-wide preview reports the unreadable file.
    assert cli.main(['--root', str(root), 'show', 'CLAUDE.md']) == 2
    output = capsys.readouterr()
    assert output.out.startswith('show CLAUDE.md\nrule 1 differs'), output
    assert '\nrule 3 differs' in output.out, output
    assert 'AGENTS.md is no UTF-8 or UTF-16 text:' in output.err, output


@pytest.mark.parametrize('content', ('<!-- flowguard:start --><!-- flowguard:end -->',
                                     '## FlowGuard rules for the project agent\n'))
def test_stale_empty_claude_block_has_a_working_preview(tmp_path, capsys, content):
    root, cfg = project(tmp_path, rules=0)
    path = root / 'CLAUDE.md'
    path.write_text(content, encoding='utf-8', newline='\n')
    assert cli.screen(cfg) == 0
    assert 'CLAUDE.md holds a FlowGuard rules block that differs' in capsys.readouterr().out
    assert cli.main(['--root', str(root), 'show', 'CLAUDE.md']) == 0
    assert capsys.readouterr().out.startswith('show CLAUDE.md\nrule 1 differs\n  current: 1. (absent)'), content
    assert path.read_text(encoding='utf-8') == content


def test_brief_never_hides_transient_startup_details(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    rules_toml(root, [('limit', 'Keep the limit.', 'doc SPEC.txt "The fourth day stays refused."')])
    (root / 'AGENTS.md').write_text(RULES_43, encoding='utf-8')
    baseline = git(root, 'rev-parse', 'HEAD')
    notices = tuple(f'Startup notice {number}' for number in range(1, 7))
    lines = cli._brief(cfg, cache.read(cfg), baseline, '', runs=(),
                       notices=notices, records='1 review expired')
    assert len(lines) == 8, lines
    assert all(any(note in line for line in lines) for note in notices), lines
    assert lines[4] == 'Startup notice 4; Startup notice 5; Startup notice 6', lines
    assert lines[5].startswith('rule.limit (AI summary):'), lines


def test_hidden_ledger_fact_points_to_the_saved_result_and_the_current_check(tmp_path):
    root, cfg = project(tmp_path, rules=0)
    baseline = git(root, 'rev-parse', 'HEAD')
    past_ledger = {'stamp': None, 'lines': [{'kind': 'red', 'name': 'ledger:entry'}]}
    [line] = cli._brief(cfg, cache.read(cfg), baseline, '', runs=(), past_ledger=past_ledger, budget=1)
    assert line.endswith('+1 more: 1 last-run fact (python -m flowguard show --last; python -m flowguard ledger check)')


def test_archive_location_newline_does_not_consume_another_row(tmp_path, monkeypatch):
    root, cfg = project(tmp_path, rules=0)
    baseline = git(root, 'rev-parse', 'HEAD')
    monkeypatch.setattr(cli, 'request_checkout_lines', lambda _: ['Archive in worktree/one\ntwo'])
    lines = cli._brief(cfg, cache.read(cfg), baseline, '', runs=(), budget=2)
    assert len('\n'.join(lines).splitlines()) == 2
    assert lines[-1] == repr('Archive in worktree/one\ntwo')


def test_multiline_known_text_is_flat_only_in_the_brief(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    path = root / '.flowguard/known.toml'
    path.parent.mkdir()
    raw = (b'[known.rate]\nsites = ["app.py:eligible"]\nact = "ask"\nwhy = "Need the amount."\n'
           b'ask = """Which fee\napplies?"""\n'
           b'[known.docs]\nsites = ["app.py:eligible"]\nact = "leave"\n'
           b'why = """Keep the original policy.\nThe export still reads it."""\n')
    path.write_bytes(raw)
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        'known.rate: open question for the owner: Which fee applies?',
        'known.docs: left as it is: Keep the original policy. The export still reads it.']
    assert cli.show_catalog(cfg, 'rules') == 0
    detailed = capsys.readouterr().out
    assert '    ask: Which fee\napplies?' in detailed
    assert '    why: Keep the original policy.\nThe export still reads it.' in detailed
    assert path.read_bytes() == raw


def _last_run(cfg, baseline, lines, *, intent_collection=False):
    from dataclasses import asdict
    from flowguard.intent.signals import Line
    stamp = 1.0
    with cache.task_writer(cfg) as con:
        cache.save_last(con, dict(scope='repo', stamp=stamp, run='check --static', baseline=baseline, baseline_kind='task',
                                  lines=[asdict(Line(*line)) for line in lines]))
        if intent_collection:
            cache.put_meta(con, 'intent_collection', json.dumps(dict(stamp=stamp, unverified=[])))



def test_an_all_invalid_rule_catalog_still_counts_all_rules(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    rule_file = root / '.flowguard/rules.toml'
    rule_file.parent.mkdir()
    rule_file.write_text('[rule.incomplete]\ntext = "No source yet."\n', encoding='utf-8')
    assert cli.screen(cfg) == 0
    assert '1 owner rules: python -m flowguard show rules (1 invalid)' in capsys.readouterr().out.splitlines()


def test_task_recording_notice_does_not_repeat_in_later_receipts(tmp_path, capsys, monkeypatch):
    root, cfg = project(tmp_path, rules=0)
    head = git(root, 'rev-parse', 'HEAD')
    monkeypatch.setattr(cache.time, 'gmtime', lambda: time.struct_time((2026, 12, 7, 9, 8, 7, 0, 341, 0)))

    def command(*arguments):
        assert cli.main(['--root', str(root), *arguments]) == 0
        return capsys.readouterr().out

    assert f'task start recorded now at HEAD {head[:7]}' in command('new-task')
    stable = f'task started at 2026-12-07 09:08:07 UTC, HEAD {head[:7]}'
    assert stable in command('show', '--last', '--full')
    monkeypatch.setattr(cache.time, 'gmtime', lambda: time.struct_time((2026, 12, 7, 9, 9, 7, 0, 341, 0)))
    assert 'task start recorded now' not in command('new-task')
    assert stable in command('show', '--last', '--full')
    for index in range(3):
        git(root, 'commit', '--allow-empty', '--quiet', '-m', f'Continue the task {index}')
        command('check', '--static')
        receipt = command('show', '--last', '--full')
        assert 'task start recorded now' not in receipt and stable in receipt, receipt

    # Old task baselines have no time. Keeping that task does not invent one.
    with cache.task_writer(cfg) as con:
        cache.put_meta(con, 'task_baseline', json.dumps({'commit': head}))
    receipt = command('show', '--last', '--full')
    assert f'task start at HEAD {head[:7]} (time was not recorded)' in receipt, receipt


def test_behind_head_brief_includes_the_last_measured_change_size_and_time(tmp_path, capsys):
    """The brief names the size of the last measured run as its receipt counted it: since 7.0 the changed agreement
    functions it observed; a receipt written before 7.0, which counted every changed function its comparison observed,
    keeps its number and its words."""
    import json
    from flowguard.intent import signals

    root, cfg = project(tmp_path, rules=0)
    start = cache.session_baseline(cfg, remember=True)
    (root / 'app.py').write_text('def eligible(days: int): return days <= 4\n')
    git(root, 'commit', '--quiet', '-am', 'fixture change')
    for changed, files, said in ((60, 4, 'the last run covered 60 changed agreement functions in 4 files in 25.4 s'),
                                 (1, 1, 'the last run covered 1 changed agreement function in 1 file in 25.4 s')):
        metrics = signals.run_timing({}, jobs={}, changed=changed, files=files, observations={})
        payload = signals.last_run([], 0, scope=cache.REPO, run='pytest', stamp=1.0, baseline=start,
                                   kind='task', title='FlowGuard', seconds=25.4, timing=metrics,
                                   tests=single_test_outcome())
        with cache.task_writer(cfg) as con:
            cache.save_last(con, payload)
        assert cli.screen(cfg) == 0
        assert said in capsys.readouterr().out.splitlines()
    # a 6.3.0 receipt, as it was saved
    old = json.loads('{"phases": [], "changed": 60, "files": 4, "observations": []}')
    payload = dict(payload, version='6.3.0', timing=old)
    del payload['tests']
    with cache.task_writer(cfg) as con:
        cache.save_last(con, payload)
    assert cli.screen(cfg) == 0
    out = capsys.readouterr().out
    assert 'the last run covered 60 changed functions in 4 files in 25.4 s' in out.splitlines(), out
    assert 'agreement' not in out, out


def test_new_task_says_which_reds_of_the_previous_task_are_before_now(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    (root / 'other.py').write_text('def write(): pass\n')
    git(root, 'add', '.'); git(root, 'commit', '--quiet', '-m', 'fixture other file')
    start = cache.session_baseline(cfg, remember=True)
    _last_run(cfg, start, [('red', 'pair:Order.total>Order.tax', 'app:eligible', 'together Order.total: ...', 'also write', ('app.py:eligible',)),
                    ('red', 'values:Order.status', 'other:write', 'values Order.status: ...', 'use one', ('other.py:write',)),
                    ('red', 'rules-entry:rule.x', '', 'rule.x: ...', 'correct it', ('.flowguard/rules.toml:rule.x',)),
                    ('before', 'pair:Order.a>Order.b', 'app:eligible', 'together Order.a', 'leave it', ('app.py:eligible',))])
    # Within the task the last run's reds still stand.
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == '2 red in the last run: python -m flowguard show --last'
    # The next task's baseline makes a red whose files are clean against HEAD old: before; a dirty one stays red.
    (root / 'app.py').write_text('def eligible(days: int): return days <= 3  # committed\n')
    git(root, 'commit', '--quiet', '-am', 'the previous task')
    (root / 'other.py').write_text('def write(): return 1\n')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    moved = ('1 red from the previous task are now before; 1 red in the last run: python -m flowguard show --last')
    assert capsys.readouterr().out.splitlines()[-1] == moved
    # The brief says so until the next run records its own lines (a brief after a loss of context, new-task again).
    assert cli.screen(cfg) == 0 and capsys.readouterr().out.splitlines()[-1] == moved
    assert cli.main(['--root', str(root), 'new-task']) == 0 and capsys.readouterr().out.splitlines()[-1] == moved
    _last_run(cfg, cache.session_baseline(cfg), [('red', 'values:Order.status', 'other:write', 'values Order.status: ...',
                                                  'use one', ('other.py:write',))])
    assert cli.screen(cfg) == 0 and capsys.readouterr().out.splitlines()[-1] == '1 red in the last run: python -m flowguard show --last'


@pytest.mark.parametrize(('current', 'status', 'verdict'), [
    ('registered', 0, '0 red, 0 unverified'),
    ('unregistered', 1, '1 red, 0 unverified'),
    ('unreadable', 0, '0 red, 1 unverified'),
])
def test_new_task_keeps_the_last_static_ledger_red_distinct_from_current_evidence(tmp_path, capsys, current, status, verdict):
    from flowguard.intent.signals import last_run

    root, cfg = project(tmp_path, rules=0)

    def invoke(*args):
        return cli.main(['--root', str(root), *args])

    helper = root / 'limits.py'
    helper.write_text('def display_day(text: str) -> str:\n    return text\n', encoding='utf-8')
    rule = 'Keep the original display text when an optional date format cannot be decoded.'
    (root / 'POLICY.md').write_text(rule + '\n', encoding='utf-8')
    ledger = root / '.flowguard' / 'ledger.toml'
    ledger.parent.mkdir()
    ledger.write_text('# Fallback ledger fixture\n', encoding='utf-8')
    git(root, 'add', '.'); git(root, 'commit', '-qm', 'fixture ledger')

    assert cli.screen(cfg, new_task=True) == 0
    capsys.readouterr()
    helper.write_text('from datetime import date\n\ndef display_day(text: str) -> str:\n'
                      '    try:\n        return date.fromisoformat(text).isoformat()\n'
                      '    except ValueError:\n        return text\n', encoding='utf-8')
    assert invoke('check', '--static', '--all') == 1
    assert 'red: ledger: New unregistered fallback: limits.py:' in capsys.readouterr().out
    original = report_slot(cfg, cache.STATIC)

    if current != 'unregistered':
        ledger.write_text(f'["limits.py:display_day:ValueError"]\ncount = 1\n'
                          'reason = "If an optional date cannot be decoded, show the original text to the operator."\n'
                          f'rule = {{ file = "POLICY.md", text = "{rule}" }}\n', encoding='utf-8')
    if current == 'unreadable':
        helper.write_text('def display_day(\n', encoding='utf-8')
    git(root, 'add', '.'); git(root, 'commit', '-qm', 'commit the current source and ledger')

    if current == 'registered':
        assert invoke('ledger', 'check') == 0
        assert verdict in capsys.readouterr().out
    assert cli.screen(cfg, new_task=True) == 0
    brief = capsys.readouterr().out
    assert '1 red from the previous task are now before' not in brief, brief
    assert re.search(r'last saved check --static at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d: 1 ledger red', brief), brief
    assert f'current ledger recheck: {verdict}' in brief, brief
    assert report_slot(cfg, cache.STATIC) == original
    assert invoke('ledger', 'check') == status
    assert verdict in capsys.readouterr().out

    with cache.task_writer(cfg) as con:
        unrelated = last_run([], 0, scope='vitest:.', run='vitest', stamp=original['stamp'] + 1,
                             baseline=git(root, 'rev-parse', 'HEAD'), kind='task', title='FlowGuard', seconds=0)
        cache.save_last(con, unrelated)
    assert invoke('show', '--last') == 0
    assert 'red: ledger: New unregistered fallback: limits.py:' in capsys.readouterr().out
    assert cli.screen(cfg) == 0
    standalone = capsys.readouterr().out
    assert 'last saved check --static' in standalone and 'python -m flowguard ledger check' in standalone, standalone
    assert 'current ledger recheck:' not in standalone, standalone
    assert invoke('check', '--static', '--all') == status
    capsys.readouterr()
    assert cli.screen(cfg, new_task=True) == 0
    assert 'last saved check --static' not in capsys.readouterr().out


def test_checks_own_pytest_red_counts_with_its_run_and_a_failed_tests_red_line_counts_as_a_failed_test(tmp_path, capsys):
    """`check` says a failed test as `red: test ...` and a pytest that failed with no finding to say why as `red: pytest:
    exit 2`. The brief counts the test by its reading, as a failed test, and the pytest red with the run's reds; 5.0.1
    counted the test as red and the pytest red nowhere."""
    root, cfg = project(tmp_path, rules=0)
    start = cache.session_baseline(cfg, remember=True)
    test = 'tests/test_a.py::test_x'
    (root / 'tests/test_a.py').write_text('def test_x(): assert False\n')
    with closing(sqlite3.connect(cfg.cache / 'task.sqlite')) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS reading(test TEXT PRIMARY KEY, outcome TEXT, kind TEXT, reason TEXT, '
                    'phase TEXT, seconds REAL, stamp REAL)')
        con.execute('INSERT INTO reading VALUES(?,?,?,?,?,?,?)', (test, 'failed', 'code', '', 'call', 0.0, 1.0))
    _last_run(cfg, start, [('red', f'test:{test}', '', f'test {test}: call', 'rerun this test after correcting the cause',
                            ('tests/test_a.py',)),
                           ('red', 'test:pytest', '', 'pytest: exit 2', 'read .flowguard/cache/check-output.txt and correct the reported error', ())])
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[-1] == ('1 red in the last run: python -m flowguard show --last; '
                                                        '1 test failed when last run and has not run since: tests/test_a.py::test_x')


def test_new_task_keeps_every_red_no_baseline_moves_and_one_without_places(tmp_path, capsys):
    root, cfg = project(tmp_path, rules=0)
    start = cache.session_baseline(cfg, remember=True)
    _last_run(cfg, start, [
        ('red', 'pair:Order.total>Order.tax', 'app:eligible', 'together Order.total: ...', 'also write', ('app.py:eligible',)),
        ('red', 'ledger:app.py:eligible:Exception', '', 'ledger app.py: ...', 'add the entry', ()),     # no places
        ('red', 'input:comment', '', 'comment app.py:1: ...', 'correct it', ('app.py:1',)),           # no baseline moves it
        ('red', 'rule:LIMIT', 'LIMIT', 'rule LIMIT: ...', 'fix', ('tests/intent/policy.py:LIMIT',)),  # the intent cache's
        ('red', 'rules-entry:rule.x', '', 'rule.x: ...', 'correct it', ('.flowguard/rules.toml:rule.x',)),   # the catalog's
        ('red', 'input:load', '', 'load tests/intent/policy.py:3: ...', 'correct it', ('tests/intent/policy.py:3',))],
        intent_collection=True)
    (root / 'app.py').write_text('def eligible(days: int): return days <= 3  # committed\n')
    git(root, 'commit', '--quiet', '-am', 'the previous task')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    # The pair's file is clean: before. The ledger red names no place and the comment's red is no baseline's: still
    # red. The rule's red, the invalid entry and the load error are counted where they are read now (none here).
    assert capsys.readouterr().out.splitlines()[-1] == (
        '1 red from the previous task are now before; 2 red in the last run: python -m flowguard show --last')


# FlowGuard 4.3's rules block, as Planning Tool's AGENTS.md still holds it: its rule 4 tells the agent to tell the owner
# when a line says `ask owner`, which 5.0 never prints.
RULES_43 = '''<!-- flowguard:start -->
## FlowGuard rules for the project agent
1. Start each task with `python -m flowguard new-task`; read its brief (owner rules, open items) before you change code.
2. Run the project's tests. FlowGuard prints last; its first line counts each kind. `python -m flowguard show NAME` explains any name.
3. `red` means your change broke a recorded agreement: fix the code. Never add `except=`, remove a flowguard comment or edit `.flowguard/known.toml` to clear it without the owner's yes.
4. `known` and `before` were there before your task: do what the line says after `->`. Tell the owner only when it says `ask owner`.
5. `changed` means a function returns something else for the input shown: if you meant it, say so in your report; if not, fix it. `impact` and `not compared` are not failures.
6. When you find two places that must agree, mark each with `flowguard: same NAME` in the same change; when you find a problem only the owner can decide, add it to `.flowguard/known.toml` with `act = "ask"`.
7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text, and keep `.flowguard/rules.toml` current, each rule's source quoting those words.
<!-- flowguard:end -->
'''


def test_the_brief_says_when_a_rules_block_differs_from_this_version_s_and_init_rewrites_it(tmp_path, capsys):
    # Planning Tool's AGENTS.md kept 4.3's block; no run said so, and `show AGENTS.md` printed only a module line.
    root, cfg = project(tmp_path, rules=0)

    def brief():
        assert cli.screen(cfg) == 0
        return [line for line in capsys.readouterr().out.splitlines()
                if not line.startswith('task start recorded now at HEAD ')]
    assert len(brief()) == 1                     # no block anywhere: nothing to say
    agents = '# Planning Tool\n\nRead the README.\n\n' + RULES_43 + '\n## Project-specific limits\n\nNo database.\n'
    (root / 'AGENTS.md').write_text(agents, encoding='utf-8')
    (root / 'CLAUDE.md').write_text('@AGENTS.md\n', encoding='utf-8')
    assert brief()[1:] == [f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '
                           'python -m flowguard init rewrites it']
    # A block in CLAUDE.md too, and one written without the markers (WorldGuard's layout), CRLF as written on Windows.
    (root / 'CLAUDE.md').write_bytes(('@AGENTS.md\n\n' + RULES_43.split('\n', 1)[1].rsplit('<!--', 1)[0]
                                      + '\n## Other\n').replace('\n', '\r\n').encode())
    assert brief()[1:] == [f'AGENTS.md and CLAUDE.md hold FlowGuard rules blocks that differ ({VERSION}, rules 1,2,3,4,5,6,7): '
                           'python -m flowguard init rewrites them']
    assert cli.init(cfg) == 0
    capsys.readouterr()
    assert len(brief()) == 1
    claude = (root / 'CLAUDE.md').read_bytes().decode()
    assert claude == ('@AGENTS.md\n\n' + cli.PROJECT_RULES + '\n## Other\n').replace('\n', '\r\n'), claude
    text = (root / 'AGENTS.md').read_text(encoding='utf-8')
    assert text == agents.replace(RULES_43, cli.PROJECT_RULES), text
    # The current block with CRLF line endings is the same block.
    (root / 'AGENTS.md').write_bytes(text.replace('\n', '\r\n').encode())
    assert len(brief()) == 1


def test_the_brief_reads_a_utf16_rules_file_and_names_one_it_cannot_decode(tmp_path, capsys):
    # K2-1 (2026-11): CLAUDE.md saved by Windows PowerShell 5.1's `>` (UTF-16LE with a BOM) and an AGENTS.md in Latin-1
    # made new-task and the brief end with `flowguard: 'utf-8' codec can't decode byte 0xff in position 0: invalid start
    # byte`, exit 2, naming no file. A BOM selects UTF-8 or UTF-16 as for other project text; bytes that are neither
    # give one brief line naming the file and the decoder's text.
    root, cfg = project(tmp_path, rules=0)
    (root / 'AGENTS.md').write_text('# Agents\n', encoding='utf-8')
    (root / 'CLAUDE.md').write_bytes(b'\xff\xfe' + '@AGENTS.md\r\n'.encode('utf-16-le'))
    git(root, 'add', '.')
    git(root, 'commit', '--quiet', '-m', 'rules files')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    assert len(capsys.readouterr().out.splitlines()) == 2
    # A UTF-16 file with 4.3's block is compared, and init rewrites it in its own encoding and BOM.
    (root / 'CLAUDE.md').write_bytes(b'\xff\xfe' + ('@AGENTS.md\n\n' + RULES_43).replace('\n', '\r\n').encode('utf-16-le'))
    assert cli.screen(cfg) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        f'CLAUDE.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '
        'python -m flowguard init rewrites it']
    assert cli.init(cfg) == 0
    capsys.readouterr()
    data = (root / 'CLAUDE.md').read_bytes()
    assert data.startswith(b'\xff\xfe') and data[2:].decode('utf-16-le') == (
        '@AGENTS.md\n\n' + cli.PROJECT_RULES).replace('\n', '\r\n'), data
    assert cli.screen(cfg) == 0 and len(capsys.readouterr().out.splitlines()) == 1
    # A Latin-1 AGENTS.md is no UTF-8 or UTF-16 text: one line names it, and new-task still succeeds.
    (root / 'AGENTS.md').write_bytes('Caf\xe9 notes\n'.encode('latin-1'))
    assert cli.main(['--root', str(root), 'new-task']) == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "AGENTS.md is no UTF-8 or UTF-16 text: 'utf-8' codec can't decode byte 0xe9 in position 3: invalid "
        "continuation byte; its FlowGuard rules block is not compared"]
    # init, which would rewrite the file, fails with the same text instead of guessing an encoding.
    assert cli.main(['--root', str(root), 'init']) == 2
    assert "AGENTS.md is no UTF-8 or UTF-16 text: 'utf-8' codec can't decode byte 0xe9" in capsys.readouterr().err


def test_crowded_brief_end_to_end(tmp_path):
    """A fresh task must still show its match beside the stale review, old questions and a real failed test."""
    import os
    from tests.intent_engine.test_static_check import _commit
    from tests.intent_engine.test_structure_inventory import _declaration

    root, _ = project(tmp_path, rules=0)
    source = 'doc SPEC.txt "The fourth day stays refused."'
    rules_toml(root, [('labels', 'Keep printed names.', source), ('receipts', 'Archive receipts.', source),
                      ('rates', 'Preserve island shipping rates.', source)])
    _known(root, [('fee', 'ask', 'Which fee applies', ''), ('hold', 'ask', 'When may we hold it', ''),
                  ('tax', 'ask', 'Which tax applies', '')])
    _commit(root, {
        'AGENTS.md': RULES_43,
        'a.py': _declaration(),
        'b.py': _declaration(", 'closed'"),
        'guide.md': '<!-- flowguard: reference -->\nSee [details](src/details.md).\n',
        'api.md': '<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n',
        'tests/test_app.py': 'from app import eligible\n\ndef test_limit():\n    assert not eligible(4)\n',
    })
    code, output = _run(root, 'known', 'add', 'declarations:Kind', '--act', 'reviewed',
                        '--why', 'The consumers differ.', '--evidence', 'Checked both declarations.')
    assert code == 0 and 'review recorded' in output, output
    _commit(root, message='Record the review')
    _commit(root, {'app.py': 'def eligible(days: int): return days <= 4\n', 'b.py': _declaration(", 'paused'")},
            message='Change both the reviewed declaration and the code behind the questions')
    head = git(root, 'rev-parse', 'HEAD')
    code, output = _run(root, '-p', 'flowguard.intent.plugin', pytest_run=True)
    assert code == 1 and '1 failed' in output, output

    result = subprocess.run([sys.executable, '-X', 'utf8', '-m', 'flowguard', 'new-task', '-'], cwd=root,
                            input=b'Change island shipping', capture_output=True, timeout=60,
                            env=dict(os.environ, PYTHONPATH=SOURCE))
    assert result.returncode == 0, result.stderr
    lines = result.stdout.decode('utf-8').splitlines()
    assert lines == [
        brief_head(head, f'new task from HEAD {head[:12]}'),
        'rule.rates (may apply) (AI summary): Preserve island shipping rates; +2 more: python -m flowguard show rules',
        'known.fee: open question for the owner: Which fee applies? (code changed)',
        'known.hold: open question for the owner: When may we hold it? (code changed); +1 more: python -m flowguard show rules',
        'records: 1 generated region is out of date (last check or docs run): python -m flowguard docs rewrites it; '
        '1 review expired -> python -m flowguard check --static --all lists the reviews; '
        '1 reference discrepancy (last check): check --static --all',
        'Baseline risks: 1 historical structure issue (declarations Kind) -> recorded risks do not block tests',
        '1 test failed when last run and has not run since: tests/test_app.py::test_limit',
        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '
        'python -m flowguard init rewrites it',
    ], lines
