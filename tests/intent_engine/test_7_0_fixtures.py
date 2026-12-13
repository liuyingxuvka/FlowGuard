"""The 7.0 reference fixtures (U6b) hold what FlowGuard 7.0.0 wrote and did, and keep holding it: `capture_7_0.py`
measured them once with real 7.0.0 (commit 1978ef77) on Python 3.11, 3.12 and 3.13, on the platform the record names
(Linux: the counts of CI's Windows job were not measured for 7.0). A suite test cannot run 7.0 itself (a shallow
clone lacks the commit, and no test may skip), so these tests check the committed files against the record that run
left, and that the reference projects and the counting child still do what the record assumes."""
import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
import textwrap
from contextlib import closing
from pathlib import Path

import pytest

from tests.intent_engine.fixtures import count_runs, reference_projects
from tests.intent_engine.fixtures.docs_7_0 import decode_text, markers
from tests.intent_engine.test_vitest_adapter import VITEST

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
REFERENCE = json.loads((FIXTURES / 'reference_7_0.json').read_bytes().decode('utf-8'))
COMMIT = '1978ef770b86001ab427941ea8888c304fefbe3d'
REFERENCE_COMMENT = '<!-- flowguard: reference -->'
VITEST_RUNS = [step for step, *_ in count_runs.VITEST_STEPS]


def _read_as_7_0(data):
    """What 7.0's `markers(document(name, data)[0])` reads from decodable bytes, through the copy (docs_7_0.py's
    header)."""
    return [list(found) for found in markers(decode_text(data)[0].replace('\r\n', '\n').replace('\r', '\n'))]


