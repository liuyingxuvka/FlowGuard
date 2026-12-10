"""The ordinary AI path stays short, honest and executable on a fresh project."""
import ast
import os
from pathlib import Path
import re
import uuid
import tomllib

import pytest

from tests.intent_engine import _cli_fixture as cli_fixture

from flowguard import __version__
from flowguard.intent import cache, cli
from flowguard.intent.config import load_config
from tests.intent_engine._source_fixture import annotate


def project(tmp_path, wrong=False):
    root = tmp_path / ('p' + uuid.uuid4().hex)
    root.mkdir()
    name = root.name
    (root / 'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["policy.txt"]\n')
    (root / 'policy.txt').write_text('At most three days.\n')
    (root / (name + '.py')).write_text(annotate('def accept(days):\n    return days <= ' + ('4' if wrong else '3') + '\n','accept','LIMIT',{'days':'int'}))
    folder = root / 'tests/intent'
    folder.mkdir(parents=True)
    (folder / 'policy.py').write_text(f'''from flowguard.intent import rule,row
@rule('LIMIT',decides='acceptance',fields={{'days':int}},anchor='LIMIT',source='doc policy.txt "At most three days."')
def LIMIT(days):
    """The fourth day must stay refused across later sessions."""
    return days <= 3
LIMIT.rows(row(days=4,expect=False,why='a corrected fourth-day regression'))
''')
    return root, load_config(root)


def test_check_output_reports_its_original_error_and_leaves_broken_pipes_to_the_command_entry(monkeypatch, capsys):
    from flowguard.intent import differences
    from flowguard.map.common import ClosedOutputPipe

    def fail(_):
        raise OSError('stdout device rejected verification')

    monkeypatch.setattr(differences, 'display', fail)
    cli._show_signals('verification block', 1)
    seen = capsys.readouterr()
    assert seen.out == ''
    assert seen.err == 'FlowGuard output unavailable: OSError: stdout device rejected verification; verification status 1\n'

    def closed(_):
        raise ClosedOutputPipe('consumer closed stdout')

    monkeypatch.setattr(differences, 'display', closed)
    with pytest.raises(ClosedOutputPipe, match='consumer closed stdout'):
        cli._show_signals('verification block', 0)
    assert capsys.readouterr().err == ''


def test_a_fresh_screen_lists_rules_without_executing_them(tmp_path, capsys):
    root, cfg = project(tmp_path)
    path = cfg.intent / 'policy.py'
    path.write_text('raise RuntimeError("screen must not execute this")\n' + path.read_text())
    (root / '.flowguard').mkdir()
    (root / '.flowguard/rules.toml').write_text('[rule.three-days]\ntext = "A loan lasts at most three days."\n'
                                                'source = \'doc policy.txt "At most three days."\'\n', encoding='utf-8')
    assert cli.screen(cfg) == 0
    text = capsys.readouterr().out
    # The rules in force are those of rules.toml (design 4.4); the intent rule that checks one is not listed.
    assert text.splitlines()[1:] == ['rule.three-days (AI summary): A loan lasts at most three days.'], text


def test_no_rules_is_one_quiet_line_without_building_a_map(tmp_path, capsys, monkeypatch):
    (tmp_path / 'app.py').write_text('def value(): return 1\n')
    def unused_map(*args, **kwargs):
        raise AssertionError('no intent should not parse the full project')
    monkeypatch.setattr(cli, 'build', unused_map)
    assert cli.screen(load_config(tmp_path)) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert cli_fixture.check(load_config(tmp_path), before_main="""
from flowguard.intent import cli

def unused_map(*args, **kwargs):
    raise AssertionError('no intent should not parse the full project')

cli.build = unused_map
""") == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_output_limit_keeps_whole_decisive_red_lines_and_counts_the_rest(tmp_path):
    # check's block: a rule with fifty reds is one red line, its first red whole and the others counted; every one of
    # them is the line's detail (show --last).
    from flowguard.intent import signals
    from flowguard.intent.loader import load
    _, cfg = project(tmp_path)
    data = cache.read(cfg)
    expected = 'exact values days=4 -> rule False, code True; case '
    data['results'] = {'LIMIT': {'items': {'one': dict(verdict='red', red=[expected + str(n) for n in range(50)], grey=[], info=[])}}}
    issues, lines = cli._cache_findings(cfg, load(cfg), data)
    found, ignored = signals.collect([signals.delivery(issues, lines)])
    output = signals.render_block(found, title='FlowGuard').splitlines()
    # the line's one ` -> ` comes before its step: the engine's `days=4 -> rule False` reads `days=4: rule False`
    shown = 'exact values days=4: rule False, code True; case '
    assert output[1:] == [f'red: rule LIMIT: {shown}0 (+49 more) -> change the code so {cfg.root.name}.py:accept follows rule LIMIT'], output
    assert [shown + str(n) for n in range(1, 50)] == list(found[0].detail[:49]) and ignored == 0, found


def test_every_command_has_a_description_in_the_help(capsys, monkeypatch):
    # Round 22 F4: `--help` described only new-task and ledger; the other nine were bare names in the choice list.
    import re
    monkeypatch.setenv('COLUMNS', '100')        # argparse wraps at the terminal's width: the same lines in any terminal
    with pytest.raises(SystemExit) as stopped:
        cli.main(['--help'])
    text = capsys.readouterr().out
    assert stopped.value.code == 0
    commands = re.search(r'^  \{([\w,-]+)\}$', text, re.M)[1].split(',')
    assert set(commands) == {'new-task', 'check', 'show', 'req', 'ledger', 'init', 'docs', 'known'}, text
    for command in commands:
        assert re.search(rf'^    {re.escape(command)} +\w', text, re.M), (command, text)


NEW_COMMANDS = 'python -m flowguard new-task, check or show NAME'


