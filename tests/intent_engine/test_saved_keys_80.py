"""The keys 8.0 adds to FlowGuard's saved files (U1a: `every_task` in `.flowguard/rules.toml`), and the 7.0 files
that must keep their meaning. 7.0's own code, archived from its release commit (CI checks out the whole history, as
for `test_catalog_compat_421.py`), and this checkout's code read the same files in two child interpreters started
alike; their readings are compared field by field."""
import io
import json
import site
import subprocess
import sys
import tarfile
import textwrap
from pathlib import Path

import pytest

from flowguard.intent import cli, sources
from flowguard.intent.config import load_config
from flowguard.map.requests import store_request

ROOT = Path(__file__).resolve().parents[2]
RELEASE_7_0 = '1978ef770b86001ab427941ea8888c304fefbe3d'      # "Release FlowGuard v7.0.0"
SHAPE = 'a rule has text, source and optionally every_task'
# The fields 8.0 adds to what 7.0 parses, with the value a file without the new key reads as: a rule's `every_task`
# (U1a), and its sites with their resolution, none until a rule names sites (U2a's `catalog_sites`).
ADDED = {'rules': {'every_task': False, 'sites': [], 'nodes': [], 'files': [], 'resolved': []}, 'known': {}, 'ledger': {}}
# One reader for both versions: what `sources.catalog` and `ledger.parse` give for a project, as JSON. It names only
# what 7.0 also has, so the same text runs on either package.
READ = r'''
import dataclasses, json, os, sys
from pathlib import Path
import flowguard
from flowguard.intent import ledger, sources
from flowguard.intent.config import load_config


def plain(value):
    if dataclasses.is_dataclass(value):
        return {field.name: plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, (tuple, list)):
        return [plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(plain(item) for item in value)
    return value


root = Path(sys.argv[1])
found = sources.catalog(load_config(root))
held = root / '.flowguard/ledger.toml'
entries, red, malformed, sections = ledger.parse(held.read_text(encoding='utf-8-sig')) if held.is_file() else ({}, [], (), [])
print(json.dumps(dict(
    version=flowguard.__version__, package=os.path.dirname(os.path.abspath(flowguard.__file__)),
    known_keys=list(sources.KNOWN_KEYS), acts=list(sources.ACTS),
    rules=[plain(rule) for rule in found.rules.values()], known=[plain(entry) for entry in found.known.values()],
    issues=[[issue.name, list(issue.detail)] for issue in found.issues],
    ledger=dict(entries=[plain(entry) for entry in entries.values()], red=[plain(finding) for finding in red],
                malformed=sorted(malformed or ()), sections=list(sections)))))
'''
# Every key and act a 7.0 known.toml entry may hold, each source form, a document site and a reviewed entry's proof.
KNOWN_7_0 = '''
    [known.scale]
    sites = ["src/fees.py:fee", "src/fees.py:Shop.buy"]
    why = "fee reads two scales"
    act = "ask"
    ask = "Which scale is stored?"
    asked = "2026-11-12"
    source = 'R1 "Members pay less than others."'

    [known.weeks]
    sites = ["src/fees.py:WEEKS", "docs/fees.md"]
    why = "two week counts"
    act = "leave"
    fix = "count ISO weeks"
    source = 'doc SPEC.md "At most three days."'
    finding = "same:WEEKS"

    [known.rounding]
    sites = ["src/fees.py:fee"]
    why = "fees round half up in one place only"
    act = "fix"
    fix = "round half to even everywhere"
    source = 'R2 picked "Round half to even"'

    [known.orphans]
    sites = ["src/models.py:Shop"]
    why = "rows of a deleted shop stay"
    act = "ignore"
    finding = "delete:shops"

    [known.fee-copies]
    sites = ["src/fees.py:fee", "src/legacy.py:fee"]
    why = "two fee functions compute one value"
    act = "reviewed"
    finding = "copies:fee"
    evidence = "both compute days * 2 and the legacy one has no caller"
    reviewed_at = "2026-12-07T10:01:02Z"
    fingerprint = "structure-v1:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
'''


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, timeout=120).stdout