def _capture(monkeypatch):
    """`capture_7_0` as a module: it imports its neighbours by their bare names, as the script run from its folder."""
    monkeypatch.setitem(sys.modules, 'count_runs', count_runs)
    monkeypatch.setitem(sys.modules, 'reference_projects', reference_projects)
    spec = importlib.util.spec_from_file_location('capture_7_0', FIXTURES / 'capture_7_0.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reference_names_7_0_from_its_commit_on_three_pythons():
    assert (REFERENCE['flowguard'], REFERENCE['commit']) == ('7.0.0', COMMIT)
    assert sorted(REFERENCE['pythons']) == ['3.11', '3.12', '3.13']
    assert {held['vcs_info']['commit_id'] for held in REFERENCE['pythons'].values()} == {COMMIT}
    assert REFERENCE['platform'] == 'Linux'


def test_vitest_project_is_wired_as_7_0_init_wires_it_on_the_suites_vitest():
    """The `vitest` project holds the two files 7.0's `init` wrote for it at capture time, it ran on the Vitest the
    suite installs, and 7.0's adapter never calls `globTestFiles` (U11a adds that call)."""
    assert REFERENCE['vitest']['vitest'] == reference_projects.VITEST_VERSION == VITEST
    assert REFERENCE['vitest']['wiring'] == {name: hashlib.sha256(text.encode('utf-8')).hexdigest()
                                             for name, text in sorted(reference_projects.VITEST_WIRING.items())}
    assert set(reference_projects.VITEST_WIRING) <= set(reference_projects.PROJECTS['vitest']['files'])
    glob = REFERENCE['vitest']['adapter_glob_test_files']
    assert 'flowguard/adapters/vitest/session.test.mjs' in glob and set(glob.values()) == {0}


def test_counts_cover_every_project_and_step_of_a_clean_7_0_run():
    assert REFERENCE['steps'] == [[step, tool, list(arguments), cold, added]
                                  for step, tool, arguments, cold, added in count_runs.STEPS]
    assert REFERENCE['vitest_steps'] == [[step, tool, list(arguments), cold, added]
                                         for step, tool, arguments, cold, added in count_runs.VITEST_STEPS]
    for version, projects in REFERENCE['counts'].items():
        assert sorted(projects) == sorted(reference_projects.PROJECTS)
        for name, found in projects.items():
            vitest = reference_projects.PROJECTS[name]['vitest']
            assert sorted(found) == sorted(step for step, *_ in count_runs.steps(vitest))
            for step, counted in found.items():
                place = (version, name, step)
                assert all(type(counted[key]) is int for key in count_runs.NUMBERS), place
                assert counted['exit'] == 0, place
                assert counted['project_reads'] == sum(counted['files']['project'].values()) - counted['project_writes']
                assert counted['git_processes'] == sum(counted['git_commands'].values()), place
                assert counted['sql_statements'] == counted['sql_map'] + counted['sql_task'] + counted['sql_other']
                # a small project's map is parsed in this process (`store.PARALLEL_MIN`), so every count is seen
                assert counted['forks'] == 0 and counted['map_builds'] >= 1, place
                if step not in VITEST_RUNS:
                    assert (counted['counted_processes'], counted['stdin_bytes'], counted['sealed_jobs']) == (1, 0, 0)


def test_7_0_sends_the_same_sealed_jobs_and_its_empty_faults_on_every_vitest_run():
    """U11a's and U19a's starting point: a Vitest run counts two FlowGuard processes (`prepare` and the session
    test's `report --worker-verdict`); 7.0 sends that report its observation faults (`[]`, none) and compares the
    copies of the changed `lateFee` in sealed jobs, as many again on the unchanged second run (the count equals the
    one 7.0 wrote into that run's receipt, which the capture checked)."""
    for version, projects in REFERENCE['counts'].items():
        first, again = (projects['vitest'][step] for step in VITEST_RUNS)
        for counted in (first, again):
            assert (counted['counted_processes'], counted['stdin_bytes']) == (2, len(b'[]')), version
        assert first['sealed_jobs'] == again['sealed_jobs'] > 0, version


def test_repeats_differed_only_in_sizes_and_new_task_git():
    """What varied when 7.0 ran the same steps again: the size of the files where 7.0 writes the seconds of a run
    (its receipts on every step, its Vitest plan on the Vitest steps). The Git processes of a `new-task` may vary too:
    two earlier captures saw one `ls-files` fewer in two and in one of their 63 `new-task` runs, the recorded one in
    none. Between machines more varies: `check-output.txt` keeps pytest's output (`count_runs`), so a comparison reads
    the bytes a step wrote, never the total."""
    assert REFERENCE['repeats'] == 3
    sizes = {'receipts', 'cache_before', 'cache_after', 'cache_bytes_before', 'cache_bytes_after'}
    varied = {(change['count'], change['step']) for change in REFERENCE['repeat_differences']}
    assert {count for count, _ in varied} <= sizes | {'git_processes', 'processes', 'git_commands'}
    assert {step for count, step in varied if count not in sizes} <= {'new-task'}
    assert {step for count, step in varied if count in sizes - {'receipts'}} <= set(VITEST_RUNS)
    for change in REFERENCE['repeat_differences']:
        if change['count'] in ('cache_before', 'cache_after'):
            kept, value = change['kept'], change['value']
            assert {name for name in kept.keys() | value.keys() if kept.get(name) != value.get(name)} == {
                name for name in kept if name.startswith('vitest/plan-')}, change


def test_each_kept_count_is_the_largest_its_repeats_saw():
    """A count or size U6a compares with is 7.0's largest on that project and step: no repeat saw a larger one."""
    for change in REFERENCE['repeat_differences']:
        if type(change['value']) is int:
            assert change['value'] <= change['kept'], change
        elif change['count'] in ('receipts', 'cache_before', 'cache_after'):
            assert all(size <= change['kept'][slot] for slot, size in change['value'].items()), change


def test_keep_takes_one_whole_repeat_and_the_largest_sizes(monkeypatch):
    """When a later repeat counts more, its whole record is kept, so its counts and their breakdowns agree; equal
    counts keep the earlier repeat; sizes (receipts, cache files before and after) keep each slot's largest, and the
    cache totals are their sums; every other value is listed."""
    keep = _capture(monkeypatch).keep

    def record(git, ls_files, receipt, plan):
        before, after = {'map.sqlite': 100}, {'map.sqlite': 100, 'vitest/plan-1.json': plan}
        return dict({key: 0 for key in count_runs.NUMBERS}, git_processes=git, processes=git,
                    git_commands={'ls-files': ls_files, 'rev-parse': git - ls_files}, receipts={'last_lines': receipt},
                    cache_before=before, cache_after=after, cache_bytes_before=sum(before.values()),
                    cache_bytes_after=sum(after.values()))

    runs = [{'p': {'new-task': record(14, 3, 600, 30)}}, {'p': {'new-task': record(15, 4, 598, 27)}},
            {'p': {'new-task': record(15, 5, 590, 28)}}]
    kept, differences = keep(runs)
    assert kept == {'p': {'new-task': record(15, 4, 600, 30)}}
    assert [(change['repeat'], change['count'], change['value']) for change in differences] == [
        (0, 'git_processes', 14), (0, 'processes', 14), (0, 'git_commands', {'ls-files': 3, 'rev-parse': 11}),
        (1, 'cache_bytes_after', 127), (1, 'receipts', {'last_lines': 598}),
        (1, 'cache_after', {'map.sqlite': 100, 'vitest/plan-1.json': 27}),
        (2, 'cache_bytes_after', 128), (2, 'git_commands', {'ls-files': 5, 'rev-parse': 10}),
        (2, 'receipts', {'last_lines': 590}), (2, 'cache_after', {'map.sqlite': 100, 'vitest/plan-1.json': 28})]


def test_reference_projects_rebuild_their_recorded_commits(tmp_path):
    for name, commit in REFERENCE['projects'].items():
        root = tmp_path / name
        assert reference_projects.build(name, root) == commit
        project = reference_projects.PROJECTS[name]
        assert reference_projects.git(root, 'status', '--porcelain').decode() == ''.join(
            f' M {path}\n' for path in sorted(project['change']))
        reference_projects.add(name, root)
        untracked = reference_projects.git(root, 'status', '--porcelain', '--untracked-files=all').decode()
        assert sorted(line[3:] for line in untracked.splitlines() if line.startswith('??')) == sorted(project['added'])


def test_a_failed_reference_git_command_says_what_git_said(tmp_path):
    with pytest.raises(reference_projects.GitFailed, match='not a git repository'):
        reference_projects.git(tmp_path, 'rev-parse', 'HEAD')


def test_7_0_links_every_typescript_file_again_when_one_is_added():
    """S2's starting point: the `ts` project adds `web/src/helper.ts`, which one file imports; 7.0 parses that file
    and links every TypeScript file again (`store._build`: a new module name relinks every non-Python file)."""
    project = reference_projects.PROJECTS['ts']
    typescript = [path for path in {**project['files'], **project['added']} if path.endswith('.ts')]
    for version, projects in REFERENCE['counts'].items():
        counted = projects['ts']['check --static after add']
        assert (counted['map_files_parsed'], counted['map_files_linked']) == (1, len(typescript)), version
        assert len(typescript) == 6


def test_task_db_holds_the_7_0_receipt_of_its_project():
    with closing(sqlite3.connect((FIXTURES / 'task_7_0.sqlite').resolve().as_uri() + '?mode=ro&immutable=1',
                                 uri=True)) as connection:
        meta = dict(connection.execute('SELECT k, v FROM meta'))
    recorded = REFERENCE['receipt']
    assert recorded['project'] == 'docs' and sorted(meta) == recorded['keys'] and recorded['exits'] == [0, 0, 0]
    assert meta['format'] == 'flowguard-task-1'
    stored = (FIXTURES / 'receipt_7_0.json').read_bytes()
    assert meta['last_lines'].encode('utf-8') == stored
    receipt = json.loads(stored)
    assert (receipt['version'], receipt['run'], receipt['scope']) == ('7.0.0', 'pytest', 'repo')
    assert 'tests' not in receipt and receipt['pytest'] == dict(errors=0, exit=0, failed=0, stopped='')
    assert [(line['kind'], line['name']) for line in receipt['lines']] == [('impact', 'docs:docs/fees.md:3')]
    commit = REFERENCE['projects'][recorded['project']]
    assert receipt['baseline'] == json.loads(meta['task_baseline'])['commit'] == recorded['commit'] == commit


def test_docs_copy_is_the_7_0_text_and_nothing_else():
    text = (FIXTURES / 'docs_7_0.py').read_bytes().decode('utf-8')
    lines = text.split('\n')
    found, rebuilt = [], ''
    for index, line in enumerate(lines):
        if match := re.fullmatch(r'# 7\.0 (\S+) lines (\d+)-(\d+)', line):
            name, first, last = match[1], int(match[2]), int(match[3])
            block = '\n'.join(lines[index + 1:index + 2 + last - first]) + '\n'
            found.append([name, first, last, hashlib.sha256(block.encode('utf-8')).hexdigest()])
            rebuilt += f'\n\n{line}\n{block}'
    assert found == REFERENCE['docs']['segments']
    header, _, rest = text.partition('\n"""\nimport re\n')
    assert header.startswith('"""A byte-exact copy of FlowGuard 7.0.0') and COMMIT in header
    assert rest == rebuilt


@pytest.mark.parametrize('name', sorted(REFERENCE['docs']['probes']))
def test_docs_copy_parses_each_probe_as_7_0_did(name):
    probe = REFERENCE['docs']['probes'][name]
    assert _read_as_7_0(probe['text'].encode('utf-8')) == probe['markers']


def test_reference_comment_on_line_1_is_no_marker_in_7_0():
    """A2's reference comment on a document's first line: 7.0 reads no marker in it, and a marker below it describes
    the same text as without the comment."""
    text = '# Fees\n\n<!-- flowguard: about app/fees.py:late_fee -->\nEach late day after the third costs 2.\n'
    plain = _read_as_7_0(text.encode('utf-8'))
    assert _read_as_7_0(f'{REFERENCE_COMMENT}\n# Orders\n\nStatus is one of open or closed.\n'.encode()) == []
    assert [[site, line + 1, span] for site, line, span in plain] == _read_as_7_0(
        f'{REFERENCE_COMMENT}\n{text}'.encode('utf-8'))
    assert plain == [['app/fees.py:late_fee', 3, 'Each late day after the third costs 2.']]


def test_reference_comment_under_a_marker_unties_its_section_in_7_0():
    """Anywhere but line 1, under an `about` marker, 7.0 takes the comment for the text the marker describes: the
    section below it is described by nothing (why 8.0 reports such a comment as misplaced)."""
    marker = '<!-- flowguard: about app/fees.py:late_fee -->\n'
    section = '## Fees\nEach late day after the third costs 2.\n\n## Other\nx\n'
    assert _read_as_7_0(f'{marker}{section}'.encode()) == [
        ['app/fees.py:late_fee', 1, '## Fees\nEach late day after the third costs 2.']]
    assert _read_as_7_0(f'{marker}{REFERENCE_COMMENT}\n{section}'.encode()) == [
        ['app/fees.py:late_fee', 1, REFERENCE_COMMENT]]


def test_reference_comment_later_in_a_marker_section_joins_its_text_in_7_0():
    """Later inside the text a marker describes, 7.0 keeps the marker on its text and counts the comment as part of
    it (A2 reports this placement too)."""
    text = '<!-- flowguard: about app/fees.py:late_fee -->\nEach late day after the third costs 2.\n'
    assert _read_as_7_0(f'{text}\n{REFERENCE_COMMENT}\n'.encode()) == [
        ['app/fees.py:late_fee', 1, f'Each late day after the third costs 2.\n\n{REFERENCE_COMMENT}']]


def test_counting_child_sees_files_git_sql_and_the_map(tmp_path):
    """The counting child works with the FlowGuard under test (U6a compares its counts with the record)."""
    root = tmp_path / 'known'
    reference_projects.build('known', root)
    found, run = count_runs.count(sys.executable, root, 'flowguard', 'check', '--static', out=tmp_path / 'counts.json')
    assert found['exit'] == 0, run.stdout + run.stderr
    assert found['counted_processes'] == 1 and found['stdin_bytes'] == 0
    assert found['files']['project']['app/orders.py'] >= 1 and found['project_reads'] >= 1
    assert found['git_processes'] == sum(found['git_commands'].values()) >= 1
    assert found['map_loads'] >= 1 and found['map_builds'] >= 1 and found['map_files_parsed'] >= 1
    assert found['sql_statements'] == found['sql_map'] + found['sql_task'] + found['sql_other']
    assert found['sql_map'] > 0 and found['sql_task'] > 0 and found['map_stages_saved'] > 0
    assert found['pytest_batches'] == 0 and found['cache_bytes_after'] > 0


def test_counting_child_counts_pytest_however_the_interpreter_starts_it(tmp_path):
    """A process runs pytest when its arguments hold `-m pytest` (or `-mpytest`), after any interpreter options."""
    root = tmp_path / 'probe'
    (root / 'tests').mkdir(parents=True)
    (root / 'tests/test_start.py').write_text(textwrap.dedent('''
        import subprocess
        import sys


        def test_start():
            for options in (['-m', 'pytest'], ['-I', '-m', 'pytest'], ['-X', 'utf8', '-mpytest'], ['-c', 'pass']):
                rest = ['--version'] if options[-1] != 'pass' else []
                subprocess.run([sys.executable, *options, *rest], check=True, capture_output=True)
    '''), encoding='utf-8')
    found, run = count_runs.count(sys.executable, root, 'pytest', '-q', '-p', 'no:cacheprovider',
                                  out=tmp_path / 'counts.json')
    assert found['exit'] == 0, run.stdout + run.stderr
    assert (found['processes'] - found['git_processes'], found['pytest_processes']) == (4, 3)


def test_counting_child_counts_a_vitest_run(vitest_home, tmp_path):
    """In a Vitest run every FlowGuard process counts itself (U11a's and U19a's rows read these counts), and the
    cache files it names hold no process id, clock or random name, so two runs name the same files."""
    root = vitest_home / 'u6b-reference-vitest'
    reference_projects.build('vitest', root)
    found, run = count_runs.count(sys.executable, root, 'vitest', 'run', out=tmp_path / 'counts.json')
    assert found['exit'] == 0, run.stdout + run.stderr
    assert found['counted_processes'] == 2 and found['stdin_bytes'] > 0 and found['sealed_jobs'] == 24
    repeated, run = count_runs.count(sys.executable, root, 'vitest', 'run', out=tmp_path / 'unchanged.json')
    assert repeated['exit'] == 0, run.stdout + run.stderr
    assert repeated['counted_processes'] == 2 and repeated['sealed_jobs'] == 0
    assert found['files']['cache']['.flowguard/cache/vitest/obs-*/obs-*.jsonl'] >= 1
    assert not [name for name in found['files']['cache'] if re.search(r'obs-[0-9]|/tmp[a-z0-9_]{8}$', name)]
    assert found['git_processes'] == sum(found['git_commands'].values()) >= 1
    assert found['sql_statements'] == found['sql_map'] + found['sql_task'] + found['sql_other'] > 0