@pytest.mark.parametrize('arguments, line', [
    (['anchor', 'draft', 'app:accept'], f'anchor draft was removed in 5.0 -> {NEW_COMMANDS}'),
    (['anchor', '--help'], f'anchor draft was removed in 5.0 -> {NEW_COMMANDS}'),
    (['model', 'draft', 'PUBLISH'], f'model draft was removed in 5.0 -> {NEW_COMMANDS}'),
    (['try', 'LIMIT', 'days=4', '--grid'], f'try was removed in 5.0 -> {NEW_COMMANDS}'),
    (['watch', '--', 'python', 'app.py'], f'watch was removed in 5.0 -> {NEW_COMMANDS}'),
    (['compare', 'app:accept', 'app:other'], f'compare was removed in 5.0 -> {NEW_COMMANDS}'),
    (['show', '--draft', 'app:accept'], 'show --draft was removed in 5.0 -> python -m flowguard show NAME'),
    (['show', 'LIMIT', '--gaps=acceptance'], 'show --gaps was removed in 5.0 -> python -m flowguard show NAME'),
    (['check', '--since', 'HEAD~1'], 'check --since was removed in 5.0 -> python -m flowguard check --base REV'),
    (['check', '--static', '--since=HEAD'], 'check --since was removed in 5.0 -> python -m flowguard check --base REV'),
    (['check', '--leads'], 'check --leads was removed in 5.0 -> python -m flowguard show --last'),
    (['check', '--static', '--all', '--leads'], 'check --leads was removed in 5.0 -> python -m flowguard show --last'),
    (['req', 'add', 'owner.md', '--kind', 'glossary'],
     'req add --kind glossary was removed in 5.0 -> python -m flowguard req add FILE --id R<n>'),
    (['req', 'add', '-', '--id', 'R1', '--kind', 'adoption'],
     'req add --kind adoption was removed in 5.0 -> python -m flowguard req add FILE --id R<n>'),
])
def test_a_command_or_option_removed_in_5_0_exits_2_and_names_its_replacement(tmp_path, capsys, monkeypatch, arguments, line):
    """Each command and option 4.3 announced for 5.0 is refused with one line on stderr: it never runs, writes nothing,
    and is neither ignored nor read as another command; --help lists none of them."""
    for name in ('show', 'check', 'static_check', 'requests', 'screen'):
        monkeypatch.setattr(cli, name, lambda *args, **kwargs: pytest.fail('a removed command or option ran'))
    assert cli.main(['--root', str(tmp_path), *arguments]) == 2
    assert capsys.readouterr() == ('', f'flowguard: {line}\n')
    assert not (tmp_path / '.flowguard').exists()


def test_req_add_kind_request_which_4_3_never_announced_for_removal_still_stores_the_words(tmp_path, capsys):
    # 4.3's default kind printed no notice: 5.0 refused it with the glossary and adoption kinds it did announce.
    words = tmp_path / 'words.txt'
    words.write_bytes('Late fees start after three days.\n'.encode())
    assert cli.main(['--root', str(tmp_path), 'req', 'add', str(words), '--kind', 'request', '--id', 'R1']) == 0
    out, err = capsys.readouterr()
    assert out.startswith('stored R1 (request, ') and err == '', out + err
    assert cli.main(['--root', str(tmp_path), 'req', 'add', str(words), '--id', 'R2']) == 0
    out, err = capsys.readouterr()
    assert out.startswith('stored R2 (request, ') and err == '', out + err
    # a value 4.3 knew no kind of stays a usage error, not a removal
    with pytest.raises(SystemExit) as stopped:
        cli.main(['--root', str(tmp_path), 'req', 'add', str(words), '--kind', 'note', '--id', 'R3'])
    out, err = capsys.readouterr()
    assert stopped.value.code == 2 and "argument --kind: invalid choice: 'note' (choose from 'request')" in err, err
    assert 'removed' not in err, err


