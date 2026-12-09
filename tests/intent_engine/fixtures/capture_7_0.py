"""Capture, once, what FlowGuard 7.0.0 (commit 1978ef77) does, so that 8.0's tests compare with it (U6b) without
running 7.0 themselves: a suite test cannot check out 1978ef77 in a shallow clone, and it may not skip. Test data,
not product code. Run it from a full clone of this repository (one that holds commit 1978ef77):

    python -E -s tests/intent_engine/fixtures/capture_7_0.py WORK PYTHON_7_0 [PYTHON_7_0 ...] --node-modules FOLDER
        [--repeats N]

(not `-I`, which leaves this folder off `sys.path`, where `count_runs` and `reference_projects` are). WORK is an
empty folder outside the project for the reference projects; each PYTHON_7_0 an interpreter outside the project with
FlowGuard 7.0.0 installed from Git at commit 1978ef77 (its `direct_url.json` names that commit), one per Python
version to measure; FOLDER a `node_modules` folder holding Vitest `reference_projects.VITEST_VERSION` (the Vitest the
suite installs), which WORK links to so that the `vitest` project finds it; `node` must be on PATH. Nothing is timed
(R20261209-99a2): the script reads no clock and keeps no seconds (the receipt it copies holds the seconds 7.0 wrote
there; nothing reads them). It measures on the machine it runs on: the record names its platform and Git, and a count
on another platform (CI's Windows job) was not measured. It writes, next to itself:

- `reference_7_0.json`: per Python version, the interpreter's Python and pytest and the commit FlowGuard came from;
  the Git, Node and Vitest that ran; the commit of each reference project (`reference_projects.build`); (a) U6a's
  count constants, `count_runs.sequence` on each reference project (with the Vitest steps on the `vitest` project),
  repeated N times per Python version, one whole repeat kept per project and step with each file's largest size
  (`keep`), every value of another repeat that differs from it listed in `repeat_differences`; the digests of the
  Vitest wiring 7.0's `init` wrote (`reference_projects.VITEST_WIRING`, checked byte for byte) and how often 7.0's
  Vitest adapter names `globTestFiles` (U11a); (c) the line ranges and SHA-256 of the 7.0 source `docs_7_0.py`
  copies, and what 7.0's own `markers(document(...))` gave for each probe document;
- `docs_7_0.py`: (c) a byte-exact copy of 7.0's marker parser, each line range as 1978ef77 holds it, checked against
  `git show` and against every interpreter's installed package;
- `task_7_0.sqlite` and `receipt_7_0.json`: (b) the task cache the first interpreter's 7.0.0 wrote in the `docs`
  project after `new-task`, `check --static` and `python -m pytest -q`, and the receipt of that pytest run
  (`last_lines`) as 7.0 stored it there. The `intent` project is not used for it: 7.0 keeps the absolute paths of
  the test files that called its `same` copies in that cache (`runtime_observations`), which would put this
  machine's folders into the repository; the script refuses a cache that holds the WORK path."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import count_runs
import reference_projects

COMMIT = '1978ef770b86001ab427941ea8888c304fefbe3d'
HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[2]
# (file, first line, last line) of 7.0's marker parser and what it needs to run: MARKER and HEADING, FENCE and SPAN,
# _outside_fences and _outside_code, _marker_start and markers; the BOM table and decode_text. 7.0's `document`
# (docs.py:64-69) reads a file's bytes through `document_text` (common.py:774-784), which calls `decode_text`; the
# copy leaves those two out (DOCS_HEADER says what that changes).
SEGMENTS = (('flowguard/intent/docs.py', 31, 32), ('flowguard/intent/docs.py', 38, 39),
            ('flowguard/intent/docs.py', 42, 61), ('flowguard/intent/docs.py', 87, 117),
            ('flowguard/map/common.py', 756, 757), ('flowguard/map/common.py', 760, 768))
DOCS_HEADER = '''"""A byte-exact copy of FlowGuard 7.0.0's Markdown marker parser (U6b), for tests that read a document as 7.0 reads
it: a Markdown form a later version reads (A2's line-1 reference comment) must leave every span 7.0 parses as it
was, and where it cannot, the upgrade note says what 7.0 does. Test data, not product code: never edit it;
`capture_7_0.py` writes it and `test_7_0_fixtures.py` checks it.

Source: commit 1978ef770b86001ab427941ea8888c304fefbe3d ("Release FlowGuard v7.0.0"). Each block below is the line
range its comment names, byte for byte (`reference_7_0.json` keeps each range's SHA-256): `MARKER` (docs.py:31),
`_marker_start` and `markers` (docs.py:87-117) and what `markers` needs to run. 7.0 reads a document's bytes with
`document` (docs.py:64-69), whose text comes from `document_text` (common.py:774-784): `decode_text` (a BOM selects
UTF-8 or UTF-16, else UTF-8), then CRLF and CR become LF. The copy holds `decode_text` but neither `document` nor
`document_text`, so it reads decodable text only, as
`markers(decode_text(data)[0].replace('\\r\\n', '\\n').replace('\\r', '\\n'))`. On bytes that no such codec reads, the
copy raises UnicodeDecodeError, where 7.0's `document` gives no text and a problem naming the file
(`x.md is no UTF-8 or UTF-16 text: ...`), so 7.0 reads no marker in them.
"""
import re
'''
# Documents 7.0's own `markers(document(...))` reads at capture time; the copy must give the same for each.
PROBES = {
    'single': '# Fees\n\n<!-- flowguard: about app/fees.py:late_fee -->\nEach late day after the third costs 2.\n',
    'stack-2': '<!-- flowguard: about app/a.py:f -->\n<!-- flowguard: about app/b.py:g -->\nThe late fee is 5.\n',
    'stack-3': ('<!-- flowguard: about app/a.py:f -->\n<!-- flowguard: about app/b.py:g -->\n'
                '<!-- flowguard: about app/c.py:h -->\nThe late fee is 5.\n'),
    'heading-section': '<!-- flowguard: about app/a.py:f -->\n## Fees\nOne.\n### Late\nTwo.\n## Next\nOther.\n',
    'fenced': '```md\n<!-- flowguard: about app/a.py:f -->\n```\nText.\n<!-- flowguard: about app/b.py:g -->\nMore.\n',
    'crlf-bom': '\ufeff<!-- flowguard: about app/a.py:f -->\r\nText\r\n',
    'reference-line-1': '<!-- flowguard: reference -->\n# Orders\n\nStatus is one of open or closed.\n',
    'reference-line-1-then-marker': ('<!-- flowguard: reference -->\n# Fees\n\n'
                                     '<!-- flowguard: about app/fees.py:late_fee -->\n'
                                     'Each late day after the third costs 2.\n'),
    'reference-under-marker-heading': ('<!-- flowguard: about app/fees.py:late_fee -->\n<!-- flowguard: reference -->\n'
                                       '## Fees\nEach late day after the third costs 2.\n\n## Other\nx\n'),
    'reference-under-marker-text': ('<!-- flowguard: about app/fees.py:late_fee -->\n<!-- flowguard: reference -->\n'
                                    'Each late day after the third costs 2.\n'),
    'reference-in-marker-section': ('<!-- flowguard: about app/fees.py:late_fee -->\n'
                                    'Each late day after the third costs 2.\n\n<!-- flowguard: reference -->\n'),
    'owner-region': ('# Agents\n\n<!-- flowguard:owner-start -->\nSpeak plain words.\n<!-- flowguard:owner-end -->\n'
                     '<!-- flowguard: about app/fees.py:late_fee -->\nEach late day after the third costs 2.\n'),
}
INSTALLED = r'''
import importlib.metadata, json, os, platform, sys
import flowguard, pytest
from flowguard.intent.docs import document, markers
probes = json.loads(sys.stdin.read())
url = importlib.metadata.distribution('flowguard').read_text('direct_url.json')
print(json.dumps(dict(version=flowguard.__version__, direct_url=json.loads(url) if url else None,
                      package=os.path.dirname(os.path.abspath(flowguard.__file__)), python=platform.python_version(),
                      pytest=pytest.__version__,
                      markers={name: [list(found) for found in markers(document(name + '.md', text.encode('utf-8'))[0])]
                               for name, text in probes.items()})))
'''
RECEIPT_PROJECT = 'docs'
RECEIPT_COMMANDS = (('-m', 'flowguard', 'new-task'), ('-m', 'flowguard', 'check', '--static'), ('-m', 'pytest', '-q'))
ADAPTER = 'flowguard/adapters/vitest'


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def output(command, **options):
    """The text `command` prints; a failure stops the capture with the command's own output."""
    run = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', **options)
    if run.returncode:
        raise SystemExit(f'{" ".join(map(str, command[:3]))} ... exited {run.returncode}:\n{run.stdout}{run.stderr}')
    return run.stdout


def installed(python):
    """What the interpreter holds: FlowGuard's version and the commit it came from, Python, pytest, and 7.0's own
    `markers` of each probe document. Refuses an interpreter whose FlowGuard is not 7.0.0 from 1978ef77."""
    found = json.loads(output([str(python), '-I', '-B', '-c', INSTALLED], input=json.dumps(PROBES)))
    vcs = (found['direct_url'] or {}).get('vcs_info') or {}
    if found['version'] != '7.0.0' or vcs.get('commit_id') != COMMIT:
        raise SystemExit(f'{python} holds FlowGuard {found["version"]} from {vcs.get("commit_id") or "no named commit"}; '
                         f'install it from Git at {COMMIT}')
    return dict(found, vcs_info=vcs)


def sources(packages):
    """{file: its bytes at COMMIT} of the files SEGMENTS copies; each installed package must hold the same bytes."""
    texts = {}
    for name in sorted({name for name, _, _ in SEGMENTS}):
        texts[name] = reference_projects.git(REPOSITORY, 'show', f'{COMMIT}:{name}')
        for package in packages:
            installed_text = (Path(package) / Path(name).relative_to('flowguard')).read_bytes()
            assert installed_text == texts[name], f'{package}: its {name} differs from {name} at {COMMIT}'
    return texts


def write_docs_copy(texts):
    """Write docs_7_0.py; [file, first, last, SHA-256] of each copied range."""
    blocks, digests = [DOCS_HEADER], []
    for name, first, last in SEGMENTS:
        block = '\n'.join(texts[name].decode('utf-8').split('\n')[first - 1:last]) + '\n'
        digests.append([name, first, last, sha256(block.encode('utf-8'))])
        blocks.append(f'\n\n# 7.0 {name} lines {first}-{last}\n{block}')
    (HERE / 'docs_7_0.py').write_bytes(''.join(blocks).encode('utf-8'))
    return digests


def adapter_glob_test_files():
    """{file of 7.0's Vitest adapter: how often it names `globTestFiles`} (U11a adds that call)."""
    names = reference_projects.git(REPOSITORY, 'ls-tree', '-r', '--name-only', COMMIT, ADAPTER).decode().split()
    return {name: reference_projects.git(REPOSITORY, 'show', f'{COMMIT}:{name}').count(b'globTestFiles')
            for name in names}


def wiring(python, work):
    """Check that 7.0's `init` writes `reference_projects.VITEST_WIRING` for the `vitest` project: its other files,
    committed, then `python -m flowguard init`."""
    root = work / 'wiring'
    root.mkdir(parents=True)
    files = reference_projects.PROJECTS['vitest']['files']
    reference_projects._write(root, {name: text for name, text in files.items()
                                     if name not in reference_projects.VITEST_WIRING})
    reference_projects.git(root, 'init', '-q', '--object-format=sha1')
    reference_projects.git(root, 'add', '-A')
    reference_projects.git(root, 'commit', '-q', '--no-verify', '-m', reference_projects.MESSAGE,
                           env={**os.environ, **reference_projects.AUTHOR})
    output([str(python), '-I', '-B', '-m', 'flowguard', 'init'], cwd=root, stdin=subprocess.DEVNULL,
           env=count_runs.child_environment())
    for name, text in reference_projects.VITEST_WIRING.items():
        assert (root / name).read_bytes() == text.encode('utf-8'), f'7.0 init wrote another {name} than VITEST_WIRING'
    return {name: sha256(text.encode('utf-8')) for name, text in sorted(reference_projects.VITEST_WIRING.items())}


def receipt_sealed_jobs(root):
    """The sealed jobs 7.0 recorded in the receipt of the last Vitest run in `root` (its `sealed compare` phase)."""
    with closing(sqlite3.connect((root / '.flowguard/cache/task.sqlite').resolve().as_uri() + '?mode=ro',
                                 uri=True)) as connection:
        (stored,), = connection.execute("SELECT v FROM meta WHERE k LIKE 'last_lines:vitest%'").fetchall()
    jobs, = [phase['jobs'] for phase in json.loads(stored)['timing']['phases'] if phase['name'] == 'sealed compare']
    return jobs


def receipt(python, work):
    """Run RECEIPT_COMMANDS with 7.0 in a fresh RECEIPT_PROJECT; keep its task cache and its pytest receipt."""
    root = work / 'receipt' / RECEIPT_PROJECT
    commit = reference_projects.build(RECEIPT_PROJECT, root)
    exits = [subprocess.run([str(python), '-I', '-B', *command], cwd=root, stdin=subprocess.DEVNULL,
                            capture_output=True, env=count_runs.child_environment()).returncode
             for command in RECEIPT_COMMANDS]
    database = root / '.flowguard/cache/task.sqlite'
    data = database.read_bytes()
    assert str(work).encode() not in data and str(root).encode() not in data, f'{database} holds a path of {work}'
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        keys = [key for key, in connection.execute('SELECT k FROM meta ORDER BY k')]
        stored, = connection.execute("SELECT v FROM meta WHERE k = 'last_lines'").fetchone()
    shutil.copyfile(database, HERE / 'task_7_0.sqlite')
    (HERE / 'receipt_7_0.json').write_bytes(stored.encode('utf-8'))
    return dict(project=RECEIPT_PROJECT, commit=commit, exits=exits, keys=keys,
                commands=[' '.join(('python',) + command) for command in RECEIPT_COMMANDS],
                database='task_7_0.sqlite', receipt='receipt_7_0.json')


def largest(seen, key):
    """{slot: its largest size} of the size maps `key` holds in the repeats `seen`, over every slot any of them has."""
    slots = sorted({slot for values in seen for slot in values[key]})
    return {slot: max(values[key][slot] for values in seen if slot in values[key]) for slot in slots}


def keep(runs):
    """(kept, differences) of repeated counts, `runs` holding one {project: {step: counts}} per repeat. For each
    project and step one whole repeat is kept, so that its counts and their breakdowns (the files, the Git commands)
    come from one run: the repeat whose counts are largest, compared in the order of `count_runs.NUMBERS` (Git
    processes first) without the cache totals, the earliest of equals. Only sizes keep each slot's largest, as 7.0
    writes the seconds a step took into some of those files (`count_runs`): the receipt sizes, and the cache sizes by
    file before and after the step, whose totals (`cache_bytes_before`, `cache_bytes_after`) are then the sums of the
    sizes kept. `differences` lists every value of a repeat that differs from the one kept."""
    order = [key for key in count_runs.NUMBERS if key not in ('cache_bytes_before', 'cache_bytes_after')]
    kept, differences = {}, []
    for name, found in runs[0].items():
        kept[name] = {}
        for step in found:
            seen = [run[name][step] for run in runs]
            chosen = max(range(len(seen)), key=lambda index: ([seen[index][key] for key in order], -index))
            record = dict(seen[chosen], receipts=largest(seen, 'receipts'))
            for moment in ('before', 'after'):
                record[f'cache_{moment}'] = largest(seen, f'cache_{moment}')
                record[f'cache_bytes_{moment}'] = sum(record[f'cache_{moment}'].values())
            kept[name][step] = record
            differences += [dict(project=name, step=step, count=key, kept=record[key], repeat=repeat, value=value)
                            for repeat, values in enumerate(seen) for key, value in values.items()
                            if value != record[key]]
    return kept, differences


def counts(python, work, repeats):
    """`keep` of `repeats` runs of `count_runs.sequence` on every reference project. On the `vitest` project the
    sealed jobs counted in its last Vitest run must equal those 7.0 recorded in that run's receipt."""
    runs = []
    for repeat in range(repeats):
        found = {}
        for name, project in reference_projects.PROJECTS.items():
            root = work / f'repeat-{repeat}' / name
            reference_projects.build(name, root)
            found[name] = count_runs.sequence(python, root, work / f'repeat-{repeat}' / f'{name}.out',
                                              add=lambda: reference_projects.add(name, root), vitest=project['vitest'])
            if project['vitest']:
                last = found[name][count_runs.VITEST_STEPS[-1][0]]['sealed_jobs']
                assert last == receipt_sealed_jobs(root), f'{root}: counted {last} sealed jobs, 7.0 recorded another'
        runs.append(found)
    return keep(runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('work', help='an empty folder outside this project for the reference projects')
    parser.add_argument('pythons', nargs='+', help='interpreters with FlowGuard 7.0.0 installed from commit 1978ef77')
    parser.add_argument('--node-modules', required=True, type=Path,
                        help=f'a node_modules folder holding vitest {reference_projects.VITEST_VERSION}')
    parser.add_argument('--repeats', type=int, default=2)
    options = parser.parse_args()
    work = Path(options.work).resolve()
    if work.is_relative_to(REPOSITORY) or work.exists() and any(work.iterdir()):
        raise SystemExit(f'{work}: give an empty folder outside {REPOSITORY}')
    modules = options.node_modules.resolve()
    vitest = json.loads((modules / 'vitest/package.json').read_text(encoding='utf-8'))['version']
    if vitest != reference_projects.VITEST_VERSION:
        raise SystemExit(f'{modules} holds vitest {vitest}; the suite runs {reference_projects.VITEST_VERSION}')
    node = output(['node', '--version']).strip()
    found = {}
    for python in options.pythons:
        held = installed(python)
        version = '.'.join(held['python'].split('.')[:2])
        assert version not in found, f'two interpreters of Python {version}'
        found[version] = dict(held, interpreter=python)
    first = found[next(iter(found))]
    assert all(held['markers'] == first['markers'] for held in found.values()), '7.0 parsed a probe differently'
    texts = sources([held['package'] for held in found.values()])
    work.mkdir(parents=True, exist_ok=True)
    (work / 'node_modules').symlink_to(modules, target_is_directory=True)
    wired = {version: wiring(held['interpreter'], work / f'python-{version}') for version, held in found.items()}
    assert all(digests == wired[next(iter(wired))] for digests in wired.values()), '7.0 init wired Vitest differently'
    measured, differences = {}, []
    for version, held in found.items():
        measured[version], repeated = counts(held['interpreter'], work / f'python-{version}', options.repeats)
        differences += [dict(change, python=version) for change in repeated]
    digests = write_docs_copy(texts)
    reference = dict(
        flowguard='7.0.0', commit=COMMIT, script='tests/intent_engine/fixtures/capture_7_0.py', platform=platform.system(),
        git=output(['git', '--version']).strip(),
        pythons={version: dict(python=held['python'], pytest=held['pytest'], vcs_info=held['vcs_info'])
                 for version, held in found.items()},
        projects={name: reference_projects.build(name, work / 'commits' / name) for name in reference_projects.PROJECTS},
        steps=[[step, tool, list(arguments), cold, added] for step, tool, arguments, cold, added in count_runs.STEPS],
        vitest_steps=[[step, tool, list(arguments), cold, added]
                      for step, tool, arguments, cold, added in count_runs.VITEST_STEPS],
        vitest=dict(node=node, vitest=vitest, wiring=wired[next(iter(wired))],
                    adapter_glob_test_files=adapter_glob_test_files()),
        repeats=options.repeats, counts=measured, repeat_differences=differences,
        docs=dict(segments=digests, sources={name: sha256(text) for name, text in texts.items()},
                  probes={name: dict(text=text, markers=first['markers'][name]) for name, text in PROBES.items()}),
        receipt=receipt(first['interpreter'], work))
    (HERE / 'reference_7_0.json').write_text(json.dumps(reference, indent=1, sort_keys=True, ensure_ascii=True) + '\n',
                                             encoding='utf-8', newline='\n')
    print(f'wrote {HERE.relative_to(REPOSITORY).as_posix()}: reference_7_0.json, docs_7_0.py, task_7_0.sqlite, '
          f'receipt_7_0.json; Python {", ".join(found)}; {len(differences)} counts differed between '
          f'{options.repeats} repeats')


if __name__ == '__main__':
    sys.exit(main())
