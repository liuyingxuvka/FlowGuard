"""One resolver for the sites of `.flowguard/known.toml` and `.flowguard/rules.toml` (`sources.catalog_sites`, 8.0
U2a), and the finding of a rule site that names nothing, `rule-site:rule.<id>:<site>`: red only when this change caused
it (it adds or edits that site, or renames, moves or deletes what it named), `before` otherwise (R126). The rule stays
in force, and its sites are resolved only in a run that touches rules.toml or a site's file, or with `--all`.

A rule has no saved `sites` yet: U1b gives them the form experiment E5 picks. Until then the `rule_sites` fixture
stands in for that reader, test code only: it reads a `sites` list of a `[rule.<id>]` table, at the working tree and
at a commit alike, into `CatalogRule.sites`. Known entries keep 7.0's names, texts and red in every run, measured
against FlowGuard 7.0.0's own `known_sites` (archived from its release commit, as `test_saved_keys_80.py` reads it)."""
from tests.intent_engine._cli_fixture import report_slot
import io
import json
import shutil
import site
import subprocess
import sys
import tarfile
import textwrap
import tomllib
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from flowguard.intent import cache, cli, sources
from flowguard.intent.config import load_config
from flowguard.intent.owners import Change
from flowguard.map.requests import store_request
from flowguard.structure import build

ROOT = Path(__file__).resolve().parents[2]
RELEASE_7_0 = '1978ef770b86001ab427941ea8888c304fefbe3d'      # "Release FlowGuard v7.0.0"
STEP = 'correct the sites of [rule.{}] in .flowguard/rules.toml'
WHAT = 'name one function, object.method, constant or Model.field of that file'
# One site of each kind a site names (function, method, constant, a class's written field, an object's member, a TS
# function and constant, a Prisma field, a SQL table, a document), the files that hold them, and an edit of those files
# after which each site names nothing.
SITES = ['app/fees.py:late_fee', 'app/fees.py:Order.accept', 'app/fees.py:GRACE_DAYS', 'app/fees.py:Order.status',
         'web/service.ts:holder.open', 'web/service.ts:close', 'web/service.ts:LIMIT', 'prisma/schema.prisma:Entry.hours',
         'db/setup.sql:shops', 'docs/fees.md']
FILES = {
    'app/fees.py': '''
        class Order:
            def accept(self):
                self.status = 'accepted'

        def late_fee(days):
            return days * 2

        GRACE_DAYS = 3
    ''',
    'web/service.ts': '''
        export const holder = { open() { return 1; } };
        export function close() { return 2; }
        export const LIMIT = 4;
    ''',
    'prisma/schema.prisma': 'model Entry {\n  id String @id\n  hours Int\n}\n',
    'db/setup.sql': 'CREATE TABLE shops (id INT, name TEXT);\n',
    'docs/fees.md': '# Fees\n',
}
RENAMED = {
    'app/fees.py': '''
        class Order:
            def confirm(self):
                self.state = 'accepted'

        def late_charge(days):
            return days * 2

        GRACE = 3
    ''',
    'web/service.ts': '''
        export const holder = { start() { return 1; } };
        export function shut() { return 2; }
        export const MAX = 4;
    ''',
    'prisma/schema.prisma': 'model Entry {\n  id String @id\n  minutes Int\n}\n',
    'db/setup.sql': 'CREATE TABLE stores (id INT, name TEXT);\n',
}
# What each site says once RENAMED (and the document's removal) made it name nothing in this change.
BROKEN = {
    'app/fees.py:late_fee': 'site app/fees.py:late_fee names nothing in app/fees.py; its code is now late_charge (app/fees.py:5)',
    'app/fees.py:Order.accept': f'site app/fees.py:Order.accept names nothing in app/fees.py: {WHAT}',
    'app/fees.py:GRACE_DAYS': f'site app/fees.py:GRACE_DAYS names nothing in app/fees.py: {WHAT}',
    'app/fees.py:Order.status': f'site app/fees.py:Order.status names nothing in app/fees.py: {WHAT}',
    'web/service.ts:holder.open': f'site web/service.ts:holder.open names nothing in web/service.ts: {WHAT}',
    'web/service.ts:close': 'site web/service.ts:close names nothing in web/service.ts; its code is now shut (web/service.ts:2)',
    'web/service.ts:LIMIT': f'site web/service.ts:LIMIT names nothing in web/service.ts: {WHAT}',
    'prisma/schema.prisma:Entry.hours': f'site prisma/schema.prisma:Entry.hours names nothing in prisma/schema.prisma: {WHAT}',
    'db/setup.sql:shops': 'site db/setup.sql:shops names nothing in db/setup.sql: name one table or table.column of that file',
    'docs/fees.md': "site docs/fees.md: docs/fees.md was deleted in this change; it was the rule's only site",
}