@pytest.mark.parametrize('command', [['show'], ['check'], ['req', 'add']])
def test_the_help_of_a_command_names_no_option_removed_in_5_0(command, capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main([*command, '--help'])
    text = capsys.readouterr().out
    assert stopped.value.code == 0 and text.startswith('usage: flowguard ' + ' '.join(command)), text
    assert not re.search(r'--(draft|gaps|since|leads|kind)\b', text), text


@pytest.mark.parametrize('arguments, line', [
    # PEMEL Studio's Cloud skill, bundled for 0.7x, told agents to run `read --find`; 5.0.1 gave argparse's
    # `invalid choice: 'read'`, which names no route, and exited 0 for status and where with a note that sent where's
    # user to new-task.
    (['read', '--find', 'bounded validation'], 'read was removed in 1.0 -> python -m flowguard show "words"'),
    (['change', '--run'], 'change was removed in 1.0 -> python -m flowguard check'),
    (['map', 'confirm', 'billing'], 'map was removed in 1.0 -> python -m flowguard show NAME or check --static'),
    (['target', 'start', 'late-fees'], 'target was removed in 1.0 -> python -m flowguard new-task or check'),
    (['template', '--list'], 'template was removed in 2.0 -> python -m flowguard init'),
    (['release', '--shards', '4'], 'release was removed in 2.0 -> python -m flowguard check --all'),
    (['status', '--hook'], 'status was removed in 2.0 -> python -m flowguard, which prints the brief'),
    (['status'], 'status was removed in 2.0 -> python -m flowguard, which prints the brief'),
    (['where', 'late fee'], 'where was removed in 2.0 -> python -m flowguard show "words"'),
    (['decide', 'C1', '--help'], 'decide was removed in 2.0 -> python -m flowguard req add FILE --id R<n>'),
    (['draft', 'app.py:accept'], 'draft was removed in 2.0 -> python -m flowguard show NAME'),
])
def test_a_top_level_command_of_flowguard_0_70_to_1_4_exits_2_and_names_its_replacement(tmp_path, capsys, monkeypatch,
                                                                                         arguments, line):
    """Each top-level command an earlier FlowGuard had, which init names in an AGENTS.md that still asks for one, is
    refused as a command 5.0 removed is: one line on stderr with the release that removed it and the command that does
    its job now, exit 2, before any project file is read."""
    for name in ('show', 'check', 'static_check', 'requests', 'screen', 'init'):
        monkeypatch.setattr(cli, name, lambda *args, **kwargs: pytest.fail('a removed command ran'))
    assert cli.main(['--root', str(tmp_path), *arguments]) == 2
    assert capsys.readouterr() == ('', f'flowguard: {line}\n')
    assert not (tmp_path / '.flowguard').exists()


def test_full_check_assembles_static_findings_once_across_pytest_and_cli(tmp_path):
    _, cfg = project(tmp_path)
    cli.init(cfg)
    assert cli_fixture.check(cfg, everything=True, before_main='''
from flowguard.intent import owners
_static = owners.static_findings
_calls = []
def counted(*args, **kwargs):
    _calls.append(1)
    return _static(*args, **kwargs)
owners.static_findings = counted
_main = cli.main
def checked_main(*args, **kwargs):
    result = _main(*args, **kwargs)
    assert len(_calls) == 1, f'static findings computed {len(_calls)} times'
    return result
cli.main = checked_main
''') == 0


def test_init_is_idempotent_and_merges_existing_plugin_and_project_rules(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'tests/conftest.py').write_text('pytest_plugins = ["pytester"]\n')
    (root / 'AGENTS.md').write_text('Keep this project rule.\n\n## FlowGuard rules for the project agent\nOld model workflow.\n\n## Other rules\nKeep these too.\n')
    assert cli.init(cfg) == 0
    paths = ['tests/conftest.py', 'conftest.py', '.flowguard/pytest-enabled', 'AGENTS.md', '.flowguard/ci.yml']
    first = {name: (root / name).read_bytes() for name in paths}
    assert cli.init(cfg) == 0
    assert first == {name: (root / name).read_bytes() for name in first}
    assert 'pytester' in (root / 'tests/conftest.py').read_text()
    # Keep the project's other plugin and make the FlowGuard registration optional.
    assert 'flowguard.intent.plugin' not in (root / 'tests/conftest.py').read_text()
    assert '-p flowguard.intent.plugin' not in (root / 'pyproject.toml').read_text()
    assert 'pytest_flowguard_register' in (root / 'conftest.py').read_text()
    agents = (root / 'AGENTS.md').read_text()
    assert 'Old model workflow' not in agents
    assert 'Keep this project rule' in agents and 'Keep these too' in agents
    assert 'fetch-depth: 0' in (root / '.flowguard/ci.yml').read_text()


PYTHON_CI = '''# Merge these steps into the project CI after installing FlowGuard.
# This step runs the project's whole pytest suite with the FlowGuard plugin; it replaces an existing python -m pytest step. To keep that step, add python -m flowguard check --static instead.
- uses: actions/checkout@v5
  with:
    fetch-depth: 0
- run: python -m flowguard check --all --deep
'''


# The base on a line of its own: under GitHub's `bash -eo pipefail` a failed merge-base fails the step (round 22
# F3 review: inside "$(...)" it gave `--base ""`, and the step passed without comparing anything).
STATIC_RUN = '''- run: |
    base=$(git merge-base HEAD "origin/${GITHUB_BASE_REF:-main}")
    python -m flowguard check --static --base "$base"
  shell: bash
'''


@pytest.mark.skipif(os.name == 'nt', reason='GitHub runs the step in bash; a POSIX bash stands in for it')
def test_the_static_ci_step_fails_where_the_default_branch_cannot_be_found(tmp_path):
    import subprocess
    import sys
    root = tmp_path / 'web'
    root.mkdir()
    for command in (['init', '-q', '-b', 'master'], ['-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                                                     'commit', '-q', '--allow-empty', '-m', 'base']):
        subprocess.run(['git', '-C', str(root), *command], check=True, capture_output=True)
    step = cli.CI_STATIC.partition('- run: ')[2].partition('  shell: bash')[0]      # the step init writes
    script = '\n'.join(line[4:] for line in step.splitlines()[1:]) if step.startswith('|') else step
    path = os.pathsep.join([str(Path(sys.executable).parent), os.environ['PATH']])   # `python` is this one
    ran = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script], cwd=root,
                         capture_output=True, text=True, timeout=60, env=dict(os.environ, GITHUB_BASE_REF='', PATH=path))
    assert ran.returncode != 0 and 'origin/main' in ran.stderr and 'FlowGuard' not in ran.stdout, ran


def test_check_refuses_an_empty_base(tmp_path, capsys):
    root, cfg = project(tmp_path)
    for options in (['--static'], []):
        assert cli_fixture.main(['--root', str(root), 'check', *options, '--base', '']) == 2
        err = capsys.readouterr().err
        assert '--base' in err and 'commit' in err, err


def test_init_writes_a_ci_fragment_that_runs_the_checks_the_project_can_run(tmp_path, capsys):
    # Round 22 F3: a TS project got `check --all --deep`, which runs pytest (nothing of the project's there), and
    # in CI compared nothing: a detached checkout's task start is HEAD. Its fragment runs check --static against
    # where the branch left the default branch.
    root, cfg = project(tmp_path)
    assert cli.init(cfg) == 0
    assert (root / '.flowguard/ci.yml').read_text() == PYTHON_CI          # a Python project: as before
    web = tmp_path / 'web'
    (web / 'src').mkdir(parents=True)
    (web / 'package.json').write_text('{"name": "web", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n')
    (web / 'src/limit.ts').write_text('export function limit(days: number) { return days <= 3; }\n')
    assert cli.init(load_config(web)) == 0
    fragment = (web / '.flowguard/ci.yml').read_text()
    assert 'fetch-depth: 0' in fragment and 'check --all' not in fragment and '--deep' not in fragment, fragment
    assert fragment.endswith(STATIC_RUN), fragment
    assert 'not called main' in fragment, fragment          # the comment says what to change
    assert cli.init(load_config(web)) == 0 and (web / '.flowguard/ci.yml').read_text() == fragment
    # A new mixed project gets the pytest fragment. Adding Python tests after initialization keeps the existing scope.
    mixed = tmp_path / 'mixed'
    (mixed / 'tests').mkdir(parents=True)
    (mixed / 'package.json').write_bytes((web / 'package.json').read_bytes())
    for project_root in (web, mixed):
        (project_root / 'tests/test_limit.py').write_text('def test_limit():\n    assert True\n')
        assert cli.init(load_config(project_root)) == 0
    assert (web / '.flowguard/ci.yml').read_text() == fragment
    assert (mixed / '.flowguard/ci.yml').read_text() == PYTHON_CI


# The sentinel FlowGuard 5.0.1 init wrote, and that file after `ruff format` (0.16.9) or `black` (26.5.1): both add two
# blank lines after the docstring and one after the inner import (PEMEL Studio, 2026-11-23).
SENTINEL_501 = '''"""Fail when declared FlowGuard intent was not collected."""
def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel
    sentinel(request.config)
'''
SENTINEL_FORMATTED = '''"""Fail when declared FlowGuard intent was not collected."""


def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel

    sentinel(request.config)
'''
RULE_7_501 = ("7. Store the owner's own words once with `python -m flowguard req add - --id R<n>`, never your own text, and "
              "keep `.flowguard/rules.toml` current, each rule's source quoting those words.")


@pytest.mark.parametrize('held', [SENTINEL_FORMATTED, SENTINEL_501, SENTINEL_FORMATTED.replace(
    'sentinel(request.config)', 'sentinel(request.config)  # noqa: F401')], ids=['formatted', '5.0.1', 'comment'])
def test_init_rewrites_a_5_0_1_rules_block_beside_a_sentinel_a_formatter_rewrote(tmp_path, capsys, held):
    # PEMELPM-16: after `ruff format` of the sentinel, init stopped with `an existing test needs merging with the intent
    # sentinel`, exit 2, and the 5.0.1 rules block the brief calls stale stayed. Syntax trees are compared, not bytes,
    # and a sentinel whose tree is the current one is kept as the project formatted it.
    root, cfg = project(tmp_path)
    (root / 'tests/test_flowguard_intent.py').write_text(held, encoding='utf-8')
    (root / 'AGENTS.md').write_text('# Project\n\n' + cli.PROJECT_RULES.replace(
        next(line for line in cli.PROJECT_RULES.splitlines() if line.startswith('7. ')), RULE_7_501), encoding='utf-8')
    assert cli._stale_rules(cfg) == ({'AGENTS.md': (7,)}, {})
    assert cli.init(cfg) == 0, capsys.readouterr()
    assert cli._stale_rules(cfg) == ({}, {})
    assert (root / 'AGENTS.md').read_text(encoding='utf-8') == '# Project\n\n' + cli.PROJECT_RULES
    assert (root / 'tests/test_flowguard_intent.py').read_text(encoding='utf-8') == held
    assert ast.dump(ast.parse(cli.SENTINEL)) == ast.dump(ast.parse(SENTINEL_FORMATTED)) and cli.SENTINEL == SENTINEL_FORMATTED


@pytest.mark.parametrize('held', [
    SENTINEL_FORMATTED + '\n\ndef test_more():\n    assert True\n',
    SENTINEL_FORMATTED.replace('was not collected', 'was collected'),
    SENTINEL_FORMATTED.replace('(request):', '(request:'),
], ids=['extra code', 'other docstring', 'no parse'])
def test_init_still_refuses_a_sentinel_with_other_code(tmp_path, capsys, held):
    root, cfg = project(tmp_path)
    (root / 'tests/test_flowguard_intent.py').write_text(held, encoding='utf-8')
    with pytest.raises(ValueError, match='an existing test needs merging with the intent sentinel'):
        cli.init(cfg)
    assert (root / 'tests/test_flowguard_intent.py').read_text(encoding='utf-8') == held


def test_init_in_an_empty_repository_starts_agents_md_with_the_block(tmp_path, capsys):
    # PEMELPM-17: a new AGENTS.md began with two blank lines.
    root = tmp_path / 'empty'
    root.mkdir()
    assert cli.init(load_config(root)) == 0
    assert (root / 'AGENTS.md').read_text(encoding='utf-8') == cli.PROJECT_RULES
    assert (root / 'tests/test_flowguard_intent.py').read_text(encoding='utf-8') == cli.SENTINEL


def test_init_says_its_ci_step_replaces_the_projects_pytest_step(tmp_path, capsys):
    # PEMELPM-15: merged as written beside the project's own pytest step, CI ran the suite twice.
    root, cfg = project(tmp_path)
    assert cli.init(cfg) == 0
    fragment = (root / '.flowguard/ci.yml').read_text(encoding='utf-8')
    assert ("# This step runs the project's whole pytest suite with the FlowGuard plugin; it replaces an existing "
            "python -m pytest step. To keep that step, add python -m flowguard check --static instead.\n") in fragment
    assert fragment.endswith('- run: python -m flowguard check --all --deep\n')


def test_new_task_in_a_fresh_repository_leaves_git_status_empty(tmp_path, capsys):
    # Found in the re-check of 5.0.1: new-task made .flowguard/cache through store.connect without its `*` .gitignore,
    # so `git status --short` showed `?? .flowguard/`, again after the cache was deleted.
    import shutil
    from tests._pure_helpers import git
    root = tmp_path / 'fresh'
    root.mkdir()
    (root / 'app.py').write_text('x = 1\n', encoding='utf-8')
    git(root, 'init', '-q')
    git(root, 'add', 'app.py')
    git(root, 'commit', '-q', '-m', 'base')
    for _ in range(2):
        assert cli_fixture.main(['--root', str(root), 'new-task']) == 0
        assert (root / '.flowguard/cache/.gitignore').read_text(encoding='utf-8') == '*\n'
        assert git(root, 'status', '--short') == b''
        shutil.rmtree(root / '.flowguard/cache')


def test_a_virtual_environment_beside_package_json_holds_no_test_of_the_project(tmp_path):
    # Round 22 F3 review: a venv folder (pyvenv.cfg) with a package's tests made a TS project look like one with
    # Python tests of its own, so init wrote the pytest fragment; pytest itself never enters a venv (`_in_venv`).
    # The project's own norecursedirs replaces pytest's list, which would have kept a folder named venv out.
    web = tmp_path / 'web'
    (web / 'env/lib/python3.12/site-packages/somepkg/tests').mkdir(parents=True)
    (web / 'env/pyvenv.cfg').write_text('home = /usr/bin\n')
    (web / 'env/lib/python3.12/site-packages/somepkg/tests/test_x.py').write_text('def test_x():\n    assert True\n')
    (web / 'package.json').write_text('{"name": "web", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n')
    (web / 'pyproject.toml').write_text('[tool.pytest.ini_options]\nnorecursedirs = ["build"]\n')
    assert cli.init(load_config(web)) == 0
    assert (web / '.flowguard/ci.yml').read_text().endswith(STATIC_RUN)


def test_a_conda_environment_or_a_folder_that_cannot_be_entered_holds_no_test_of_the_project(tmp_path, monkeypatch):
    # Round 22 F3, second review: a folder init may not enter (a database volume of another user) made
    # own_python_tests raise PermissionError, and init stopped; a conda environment (conda-meta/history, no
    # pyvenv.cfg) was walked into. pytest's `_in_venv` takes the first for no environment and reads the second as one.
    from flowguard.intent import deps
    web = tmp_path / 'web'
    for folder in ('conda', 'locked'):
        (web / folder / 'pkgs/tests').mkdir(parents=True)
        (web / folder / 'pkgs/tests/test_x.py').write_text('def test_x():\n    assert True\n')
    (web / 'conda/conda-meta').mkdir()
    (web / 'conda/conda-meta/history').write_text('==> 2024-05-01 12:00:00 <==\n')
    (web / 'package.json').write_text('{"name": "web", "scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "4.1.11"}}\n')
    (web / 'pyproject.toml').write_text('[tool.pytest.ini_options]\nnorecursedirs = ["build", "locked"]\n')
    assert cli.init(load_config(web)) == 0
    assert (web / '.flowguard/ci.yml').read_text().endswith(STATIC_RUN)
    # What a user without access to locked/ meets (root reads past a mode of 000): looking inside it is refused.
    (web / 'pyproject.toml').write_text('[tool.pytest.ini_options]\nnorecursedirs = ["build"]\n')
    cfg = load_config(web)
    is_file = Path.is_file
    def refused(path):
        if 'locked' in path.parts[len(web.parts):]:
            raise PermissionError(13, 'Permission denied', str(path))
        return is_file(path)
    monkeypatch.setattr(Path, 'is_file', refused)
    assert deps.own_python_tests(cfg) is False


def test_init_registers_the_plugin_once_and_removes_the_conftest_line_an_older_init_wrote(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'tests').mkdir(exist_ok=True)
    (root / 'tests/conftest.py').write_text('\n\npytest_plugins = ["flowguard.intent.plugin"]\n')
    assert cli.init(cfg) == 0
    assert not (root / 'tests/conftest.py').exists()            # it held nothing but that line
    (root / 'tests/conftest.py').write_text('import os\n\npytest_plugins = ["flowguard.intent.plugin"]\n')
    assert cli.init(cfg) == 0
    assert (root / 'tests/conftest.py').read_text() == 'import os\n'
    # The optional route also works with a separate pytest configuration.
    other, other_cfg = project(tmp_path)
    (other / 'pytest.ini').write_text('[pytest]\ntestpaths = tests\naddopts = -rA\n    -p flowguard.intent.plugin\n')
    assert cli.init(other_cfg) == 0
    assert 'ini_options' not in (other / 'pyproject.toml').read_text()
    assert (other / 'pytest.ini').read_text() == '[pytest]\ntestpaths = tests\naddopts = -rA\n'
    assert (other / 'conftest.py').is_file() and not (other / 'tests/conftest.py').exists()
    assert cli_fixture.main(['--root', str(other), 'check']) == 0     # the plugin runs once from conftest.py


def test_init_with_pytest_toml_registers_the_plugin_where_pytest_reads_it(tmp_path, capsys):
    # pytest 9 reads pytest.toml before pyproject.toml. Migrate the effective option and keep the other paths.
    root, cfg = project(tmp_path)
    (root / 'pytest.toml').write_text('[pytest]\ntestpaths = ["tests"]\naddopts = ["-rA", "-pflowguard.intent.plugin"]\n')
    assert cli.init(cfg) == 0
    assert 'ini_options' not in (root / 'pyproject.toml').read_text()
    assert tomllib.loads((root / 'pytest.toml').read_text())['pytest'] == {'testpaths': ['tests'], 'addopts': ['-rA']}
    assert (root / 'conftest.py').is_file()
    assert cli_fixture.main(['--root', str(root), 'check']) == 0     # the sentinel finds the plugin loaded


def test_init_prints_the_norecursedirs_line_in_the_format_of_pytest_ini(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'pytest.ini').write_text('[pytest]\ntestpaths = tests\n')
    (root / 'tests/flowguard').mkdir(parents=True)
    (root / 'tests/flowguard/test_old.py').write_text('from flowguard.map.facts import load\n')
    capsys.readouterr()
    assert cli.init(cfg) == 0
    line = next(line for line in capsys.readouterr().out.splitlines() if 'norecursedirs = ' in line)
    # an INI file takes the patterns separated by spaces; a TOML list there would be one pattern
    assert 'set in pytest.ini (' in line and line.endswith(
        'norecursedirs = *.egg .* _darcs build CVS dist node_modules venv {arch} flowguard'), line


def test_init_names_test_files_of_an_older_flowguard_and_the_norecursedirs_line(tmp_path, capsys):
    root, cfg = project(tmp_path)
    legacy = root / 'tests/flowguard'
    legacy.mkdir(parents=True)
    for name in ('test_one.py', 'test_two.py'):
        (legacy / name).write_text('from flowguard.map.facts import load\n\ndef test_bound():\n    load()\n')
    (root / 'tests/test_ordinary.py').write_text('from flowguard.intent import rule\n\ndef test_value():\n    assert rule\n')
    capsys.readouterr()
    assert cli.init(cfg) == 0
    out = capsys.readouterr().out
    assert ('tests/flowguard/ holds 2 test files that import flowguard.map.facts, which this FlowGuard does not have '
            '(bindings of an older FlowGuard): pytest cannot collect them.') in out, out
    line = next(line for line in out.splitlines() if 'norecursedirs = ' in line)
    assert line.endswith('norecursedirs = ["*.egg", ".*", "_darcs", "build", "CVS", "dist", "node_modules", "venv", "{arch}", '
                         '"flowguard"]'), line
    assert 'test_ordinary.py' not in out                         # flowguard.intent exists
    path = root / 'pyproject.toml'
    path.write_text(path.read_text().replace('[tool.pytest.ini_options]\n', '[tool.pytest.ini_options]\n' + line.partition(': ')[2] + '\n'))
    assert cli.init(cfg) == 0
    assert 'tests/flowguard/' not in capsys.readouterr().out     # pytest no longer goes there


@pytest.mark.parametrize('setting,expected', [
    ('addopts = "-q -p flowguard.intent.plugin --strict-markers"', '-q --strict-markers'),
    ('addopts = [\n "-q",\n "-p",\n "flowguard.intent.plugin",\n "--strict-markers",\n]', ['-q', '--strict-markers']),
    ('addopts = "-pflowguard.intent.plugin"', ''),
    ('', None),
])
def test_init_makes_the_project_plugin_optional_without_losing_pytest_options(tmp_path, setting, expected):
    root, cfg = project(tmp_path)
    path = root / 'pyproject.toml'
    path.write_text(path.read_text() + '\n[tool.pytest.ini_options]\n' + setting + '\ntestpaths=["tests"]\n')
    assert cli.init(cfg) == 0
    first = path.read_bytes()
    ini = tomllib.loads(first.decode())['tool']['pytest']['ini_options']
    assert ini.get('addopts') == expected
    assert ini['testpaths'] == ['tests']
    assert cli.init(cfg) == 0
    assert path.read_bytes() == first


@pytest.mark.parametrize('setting,expected', [
    ('addopts = "-q -p flowguard.intent.plugin"\n', '-q'),
    ('', None),
])
def test_init_does_not_confuse_multiline_toml_text_with_the_pytest_configuration(tmp_path, setting, expected):
    root, cfg = project(tmp_path)
    path = root / 'pyproject.toml'
    quoted = 'sample = """\n[tool.pytest.ini_options]\naddopts = "-q -p flowguard.intent.plugin"\n"""\n'
    prefix = path.read_text() + '\n[tool.sample]\n' + quoted + '\n[tool.pytest.ini_options]\n' + quoted
    path.write_text(prefix + setting + 'testpaths = ["tests"]\n')
    original = path.read_bytes()
    newline = b'\r\n' if b'\r\n' in original else b'\n'
    quoted_bytes = quoted.encode('utf-8').replace(b'\n', newline)
    assert cli.init(cfg) == 0
    first = path.read_bytes()
    assert first.count(quoted_bytes) == original.count(quoted_bytes) == 2
    ini = tomllib.loads(first.decode())['tool']['pytest']['ini_options']
    assert ini.get('addopts') == expected
    assert ini['testpaths'] == ['tests']
    assert cli.init(cfg) == 0
    assert path.read_bytes() == first


def test_init_preserves_a_final_pytest_table_without_a_trailing_newline(tmp_path):
    root, cfg = project(tmp_path)
    path = root / 'pyproject.toml'
    path.write_text(path.read_text().rstrip() + '\n[tool.pytest.ini_options]')
    first = path.read_bytes()
    assert cli.init(cfg) == 0
    assert tomllib.loads(first.decode())['tool']['pytest']['ini_options'] == {}
    assert cli.init(cfg) == 0
    assert path.read_bytes() == first


# R105: both routes of rule 7 of the rules block, as the conflict step names them (5.0.1 named only `req add`).
REQ_ADD = ("    if requirements changed, first store the owner's new typed words with python -m flowguard req add - --id R<n>, "
           'or their pick among options you offered with python -m flowguard req add REPLY --id R<n> --offer FILE --picked '
           '"TEXT", then update rule tests/intent/policy.py:2')
LONGER = """@rule('LONGER',decides='acceptance',fields={'days':int},source='doc policy.txt "At most three days."')
def LONGER(days):
    return days <= 4
"""
# A rule that decides the fourth day over LIMIT, against LIMIT's own row there (`the decision of ... is`).
FOURTH = """@rule('FOURTH',decides='acceptance',fields={'days':int},overrides=('LIMIT',),source='doc policy.txt "At most three days."')
def FOURTH(days):
    return True if days == 4 else None
"""


# Round 22 F2, second review: `gap in` and `row X ... the decision of Y is ...` were sorted by reading the code only.
@pytest.mark.parametrize('kind', ['code', 'own row', 'conflict', 'gap', 'decision of'])
def test_a_violated_rule_has_the_next_step_of_its_kind_in_pytest_and_every_check(tmp_path, capsys, kind):
    # Round 22 F2: pytest said "改代码……；需求确实变了：先 req add……再改规则", while check added its own English
    # step to a red without one ("-> show the rule and correct its source, binding or regression rows"): on
    # the same line as pytest's step, and alone when check reused the rule's last result. The first fix gave
    # every rule red "改代码" (its review): a rule that contradicts its own row or another rule is not mended in
    # the code, which already agrees with it.
    import subprocess
    import sys
    root, cfg = project(tmp_path, wrong=kind == 'code')
    policy = cfg.intent / 'policy.py'
    if kind == 'own row':
        policy.write_text(policy.read_text().replace('row(days=4,expect=False', 'row(days=2,expect=False'))
    if kind == 'conflict':
        policy.write_text(policy.read_text() + LONGER)
    if kind == 'gap':          # a total rule that decides no negative day
        policy.write_text(policy.read_text().replace('"At most three days."\')', '"At most three days."\',total=True)')
                          .replace('    return days <= 3\n', '    return days <= 3 if days >= 0 else None\n'))
    if kind == 'decision of':  # the code agrees with what decides: only LIMIT's row is red
        policy.write_text(policy.read_text() + FOURTH)
        code = root / (root.name + '.py')
        code.write_text(code.read_text().replace('return days <= 3', 'return days <= 3 or days == 4'))
    # Ordinary runs print one compact red row, with the first action. The receipt keeps each exact red and action.
    steps = {'code': [f'change the code so {root.name}.py:accept follows rule LIMIT', REQ_ADD.strip()],
             'own row': ['correct regression rows or rule tests/intent/policy.py:2 so the rule and its regression rows agree', REQ_ADD.strip()],
             # R101, R105: who decides, and both routes of storing their decision (rule 7 of the rules block).
             'conflict': ['rules LIMIT and LONGER conflict; only the owner can choose which holds',
                          'when the owner decides, first store their typed words with python -m flowguard req add - --id R<n>, '
                          'or their pick among options you offered with python -m flowguard req add REPLY --id R<n> --offer '
                          'FILE --picked "TEXT", then update rule tests/intent/policy.py:2'],
             'gap': ['add rules or regression rows at tests/intent/policy.py:2 so undecided cells have a rule result', REQ_ADD.strip()],
             'decision of': ['correct regression rows or rule tests/intent/policy.py:2 so the rule and its regression rows agree', REQ_ADD.strip()]}[kind]
    cli.init(cfg)
    capsys.readouterr()
    red_count = 2 if kind == 'conflict' else 1

    def detail():
        shown = cli_fixture.last(root).splitlines()
        full = [line for line in shown if line.startswith('red: ')]
        assert len(full) == red_count and full[0].startswith('red: rule LIMIT: '), shown
        if kind == 'conflict':
            assert full[1] == full[0].replace('red: rule LIMIT: ', 'red: rule LONGER: ', 1), shown
        for index, line in enumerate(full):
            at = shown.index(line)
            actions = steps if index == 0 else [steps[0], steps[1].replace('tests/intent/policy.py:2', 'tests/intent/policy.py:7')]
            after = shown[at + 1:shown.index(full[index + 1]) if index + 1 < len(full) else len(shown)]
            assert any(after[offset:offset + 2] == ['    ' + step for step in actions]
                       for offset in range(len(after))), shown
        return shown[0:2], full

    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))'
    ran = subprocess.run([sys.executable, '-c', bootstrap, cli_fixture.SOURCE, '-q'], cwd=root, capture_output=True, text=True, timeout=120)
    assert ran.returncode == 1, ran.stdout + ran.stderr
    headline, *rows = cli_fixture.block(ran)
    red, = [line for line in rows if line.startswith('red: ')]
    assert re.search(rf'\): {red_count} red(?:,|;)', headline), headline
    assert red.startswith('red: rule LIMIT: ') and 'show the rule' not in ran.stdout and 'correct its source' not in ran.stdout, ran.stdout
    # a conflict's red counts its second finding; the one finding of `decision of`, cut to fit, ends with `...` and the
    # pointer, no count: it read `+1 more` (U5 review)
    suffix = {'conflict': ' +1 more: python -m flowguard show --last',
              'decision of': '... more: python -m flowguard show --last'}.get(kind, '')
    assert red.endswith(' -> ' + steps[0].replace('tests/intent/policy.py', 'policy.py') + suffix), red
    _, full = detail()
    assert kind not in ('gap', 'decision of') or ('gap in acceptance (total=True)' if kind == 'gap' else
                                                  'the decision of an overriding rule is T') in full[0], full
    for run in ('check reuses the result pytest saved', 'check again', 'check --all reruns the rule'):
        everything = run.startswith('check --all')
        assert cli_fixture.check(cfg, everything=everything) == 1
        text = capsys.readouterr().out
        assert 'show the rule' not in text and 'correct its source' not in text, (run, text)
        header, actual = detail()
        assert actual == full and header[0].startswith(f'FlowGuard {__version__} last run: check at '), (run, actual)
        if everything:
            lines = text.splitlines()
            console = [line.replace('tests/intent/policy.py:2', 'policy.py:2') for line in full]
            assert header[1] in lines and [line for line in lines if line.startswith('red: ')] == console, (run, text)
        else:
            headline, *rows = cli_fixture.block(text)
            assert headline == header[1] and re.search(rf'\): {red_count} red(?:,|;)', headline), (run, text)
            assert [line for line in rows if line.startswith('red: ')] == [red], (run, text)


