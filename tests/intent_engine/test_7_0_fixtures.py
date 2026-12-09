"""The 7.0 reference fixtures (U6b) hold what FlowGuard 7.0.0 wrote and did, and keep holding it: `capture_7_0.py`
measured them once with real 7.0.0 (commit 1978ef77) on Python 3.11, 3.12 and 3.13. A suite test cannot run 7.0
itself (a shallow clone lacks the commit, and no test may skip), so these tests check the committed files against the
record that run left, and that the reference projects and the counting child still do what the record assumes."""
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from tests.intent_engine.fixtures import count_runs, reference_projects
from tests.intent_engine.fixtures.docs_7_0 import decode_text, markers

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
REFERENCE = json.loads((FIXTURES / 'reference_7_0.json').read_bytes().decode('utf-8'))
COMMIT = '1978ef770b86001ab427941ea8888c304fefbe3d'
NUMBERS = ('project_reads', 'project_writes', 'cache_reads', 'cache_writes', 'pytest_cache_reads',
           'pytest_cache_writes', 'processes', 'git_processes', 'pytest_processes', 'forks', 'pytest_batches',
           'map_loads', 'task_db_opens', 'sql_statements', 'sql_map', 'sql_task', 'sql_other', 'map_builds',
           'map_files_parsed', 'map_files_linked', 'cache_bytes_before', 'cache_bytes_after', 'exit')
REFERENCE_COMMENT = '<!-- flowguard: reference -->'


def _read_as_7_0(data):
    """What 7.0's `markers(document(name, data)[0])` reads, through the copy (docs_7_0.py's header)."""
    return [list(found) for found in markers(decode_text(data)[0].replace('\r\n', '\n').replace('\r', '\n'))]


def test_reference_names_7_0_from_its_commit_on_three_pythons():
    assert (REFERENCE['flowguard'], REFERENCE['commit']) == ('7.0.0', COMMIT)
    assert sorted(REFERENCE['pythons']) == ['3.11', '3.12', '3.13']
    assert {held['vcs_info']['commit_id'] for held in REFERENCE['pythons'].values()} == {COMMIT}


def test_counts_cover_every_project_and_step_of_a_clean_7_0_run():
    assert REFERENCE['steps'] == [[step, tool, list(arguments), cold, added]
                                  for step, tool, arguments, cold, added in count_runs.STEPS]
    for version, projects in REFERENCE['counts'].items():
        assert sorted(projects) == sorted(reference_projects.PROJECTS)
        for name, found in projects.items():
            assert sorted(found) == sorted(step for step, *_ in count_runs.STEPS)
            for step, counted in found.items():
                place = (version, name, step)
                assert all(type(counted[key]) is int for key in NUMBERS), place
                assert counted['exit'] == 0, place
                assert counted['project_reads'] == sum(counted['files']['project'].values()) - counted['project_writes']
                assert counted['git_processes'] == sum(counted['git_commands'].values()), place
                assert counted['sql_statements'] == counted['sql_map'] + counted['sql_task'] + counted['sql_other']
                # a small project's map is parsed in this process (`store.PARALLEL_MIN`), so every count is seen
                assert counted['forks'] == 0 and counted['map_builds'] >= 1, place


def test_repeats_differed_only_in_receipt_sizes_and_new_task_git():
    """What varied when 7.0 ran the same steps again: the length of its receipts, where 7.0 stores the seconds and
    stamps of the run, and the Git processes of one `new-task` (one `ls-files` fewer in one of nine runs). A count
    U6a compares is the largest seen."""
    assert REFERENCE['repeats'] == 3
    varied = {(change['count'], change['step']) for change in REFERENCE['repeat_differences']}
    assert {count for count, _ in varied} <= {'receipts', 'git_processes', 'processes', 'git_commands'}
    assert {step for count, step in varied if count != 'receipts'} <= {'new-task'}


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


def test_counting_child_sees_files_git_sql_and_the_map(tmp_path):
    """The counting child works with the FlowGuard under test (U6a compares its counts with the record)."""
    root = tmp_path / 'known'
    reference_projects.build('known', root)
    found, run = count_runs.count(sys.executable, root, 'flowguard', 'check', '--static', out=tmp_path / 'counts.json')
    assert found['exit'] == 0, run.stdout + run.stderr
    assert found['files']['project']['app/orders.py'] >= 1 and found['project_reads'] >= 1
    assert found['git_processes'] == sum(found['git_commands'].values()) >= 1
    assert found['map_loads'] >= 1 and found['map_builds'] >= 1 and found['map_files_parsed'] >= 1
    assert found['sql_statements'] == found['sql_map'] + found['sql_task'] + found['sql_other']
    assert found['sql_map'] > 0 and found['sql_task'] > 0
    assert found['pytest_batches'] == 0 and found['cache_bytes_after'] > 0