@pytest.fixture
def rule_sites(monkeypatch):
    """Stand in for U1b's reader of rule sites (test code only): a `[rule.<id>]` table's `sites` list, read where
    `sources.catalog` reads the working tree or a commit, checked as a known entry's sites are (`_site_problem`) and
    left out of the 7.0 keys `_rule_entry` checks."""
    read, entry = sources._read_catalog, sources._rule_entry

    def rule_entry(value):
        fields, problems = entry({key: item for key, item in value.items() if key != 'sites'})
        return fields, problems + [problem for problem in (sources._site_problem(None, site, None, defer_missing=True)
                                                           for site in value.get('sites', ())) if problem]

    def read_catalog(cfg, revision, *, contents=None):
        result = read(cfg, revision, contents=contents)
        raw = sources._bytes_at(cfg, revision, sources.RULES) if contents is None else contents[sources.RULES]
        tables = tomllib.loads(raw.decode('utf-8-sig')).get('rule', {}) if raw is not None else {}
        result.rules = {identifier: replace(rule, sites=tuple(tables[identifier].get('sites', ())))
                        for identifier, rule in result.rules.items()}
        return result

    monkeypatch.setattr(sources, '_rule_entry', rule_entry)
    monkeypatch.setattr(sources, '_read_catalog', read_catalog)


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, timeout=120).stdout


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if name.endswith('.toml') else textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')
    return root


def _commit(root, message='fixture'):
    if not (root / '.git').exists():
        _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '-A')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)
    return root


def _rules(sites):
    """rules.toml with one rule per entry of {id: sites}, each citing the stored R1."""
    return ''.join(f'[rule.{identifier}]\ntext = "Keep it."\nsource = \'R1 "Keep it."\'\nsites = {json.dumps(list(held))}\n\n'
                   for identifier, held in sites.items())


def _project(root, rules, **extra):
    """The fixture project with these rules (and further files), R1 stored, committed."""
    _write(root, {'.gitignore': '.flowguard/cache/\n__pycache__/\n', 'package.json': '{"name":"fixture","private":true,"type":"module"}',
                  '.flowguard/rules.toml': _rules(rules), **FILES, **extra})
    store_request(root, b'Keep it.\n', identifier='R1')
    return _commit(root, 'fixture baseline')


def _rename(root):
    """RENAMED and the document's removal, in the working tree."""
    _write(root, RENAMED)
    _git(root, 'rm', '-q', 'docs/fees.md')


def _check(root, *options):
    """(exit, lines) of `check --static` in `root`: its lines as `show --last` keeps them, (kind, name, text, step)."""
    code = cli.main(['--root', str(root), 'check', '--static', *options])
    run = report_slot(load_config(root), cache.STATIC)
    return code, [(line['kind'], line['name'], line['text'], line['step']) for line in run['lines']]


def _site_lines(lines):
    return {name.removeprefix('rule-site:'): (kind, text, step) for kind, name, text, step in lines
            if name.startswith('rule-site:')}