def test_check_names_a_ledger_change_when_it_reuses_the_intent_batch(tmp_path, capsys, monkeypatch):
    from flowguard.intent import ledger
    from tests._pure_helpers import git, write

    root, cfg = project(tmp_path)
    write(root, '.gitignore', '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n')
    write(root, 'fallback.py', 'def lookup(values, key):\n    try:\n        return values[key]\n'
          '    except KeyError:\n        return None\n')
    reason = 'missing values are printed as unknown in this specific preview'
    updated = 'the preview displays a clear unknown label when a value is absent'
    entry = ledger._entry_lines('fallback.py:lookup:KeyError', 1, reason=reason,
                                rule=dict(file='policy.txt', text='At most three days.'))
    write(root, ledger.LEDGER, ledger.HEADER + '\n'.join(entry) + '\n')
    cli.init(cfg)
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'declared rule and reviewed fallback')
    capsys.readouterr()
    assert cli_fixture.check(cfg) == 0
    capsys.readouterr()
    path = root / ledger.LEDGER
    path.write_text(path.read_text(encoding='utf-8').replace(reason, updated), encoding='utf-8')

    calls = cli_fixture.calls(monkeypatch)
    assert cli_fixture.check(cfg) == 0
    text = capsys.readouterr().out
    assert calls == [], text
    assert 'loosened: ledger: fallback.py:lookup:KeyError entry changed (reason changed)' in text
    assert 'agreement record changes ' in cli_fixture.last(root)