def _write(root, files):
    for name, text in dict(files).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')
    return root


@pytest.fixture(scope='module')
def release_7_0(tmp_path_factory):
    """The `flowguard` package of the 7.0.0 release commit, unpacked."""
    target = tmp_path_factory.mktemp('release-7.0')
    with tarfile.open(fileobj=io.BytesIO(_git(ROOT, 'archive', '--format=tar', RELEASE_7_0, 'flowguard'))) as archive:
        archive.extractall(target, filter='data')
    return target


def _read(package, project):
    """READ run on `project` by the `flowguard` package in the folder `package`: `-I -S` keeps the installed
    (editable) FlowGuard out, and the site folders give both packages the same dependencies."""
    paths = [str(package), *site.getsitepackages()]
    boot = f'import sys; sys.path[:0] = {paths!r}\n' + READ
    run = subprocess.run([sys.executable, '-I', '-S', '-X', 'utf8', '-c', boot, str(project)], capture_output=True,
                         text=True, encoding='utf-8', timeout=600)
    assert run.returncode == 0, run.stdout + run.stderr
    found = json.loads(run.stdout)
    assert Path(found['package']).resolve() == (Path(package) / 'flowguard').resolve(), found['package']
    return found


def _both(release, project):
    """(7.0's reading, 8.0's reading) of one project."""
    old, new = _read(release, project), _read(ROOT, project)
    assert old['version'] == '7.0.0'
    return old, new


def test_7_0_catalog_files_parse_identically(tmp_path, release_7_0):
    """FlowGuard's own rules.toml and ledger.toml as 7.0.0 shipped them, and a known.toml holding every key and act
    7.0 reads: 8.0 reads every field 7.0 read as 7.0 read it, and each field 8.0 adds as its absent value."""
    rules, ledger = (_git(ROOT, 'show', f'{RELEASE_7_0}:.flowguard/{name}') for name in ('rules.toml', 'ledger.toml'))
    project = _write(tmp_path, {'.flowguard/rules.toml': rules, '.flowguard/ledger.toml': ledger,
                                '.flowguard/known.toml': KNOWN_7_0})
    old, new = _both(release_7_0, project)
    # the files are what 7.0 reads without a problem, and the fixture holds each key and act 7.0 knows
    assert old['issues'] == [] and old['ledger']['red'] == [] and old['ledger']['malformed'] == [], old
    assert len(old['rules']) == rules.count(b'\n[rule.') and len(old['rules']) > 20
    assert len(old['ledger']['entries']) == ledger.count(b'\n["') and len(old['ledger']['entries']) > 100
    assert {key for entry in old['known'] for key in old['known_keys'] if entry[key]} == set(old['known_keys'])
    assert sorted(entry['act'] for entry in old['known']) == sorted(old['acts'])
    # 8.0 reads them as 7.0 did
    assert new['issues'] == old['issues'] and new['known_keys'] == old['known_keys'] and new['acts'] == old['acts']
    for part in ('rules', 'known'):
        assert new[part] == [{**entry, **ADDED[part]} for entry in old[part]], part
    assert new['ledger'] == {**old['ledger'], 'entries': [{**entry, **ADDED['ledger']} for entry in old['ledger']['entries']]}


JOINT = '''
    [rule.plain-words]
    text = "Speak plain words to the owner."
    source = 'R1 "Speak plainly."'
    every_task = true

    [rule.false-flag]
    text = "Keep only main."
    source = 'R1 "Speak plainly."'
    every_task = false

    [rule.yes-flag]
    text = "Keep only main."
    source = 'R1 "Speak plainly."'
    every_task = "yes"

    [rule.number-flag]
    text = "Keep only main."
    source = 'R1 "Speak plainly."'
    every_task = 1

    [rule.extra-key]
    text = "Keep only main."
    source = 'R1 "Speak plainly."'
    foo = "bar"

    [rule.every-problem]
    text = "Keep only main."
    every_task = "true"
    standing = true
'''
JOINT_PROBLEMS = {
    'false-flag': ['every_task is true or absent, not False'],
    'yes-flag': ["every_task is true or absent, not 'yes'"],
    'number-flag': ['every_task is true or absent, not 1'],
    'extra-key': [f'unknown key foo ({SHAPE})'],
    'every-problem': [f'unknown key standing ({SHAPE})', 'missing source', "every_task is true or absent, not 'true'"],
}