def test_rule_site_resolves_like_known_site(tmp_path, rule_sites):
    """A rule's sites resolve exactly as the same sites of a known entry do, by the one resolver: the same nodes, files
    and per-site resolution, for each kind a site names, on a change that edits some of them."""
    root = _project(tmp_path, {'governs': SITES}, **{'.flowguard/known.toml': (
        f'[known.open]\nsites = {json.dumps(SITES)}\nwhy = "the same places"\nact = "leave"\n')})
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace('days * 2', 'days * 3'),
                  'web/service.ts': FILES['web/service.ts'].replace('return 2;', '/* closed */ return 2;'),
                  'docs/fees.md': '# Fees\n\nLate fees double.\n'})
    cfg = load_config(root)
    found = sources.catalog(cfg)
    assert found.issues == [] and found.rules['governs'].sites == tuple(SITES)
    with closing(build(root, roots=cfg.roots)) as graph:
        change = Change(cfg, graph, 'HEAD')
        (known, rule), issues = sources.catalog_sites(graph, [found.known['open'], found.rules['governs']], change)
    assert issues == []
    assert isinstance(rule, sources.CatalogRule) and isinstance(known, sources.Known)
    assert (rule.nodes, rule.files, rule.resolved) == (known.nodes, known.files, known.resolved)
    assert len(rule.resolved) == len(SITES)
    assert 'app.fees:late_fee' in rule.nodes and 'app.fees:Order.accept' in rule.nodes   # function and method nodes
    assert {'docs/fees.md', 'prisma/schema.prisma', 'db/setup.sql'} <= rule.files            # document, field, table
    assert 'web/service.ts' in rule.files      # a function site whose text this change edits (a comment in close)


def test_rule_site_broken_by_this_change_is_red(tmp_path, rule_sites):
    """A site this change makes name nothing is red, for each kind a site names, with the resolver's own text and
    hints; so is a site this change adds or edits that names nothing. The rule stays in force (no input finding of
    the rule itself) and its other sites still resolve."""
    root = _project(tmp_path / 'renames', {f'k{index}': [site] for index, site in enumerate(SITES)})
    _rename(root)
    code, lines = _check(root)
    assert code == 1
    assert _site_lines(lines) == {f'rule.k{index}:{site}': ('red', f'rule.k{index}: {BROKEN[site]}', STEP.format(f'k{index}'))
                                  for index, site in enumerate(SITES)}
    assert not [name for _, name, _, _ in lines if name.startswith(('rules-entry:', 'known-entry:'))]

    # a site this change adds, or edits, that names nothing is red; the rule's other site keeps its resolution
    second = _project(tmp_path / 'edits', {'added': ['app/fees.py:late_fee'], 'edited': ['app/fees.py:GRACE_DAYS']})
    _write(second, {'.flowguard/rules.toml': _rules({'added': ['app/fees.py:late_fee', 'app/fees.py:nothing'],
                                                     'edited': ['app/fees.py:GRACE'], 'new': ['web/service.ts:none']})})
    code, lines = _check(second)
    assert code == 1
    assert {name: kind for name, (kind, _, _) in _site_lines(lines).items()} == {
        'rule.added:app/fees.py:nothing': 'red', 'rule.edited:app/fees.py:GRACE': 'red', 'rule.new:web/service.ts:none': 'red'}
    cfg = load_config(second)
    with closing(build(second, roots=cfg.roots)) as graph:
        rules, issues = sources.catalog_sites(graph, [sources.catalog(cfg).rules['added']], Change(cfg, graph, 'HEAD'))
    assert [issue.name for issue in issues] == ['rule-site:rule.added:app/fees.py:nothing']
    assert rules[0].resolved[0][0] == {'app.fees:late_fee'} and rules[0].resolved[1] == (frozenset(), frozenset())