def test_check_says_known_fixed_for_a_rule_whose_results_pass_also_when_it_reuses_them(tmp_path, capsys, monkeypatch):
    # A known entry names a rule's red, and the rule now passes: the entry may be fixed. check says so where its pytest
    # batch ran the rule and where it reused the results pytest saved, as a pytest session judges them (`ran`).
    import subprocess
    root, cfg = project(tmp_path)
    (root / '.gitignore').write_text('.flowguard/cache/\n__pycache__/\n.pytest_cache/\n')
    (root / '.flowguard').mkdir()
    (root / '.flowguard/known.toml').write_text(f'[known.limit]\nsites = ["{root.name}.py:accept"]\nwhy = "accept took a fourth day"\n'
                                                'act = "leave"\nfinding = "rule:LIMIT"\n')
    cli.init(cfg)
    for command in (['init', '-q', '-b', 'main'], ['add', '.'],
                    ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base']):
        subprocess.run(['git', '-C', str(root), *command], check=True, capture_output=True)
    capsys.readouterr()
    observed = cli_fixture.calls(monkeypatch)
    for batch in (True, False):         # the batch runs the rule; the next check, with nothing changed, reuses it
        assert cli_fixture.check(cfg) == 0
        text = capsys.readouterr().out
        assert bool(observed) is batch and cli_fixture.block(text)[1:] == [
            'known fixed?: known.limit: rule:LIMIT no longer found; this change touches none of its sites '
            '-> whether it still applies is yours to judge; known.limit can then be removed'], text
        observed.clear()


def test_a_red_that_is_no_rule_keeps_a_next_step_in_pytest_and_check(tmp_path, capsys):
    # Round 22 F2 review: with the rule steps only for rules, check printed a broken distinct with no step at all.
    # 5.0 removed distinct; a states declaration the code breaks is such a red too.
    import subprocess
    import sys
    (tmp_path / 'POLICY.md').write_text('A hire is open or returned.\n')
    (tmp_path / 'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["POLICY.md"]\n')
    (tmp_path / 'decision.py').write_text("class Hire:\n    def hold(self):\n        self.status = 'held'\n")
    (tmp_path / 'tests/intent').mkdir(parents=True)
    (tmp_path / 'tests/intent/policies.py').write_text(
        "from flowguard.intent import states\nstates('decision:Hire.status', ['open', 'returned'], "
        "source='doc POLICY.md \"A hire is open or returned.\"')\n")
    cfg = load_config(tmp_path)
    cli.init(cfg)
    capsys.readouterr()
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))'
    for run in ('pytest', 'check'):
        if run == 'pytest':
            ran = subprocess.run([sys.executable, '-c', bootstrap, cli_fixture.SOURCE, '-q'], cwd=tmp_path,
                                 capture_output=True, text=True, timeout=120)
            assert ran.returncode == 1, ran.stdout + ran.stderr
            text = ran.stdout
        else:
            assert cli_fixture.check(cfg) == 1
            text = capsys.readouterr().out
        headline, red = cli_fixture.block(text)
        assert ': 1 red; ' in headline and red.startswith('red: states states:decision:Hire.status: '), text
        # the line's one finding, cut to fit, ends with `...` and the pointer, no count: it read `+1 more` (U5 review)
        assert red.endswith(' -> correct the code or states states:decision:Hire.status at policies.py:2'
                            '... more: python -m flowguard show --last'), red
        receipt = cli_fixture.last(tmp_path).splitlines()
        assert headline in receipt, receipt
        assert [line for line in receipt if line.startswith('red: ')] == [
            "red: states states:decision:Hire.status: code writes decision:Hire.status='held'; allowed: 'open' | 'returned' "
            '(decision.py:3): write a declared value; to add one, change the declaration first (states() tests/intent/policies.py:2) '
            '-> correct the code or states states:decision:Hire.status at tests/intent/policies.py:2'], receipt