def test_joint_counterexample_reports_every_problem(tmp_path, capsys):
    """Every bad form of the keys 8.0 adds, in one rules.toml beside a valid rule: each entry is its own red input
    finding naming each of its problems, in the catalog and in `check --static` (all of them in `show --last`), and
    the valid rule is read."""
    root = _write(tmp_path, {'.gitignore': '.flowguard/cache/\n__pycache__/\n', '.flowguard/rules.toml': JOINT})
    store_request(root, b'Speak plainly.\n', identifier='R1')
    found = sources.catalog(load_config(root))
    assert found.rules == {'plain-words': sources.CatalogRule('plain-words', 'Speak plain words to the owner.',
                                                              'R1 "Speak plainly."', 1, every_task=True)}
    assert {issue.name: list(issue.detail) for issue in found.issues} == {
        f'rules-entry:rule.{identifier}': problems for identifier, problems in JOINT_PROBLEMS.items()}
    _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'joint')
    assert cli.main(['--root', str(root), 'check', '--static']) == 1
    assert f': {len(JOINT_PROBLEMS)} red' in capsys.readouterr().out
    assert cli.show_last(load_config(root)) == 0
    assert [line for line in capsys.readouterr().out.splitlines() if line.startswith('red: ')] == [
        f'red: rule.{identifier}: {"; ".join(problems)} -> correct [rule.{identifier}] in .flowguard/rules.toml'
        for identifier, problems in JOINT_PROBLEMS.items()]


@pytest.mark.parametrize('spelling, problem', [
    ('every_task = true\n', ''),
    ('', ''),
    ('every_task = false\n', 'every_task is true or absent, not False'),
    ('every_task = "yes"\n', "every_task is true or absent, not 'yes'"),
    ('every_task = 1\n', 'every_task is true or absent, not 1'),
    ('every_task = "true"\n', "every_task is true or absent, not 'true'"),
    ('every_task = [true]\n', 'every_task is true or absent, not [True]'),
])
def test_every_task_accepts_only_true(tmp_path, spelling, problem):
    """`true` is the one spelling; absent keeps a rule's 7.0 meaning (False); any other value is a problem of the
    entry, which then counts nothing, never a false that reads as absent."""
    root = _write(tmp_path, {'.flowguard/rules.toml': '[rule.x]\ntext = "x"\nsource = \'R1 "w"\'\n' + spelling})
    found = sources.catalog(load_config(root))
    if problem:
        assert found.rules == {} and [list(issue.detail) for issue in found.issues] == [[problem]]
    else:
        assert found.issues == [] and found.rules['x'].every_task is (spelling == 'every_task = true\n')


def test_7_0_refuses_every_task_so_a_project_raises_its_tag_first(tmp_path, release_7_0):
    """The forward direction, for the upgrade note: 7.0 reads a rule with `every_task = true` as invalid (a red input
    finding in every run), where 8.0 reads the rule."""
    project = _write(tmp_path, {'.flowguard/rules.toml': '''
        [rule.plain-words]
        text = "Speak plain words to the owner."
        source = 'R1 "Speak plainly."'
        every_task = true
    '''})
    old, new = _both(release_7_0, project)
    assert (old['rules'], old['issues']) == (
        [], [['rules-entry:rule.plain-words', ['unknown key every_task (a rule has only text and source)']]])
    assert (new['issues'], [(rule['id'], rule['every_task']) for rule in new['rules']]) == ([], [('plain-words', True)])