def test_rule_site_broken_at_baseline_is_before_not_red(tmp_path, rule_sites):
    """Renames committed, then `new-task`: each site that names nothing is `before`, never red, and the run exits 0; a
    line where this change touches the site's file, every one with `--all`. The rule is still in force: its source
    changed in this task is a `loosened` line, and its site stays `before`."""
    root = _project(tmp_path, {f'k{index}': [site] for index, site in enumerate(SITES)})
    _rename(root)
    _commit(root, 'rename the governed code')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    for name, text in {'app/fees.py': '\ndef other():\n    return 1\n', 'web/service.ts': '\nexport function other() { return 1; }\n',
                       'prisma/schema.prisma': '\nmodel Other {\n  id String @id\n}\n',
                       'db/setup.sql': 'CREATE TABLE others (id INT);\n'}.items():
        with open(root / name, 'a', encoding='utf-8', newline='\n') as handle:
            handle.write(text)
    code, lines = _check(root)
    touched = [site for site in SITES if site != 'docs/fees.md']        # the removed document is no file it touches
    expected = {f'rule.k{index}:{site}': ('before', f'rule.k{index} was broken at task start: '
                                          + BROKEN[site].split('; its code is now')[0], 'there at task start; yours to change '
                                          'if your task is about it') for index, site in enumerate(SITES) if site in touched}
    for key in ('rule.k0:app/fees.py:late_fee', 'rule.k5:web/service.ts:close'):    # no move proven in this change
        kind, text, step = expected[key]
        expected[key] = kind, f'{text}: {WHAT}', step
    assert code == 0 and _site_lines(lines) == expected
    assert not [line for line in lines if line[0] == 'red']

    code, lines = _check(root, '--all')
    assert code == 0
    found = _site_lines(lines)
    assert set(found) == {f'rule.k{index}:{site}' for index, site in enumerate(SITES)}
    assert {kind for kind, _, _ in found.values()} == {'before'}
    assert found['rule.k9:docs/fees.md'][1] == 'rule.k9 was broken at task start: site docs/fees.md: no such document in this repository'

    store_request(root, b'Keep it, always.\n', identifier='R2')
    rules = (root / '.flowguard/rules.toml').read_text(encoding='utf-8')
    first = '[rule.k0]\ntext = "Keep it."\nsource = \'R1 "Keep it."\''
    assert rules.count(first) == 1
    _write(root, {'.flowguard/rules.toml': rules.replace(first, first.replace('R1 "Keep it."', 'R2 "Keep it, always."'))})
    code, lines = _check(root)
    assert code == 0
    assert ('loosened', 'loosened:rule.k0', 'rule.k0 changed source') in [line[:3] for line in lines]
    assert _site_lines(lines)['rule.k0:app/fees.py:late_fee'][0] == 'before'


def test_looking_up_class_sites_does_not_resolve_unrelated_writes(tmp_path, monkeypatch):
    from flowguard.structure import api
    from flowguard.structure.readers import prisma

    bind_sql = prisma.bind_sql
    bound = []
    assignment_field = api._assignment_field
    other_assignments = []

    def counted_bind(rows, models):
        if rows:
            bound.append(len(rows))
        return bind_sql(rows, models)

    def counted_field(row, kind):
        field = assignment_field(row, kind)
        if field == 'other':
            other_assignments.append(row['file'])
        return field

    monkeypatch.setattr(prisma, 'bind_sql', counted_bind)
    monkeypatch.setattr(api, '_assignment_field', counted_field)
    files = {
        'target.py': 'class Target:\n    def accept(self): return True\n    def explain(self): return True\n'
                     '    def collision(self): return True\n',
        'exported.py': 'from target import Target\n',
        'limits.py': 'VALUE = 3\n',
        'write.py': 'from exported import Target as Alias\nfrom limits import VALUE\n'
                    'def update(value: Alias):\n    value.collision = VALUE\n',
        'persist.py': 'def save(db):\n    db.execute("UPDATE audit SET total = 1")\n',
    }
    unrelated = {
        f'noise{number}.py': f'from limits import VALUE\nclass Noise{number}:\n'
                             '    def __init__(self): self.other = VALUE\n'
                             f'def change(item: Noise{number}): item.other = VALUE\n'
        for number in range(24)
    }
    measured = []
    for ordinal, noise in enumerate(({}, unrelated)):
        root = tmp_path / str(ordinal)
        _write(root, {**files, **noise})
        with closing(build(root, workers=1)) as graph:
            resolve = sources.site_resolver(graph)
            statements = []
            bound.clear()
            other_assignments.clear()
            graph.con.set_trace_callback(statements.append)
            assert resolve('target.py:Target.accept') == ({'target:Target.accept'}, set(), '')
            assert resolve('target.py:Target.explain') == ({'target:Target.explain'}, set(), '')
            nodes, paths, problem = resolve('target.py:Target.collision')
            assert (nodes, paths, problem) == (
                set(), set(), 'site target.py:Target.collision names 2 declarations in target.py: ' + WHAT,
            )
            assert sorted(other_assignments) == sorted(list(noise) * 2)
            measured.append(len(statements))
            graph.con.set_trace_callback(None)
            assert bound == [1], bound
            [saved] = graph.writes('audit.total')
            assert saved['value'] == 1
            saved['value'] = 7
            assert [row['value'] for row in graph.writes('audit.total')] == [1]
            assert bound == [1], bound

            [written] = graph.writes('TARGET.COLLISION')
            assert (written['owner'], written['model'], written['file'], written['value']) == (
                'target', 'Target', 'write.py', 3,
            )
            _write(root, {'limits.py': 'VALUE = 8\n', 'arrived.py': 'def added(): return True\n'})
            with closing(build(root, workers=1)):
                assert graph.canonical('arrived:added') == 'arrived:added'
            graph.refresh()
            assert [row['value'] for row in graph.writes('Target.collision')] == [8]
    assert measured[0] == measured[1] > 0, measured