def test_check_uses_real_pytest_items_and_finds_the_regression(tmp_path, capsys):
    _, cfg = project(tmp_path, wrong=True)
    cli.init(cfg)
    capsys.readouterr()
    assert cli_fixture.check(cfg) == 1
    text = capsys.readouterr().out
    assert 'LIMIT' in text and 'rule False, code True' in text
    assert len(text.splitlines()) <= 20
    stored = cache.read(cfg)
    assert stored['attempt']['sentinel'] == 'ok'
    assert any(result['verdict'] == 'red' for result in stored['results']['LIMIT']['items'].values())


def test_a_load_error_does_not_fall_back_to_word_search(tmp_path, capsys):
    _, cfg = project(tmp_path)
    path = cfg.intent / 'policy.py'
    path.write_text(path.read_text().replace('row(days=4', 'row(days=int("4")'))
    assert cli.show(cfg, 'LIMIT') == 1
    text = capsys.readouterr().out
    assert 'red load' in text and 'must be a literal' in text


def test_a_skipped_declaration_is_a_visible_load_failure(tmp_path, capsys):
    _, cfg = project(tmp_path)
    path = cfg.intent / 'policy.py'
    path.write_text('import pytest\npytest.skip("missing declaration must fail")\n' + path.read_text())
    cli.init(cfg)
    capsys.readouterr()
    assert cli_fixture.check(cfg) == 1
    assert 'Skipped' in capsys.readouterr().out
    assert cli.screen(cfg) == 0  # A screen reports cached facts; check owns execution status.
    assert capsys.readouterr().out.splitlines()[-1] == '1 red in the last run: python -m flowguard show --last'