def test_rule_site_rename_hint_names_new_place(tmp_path, rule_sites):
    """A site whose code this change renamed in its file names the new place, as a known site does, in the same words:
    `its code is now late_charge (app/fees.py:5)`; a member spelt without its holder names the one member."""
    root = _project(tmp_path, {'late': ['app/fees.py:late_fee'], 'member': ['web/service.ts:open']}, **{
        '.flowguard/known.toml': '[known.late]\nsites = ["app/fees.py:late_fee"]\nwhy = "x"\nact = "leave"\n'})
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace('def late_fee', 'def late_charge')})
    cfg = load_config(root)
    found = sources.catalog(cfg)
    with closing(build(root, roots=cfg.roots)) as graph:
        _, issues = sources.catalog_sites(graph, [found.known['late'], *found.rules.values()], Change(cfg, graph, 'HEAD'))
    by_name = {issue.name: issue for issue in issues}
    moved = 'site app/fees.py:late_fee names nothing in app/fees.py; its code is now late_charge (app/fees.py:5)'
    assert by_name['known-entry:known.late'].detail == (moved,)
    assert by_name['rule-site:rule.late:app/fees.py:late_fee'].detail == (moved,)
    assert by_name['rule-site:rule.late:app/fees.py:late_fee'].fresh == {''}      # this change renamed it: red
    member = by_name['rule-site:rule.member:web/service.ts:open']
    assert member.detail == ('site web/service.ts:open names nothing in web/service.ts; web/service.ts:holder.open is the '
                             'one member of that name',)
    assert member.fresh == frozenset()          # it named nothing at the baseline either: before
    assert member.step == STEP.format('member') and member.files == {'.flowguard/rules.toml', 'web/service.ts'}


def _resolving(monkeypatch):
    """`findings(root, **options)`: ((name, fresh) of each finding `sources.findings` gives against HEAD, the number of
    site resolvers it built), the count of count row 6 of U6a."""
    built, real = [], sources.site_resolver
    monkeypatch.setattr(sources, 'site_resolver', lambda graph, change=None: built.append(change) or real(graph, change))

    def findings(root, **options):
        built.clear()
        cfg = load_config(root)
        with closing(build(root, roots=cfg.roots)) as graph:
            found = sources.findings(cfg, graph, Change(cfg, graph, 'HEAD'), **options)
        return [(issue.name, issue.fresh) for issue in found.issues], len(built)
    return findings