def test_show_short_function_name_is_an_exact_owner_candidate(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'short.py').write_text('def f(x): return x > 2\n')
    assert cli.show(cfg, 'f') == 0
    assert 'short:f' in capsys.readouterr().out


def test_show_import_alias_points_to_the_actual_source_owner(tmp_path, capsys):
    root, cfg = project(tmp_path)
    (root / 'entry.py').write_text(f'from {root.name} import accept as permit\n')
    assert cli.show(cfg, 'permit') == 0
    text = capsys.readouterr().out
    assert f'entry:permit (entry.py) -> {root.name}:accept' in text
    source = root / (root.name + '.py')
    declaration = next(node for node in ast.parse(source.read_text()).body
                       if isinstance(node, ast.FunctionDef) and node.name == 'accept')
    assert f'{root.name}.py:{declaration.lineno}' in text


def test_short_show_retains_each_red_and_grey_reading(tmp_path, capsys):
    root, cfg = project(tmp_path, wrong=True)
    cli.init(cfg)
    assert cli_fixture.check(cfg, everything=True) == 1
    capsys.readouterr()
    saved = cache.read(cfg)['results']['LIMIT']['items']
    messages = [text for result in saved.values() for kind in ('red', 'grey') for text in result.get(kind, [])]
    assert messages
    assert cli.show(cfg, 'LIMIT') == 0
    short = capsys.readouterr().out
    assert cli.show(cfg, 'LIMIT', full=True) == 0
    full = capsys.readouterr().out
    assert all(message in short and message in full for message in messages)
    assert len(short.encode()) < len(full.encode())
    assert 'source: doc policy.txt' in short
    assert f'anchor LIMIT -> {root.name}:accept' in short


def test_foreign_source_navigation_displays_static_coverage_and_execution_boundary(tmp_path, capsys):
    (tmp_path / 'service.ts').write_text('export function accept(days: number) { return days <= 3; }\n')
    cfg = load_config(tmp_path)
    assert cli.show(cfg, 'accept') == 0
    text = capsys.readouterr().out
    assert 'typescript 1/1 parsed' in text
    assert 'static facts' in text and 'execution not verified' in text