def test_rule_sites_resolved_only_when_touched_or_all(tmp_path, rule_sites, monkeypatch):
    """Rule sites are resolved only in a run whose map checks run, and there only when the change touches rules.toml
    or a file a site names, or with `--all` (count row 6 of U6a: a change touching neither builds no resolver).
    `input_findings`, the route of a run without map checks, never reads the map for them."""
    root = _project(tmp_path, {'gone': ['app/fees.py:nothing']}, **{'app/other.py': 'def other():\n    return 1\n'})
    cfg = load_config(root)
    assert sources.input_findings(cfg, lambda: pytest.fail('the map was read for a rule site')) == []
    findings = _resolving(monkeypatch)
    _write(root, {'app/other.py': 'def other():\n    return 2\n'})
    assert findings(root) == ([], 0)
    assert findings(root, everything=True) == ([('rule-site:rule.gone:app/fees.py:nothing', frozenset())], 1)
    _write(root, {'app/fees.py': FILES['app/fees.py'] + '\ndef other():\n    return 1\n'})
    assert findings(root) == ([('rule-site:rule.gone:app/fees.py:nothing', frozenset())], 1)
    _git(root, 'checkout', '-q', '--', 'app/fees.py')
    _write(root, {'.flowguard/rules.toml': _rules({'gone': ['app/fees.py:nothing']}).replace('Keep it."\nsource', 'Keep it!"\nsource')})
    assert findings(root) == ([('rule-site:rule.gone:app/fees.py:nothing', frozenset())], 1)
    _git(root, 'checkout', '-q', '--', '.flowguard/rules.toml')
    _git(root, 'mv', 'app/fees.py', 'app/charges.py')            # renamed away: no path of the change's files names it
    assert findings(root) == ([('rule-site:rule.gone:app/fees.py:nothing', frozenset())], 1)


def test_rule_sites_newlines_alone_touch_nothing(tmp_path, rule_sites, monkeypatch):
    """A checkout that writes CRLF where the commit holds LF (Git's `core.autocrlf`, as on Windows) changes no
    rules.toml: Git calls the tree clean, and a change touching neither rules.toml nor a site's file builds no site
    resolver; an edit of rules.toml in that checkout still does."""
    source = _project(tmp_path / 'source', {'gone': ['app/fees.py:nothing']}, **{'app/other.py': 'def other():\n    return 1\n'})
    root = tmp_path / 'crlf'
    subprocess.run(['git', 'clone', '-q', '--config', 'core.autocrlf=true', str(source), str(root)], check=True,
                   capture_output=True, timeout=120)
    rules = (root / '.flowguard/rules.toml').read_bytes()
    assert b'\r\n' in rules and _git(root, 'status', '--porcelain') == b''
    findings = _resolving(monkeypatch)
    _write(root, {'app/other.py': 'def other():\n    return 2\n'})
    assert findings(root) == ([], 0)
    (root / '.flowguard/rules.toml').write_bytes(rules.replace(b'Keep it."\r\nsource', b'Keep it!"\r\nsource'))
    assert findings(root) == ([('rule-site:rule.gone:app/fees.py:nothing', frozenset())], 1)


def test_rule_site_of_a_file_this_change_excludes_is_red(tmp_path, rule_sites):
    """A change that takes a governed file out of the map (`[tool.flowguard] exclude`) breaks each site of it that
    named one declaration at the baseline, a class's field written only in that file too: red, though neither
    rules.toml nor the file is a file of the change. A site there that named nothing at the baseline stays `before`,
    a line of the daily block, since this change touches what it names."""
    project = '[project]\nname = "fixture"\nversion = "0"\n'
    root = _project(tmp_path, {'late': ['app/fees.py:late_fee'], 'field': ['app/fees.py:Order.status'],
                               'old': ['app/fees.py:nothing']}, **{'pyproject.toml': project})
    _write(root, {'pyproject.toml': project + '\n[tool.flowguard]\nexclude = ["app/fees.py"]\n'})
    code, lines = _check(root)
    gone = 'the map reads no app/fees.py (excluded, or no source or schema file)'
    assert code == 1 and _site_lines(lines) == {
        'rule.late:app/fees.py:late_fee': ('red', f'rule.late: site app/fees.py:late_fee: {gone}', STEP.format('late')),
        'rule.field:app/fees.py:Order.status': ('red', f'rule.field: site app/fees.py:Order.status: {gone}', STEP.format('field')),
        'rule.old:app/fees.py:nothing': ('before', f'rule.old was broken at task start: site app/fees.py:nothing: {gone}',
                                         'there at task start; yours to change if your task is about it')}


def test_rule_site_before_shows_when_this_change_edits_its_rule(tmp_path, rule_sites):
    """A site that named nothing at task start is a `before` line of the daily block when this change edits its rule's
    entry, a sibling site added or its text alone, though it touches no file the site names; the run exits 0. A rule
    this change leaves as it was, moved down by a rule added above it, keeps its broken site to `--all`."""
    expected = ('before', 'rule.a was broken at task start: ' + BROKEN['app/fees.py:late_fee'].split('; its code is now')[0]
                + f': {WHAT}', 'there at task start; yours to change if your task is about it')
    base = _rules({'a': ['app/fees.py:late_fee'], 'b': ['web/service.ts:close']})
    for name, rules in {'sibling': base.replace('["app/fees.py:late_fee"]', '["app/fees.py:late_fee", "app/fees.py:late_charge"]'),
                        'text': base.replace('text = "Keep it."', 'text = "Keep it now."', 1),
                        'moved': _rules({'c': ['app/fees.py:late_charge']}) + base}.items():
        root = _project(tmp_path / name, {'a': ['app/fees.py:late_fee'], 'b': ['web/service.ts:close']})
        _rename(root)
        _commit(root, 'rename the governed code')
        assert cli.main(['--root', str(root), 'new-task']) == 0
        _write(root, {'.flowguard/rules.toml': rules})
        code, lines = _check(root)
        assert code == 0, name
        assert _site_lines(lines) == ({} if name == 'moved' else {'rule.a:app/fees.py:late_fee': expected}), name
        code, lines = _check(root, '--all')
        assert code == 0 and set(_site_lines(lines)) == {'rule.a:app/fees.py:late_fee', 'rule.b:web/service.ts:close'}, name


# ---- known entries keep 7.0's resolution, names, texts and severity --------------------------------------------

# One reader for both versions: the known entries resolved on the map against HEAD by the function named on the
# command line (7.0 `known_sites`, 8.0 `catalog_sites`), then `check --static`'s lines of known entries, as JSON.
READ = r'''
import dataclasses, json, os, sys
from contextlib import closing
from pathlib import Path
import flowguard
from flowguard.intent import cache, cli, sources
from flowguard.intent.config import load_config
from flowguard.intent.owners import Change
from flowguard.structure import build


def plain(value):
    if dataclasses.is_dataclass(value):
        return {field.name: plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, (tuple, list)):
        return [plain(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(plain(item) for item in value)
    return value


root, function = Path(sys.argv[1]), sys.argv[2]
cfg = load_config(root)
with closing(build(root, roots=cfg.roots)) as graph:
    entries, issues = getattr(sources, function)(graph, sources.catalog(cfg).known.values(), Change(cfg, graph, 'HEAD'))
sys.stdout = open(os.devnull, 'w', encoding='utf-8')
code = cli.main(['--root', str(root), 'check', '--static'])
sys.stdout = sys.__stdout__
[static] = [report for report in cache.read_runs(cfg) if report['scope'] == cache.STATIC]
lines = [line for line in static['lines'] if line['name'].startswith(('known', 'known-entry:'))]
print(json.dumps(dict(version=flowguard.__version__, package=os.path.dirname(os.path.abspath(flowguard.__file__)),
                      entries=plain(entries), issues=plain(issues), code=code, lines=lines)))
'''
KNOWN_7_0 = '''
[known.valid]
sites = ["app/fees.py:Order.accept", "app/fees.py:GRACE_DAYS", "app/fees.py:Order.status", "web/service.ts:holder.open", "web/service.ts:LIMIT", "prisma/schema.prisma:Entry.hours", "db/setup.sql:shops"]
why = "every kind a site names"
act = "fix"
fix = "keep them"

[known.renamed]
sites = ["app/fees.py:late_fee"]
why = "renamed in place"
act = "leave"

[known.gone]
sites = ["docs/fees.md", "web/service.ts:close", "app/fees.py:GRACE_DAYS"]
why = "a removed document"
act = "ask"
ask = "Keep the document?"

[known.member]
sites = ["web/service.ts:open"]
why = "a member without its holder"
act = "leave"

[known.missing]
sites = ["app/nothing.py:f", "app/fees.py:Order"]
why = "no such file, and a class"
act = "leave"
'''


@pytest.fixture(scope='module')
def release_7_0(tmp_path_factory):
    """The `flowguard` package of the 7.0.0 release commit, unpacked."""
    target = tmp_path_factory.mktemp('release-7.0')
    with tarfile.open(fileobj=io.BytesIO(_git(ROOT, 'archive', '--format=tar', RELEASE_7_0, 'flowguard'))) as archive:
        archive.extractall(target, filter='data')
    return target


def _read(package, project, function):
    """READ run on `project` by the `flowguard` package in the folder `package`, in a child interpreter: `-I -S` keep
    the installed (editable) FlowGuard out, and the site folders give both packages the same dependencies."""
    paths = [str(package), *site.getsitepackages()]
    boot = f'import sys; sys.path[:0] = {paths!r}\n' + READ
    run = subprocess.run([sys.executable, '-I', '-S', '-X', 'utf8', '-c', boot, str(project), function], capture_output=True,
                         text=True, encoding='utf-8', timeout=600)
    assert run.returncode == 0, run.stdout + run.stderr
    found = json.loads(run.stdout)
    assert Path(found['package']).resolve() == (Path(package) / 'flowguard').resolve(), found['package']
    return found


def test_known_site_findings_unchanged_from_7_0(tmp_path, release_7_0):
    """Known entries with valid sites of every kind, a site renamed in place, a removed document beside remaining
    sites, a member without its holder, a missing file and a class: 8.0's `catalog_sites` resolves them, names their
    input findings and words them exactly as 7.0.0's `known_sites`, and `check --static` prints the same lines of them
    with the same exit, each version in its own copy of the project."""
    project = _project(tmp_path / 'project', {}, **{'.flowguard/known.toml': KNOWN_7_0})     # rules.toml holds no rule
    _write(project, {'app/fees.py': FILES['app/fees.py'].replace('def late_fee', 'def late_charge'),
                     'web/service.ts': FILES['web/service.ts'].replace('return 2;', 'return 3;')})
    _git(project, 'rm', '-q', 'docs/fees.md')
    copies = {}
    for name in ('7.0', '8.0'):
        copies[name] = tmp_path / name
        shutil.copytree(project, copies[name], symlinks=True)
    old = _read(release_7_0, copies['7.0'], 'known_sites')
    new = _read(ROOT, copies['8.0'], 'catalog_sites')
    assert old['version'] == '7.0.0'
    assert old['entries'] and [entry['id'] for entry in old['entries']] == ['valid']
    assert sorted(issue['name'] for issue in old['issues']) == [
        'known-entry:known.gone', 'known-entry:known.member', 'known-entry:known.missing', 'known-entry:known.renamed']
    assert 'its code is now late_charge (app/fees.py:5)' in json.dumps(old['issues'])
    assert old['code'] == 1 and sorted((line['kind'], line['name']) for line in old['lines']) == [
        ('known', 'known.valid'), ('red', 'known-entry:known.gone'), ('red', 'known-entry:known.member'),
        ('red', 'known-entry:known.missing'), ('red', 'known-entry:known.renamed')]   # valid: a fix whose file changed
    # 8.0's findings carry `record_touched` (a rule site's before line in the daily block); a known entry's never sets it
    assert [issue.pop('record_touched') for issue in new['issues']] == [False] * len(old['issues'])
    for part in ('entries', 'issues', 'code', 'lines'):
        assert new[part] == old[part], part
