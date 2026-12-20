"""`.flowguard/rules.toml` and `.flowguard/known.toml` (design 4.4): one parser each, fail-closed (an invalid entry is
a red input finding and counts nothing), sites resolved on the map, what a change loosened in them, and `show rules`."""
from contextlib import closing
import io
import subprocess
import sys
import textwrap

import pytest

from flowguard.intent import anchors, cli, owners, signals, sources
from flowguard.intent.config import load_config
from flowguard.intent.signals import deliver
from flowguard.map.requests import store_request
from flowguard.structure import build
from tests.intent_engine.test_catalog_sites import rule_sites
from tests.intent_engine.test_plugin import run as run_pytest


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, text=True, timeout=60).stdout


def _write(root, files):
    for name, text in dict(files).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')


def _commit(root, files=(), message='fixture'):
    _write(root, {'.gitignore': '.flowguard/cache/\n__pycache__/\n', **dict(files)})
    if not (root / '.git').exists():
        _git(root, 'init', '-q', '-b', 'main')
    _git(root, 'add', '.')
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', message)
    return root


RULES = '''
    # The rules in force.
    [rule.three-days]
    text = "A loan lasts at most three days."
    source = 'doc SPEC.md "At most three days."'

    [rule.members]
    text   = "Members pay less."      # the AI's summary
    source = 'R1 "Members pay less than others."'
'''

KNOWN = '''
    [known.scale]
    sites = ["src/fees.py:fee"]
    why = "fee reads two scales"
    act = "ask"
    ask = "Which scale is stored?"

    [known.weeks]
    sites = ["src/fees.py:WEEKS", "src/fees.py:Shop.buy"]
    why = "two week counts"
    act = "leave"
    asked = "2026-11-12"
    fix = "count ISO weeks"
    source = 'doc SPEC.md "At most three days."'
    finding = "same:WEEKS"
'''

PYTHON = '''
    WEEKS = 52


    def fee(days):
        return days * 2


    class Shop:
        def buy(self, n):
            return n
'''


def _project(tmp_path, rules=RULES, known=KNOWN, **files):
    _write(tmp_path, {'SPEC.md': 'At most three days.\n', 'src/fees.py': PYTHON,
                      'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["SPEC.md"]\n', **files})
    if rules is not None:
        _write(tmp_path, {'.flowguard/rules.toml': rules})
    if known is not None:
        _write(tmp_path, {'.flowguard/known.toml': known})
    return load_config(tmp_path)


def test_a_valid_catalog_is_read_in_file_order_with_its_lines(tmp_path):
    found = sources.catalog(_project(tmp_path))
    assert found.issues == [], found.issues
    assert list(found.rules) == ['three-days', 'members']
    assert found.rules['members'] == sources.CatalogRule('members', 'Members pay less.', 'R1 "Members pay less than others."', 6)
    assert list(found.known) == ['scale', 'weeks']
    assert found.known['scale'] == sources.Known('scale', ('src/fees.py:fee',), 'fee reads two scales', 'ask',
                                                 ask='Which scale is stored?', line=1)
    weeks = found.known['weeks']
    assert (weeks.sites, weeks.act, weeks.asked, weeks.fix, weeks.finding, weeks.line) == (
        ('src/fees.py:WEEKS', 'src/fees.py:Shop.buy'), 'leave', '2026-11-12', 'count ISO weeks', 'same:WEEKS', 7)
    assert weeks.source == 'doc SPEC.md "At most three days."'


def _problems(found, name):
    issue = next(issue for issue in found.issues if issue.name == name)
    assert issue.family == 'input' and issue.fresh == frozenset({''}) and len(issue.parts) == 1, issue
    return issue.parts[0][2]


@pytest.mark.parametrize('entry, problem', [
    ('text = "x"\nsource = \'R1 "w"\'\nwhy = "y"\n', 'unknown key why (a rule has text, source and optionally every_task)'),
    ('source = \'R1 "w"\'\n', 'missing text'),
    ('text = "x"\n', 'missing source'),
    ('text = """two\nlines"""\nsource = \'R1 "w"\'\n', 'text is one line of words'),
    ('text = 3\nsource = \'R1 "w"\'\n', 'text is one line of words'),
    ('text = " "\nsource = \'R1 "w"\'\n', 'text is one line of words'),
    ('text = "x"\nsource = \'owner R1: w\'\n', "source 'owner R1: w' is neither R<id> \"exact words\", R<id> picked \"exact words\" nor doc PATH \"exact words\""),
    ('text = "x"\nsource = \'R1 words\'\n', "source 'R1 words' is neither R<id> \"exact words\", R<id> picked \"exact words\" nor doc PATH \"exact words\""),
    # R105-5: a pick without its words between double quotes says where they go.
    ('text = "x"\nsource = "R1 picked \'Keep one version\'"\n', 'source "R1 picked \'Keep one version\'" names a pick: the option\'s words go between double quotes, R1 picked "exact words"'),
    # ... and one whose words are between them names the text after them.
    ('text = "x"\nsource = \'R1 picked "Keep one version" (A)\'\n', 'source \'R1 picked "Keep one version" (A)\' names a pick with text after the closing double quote of its words: \' (A)\''),
    ('text = "x"\nsource = \'rule.other\'\n', "source rule.other cites another catalog entry: quote the owner's words or a document instead"),
    ('text = "x"\nsource = 1\n', 'source is a string R<id> "exact words", R<id> picked "exact words" or doc PATH "exact words", not 1'),
])
def test_every_invalid_rule_entry_is_an_input_finding_and_counts_nothing(tmp_path, entry, problem):
    found = sources.catalog(_project(tmp_path, rules='[rule.x]\n' + entry + '\n[rule.ok]\ntext = "y"\nsource = \'R1 "w"\'\n', known=None))
    assert list(found.rules) == ['ok']
    assert problem in _problems(found, 'rules-entry:rule.x').split('; ')
    issue = next(issue for issue in found.issues if issue.name == 'rules-entry:rule.x')
    # the entry is the line's subject and place, named once: `red: rule.x: missing source -> ...`
    assert issue.parts[0][1] == ('.flowguard/rules.toml:rule.x',) and issue.subject == 'rule.x' and issue.files == {'.flowguard/rules.toml'}
    assert issue.rank == 0 and issue.fresh == {''}    # only the 4.3 lines report it, red in every run: no structure count


@pytest.mark.parametrize('text, name, problem', [
    ('[rule.x\n', 'rules-file:.flowguard/rules.toml', 'not TOML: '),
    ('[rules.x]\ntext = "x"\n', 'rules-file:.flowguard/rules.toml', 'holds only [rule.<id>] tables, not rules'),
    ('rule = "x"\n', 'rules-file:.flowguard/rules.toml', "holds only [rule.<id>] tables, not 'x'"),
    ('[rule]\nx = "y"\n', 'rules-entry:rule.x', "[rule.x] is a table of keys, not 'y'"),
    ('[rule."a b"]\ntext = "x"\nsource = \'R1 "w"\'\n', 'rules-entry:rule.a b', "the id 'a b' is letters, digits, - and _"),
])
def test_a_rules_file_that_is_no_table_of_rule_entries_is_an_input_finding(tmp_path, text, name, problem):
    found = sources.catalog(_project(tmp_path, rules=text, known=None))
    assert found.rules == {} and _problems(found, name).startswith(problem), found.issues


def test_bytes_that_are_not_utf8_are_an_input_finding_too(tmp_path):
    cfg = _project(tmp_path, rules=None, known=None)
    (tmp_path / '.flowguard').mkdir()
    (tmp_path / '.flowguard/known.toml').write_bytes(b'[known.x]\nwhy = "\xff"\n')
    found = sources.catalog(cfg)
    assert found.known == {} and _problems(found, 'known-file:.flowguard/known.toml').startswith('not TOML: ')



def test_the_red_of_an_invalid_entry_or_file_names_it_once(tmp_path, capsys):
    """The entry (or file) is the line's subject; the line does not name it a second time as its place."""
    cfg = _project(tmp_path, rules='rule = 1\n', known=KNOWN + '''
        [known.night-transfer]
        sites = ["src/fees.py:fee"]
        why = "transfers after midnight"
        act = "later"
    ''')
    _commit(tmp_path)
    assert cli.main(['--root', str(tmp_path), 'check', '--static']) == 1
    headline, *daily = capsys.readouterr().out.splitlines()
    assert ': 2 red;' in headline and len(daily) == 2, (headline, daily)
    assert cli.show_last(cfg) == 0
    findings = [line for line in capsys.readouterr().out.splitlines() if line.startswith('red: ')]
    assert findings == [
        'red: .flowguard/rules.toml: holds only [rule.<id>] tables, not 1 '
        '-> move each entry under [rule.<id>] in .flowguard/rules.toml',
        "red: known.night-transfer: act is one of leave, ask, fix, ignore, reviewed, not 'later' "
        '-> correct [known.night-transfer] in .flowguard/known.toml']
    assert daily == [line.replace('.flowguard/', '') for line in findings]

BASE = 'sites = ["src/fees.py:fee"]\nwhy = "w"\nact = "leave"\n'


@pytest.mark.parametrize('entry, problem', [
    ('why = "w"\nact = "leave"\n', 'missing sites'),
    ('sites = ["src/fees.py:fee"]\nact = "leave"\n', 'missing why'),
    ('sites = ["src/fees.py:fee"]\nwhy = "w"\n', 'missing act'),
    (BASE + 'kind = "x"\n', 'unknown key kind (known.toml entries have sites, why, act, ask, asked, fix, source, finding, '
                            'evidence, reviewed_at, fingerprint)'),
    (BASE.replace('["src/fees.py:fee"]', '[]'), 'sites is a non-empty list of path:symbol'),
    (BASE.replace('["src/fees.py:fee"]', '"src/fees.py:fee"'), 'sites is a non-empty list of path:symbol'),
    (BASE.replace('["src/fees.py:fee"]', '[3]'), 'a site is a string path:symbol, not 3'),
    (BASE.replace('src/fees.py:fee', 'fee'), 'site fee is a bare name: write path:symbol, the path relative to the repository'),
    (BASE.replace('src/fees.py:fee', '/src/fees.py:fee'), 'site /src/fees.py:fee needs a repository-relative path before the colon (forward slashes, no ..)'),
    (BASE.replace('src/fees.py:fee', 'src/../fees.py:fee'), 'site src/../fees.py:fee needs a repository-relative path before the colon (forward slashes, no ..)'),
    (BASE.replace('src/fees.py:fee', 'src\\\\fees.py:fee'), 'site src\\fees.py:fee needs a repository-relative path before the colon (forward slashes, no ..)'),
    (BASE.replace('src/fees.py:fee', 'src/fees.py:'), 'site src/fees.py: needs a function, object.method, constant or Model.field after the colon'),
    (BASE.replace('"w"', '" "'), 'why says what the matter is: it is empty'),
    (BASE.replace('"leave"', '"maybe"'), "act is one of leave, ask, fix, ignore, reviewed, not 'maybe'"),
    (BASE.replace('"leave"', '"ask"'), 'act = "ask" needs ask: the question for the owner'),
    (BASE + 'asked = "12.11.2026"\n', "asked is a date written YYYY-MM-DD, not '12.11.2026'"),
    (BASE + 'asked = "2026-02-30"\n', 'asked 2026-02-30 is no calendar date'),
    (BASE + 'ask = 3\n', 'ask is a string, not 3'),
    (BASE + 'finding = "pairs:A>B"\n', 'finding pairs:A>B names no finding FlowGuard reports (pair:, values:, same:, ...)'),
    (BASE.replace('"leave"', '"ignore"'), 'act = "ignore" is only for a finding of an automatic structure check'),
    (BASE.replace('"leave"', '"ignore"') + 'finding = "pair:A>B"\n', 'act = "ignore" is only for a finding of an automatic structure check'),
    (BASE.replace('"leave"', '"ignore"') + 'finding = "same:WEEKS"\n', 'act = "ignore" is only for a finding of an automatic structure check'),
    (BASE + 'evidence = "looked at code"\n', 'evidence, reviewed_at and fingerprint belong only to act = "reviewed"'),
    (BASE.replace('"leave"', '"reviewed"') + 'finding = "same:WEEKS"\n',
     'act = "reviewed" needs an exact structural finding with complete review evidence'),
    (BASE.replace('"leave"', '"reviewed"') + 'finding = "copies:fee"\nevidence = "review"\nreviewed_at = "2026-02-30T00:00:00Z"\n',
     'reviewed_at needs a UTC timestamp written YYYY-MM-DDTHH:MM:SSZ'),
    (BASE + "source = 'assumed: x'\n", "source 'assumed: x' is neither R<id> \"exact words\", R<id> picked \"exact words\" nor doc PATH \"exact words\""),
    (BASE + 'source = "R1 picked \'Keep one version\'"\n', 'source "R1 picked \'Keep one version\'" names a pick: the option\'s words go between double quotes, R1 picked "exact words"'),
    # A valid site beside an invalid one does not make the entry count.
    (BASE.replace('["src/fees.py:fee"]', '["src/fees.py:fee", "fee"]'), 'site fee is a bare name: write path:symbol, the path relative to the repository'),
])
def test_every_invalid_known_entry_is_an_input_finding_and_counts_nothing(tmp_path, entry, problem):
    found = sources.catalog(_project(tmp_path, rules=None, known='[known.x]\n' + entry + '\n[known.ok]\n' + BASE))
    assert list(found.known) == ['ok'], found
    problems = _problems(found, 'known-entry:known.x').split('; ')
    assert any(item.startswith(problem) for item in problems), problems



def test_a_missing_known_site_is_refused_when_the_map_can_check_its_history(tmp_path):
    entry = BASE.replace('src/fees.py:fee', 'src/gone.py:fee')
    cfg = _project(tmp_path, rules=None, known='[known.x]\n' + entry + '\n[known.ok]\n' + BASE)
    found = sources.catalog(cfg)
    with closing(build(tmp_path)) as graph:
        known, issues = sources.catalog_sites(graph, found.known.values())
    assert [entry.id for entry in known] == ['ok']
    assert len(issues) == 1 and issues[0].name == 'known-entry:known.x'
    assert 'site src/gone.py:fee: src/gone.py is not a file of this repository' in issues[0].parts[0][2]


def test_an_ignore_entry_of_a_structure_finding_is_valid(tmp_path):
    entry = BASE.replace('"leave"', '"ignore"') + 'finding = "delete:Order"\n'
    found = sources.catalog(_project(tmp_path, rules=None, known='[known.x]\n' + entry))
    assert found.issues == [] and found.known['x'].act == 'ignore'


SITES = {
    'src/fees.py': PYTHON,
    'src/orders.py': '''
        class Order:
            status: str = 'new'


        def pay(order: Order):
            order.status = 'paid'
    ''',
    'web/a.ts': '''
        export const GRACE_DAYS = 14;
        export function overdue(days: number) { return days > GRACE_DAYS; }
        export const service = {
          update(x: number) { return x + 1; },
        };
        export class Repo {
          save(x: number) { return x; }
        }
    ''',
    'web/store.ts': '''
        import { PrismaClient } from '@prisma/client';
        const prisma = new PrismaClient();
        export async function setValue(id: string, value: number) {
          return prisma.entry.update({ where: { id }, data: { value } });
        }
    ''',
    'prisma/schema.prisma': '''
        datasource db {
          provider = "postgresql"
          url      = env("DATABASE_URL")
        }
        model Entry {
          id    String @id
          value Float
        }
    ''',
    'package.json': '{"name": "web", "dependencies": {"@prisma/client": "5.0.0"}}\n',
    'README.md': 'Not code.\n',
}


def _resolved(tmp_path, sites, files=SITES):
    cfg = _project(tmp_path, rules=None, known='[known.x]\nsites = ' + repr(list(sites)).replace("'", '"')
                   + '\nwhy = "w"\nact = "leave"\n', **files)
    found = sources.catalog(cfg)
    assert found.issues == [], found.issues
    with closing(build(tmp_path, workers=1)) as graph:
        return sources.catalog_sites(graph, found.known.values())


@pytest.mark.parametrize('site, node', [
    ('src/fees.py:fee', 'src.fees:fee'),                         # a Python function
    ('src/fees.py:Shop.buy', 'src.fees:Shop.buy'),               # a Python method
    ('src/fees.py:WEEKS', 'src.fees:WEEKS'),                     # a Python constant
    ('web/a.ts:overdue', 'typescript/web/a.ts:overdue'),         # a TS function
    ('web/a.ts:Repo.save', 'typescript/web/a.ts:Repo.save'),     # a TS class method
    ('web/a.ts:service.update', 'typescript/web/a.ts:update'),   # a TS object's method (holder.method)
    ('web/a.ts:GRACE_DAYS', 'typescript/web/a.ts:GRACE_DAYS'),   # a TS constant
])
def test_a_site_resolves_to_its_one_declaration(tmp_path, site, node):
    resolved, issues = _resolved(tmp_path, [site])
    assert issues == [] and [(entry.nodes, entry.files) for entry in resolved] == [(frozenset({node}), frozenset())], resolved


def test_a_model_field_site_resolves_to_its_writers_and_its_schema_file(tmp_path):
    resolved, issues = _resolved(tmp_path, ['prisma/schema.prisma:Entry.value'])
    assert issues == [] and [(entry.nodes, entry.files) for entry in resolved] == [
        (frozenset({'typescript/web/store.ts:setValue'}), frozenset({'prisma/schema.prisma'}))], resolved


def test_a_python_class_field_site_resolves_to_its_writers_and_the_file_of_its_class(tmp_path):
    resolved, issues = _resolved(tmp_path, ['src/orders.py:Order.status'])
    assert issues == [] and [(entry.nodes, entry.files) for entry in resolved] == [
        (frozenset({'src.orders:Order', 'src.orders:pay'}), frozenset({'src/orders.py'}))], (resolved, issues)


@pytest.mark.parametrize('site, problem', [
    ('src/orders.py:Order.gone', 'site src/orders.py:Order.gone names nothing'),      # no write binds the field
    ('src/fees.py:Order.status', 'site src/fees.py:Order.status names nothing'),      # its class is in another file
    ('src/fees.py:missing', 'site src/fees.py:missing names nothing in src/fees.py: name one function, object.method, constant or Model.field of that file'),
    ('src/fees.py:Shop', 'site src/fees.py:Shop names nothing in src/fees.py'),               # a class is no site
    ('web/a.ts:update', 'site web/a.ts:update names nothing in web/a.ts'),                    # the holder belongs to it
    ('prisma/schema.prisma:Entry', 'site prisma/schema.prisma:Entry names nothing'),          # a model alone is no site
    ('prisma/schema.prisma:Entry.gone', 'site prisma/schema.prisma:Entry.gone names nothing'),
    ('README.md:intro', 'site README.md:intro: the map reads no README.md (excluded, or no source or schema file)'),
])
def test_a_site_that_names_no_single_declaration_is_an_input_finding(tmp_path, site, problem):
    resolved, issues = _resolved(tmp_path, ['src/fees.py:fee', site])
    assert resolved == [] and [issue.name for issue in issues] == ['known-entry:known.x'], issues
    assert issues[0].parts[0][2].startswith(problem), issues[0].parts


# Planning Tool (5.0 gate): a site on a .sql file raised KeyError 'models' in known add, in check --static and in an
# about marker. Its prisma/constraints.sql holds its CHECKs only in comments; azure-sql-setup.sql creates the tables
# in T-SQL with a CHECK on fte_share and adds one to a table another file creates.
SQL_SITES = {
    'prisma/schema.prisma': '''
        datasource db {
          provider = "postgresql"
          url      = env("DATABASE_URL")
        }
        model Assignment {
          id       String  @id
          fteShare Decimal @map("fte_share")
          status   String
          @@map("assignments")
        }
    ''',
    'prisma/constraints.sql': '''
        -- 6. assignments: FTE share must be between 0 and 2
        -- CHECK (fte_share >= 0.0000 AND fte_share <= 2.0000)
        /*
        ALTER TABLE assignments ADD CONSTRAINT chk_assignment_fte_range CHECK (fte_share >= 0.0000 AND fte_share <= 2.0000);
        */
    ''',
    'prisma/azure-sql-setup.sql': '''
        CREATE TABLE [dbo].[assignments] (
            [id]        NVARCHAR(36) NOT NULL,
            [fte_share] DECIMAL(6,4) NOT NULL,
            CONSTRAINT [chk_assignment_fte_range] CHECK ([fte_share] >= 0.0000 AND [fte_share] <= 2.0000)
        );
        GO
        ALTER TABLE lending_assignments ADD CONSTRAINT chk_lending_fte_range CHECK (fte_share >= 0.0000 AND fte_share <= 1.0000);
    ''',
    'web/assign.ts': '''
        import { PrismaClient } from '@prisma/client';
        const prisma = new PrismaClient();
        export async function setShare(id: string, fteShare: number) {
          return prisma.assignment.update({ where: { id }, data: { fteShare } });
        }
    ''',
    'package.json': '{"name": "web", "dependencies": {"@prisma/client": "5.0.0"}}\n',
}


@pytest.mark.parametrize('site, nodes', [
    ('prisma/azure-sql-setup.sql:assignments.fte_share', {'typescript/web/assign.ts:setShare'}),
    ('prisma/azure-sql-setup.sql:Assignment.fteShare', {'typescript/web/assign.ts:setShare'}),   # the Prisma names
    ('prisma/azure-sql-setup.sql:ASSIGNMENTS.FTE_SHARE', {'typescript/web/assign.ts:setShare'}),  # SQL ignores case
    ('prisma/azure-sql-setup.sql:assignments', {'typescript/web/assign.ts:setShare'}),           # a table
    ('prisma/azure-sql-setup.sql:lending_assignments.fte_share', set()),     # an ALTER's CHECK on another file's table
])
def test_a_site_on_a_sql_file_names_a_table_or_column_its_statements_name(tmp_path, site, nodes):
    resolved, issues = _resolved(tmp_path, [site], SQL_SITES)
    assert issues == [] and [(entry.nodes, entry.files) for entry in resolved] == [
        (frozenset(nodes), frozenset({'prisma/azure-sql-setup.sql'}))], (resolved, issues)


@pytest.mark.parametrize('site, problem', [
    ('prisma/constraints.sql:Assignment.fteShare', 'site prisma/constraints.sql:Assignment.fteShare names nothing in '
     'prisma/constraints.sql: name one table or table.column of that file (the map reads no table statement in it)'),
    ('prisma/azure-sql-setup.sql:assignments.gone', 'site prisma/azure-sql-setup.sql:assignments.gone names nothing in '
     'prisma/azure-sql-setup.sql: name one table or table.column of that file'),
    ('prisma/azure-sql-setup.sql:Assignment.status', 'site prisma/azure-sql-setup.sql:Assignment.status names nothing in '
     'prisma/azure-sql-setup.sql: name one table or table.column of that file'),     # a field the file has no column of
])
def test_a_sql_site_that_names_nothing_is_the_usual_input_finding(tmp_path, site, problem):
    resolved, issues = _resolved(tmp_path, [site], SQL_SITES)
    assert resolved == [] and [issue.name for issue in issues] == ['known-entry:known.x'], issues
    assert issues[0].parts[0][2] == problem, issues[0].parts


# Design 4.4: a site's symbol may be a constant, whatever its value. Round 23: Planning Tool's zod schema
# `export const projectRequestCreateSchema = z.object(...)`, `APPLICATION_ROLES = [...]` and `appConfig = {...}`
# named nothing, as the map keeps a node only for a constant of a literal value.
CONSTANTS = {
    'web/c.ts': '''
        import { z } from 'zod';
        import { memo } from 'react';
        export const projectRequestCreateSchema = z.object({ name: z.string() });
        export const APPLICATION_ROLES = ['ADMIN', 'USER'] as const;
        export const appConfig = { port: 3000 };
        export let counter = 0;
        var legacy = 1;
        export const Badge = memo(() => 1);
        var twice = 1;
        var twice = 2;
        export function roles() { return APPLICATION_ROLES; }
    ''',
    'src/settings.py': '''
        defaults = {"grace_days": 3}
        limit = 1
        limit = 2
        if True:
            fallback = [1]
        else:
            fallback = [2]


        def grace():
            return defaults["grace_days"]


        grace = None
    ''',
}


@pytest.mark.parametrize('site', ['web/c.ts:projectRequestCreateSchema', 'web/c.ts:APPLICATION_ROLES', 'web/c.ts:appConfig',
                                  'web/c.ts:counter', 'web/c.ts:legacy', 'web/c.ts:Badge', 'src/settings.py:defaults'])
def test_a_module_level_constant_of_any_value_is_a_site(tmp_path, site):
    resolved, issues = _resolved(tmp_path, [site], CONSTANTS)
    assert issues == [] and [entry.sites for entry in resolved] == [(site,)], issues


@pytest.mark.parametrize('site, problem', [
    ('web/c.ts:twice', 'site web/c.ts:twice names 2 declarations in web/c.ts'),
    ('src/settings.py:limit', 'site src/settings.py:limit names 2 declarations in src/settings.py'),
    ('src/settings.py:fallback', 'site src/settings.py:fallback names 2 declarations in src/settings.py'),
    ('src/settings.py:grace', 'site src/settings.py:grace names 2 declarations in src/settings.py'),   # a def and a value
    ('web/c.ts:z', 'site web/c.ts:z names nothing in web/c.ts'),                       # an import declares no constant
    ('web/c.ts:port', 'site web/c.ts:port names nothing in web/c.ts'),                 # nor does an object's key
    ('src/settings.py:grace_days', 'site src/settings.py:grace_days names nothing in src/settings.py'),
])
def test_a_constant_site_still_names_exactly_one_declaration(tmp_path, site, problem):
    resolved, issues = _resolved(tmp_path, ['src/fees.py:fee', site], {**SITES, **CONSTANTS})
    assert resolved == [] and [issue.name for issue in issues] == ['known-entry:known.x'], issues
    assert issues[0].parts[0][2].startswith(problem), issues[0].parts


def test_a_constant_site_is_touched_when_this_change_edits_its_declaration(tmp_path):
    known = '''
        [known.roles]
        sites = ["web/c.ts:APPLICATION_ROLES"]
        why = "two role lists"
        act = "ask"
        ask = "Which roles exist?"

        [known.grace]
        sites = ["src/settings.py:defaults"]
        why = "grace read on two scales"
        act = "leave"
    '''
    cfg = _project(tmp_path, rules=None, known=known, **CONSTANTS)
    _commit(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    def known_lines(ts, py):
        _write(tmp_path, {'web/c.ts': ts, 'src/settings.py': py})
        with closing(build(tmp_path, workers=1)) as graph:
            found = owners.static_findings(cfg, graph, anchors.collect(graph), base)
        lines, _ = deliver(found.issues, touched_functions=found.touched_functions, touched_files=found.touched_files,
                           known=found.known, ran=found.ran, extra=found.lines)
        return [line.text for line in lines if line.kind == 'known']
    ts, py = CONSTANTS['web/c.ts'], CONSTANTS['src/settings.py']
    # Another declaration of the same files changed: neither entry's site is touched.
    assert known_lines(ts.replace('port: 3000', 'port: 3001'), py.replace('limit = 2', 'limit = 3')) == []
    # Each site's own declaration edited: its entry's line, as for a function site.
    assert known_lines(ts.replace("'USER'", "'GUEST'"), py.replace('"grace_days": 3', '"grace_days": 4')) == [
        'known.roles at web/c.ts:APPLICATION_ROLES: Which roles exist?', 'known.grace at src/settings.py:defaults']


def test_static_findings_carry_the_resolved_entries_input_findings_and_sources_that_do_not_hold(tmp_path):
    cfg = _project(tmp_path, rules=RULES + '''
        [rule.bad]
        text = "x"
    ''', known=KNOWN + '''
        [known.unresolved]
        sites = ["src/fees.py:nothing"]
        why = "w"
        act = "fix"
    ''')
    _commit(tmp_path)
    with closing(build(tmp_path, workers=1)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph))
    assert sorted(entry.id for entry in found.known) == ['scale', 'weeks']
    weeks = next(entry for entry in found.known if entry.id == 'weeks')
    assert weeks.nodes == {'src.fees:WEEKS', 'src.fees:Shop.buy'}
    catalog = {issue.name: issue for issue in found.issues if issue.family in ('input', 'source')}
    # R1 is not stored: its rule cites nothing; the rule without a source and the site that names nothing are input.
    assert set(catalog) == {'rules-entry:rule.bad', 'known-entry:known.unresolved', 'source:rule.members'}, catalog
    members = catalog['source:rule.members']
    assert members.parts == (('', '.flowguard/rules.toml:rule.members', 'R1 is not stored',
                              "store the owner's words with python -m flowguard req add - --id R1"),)
    assert members.subject == 'source rule.members' and members.files == {'.flowguard/rules.toml', '.flowguard/requests/R1.md'}
    # Nothing changed since the baseline commit, so the old source finding is not new: no red line, and before only
    # when the change touches it; the input findings are red in every run (D4).
    assert members.fresh == frozenset()
    lines, _ = deliver([issue for issue in catalog.values()], touched_functions=(), touched_files=())
    assert [(line.kind, line.name) for line in lines] == [('red', 'rules-entry:rule.bad'), ('red', 'known-entry:known.unresolved')]
    lines, _ = deliver([members], touched_functions=(), touched_files={'.flowguard/rules.toml'})
    assert [(line.kind, line.text) for line in lines] == [
        ('before', 'source rule.members at .flowguard/rules.toml:rule.members was broken at task start')], lines


def test_without_a_catalog_file_static_findings_read_nothing_of_it(tmp_path):
    cfg = _project(tmp_path, rules=None, known=None)
    _commit(tmp_path)
    with closing(build(tmp_path, workers=1)) as graph:
        found = sources.findings(cfg, graph, owners.Change(cfg, graph, None))
    assert (found.issues, found.known) == ([], [])


def test_the_static_findings_carry_what_the_change_loosened_in_the_catalog(tmp_path):
    cfg = _project(tmp_path)
    _commit(tmp_path)
    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    _write(tmp_path, {'.flowguard/known.toml': KNOWN.replace('why = "two week counts"', 'why = "one week count"')})
    with closing(build(tmp_path, workers=1)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph), base)
    assert [(line.kind, line.text) for line in found.lines if line.name.startswith('loosened:known')] == [
        ('loosened', 'known.weeks changed (why)')], found.lines
    # Both files deleted: every rule and entry they held is loosened.
    (tmp_path / '.flowguard/rules.toml').unlink()
    (tmp_path / '.flowguard/known.toml').unlink()
    with closing(build(tmp_path, workers=1)) as graph:
        found = owners.static_findings(cfg, graph, anchors.collect(graph), base)
    assert [line.name for line in found.lines if line.kind == 'loosened'] == [
        'loosened:rule.three-days', 'loosened:rule.members', 'loosened:known.scale', 'loosened:known.weeks'], found.lines


def _loosened(cfg, old, new):
    return sources.loosened(old, new, cfg=cfg)


def _lines(cfg, old, new):
    return [(line.kind, line.name, line.text, line.step) for line in _loosened(cfg, old, new)]


@pytest.mark.parametrize('extension', ['py', 'ts', 'js'])
def test_recorded_placement_keeps_the_pointer_in_short_reports(tmp_path, capsys, extension):
    cfg = _project(tmp_path, rules=None, known=None, **({} if extension == 'py' else {
        f'fees.{extension}': 'export function fee(days) { return days * 2; }\n'}))
    _commit(tmp_path)
    first = RULES.split('[rule.members]')[0]
    rules = first + first.replace('three-days', 'another')
    _write(tmp_path, {'.flowguard/rules.toml': rules})
    for kind, verb in [('recorded', 'added'), ('impact', 'text changed')]:
        assert cli.static_check(cfg, base='HEAD') == 0
        report = capsys.readouterr().out
        changes = [line for line in report.splitlines() if line.startswith(kind + ': ')]
        assert len(changes) == 1 and len(changes[0]) <= 200, report
        assert f'rule.three-days {verb}' in changes[0] and 'flowguard: rule three-days' in changes[0], report
        assert 'show --last' in changes[0], report
        assert cli.show_last(cfg, full=True) == 0
        detail = capsys.readouterr().out
        for name in ('three-days', 'another'):
            assert f'flowguard: rule {name} on smallest governed functions' in detail, detail
        assert ('same copy reached by Vitest' in detail) == (extension != 'py'), detail
        if kind == 'recorded':
            _commit(tmp_path, message='keep both rules')
            _write(tmp_path, {'.flowguard/rules.toml': rules.replace('A loan lasts', 'A rental lasts')})


@pytest.mark.parametrize('extension, padding', [('py', 0), ('ts', 0), ('js', 0), ('py', 64)])
@pytest.mark.parametrize('ledger', [True, False])
def test_ledger_placement_keeps_the_rule_name_and_project_language(tmp_path, capsys, extension, padding, ledger):
    spec = 's' * padding + 'SPEC.md'
    cfg = _project(tmp_path, rules=None, known=None, **{
        'pyproject.toml': f'[tool.flowguard]\nauthority_docs = ["{spec}"]\n',
        spec: 'At most three days.\n',
        **({} if extension == 'py' else {f'fees.{extension}': 'export const fee = 2;\n'})})
    if ledger:
        assert cli.ledger(cfg, 'init') == 0
        capsys.readouterr()
    _commit(tmp_path)
    first = RULES.split('[rule.members]')[0].replace('three-days', 'on').replace('SPEC.md', spec)
    _write(tmp_path, {'.flowguard/rules.toml': first})
    assert cli.ledger(cfg, 'check') == 0
    report = capsys.readouterr().out
    record, = [line for line in report.splitlines() if line.startswith('recorded: ')]
    assert 'rule.on added' in record and ' -> flowguard: rule on' in record and len(record) <= 200, record
    assert ('same copy reached by Vitest' in record) == (extension != 'py'), record


def test_what_a_change_loosens_in_the_catalog(tmp_path):
    cfg = _project(tmp_path, known=KNOWN + '''
        [known.gone]
        sites = ["src/fees.py:fee"]
        why = "w"
        act = "fix"
    ''')
    _commit(tmp_path)
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    old = sources.catalog(cfg, head)
    assert _loosened(cfg, old, sources.catalog(cfg)) == []
    step = "name it in your report; loosening an agreement is the owner's decision"
    # Current wording over the same source emits impact. Removing a rule emits loosened.
    _write(tmp_path, {'.flowguard/rules.toml': RULES.replace('Members pay less.', 'Members pay less, always.').replace(
        '[rule.three-days]\n    text = "A loan lasts at most three days."\n    source = \'doc SPEC.md "At most three days."\'\n', '')})
    # Writing asked is no loosening; changing anything else is, and so is removing an entry or adding one that is
    # not a question for the owner.
    _write(tmp_path, {'.flowguard/known.toml': KNOWN.replace('ask = "Which scale is stored?"', 'ask = "Which scale is stored?"\n    asked = "2026-11-13"')
                      .replace('why = "two week counts"', 'why = "two week counts in two files"') + '''
        [known.question]
        sites = ["src/fees.py:fee"]
        why = "w"
        act = "ask"
        ask = "q?"

        [known.deferred]
        sites = ["src/fees.py:fee"]
        why = "w"
        act = "leave"
    '''})
    assert _lines(cfg, old, sources.catalog(cfg)) == [
        ('loosened', 'loosened:rule.three-days', 'rule.three-days removed from .flowguard/rules.toml', step),
        ('impact', 'rules:rule.members', 'rules: rule.members text changed since task start (source R1 unchanged)',
         'flowguard: rule members on smallest governed functions, every_task only for all tasks'),
        ('loosened', 'loosened:known.weeks', 'known.weeks changed (why)', step),
        ('loosened', 'loosened:known.gone', 'known.gone removed from .flowguard/known.toml', step),
        ('loosened', 'loosened:known.deferred', 'known.deferred added with act = "leave"', step)]
    # An entry that is invalid now is an input finding, not a loosening as well.
    _write(tmp_path, {'.flowguard/known.toml': KNOWN.replace('act = "leave"', 'act = "later"')})
    assert _lines(cfg, old, sources.catalog(cfg))[-1:] == [('loosened', 'loosened:known.gone', 'known.gone removed from .flowguard/known.toml', step)]
    _write(tmp_path, {'.flowguard/rules.toml': '[rule.x\n'})
    assert [name for _, name, _, _ in _lines(cfg, old, sources.catalog(cfg))] == ['loosened:known.gone']


def test_a_static_check_compares_the_catalog_with_the_baseline_s_and_without_a_baseline_compares_nothing(tmp_path):
    cfg = _project(tmp_path)
    _commit(tmp_path)
    head = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    (tmp_path / '.flowguard/known.toml').unlink()
    (tmp_path / '.flowguard/rules.toml').unlink()
    with closing(build(tmp_path, workers=1)) as graph:
        moved = sources.catalog_changes(cfg, owners.Change(cfg, graph, head).baseline, graph=graph)
        assert [line.name for line in moved] == ['loosened:rule.three-days', 'loosened:rule.members',
                                                 'loosened:known.scale', 'loosened:known.weeks'], moved
        assert sources.catalog_changes(cfg, owners.Change(cfg, graph, None).baseline, graph=graph) == []


@pytest.mark.parametrize('runner', ['static', 'pytest'])
def test_new_rules_are_recorded_and_new_non_questions_are_loosened(tmp_path, capsys, runner):
    from flowguard.intent.health import REVIEW_VERSION

    cfg = _project(tmp_path, rules=None, known=None, **{
        'tests/test_loan.py': 'def test_loan():\n    assert 1 < 3\n',
    })
    _commit(tmp_path)
    baseline = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    store_request(tmp_path, b'Keep late fees documented.', identifier='R9')
    _write(tmp_path, {'.flowguard/rules.toml': RULES.partition('[rule.members]')[0],
                      '.flowguard/known.toml': KNOWN.partition('[known.weeks]')[0] + f"""
        [known.fees]
        sites = ["src/fees.py:fee"]
        why = "the source is already known"
        finding = "copies:fee"
        act = "reviewed"
        evidence = "the current source was reviewed"
        reviewed_at = "2026-12-07T10:01:02Z"
        fingerprint = "{REVIEW_VERSION}{'a' * 64}"

        [known.legacy]
        sites = ["src/fees.py:fee"]
        why = "the old fee stays for now"
        act = "leave"
    """})
    current = sources.catalog(cfg)
    assert not current.issues, current.issues
    # a new leave entry silences a finding: loosened. A new review of a historical finding is bound to the reviewed
    # source and never waives a red, so it is not a loosening (as in 6.3.0; test_standing_backlog.py keeps the review flow)
    assert [(line.kind, line.name, line.text) for line in sources.catalog_changes(cfg, baseline)] == [
        ('recorded', 'recorded:rule.three-days', 'rule.three-days added (AI summary of SPEC.md; quote verified)'),
        ('loosened', 'loosened:known.legacy', 'known.legacy added with act = "leave"'),
        ('recorded', 'recorded:request.R9', 'request archive entry R9 added'),
    ]
    _commit(tmp_path, message='new recorded agreements')
    if runner == 'pytest':
        result = run_pytest(tmp_path, '--flowguard-base', baseline)
        assert result.returncode == 0 and '1 passed' in result.stdout, result.stdout + result.stderr
        output = result.stdout
    else:
        assert cli.static_check(cfg, base=baseline) == 0
        output = capsys.readouterr().out
    lines = [line for line in output.splitlines() if line.startswith(('loosened: ', 'recorded: '))]
    assert lines == [
        'loosened: known.legacy added with act = "leave" -> ' + signals.LOOSENED_STEP,
        'recorded: rule.three-days added (AI summary of SPEC.md; quote verified) | request archive entry R9 added'
        ' -> flowguard: rule three-days on smallest governed functions, every_task only for all tasks',
    ], output
    assert 'known.fees' not in output, output
    assert cli.show_last(cfg, full=True) == 0
    shown = capsys.readouterr().out
    assert ('recorded: rule.three-days added (AI summary of SPEC.md; quote verified)'
            ' -> flowguard: rule three-days on smallest governed functions, every_task only for all tasks') in shown, shown
    assert 'recorded: request archive entry R9 added' in shown, shown
    assert 'source: doc SPEC.md "At most three days."' in shown, shown
    assert 'loosened: known.legacy added with act = "leave"' in shown, shown
    assert 'known.fees added' not in shown, shown
    assert 'agreement record changes ' in shown, shown


@pytest.mark.parametrize('bad_file', [False, True])
def test_repairing_an_invalid_baseline_catalog_does_not_assert_an_addition(tmp_path, bad_file):
    original = RULES.partition('[rule.members]')[0]
    changed = original + """
        [rule.extension]
        text = "Describe the time window."
        source = 'doc SPEC.md "At most three days."'
    """
    baseline_rules = ('[rule.three-days' if bad_file else original.replace(
        'text = "A loan lasts at most three days."', 'text = 5'))
    baseline_known = KNOWN.partition('[known.weeks]')[0].replace('act = "ask"', 'act = "invalid"')
    cfg = _project(tmp_path, rules=baseline_rules, known=baseline_known)
    _commit(tmp_path)
    baseline = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    _write(tmp_path, {'.flowguard/rules.toml': changed, '.flowguard/known.toml': '''
        [known.scale]
        sites = ["src/fees.py:fee"]
        why = "mention the stored scale"
        act = "leave"

        [known.value]
        sites = ["src/fees.py:fee"]
        why = "check the scale before editing"
        act = "leave"
    '''})
    assert [line.name for line in sources.catalog_changes(cfg, baseline)] == (
        ([] if bad_file else ['recorded:rule.extension']) + ['loosened:known.value'])


def test_compact_show_rules_marks_every_task_and_sites(tmp_path, capsys, rule_sites, monkeypatch):
    rules = RULES.replace('[rule.three-days]', '[rule.three-days]\nevery_task = true')
    rules += '''
        sites = ["src/fees.py:fee", "src/fees.py:Shop.buy", "src/fees.py:fee"]

        [rule.prices]
        every_task = true
        sites = ["src/fees.py:fee"]
        text = "Members pay less than others."
        source = 'R1 "Members pay less than others."'
    '''
    cfg = _project(tmp_path, rules=rules, known=None)
    store_request(tmp_path, b'Members pay less than others.\n', identifier='R1')
    _commit(tmp_path)

    def unexpected(*args, **kwargs):
        pytest.fail('a rule list should not scan tests or read past runs')

    monkeypatch.setattr(cli.cache, 'read', unexpected)
    monkeypatch.setattr(cli.cache, 'read_runs', unexpected)
    assert cli.show(cfg, 'rules') == 0
    assert capsys.readouterr().out.splitlines() == [
        'FlowGuard rules: 3 in .flowguard/rules.toml, 0 known in .flowguard/known.toml, 0 input problems',
        'rule.three-days: [every task] AI summary: A loan lasts at most three days.',
        'rule.members: [2 places] AI summary: Members pay less.',
        'rule.prices: [every task, 1 place] owner R1: "Members pay less than others."',
        'python -m flowguard show rules --full lists sources and checks',
    ]


def test_compact_rules_keep_full_names_and_do_not_cut_or_endorse_quotes(tmp_path, capsys):
    name = 'renewal-' + 'a' * 220
    words = 'Allow ' + 'renewal ' * 35 + 'only on request.'
    cfg = _project(tmp_path, rules=f"""
        [rule.{name}]
        text = "{words}"
        source = 'R2 "{words}"'
        every_task = true

        [rule.missing]
        text = "Always allow renewal."
        source = 'doc SPEC.md "Always allow renewal."'
    """, known=None)
    store_request(tmp_path, words.encode(), identifier='R2')
    _commit(tmp_path)
    assert cli.show(cfg, 'rules') == 0
    _, first, second, _ = capsys.readouterr().out.splitlines()
    assert first == f'rule.{name}: [every task] owner R2 (see --full)'
    assert second == 'rule.missing: its source does not hold (see --full)'
    assert cli.show(cfg, 'rules', full=True) == 0
    full = capsys.readouterr().out
    assert f'text (the owner\'s words, R2): "{words}"' in full
    assert 'does not hold: SPEC.md does not contain "Always allow renewal."' in full


def test_full_keeps_7_0_fields(tmp_path, capsys):
    cfg = _project(tmp_path, known=KNOWN + '''
        [known.unresolved]
        sites = ["src/fees.py:nothing"]
        why = "w"
        act = "fix"
    ''', **{'tests/intent/days.py': '''
        from flowguard.intent import rule


        @rule('DAYS', decides='loan days', fields={'days': int}, source='rule.three-days')
        def DAYS(days):
            return days <= 3
    '''})
    store_request(tmp_path, b'Members pay less than others.\n', identifier='R1')
    _commit(tmp_path)
    assert cli.show(cfg, 'rules', full=True) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        'FlowGuard rules: 2 in .flowguard/rules.toml, 3 known in .flowguard/known.toml, 1 input problems',
        'rule.three-days:',
        '    summary (AI wording; the source quote below is from SPEC.md): A loan lasts at most three days.',
        '    source: doc SPEC.md: "At most three days." (sentence found in SPEC.md)',
        '    cited by tests/intent/days.py:5 DAYS',
        '      last run: no result recorded',
        'rule.members:',
        "    summary (AI wording; only the source quote below is the owner's): Members pay less.",
        '    source: owner R1: "Members pay less than others." (quote found in R1)',
        '    original: Git first commit',
        '    no direct intent citation found (ordinary tests may still cover it)',
        'known.scale: act ask, not asked yet',
        '    why: fee reads two scales',
        '    ask: Which scale is stored?',
        '    site src/fees.py:fee',
        'known.weeks: act leave',
        '    why: two week counts',
        '    fix: count ISO weeks',
        '    site src/fees.py:WEEKS',
        '    site src/fees.py:Shop.buy',
        '    finding same:WEEKS: no run recorded',
        '    source: doc SPEC.md "At most three days." (sentence found in SPEC.md)',
        'known.unresolved: act fix',
        '    why: w',
        '    site src/fees.py:nothing (see the input problem below)',
        'input known-entry:known.unresolved: .flowguard/known.toml:known.unresolved site src/fees.py:nothing names nothing in '
        'src/fees.py: name one function, object.method, constant or Model.field of that file -> correct the sites of '
        '[known.unresolved] in .flowguard/known.toml'], lines
    assert cli.show(cfg, 'rules') == 1
    compact = capsys.readouterr().out.splitlines()
    assert compact[0] == lines[0] and compact[4:] == lines[lines.index('known.scale: act ask, not asked yet'):]
    assert cli.show(cfg, 'rule.three-days') == 0
    assert capsys.readouterr().out.splitlines() == lines[1:6]
    assert cli.show(cfg, 'known.weeks') == 0
    start = lines.index('known.weeks: act leave')
    assert capsys.readouterr().out.splitlines() == lines[start:start + 7]
    (tmp_path / 'SPEC.md').write_text('At most four days.\n', encoding='utf-8')
    assert cli.show(cfg, 'rule.three-days') == 0
    assert capsys.readouterr().out.splitlines()[2] == (
        '    source: doc SPEC.md "At most three days." (does not hold: SPEC.md does not contain "At most three days." '
        '-> quote the document exactly)')


def test_show_of_an_entry_names_the_problem_of_its_file(tmp_path, capsys):
    cfg = _project(tmp_path, rules='[rule.three-days]\ntext = "x"\nsource = \'unclosed\n')
    assert cli.show(cfg, 'rule.three-days') == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and lines[0].startswith('input rules-file:.flowguard/rules.toml: .flowguard/rules.toml '
                                                   'not TOML: '), lines
    # The other file's problem is not this entry's.
    assert cli.show(cfg, 'known.scale') == 0 and 'rules-file' not in capsys.readouterr().out


def test_catalog_quotes_citations_rows_and_actual_pytest_result(tmp_path, capsys):
    rules = '''
        [rule.window]
        text = "Allow requests within three days."
        source = 'R1 "三天内"'
        [rule.uncited]
        text = "Count calendar days from creation."
        source = 'R1 "三天内"'
    '''
    cfg = _project(tmp_path, rules=rules, known=None)
    store_request(tmp_path, '订单最多三天内可以接受。'.encode(), identifier='R1')
    _commit(tmp_path)
    assert cli.show(cfg, 'rules', full=True) == 0
    uncited = capsys.readouterr().out
    assert uncited.count('(quote found in R1)') == 2, uncited
    assert uncited.count('no direct intent citation found (ordinary tests may still cover it)') == 2, uncited
    assert uncited.count("summary (AI wording; only the source quote below is the owner's):") == 2, uncited
    assert 'your summary' not in uncited

    _commit(tmp_path, {
        'window.py': '''
            # flowguard: same WINDOW(days: int) -> allowed: bool
            def available(days: int) -> bool:
                return days <= 3
        ''',
    })
    _commit(tmp_path, {
        'tests/intent/window.py': '''
            from flowguard.intent import rule, row

            @rule('WINDOW', decides='availability', source='rule.window', fields={'days': int}, anchor='WINDOW')
            def WINDOW(days):
                return days <= 3

            WINDOW.rows(
                row(days=0, expect=True, why='same day'),
                row(days=1, expect=True, why='next day'),
                row(days=2, expect=True, why='two days'),
                row(days=3, expect=True, why='last day'),
                row(days=4, expect=False, why='after window'),
                row(days=5, expect=False, why='late'),
            )
        ''',
        'tests/test_flowguard_intent.py': cli.SENTINEL,
        'tests/test_window.py': 'def test_valid():\n    from window import available\n    assert available(3)\n',
    })
    assert cli.show(cfg, 'rule.window') == 0
    text = capsys.readouterr().out
    assert 'cited by tests/intent/window.py:4 WINDOW' in text and 'last run: no result recorded' in text, text
    assert 'rows: days=0, days=1, days=2 (+3)' in text, text
    for query in ('rule.window', 'WINDOW'):
        assert cli.show(cfg, query, full=True) == 0
        text = capsys.readouterr().out
        assert 'rows: days=0, days=1, days=2, days=3, days=4, days=5' in text, text

    result = run_pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert cli.show(cfg, 'rule.window') == 0
    shown = capsys.readouterr().out
    assert 'last run: held on ' in shown and ' cells' in shown, shown
    result = run_pytest(tmp_path, 'tests/test_window.py')
    assert result.returncode == 0, result.stdout + result.stderr
    assert cli.show(cfg, 'rule.window') == 0
    shown = capsys.readouterr().out
    assert 'not run since ' in shown and 'last run: held' not in shown, shown

    # The ordinary test still accepts the last valid day while the code now also accepts the first invalid day.
    result = run_pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    code = (tmp_path / 'window.py').read_text()
    _write(tmp_path, {'window.py': code.replace('<= 3', '<= 4')})
    for name in ('WINDOW', 'rule.window', 'rules'):
        assert cli.show(cfg, name, full=True) == 0
        text = capsys.readouterr().out
        assert 'cached results are stale or unverified -> run check' in text and 'last run: held' not in text, text
    result = run_pytest(tmp_path)
    assert result.returncode == 1 and 'red: rule WINDOW: days=4' in result.stdout, result.stdout + result.stderr
    assert cli.show(cfg, 'rule.window') == 0
    assert 'last run: failed' in capsys.readouterr().out


@pytest.mark.parametrize('together', [True, False])
@pytest.mark.parametrize('unresolved', [False, True])
def test_catalog_checks_inputs_before_reporting_independence_or_success(tmp_path, capsys, together, unresolved):
    # The same files, with or without an earlier independent source (#44).
    from tests.intent_engine.fixtures.reference_projects import PROJECTS
    files = PROJECTS['intent']['files'].copy()
    if unresolved:
        files['app/orders.py'] += '\n\ndef read_data(path):\n    with open(path) as f:\n        return f.read()\n'
    if not together:
        declaration = files.pop('tests/intent/window.py')
        _commit(tmp_path, files)
        files = {'tests/intent/window.py': declaration}
    _commit(tmp_path, files)
    cfg = load_config(tmp_path)
    result = run_pytest(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    for query in ('rule.window', 'rules'):
        assert cli.show(cfg, query, full=True) == 0
        shown = capsys.readouterr().out
        assert ('inputs unverified' in shown) == unresolved and 'run check' not in shown, shown
        assert ('independent confirmation pending' in shown) == together, shown
        if together:
            assert 'checks ran' in shown and 'rerunning alone' in shown, shown
        if together or unresolved:
            assert 'held on' not in shown and 'passed' not in shown, shown
        else:
            assert 'last run: held on 5 cells' in shown, shown
    if unresolved:
        assert cli.show(cfg, 'WINDOW') == 0
        shown = capsys.readouterr().out
        assert 'unverified call open in app/orders.py' in shown and 'run check' not in shown, shown

    _write(tmp_path, {'policy.txt': 'At most four days.\n'})
    assert cli.show(cfg, 'rule.window') == 0
    shown = capsys.readouterr().out
    assert 'inputs changed' in shown and 'pending' not in shown and 'held on' not in shown, shown


def test_catalog_counts_uncompared_items_and_keeps_missing_or_failed_checks_distinct(tmp_path, capsys, monkeypatch):
    # One shared reason is still two distinct comparisons. Preserve each detail (#44).
    cfg = _project(tmp_path, known=None, **{'tests/intent/days.py': """
        from flowguard.intent import rule
        @rule('DAYS', decides='duration', source='rule.three-days', fields={'days': int})
        def DAYS(days):
            return days <= 3
    """})
    _commit(tmp_path)
    data = cli.cache.read(cfg)
    data['attempt'] = dict(stamp=1)
    contract = dict(complete=True, verdict='grey', homes=['app:days'])
    decision = dict(kind='rules', cells=5, verdict='ok', stamp=1, own_contract=contract, provisional=True)
    reason = 'uses unavailable binding ValidationError -> strengthen or split the lower contract'
    prefix = 'tests/intent/days.py::DAYS'
    items = {prefix + '[rules]': decision}
    data['results']['DAYS'] = dict(items=items)
    for kind in ('cells', 'rows'):
        items[prefix + f'[app.days:{kind}]'] = dict(kind=kind, stamp=1, verdict='grey', grey=[reason])
    monkeypatch.setattr(cli.cache, 'read', lambda cfg: data)

    def view():
        assert cli.show(cfg, 'rule.three-days') == 0
        shown = capsys.readouterr().out
        assert 'held on' not in shown and 'passed' not in shown and 'pending' not in shown, shown
        return shown

    shown = view()
    assert '2 not compared' in shown and shown.count('uses unavailable binding ValidationError') == 1, shown
    assert shown.count('show DAYS') == 1 and 'run check' not in shown and 'split the lower contract' not in shown, shown
    assert cli.show(cfg, 'DAYS') == 0
    assert capsys.readouterr().out.count(reason) == 2
    contract['verdict'] = 'ok'
    cells = items[prefix + '[app.days:cells]']
    cells.update(verdict='red', red=['wrong result'], grey=[])
    assert 'last run: failed' in view()
    cells.update(verdict='ok', red=[])
    rows = items[prefix + '[app.days:rows]']
    rows.update(verdict='ok', grey=[])
    decision['before'] = ['citation already missing in SPEC.md']
    assert 'citation already missing in SPEC.md' in view()
    del decision['before']
    contract['complete'] = False
    assert 'incomplete' in view()
    contract['complete'] = True
    rows['stamp'] = 0
    assert 'missing' in view()
    del items[prefix + '[app.days:rows]']
    assert 'missing' in view()
    del items[prefix + '[rules]']
    assert 'missing rule result' in view()


def test_rule_view_reads_literal_positional_sources_and_limits_claims_about_dynamic_ones(tmp_path, capsys):
    cfg = _project(tmp_path, known=None, **{'tests/intent/days.py': '''
        from flowguard.intent import rule
        @rule('DAYS', 'duration', 'rule.three-days', {'days': int})
        def DAYS(days):
            return days <= 3
        source = 'rule.members'
        @rule('MEMBER', decides='price', source=source, fields={'cost': int})
        def MEMBER(cost):
            return cost < 5
        @rule('MORE', *(), 'rule.members', 'rule.three-days', {'days': int})
        def MORE(days):
            return days <= 3
    '''})
    assert cli.show(cfg, 'rule.three-days') == 0
    assert 'cited by tests/intent/days.py:3 DAYS' in capsys.readouterr().out
    assert cli.show(cfg, 'rule.members') == 0
    member = capsys.readouterr().out
    assert 'no direct intent citation found' in member and ' MORE' not in member, member


def test_rule_view_reads_all_sources_once_and_checks_only_current_successes(tmp_path, capsys, monkeypatch):
    cfg = _project(tmp_path, known=None)
    for n in range(1, 4):
        store_request(tmp_path, f'Members pay less than others. {n}'.encode(), identifier=f'R{n}')
    _commit(tmp_path)
    declaration = dict(id='FEE', kind='rule', file='fee.py', line=1, source='rule.members')
    result = dict(kind='rules', cells=2, verdict='ok', stamp=1, own_contract=dict(complete=True, verdict='ok'))
    items = {'fee.py::FEE[rules]': result}
    data = dict(summary=dict(errors=[], rules={'FEE': declaration}), attempt=dict(stamp=1),
                results={'FEE': dict(items=items)}, deps={})
    monkeypatch.setattr(cli.cache, 'read', lambda cfg: data)
    reads, builds, archives = [], [], []
    shared = sources.shared_archive
    monkeypatch.setattr(sources, 'shared_archive', lambda root: archives.append(root) or shared(root))
    real_read, real_build = sources.request_states, cli.build
    monkeypatch.setattr(sources, 'request_states', lambda root, ids: reads.append(list(ids)) or real_read(root, ids))
    monkeypatch.setattr(cli, 'build', lambda *a, **kw: builds.append(1) or real_build(*a, **kw))
    result['contract_failure'] = dict(message='inconsistent')
    assert cli.show(cfg, 'rule.members') == 0
    assert 'last run: failed' in capsys.readouterr().out and not builds
    del result['contract_failure']
    del items['fee.py::FEE[rules]']
    items['fee.py::FEE[app.price:cells]'] = dict(kind='cells', verdict='ok', stamp=1)
    assert cli.show(cfg, 'rule.members') == 0
    assert 'last run: unverified' in capsys.readouterr().out and not builds
    items['fee.py::FEE[rules]'] = result
    assert cli.show(cfg, 'rule.members') == 0
    assert 'stale or unverified' in capsys.readouterr().out and not builds
    data['deps']['FEE'] = dict(dependencies={'authority:R2': 'old', 'authority:R3': 'old'}, reasons=[])
    data['attempt']['stamp'] = 2
    assert cli.show(cfg, 'rule.members') == 0
    assert 'not run since' in capsys.readouterr().out and not builds
    data['attempt']['stamp'] = 1
    reads.clear()
    archives.clear()
    monkeypatch.setattr(sources, '_ARCHIVES', {})
    assert cli.show(cfg, 'rule.members') == 0
    assert 'stale or unverified' in capsys.readouterr().out
    assert len(builds) == 1 and len(reads) == 1 and set(reads[0]) == {'R1', 'R2', 'R3'}, reads
    assert len(archives) == 1


def test_rule_view_separates_unreadable_checks_from_uncited_rules(tmp_path, capsys):
    cfg = _project(tmp_path, known=None, rules=RULES.replace('[rule.three-days]', '[rule.three-days]\nevery_task = true'))
    _commit(tmp_path, {'tests/intent/days.py': 'def broken('})
    assert cli.show(cfg, 'rules') == 0
    assert 'every task' in capsys.readouterr().out
    for query in ['rules', 'rule.three-days']:
        assert cli.show(cfg, query, full=True) == 1
        lines = capsys.readouterr().out
        assert 'scope: every task' in lines
        assert lines.count('red load tests/intent/days.py') == 1 and 'incomplete' in lines
        assert 'no direct intent citation found' not in lines
    _write(tmp_path, {'tests/intent/days.py': '# No declaration.\n'})
    assert cli.show(cfg, 'rule.three-days') == 0
    assert 'no direct intent citation found (ordinary tests may still cover it)' in capsys.readouterr().out


def test_short_plain_request_receipt_says_its_offer_is_not_archived(tmp_path, capsys, monkeypatch):
    _commit(tmp_path)
    for identifier, text in [('R37', '同意'), ('R38', 'Use the same calculation whenever the window is checked.')]:
        raw = text.encode()
        with io.TextIOWrapper(io.BytesIO(raw), encoding='utf-8') as stdin:
            monkeypatch.setattr(sys, 'stdin', stdin)
            assert cli.main(['--root', str(tmp_path), 'req', 'add', '-', '--id', identifier]) == 0
        receipt = capsys.readouterr().out
        hint = (f'{identifier} holds 6 bytes; without --offer the archive does not keep the options it answers '
                '(req add REPLY --offer FILE --picked TEXT stores them)')
        if identifier == 'R37':
            assert hint in receipt, receipt
        else:
            assert 'without --offer' not in receipt, receipt
        assert (tmp_path / f'.flowguard/requests/{identifier}.md').read_bytes() == raw


RECORD_FLAG = '''
    # flowguard: writers Record.flag Record.set_flag
    class Record:
        flag: bool
        def set_flag(self):
            self.flag = False

    def reset(record: Record):
        record.flag = True
'''

KNOWN_FLAG = '''
    [known.reset]
    sites = ["src/fees.py:reset"]
    why = "Resetting a flag writes it directly."
    act = "leave"
    finding = "writer:Record.flag"
'''


@pytest.mark.parametrize(('act', 'finding', 'can_resolve'), [
    ('leave', 'writer:Record.flag', True),
    ('ask', 'writer:Record.flag', False),
    ('leave', '', False),
])
def test_removing_a_known_entry_depends_on_actual_coverage_and_its_act(tmp_path, capsys, act, finding, can_resolve):
    known = KNOWN_FLAG.replace('act = "leave"', f'act = "{act}"')
    if act == 'ask':
        known += '\nask = "Who decides when to reset?"\n'
    if not finding:
        known = known.replace('finding = "writer:Record.flag"', '')
    cfg = _project(tmp_path, rules=None, known=known, **{'src/fees.py': RECORD_FLAG})
    _commit(tmp_path)
    assert cli.screen(cfg, new_task=True) == 0
    capsys.readouterr()
    policy = tmp_path / 'src/fees.py'
    broken = policy.read_text()
    fixed = broken.replace('record.flag = True', 'record.set_flag()')
    policy.write_text(fixed)
    if finding:
        assert cli.static_check(cfg) == 0
        assert 'known fixed?: known.reset: writer:Record.flag no longer found' in capsys.readouterr().out
    (tmp_path / '.flowguard/known.toml').write_text('')

    base = _git(tmp_path, 'rev-parse', 'HEAD').strip()
    for keep_change in (False, True):
        if keep_change:
            _commit(tmp_path, message='keep the adjustment')
            policy.write_text(fixed + '\n# Other documentation\n')
        assert cli.static_check(cfg) == 0
        text = capsys.readouterr().out
        assert ('resolved: known.reset removed; writer:Record.flag is no longer found' in text) == can_resolve, text
        assert ('loosened: known.reset removed' in text) is not can_resolve, text
        if can_resolve:
            with closing(build(tmp_path, workers=1)) as graph:
                pending = sources.catalog_changes(cfg, owners.Change(cfg, graph, base).baseline, graph=graph)
            limited, _ = signals.deliver([], touched_functions=(), touched_files=(), extra=pending)
            assert [line.kind for line in limited] == ['loosened']

    if finding:
        policy.write_text(broken)
        assert cli.static_check(cfg, everything=True) == 0
        text = capsys.readouterr().out
        assert 'loosened: known.reset removed' in text and 'resolved:' not in text, text
        assert 'before: writer' in text, text


def test_existing_known_finding_is_listed_only_when_the_run_lists_it(tmp_path, capsys):
    cfg = _project(tmp_path, rules=None, known=KNOWN_FLAG, **{'src/fees.py': RECORD_FLAG})
    _commit(tmp_path)
    assert cli.static_check(cfg) == 0
    capsys.readouterr()
    assert cli.show(cfg, 'known.reset') == 0
    text = capsys.readouterr().out
    assert ('not listed in the last run (an old finding is listed only when the change touches it; '
            'check --static --all lists it)') in text, text
    assert cli.static_check(cfg, everything=True) == 0
    capsys.readouterr()
    assert cli.show(cfg, 'known.reset') == 0
    assert 'finding writer:Record.flag: found in the last run' in capsys.readouterr().out


def test_untouched_known_result_and_changed_catalog_wording_are_explicit(tmp_path, capsys):
    rules = '''
        [rule.flag]
        text = "Use the setter for a flag."
        source = 'R73 "use the setter"'
    '''
    known = KNOWN_FLAG + '''
        [known.preview]
        sites = ["src/fees.py:reset"]
        why = "Review the structural resemblance."
        finding = "copies:flag"
        act = "leave"
        source = 'R73 "use the setter"'
    '''
    cfg = _project(tmp_path, rules=rules, known=known,
                   **{'src/fees.py': RECORD_FLAG.replace('record.flag = True', 'record.set_flag()')})
    store_request(tmp_path, b'Always use the setter for flags.\n', identifier='R73')
    _commit(tmp_path)
    assert cli.static_check(cfg) == 0
    text = capsys.readouterr().out
    headline, fixed = text.splitlines()
    assert '2 known fixed?' in headline and fixed.startswith('known fixed?: known.reset:'), text
    assert fixed.endswith('+1 more: python -m flowguard show --last'), fixed
    assert cli.show_last(cfg) == 0
    text = capsys.readouterr().out
    assert ('known fixed?: known.reset: writer:Record.flag no longer found; this change touches none of its sites '
            '-> whether it still applies is yours to judge; known.reset can then be removed') in text, text
    for view in (lambda: cli.screen(cfg), lambda: cli.show(cfg, 'src/fees.py:reset')):
        assert view() == 0
        assert 'left as it is; not found in the last run' in capsys.readouterr().out
    assert cli.show(cfg, 'known.reset') == 0
    assert 'finding writer:Record.flag: not found in the last run (known fixed?)' in capsys.readouterr().out
    _write(tmp_path, {'.flowguard/rules.toml': rules.replace('Use the setter for a flag.', 'Use its setter to write the flag.'),
                      '.flowguard/known.toml': known.replace('finding = "copies:flag"\n        act = "leave"',
                                                            'finding = "copies:flag"\n        act = "ignore"')})
    assert cli.static_check(cfg) == 0
    brief = capsys.readouterr().out
    assert len([line for line in brief.splitlines() if line.startswith('loosened: ')]) == 1, brief
    assert 'loosened: known.preview changed' in brief and 'known.reset' in brief, brief
    assert "loosening an agreement is the owner's decision" in brief, brief
    assert cli.show_last(cfg) == 0
    shown = capsys.readouterr().out
    assert 'impact: rules: rule.flag text changed since task start (source R73 unchanged)' in shown, shown
    assert 'act: leave -> ignore' in shown and 'finding: copies:flag' in shown and 'quote verified' in shown, shown
    _write(tmp_path, {'.flowguard/rules.toml': rules.replace('use the setter', 'for flags')})
    assert cli.static_check(cfg) == 0
    brief = capsys.readouterr().out
    loosened = [line for line in brief.splitlines() if line.startswith('loosened: ')]
    assert loosened == [
        f'loosened: rule.flag changed source -> {signals.LOOSENED_STEP}',
        f'loosened: known.preview changed (act) -> {signals.LOOSENED_STEP}',
    ], brief
    assert cli.show_last(cfg) == 0
    shown = capsys.readouterr().out
    assert 'loosened: rule.flag changed source' in shown and 'rules: rule.flag text changed' not in shown, shown


# Shaped like Planning Tool's open matters (its known.toml of 2026-11-15): TS services and utils, a Prisma schema, two
# copies of the ISO week count marked `same`, an intent rule anchored on them that cites a rules.toml rule. As there,
# percent-scale names CapacityCalendarEntry.value only in its why, three entries quote the requirements document as
# their source and no site names it, iso-weeks' why is longer than a brief line, and two services each have an
# `update` method (employeeService.update a known site, centralEmployeeService.update not).
CAPACITY = {
    'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/requirements.md"]\n',
    'docs/requirements.md': ('Weekly capacity view aggregated by calendar weeks (KW 1-53).\nA working day has 8 hours.\n'
                             'Capacity unit toggle (hours 0-8 / percent 0-1).\nApproves/rejects project requests.\n'),
    'docs/requests.md': '# Project requests\n\nApproves/rejects project requests.\n',
    'backend/prisma/schema.prisma': '''
        model ProjectRequest {
          id               String  @id
          status           String
          decisionMetadata String?
          @@map("project_requests")
        }

        model CapacityCalendarEntry {
          id    String @id
          unit  String
          value Float
          @@map("capacity_calendar_entries")
        }
    ''',
    'backend/src/utils/capacity-conversion.ts': '''
        export const DAILY_BASELINE_HOURS = 8;

        export function convertPercentToHours(value: number): number {
          return value * DAILY_BASELINE_HOURS;
        }
    ''',
    'backend/src/utils/calendar-iso.ts': '''
        // flowguard: same ISO_WEEKS_IN_YEAR
        export function getIsoWeekCountInYear(year: number): number {
          const day = new Date(Date.UTC(year, 11, 31)).getUTCDay();
          return day === 4 || day === 5 ? 53 : 52;
        }
    ''',
    'backend/src/services/capacity.service.ts': '''
        import { prisma } from '../lib/prisma';
        import { convertPercentToHours } from '../utils/capacity-conversion';

        export const capacityService = {
          async updateCalendarEntry(entryId: string, value: number) {
            const hours = convertPercentToHours(value) / 8;
            return prisma.capacityCalendarEntry.update({ where: { id: entryId }, data: { value: hours } });
          },
        };
    ''',
    'frontend/src/utils/weeks.ts': '''
        // flowguard: same ISO_WEEKS_IN_YEAR
        export function getIsoWeeksInYear(year: number): number {
          const day = new Date(Date.UTC(year, 11, 28)).getUTCDay();
          return day === 4 ? 53 : 52;
        }
    ''',
    'backend/src/services/employee.service.ts': '''
        import { prisma } from '../lib/prisma';

        export const employeeService = {
          async findAll() {
            return prisma.$queryRawUnsafe('SELECT * FROM employees');
          },
          async update(id: string, name: string) {
            return prisma.employee.update({ where: { id }, data: { name } });
          },
        };
    ''',
    'backend/src/services/central-employee.service.ts': '''
        export const centralEmployeeService = {
          async update(id: string, name: string) {
            return { id, name };
          },
        };
    ''',
    'backend/src/services/employee-utilization.service.ts': '''
        export async function updateAssignmentPsp(employeeId: string) {
          return employeeId;
        }
    ''',
    'tests/intent/iso_weeks.py': '''
        from flowguard.intent import rule


        @rule('ISO_WEEKS', decides='iso weeks in a year', fields={'year': int}, anchor='ISO_WEEKS_IN_YEAR',
              source='rule.iso-weeks')
        def ISO_WEEKS(year):
            """A year has 53 ISO weeks when its 28 December falls in week 53."""
            return None
    ''',
    '.flowguard/rules.toml': '''
        [rule.iso-weeks]
        text = "Weekly capacity is aggregated by calendar weeks KW 1 to 53."
        source = 'doc docs/requirements.md "Weekly capacity view aggregated by calendar weeks (KW 1-53)."'

        [rule.hours]
        text = "A working day has 8 hours."
        source = 'doc docs/requirements.md "A working day has 8 hours."'
    ''',
    '.flowguard/known.toml': '''
        [known.hours-constants]
        sites = ["backend/src/utils/capacity-conversion.ts:DAILY_BASELINE_HOURS",
                 "backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry"]
        why   = "8 hours a day is written in the conversion and again in the capacity service"
        act   = "fix"
        fix   = "Read the daily hours from DAILY_BASELINE_HOURS"

        [known.percent-scale]
        sites  = ["backend/src/utils/capacity-conversion.ts:convertPercentToHours",
                  "backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry"]
        why    = "CapacityCalendarEntry.value of PERCENT rows is read on two scales, 0..1 and 0..100"
        act    = "ask"
        asked  = "2026-11-15"
        ask    = "Which scale does the database store for PERCENT rows, 0..1 or 0..100?"
        source = 'doc docs/requirements.md "Capacity unit toggle (hours 0-8 / percent 0-1)."'

        [known.iso-weeks]
        sites   = ["backend/src/utils/calendar-iso.ts:getIsoWeekCountInYear", "frontend/src/utils/weeks.ts:getIsoWeeksInYear"]
        why     = "The backend copy takes the ISO week of 31 December and returns 1 for 2025; the two frontend copies take 28 December and return 52. Left for the bug-fixing pass (commit 36edc17)"
        act     = "leave"
        source  = 'doc docs/requirements.md "Weekly capacity view aggregated by calendar weeks (KW 1-53)."'
        finding = "same:ISO_WEEKS_IN_YEAR"

        [known.project-requests]
        sites  = ["backend/prisma/schema.prisma:ProjectRequest.status", "docs/requests.md"]
        why    = "No route approves or rejects a project request"
        act    = "ask"
        ask    = "Is the project-request workflow retired, or still to be built?"
        source = 'doc docs/requirements.md "Approves/rejects project requests."'

        [known.raw-sql]
        sites = ["backend/src/services/employee.service.ts:employeeService.findAll"]
        why   = "The constitution allows raw SQL only in migration files; these services run raw SQL"
        act   = "ask"
        asked = "2026-11-15"
        ask   = "Should the constitution allow raw SQL in these services, or should the code move to Prisma queries?"

        [known.renumber-order]
        sites = ["backend/src/services/employee.service.ts:employeeService.update"]
        why   = "employeeService.update hands the employee it loaded before the renumbering to the home-unit change"
        act   = "leave"

        [known.entry-writers]
        sites   = ["backend/prisma/schema.prisma:CapacityCalendarEntry.value"]
        why     = "Each service writes its own rows"
        act     = "ignore"
        finding = "writers:CapacityCalendarEntry.value"
    ''',
}

ASKED = ('known.percent-scale: asked the owner on 2026-11-15, no answer yet: Which scale does the database store for PERCENT '
         'rows, 0..1 or 0..100? (python -m flowguard show known.percent-scale)')
OPEN = ('known.project-requests: open question for the owner: Is the project-request workflow retired, or still to be built? '
        '(python -m flowguard show known.project-requests)')
FIX = ('known.hours-constants: to fix when its code changes: 8 hours a day is written in the conversion and again in the '
       'capacity service (python -m flowguard show known.hours-constants)')
# Cut to the brief's width as Planning Tool's own iso-weeks line is, the place to read it whole kept.
LEAVE = ('known.iso-weeks: left as it is: The backend copy takes the ISO week of 31 December and returns 1 for 2025; the two '
         'frontend copies take 28 December and re... (python -m flowguard show known.iso-weeks)')
IGNORE = 'known.entry-writers: ignored, not reported: Each service writes its own rows (python -m flowguard show known.entry-writers)'
RAW = ('known.raw-sql: asked the owner on 2026-11-15, no answer yet: Should the constitution allow raw SQL in these services, '
       'or should the code move to Prisma quer... (python -m flowguard show known.raw-sql)')
RENUMBER = ('known.renumber-order: left as it is: employeeService.update hands the employee it loaded before the renumbering '
            'to the home-unit change (python -m flowguard show known.renumber-order)')
RULE = 'rule ISO_WEEKS: iso weeks in a year'
CITED = ('rule.iso-weeks (AI summary): Weekly capacity is aggregated by calendar weeks KW 1 to 53. '
         '(python -m flowguard show rule.iso-weeks)')
HOURS = 'rule.hours (AI summary): A working day has 8 hours. (python -m flowguard show rule.hours)'
SAME = 'same ISO_WEEKS_IN_YEAR backend/src/utils/calendar-iso.ts:2'
NOTICE = 'Map: prisma 1/1 parsed; typescript 7/7 parsed; static facts, foreign native-home execution not verified.'


def _shown(tmp_path, capsys, files):
    _commit(tmp_path, files)
    cfg = load_config(tmp_path)

    def shown(query):
        assert cli.show(cfg, query) == 0
        return capsys.readouterr().out.splitlines()
    return cfg, shown


def _through(line, site):
    """A known line as `show` gives it for an entry named only through the last dotted part of `site`."""
    head, _, rest = line.partition(': ')
    return f'{head} (site {site}): {rest}'


def test_show_of_a_name_or_path_begins_with_the_known_entries_and_rules_that_concern_it(tmp_path, capsys):
    # Planning Tool's agent looked names up with show and saw the open questions about them only in the session brief.
    cfg, shown = _shown(tmp_path, capsys, CAPACITY)
    # The facts branch (a function name, an object.method, a Model.field): after the header and the map notice, the
    # entries in the brief's order (questions not asked yet, asked ones, fix, leave, ignore) with the brief's words, then
    # the intent rules whose anchors name it, the rules.toml rules they cite and the flowguard comment that marks it.
    lines = shown('getIsoWeekCountInYear')
    assert lines[:6] == ['show getIsoWeekCountInYear', NOTICE, LEAVE, RULE, CITED, SAME], lines
    # The rule's word-scored line of this branch is not repeated; the uncited rules.toml rule is not listed.
    assert sum(line.startswith('rule ISO_WEEKS') for line in lines) == 1 and not any('rule.hours' in line for line in lines)
    assert shown('convertPercentToHours')[:3] == ['show convertPercentToHours', NOTICE, ASKED]
    assert shown('capacityService.updateCalendarEntry')[:4] == ['show capacityService.updateCalendarEntry', NOTICE, ASKED, FIX]
    assert shown('ProjectRequest.status')[:3] == ['show ProjectRequest.status', NOTICE, OPEN]
    # A known line is cut to the brief's width, with the place to read the whole entry kept (Planning Tool's iso-weeks).
    assert len(LEAVE) == cli.BRIEF_WIDTH and LEAVE.endswith('re... (python -m flowguard show known.iso-weeks)')
    # Planning Tool's percent-scale names CapacityCalendarEntry.value only in its why: the field's own query lists it,
    # after the entry with a site on the field, in either spelling of the field.
    for query in ('CapacityCalendarEntry.value', 'capacity_calendar_entries.value'):
        assert shown(query)[:4] == [f'show {query}', NOTICE, IGNORE, ASKED]
    # The anchor branch, under the header and the map notice every view has (gate-6): the entry whose finding names
    # the agreement, the rule anchored on it; its copies are the anchor lines that follow, not listed again.
    lines = shown('ISO_WEEKS_IN_YEAR')
    assert lines[:5] == ['show ISO_WEEKS_IN_YEAR', NOTICE, LEAVE, RULE, CITED] and lines[5].startswith('anchor ISO_WEEKS_IN_YEAR -> '), lines
    assert SAME not in lines
    # The module branch (a file, a folder, a document), under the same header and map notice (gate-4): every entry with
    # a site there, the rules anchored there and the flowguard comments written there, then the module's own line; a
    # document, which that line calls one, also lists the entries and rules.toml rules that quote it, and puts no about
    # marker for itself. A folder without a file the map reads says so instead of a module view, and lists no word
    # look-alikes (Planning Tool's docs/requirements gave render_collectors.cjs).
    assert shown('docs/requests.md') == ['show docs/requests.md', NOTICE, OPEN, 'document docs/requests.md']
    assert shown('docs/requirements.md') == ['show docs/requirements.md', NOTICE, OPEN, ASKED, LEAVE, CITED, HOURS,
                                             'document docs/requirements.md']
    assert shown('docs') == ['show docs', NOTICE, OPEN, ASKED, LEAVE, CITED, HOURS,
                             'folder docs/: no source file the map reads; 2 Markdown documents']
    assert shown('backend/prisma/schema.prisma')[:5] == ['show backend/prisma/schema.prisma', NOTICE, OPEN, IGNORE,
                                                         'module backend/prisma/schema.prisma: 1 file, 0 functions']
    lines = shown('backend/src/utils/capacity-conversion.ts')
    assert lines[:6] == ['show backend/src/utils/capacity-conversion.ts', NOTICE, ASKED, FIX,
                         'module backend/src/utils/capacity-conversion.ts: 1 file, 1 function',
                         'no registered contract (no about marker names backend/src/utils/capacity-conversion.ts)'], lines
    # A folder with a trailing slash or a leading ./, as a shell completes it, is that folder.
    folder = [NOTICE, ASKED, FIX, LEAVE, RULE, CITED, SAME, 'module backend/src/utils/: 2 files, 2 functions']
    for query in ('backend/src/utils', 'backend/src/utils/', './backend/src/utils/', './backend/src/utils'):
        assert shown(query)[:9] == [f'show {query}', *folder], query
    # The plain node branch: the map's id of the object method its site names, its node view after what concerns it.
    query = 'typescript/backend/src/services/capacity.service.ts:updateCalendarEntry'
    lines = shown(query)
    assert lines[:4] == [f'show {query}', NOTICE, ASKED, FIX] and lines[4].startswith(
        f'{query} backend/src/services/capacity.service.ts:'), lines
    # Nothing concerns these: no known or rule line (project-requests names another field of that model); the map knows
    # no such name and says so.
    assert shown('frobnicateWidgets') == ['show frobnicateWidgets', NOTICE, 'not on the map: no function, class, type, '
                                          'constant, enum, Prisma model or field, or SQL table or column is named '
                                          'frobnicateWidgets (other string literals and resource text are not searched)']
    lines = shown('ProjectRequest.decisionMetadata')
    assert lines[:2] == ['show ProjectRequest.decisionMetadata', NOTICE] and not [
        line for line in lines if line.startswith(('known.', 'rule'))], lines
    # One function gives the brief and show their words: the brief's line is show's without the place to read it.
    assert cli.screen(cfg) == 0
    brief = capsys.readouterr().out.splitlines()
    assert OPEN.removesuffix(' (python -m flowguard show known.project-requests)') in brief, brief


def test_a_known_line_found_through_a_generic_name_says_which_site_and_a_model_or_object_finds_its_members(tmp_path, capsys):
    # On Planning Tool `show status`, `show update` and `show findAll` printed an entry of one of many same-named
    # functions or fields without saying which, while `show ProjectRequest`, `show capacityService` and
    # `show project_requests.status` printed none.
    _, shown = _shown(tmp_path, capsys, CAPACITY)
    renumber = _through(RENUMBER, 'backend/src/services/employee.service.ts:employeeService.update')
    assert shown('update')[:3] == ['show update', NOTICE, renumber]
    assert shown('findAll')[:3] == ['show findAll', NOTICE, _through(RAW, 'backend/src/services/employee.service.ts:employeeService.findAll')]
    site = 'backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry'
    assert shown('updateCalendarEntry')[:4] == ['show updateCalendarEntry', NOTICE, _through(ASKED, site), _through(FIX, site)]
    assert shown('status')[:3] == ['show status', NOTICE, _through(OPEN, 'backend/prisma/schema.prisma:ProjectRequest.status')]
    # The site's words are added to the brief's line, which is cut as the brief cuts it.
    assert len(renumber) == len(RENUMBER) + len(' (site backend/src/services/employee.service.ts:employeeService.update)')
    # The model or object that holds a site, the table.column of a Prisma field, a name in another letter case: as the
    # entry itself.
    for query in ('ProjectRequest', 'projectRequest', 'project_requests', 'project_requests.status'):
        assert shown(query)[:3] == [f'show {query}', NOTICE, OPEN], query
    assert shown('capacityService')[:4] == ['show capacityService', NOTICE, ASKED, FIX]
    assert shown('employeeService')[:4] == ['show employeeService', NOTICE, RAW, RENUMBER]
    assert shown('convertpercenttohours')[:3] == ['show convertpercenttohours', NOTICE, ASKED]
    # A map node is as precise as before: the other service's update is no site of the entry.
    lines = shown('typescript/backend/src/services/employee.service.ts:update')
    assert lines[lines.index(NOTICE) + 1] == RENUMBER, lines
    lines = shown('typescript/backend/src/services/central-employee.service.ts:update')
    assert not [line for line in lines if line.startswith('known.')], lines


def test_show_of_a_site_as_known_toml_writes_it_gives_its_symbol_s_facts(tmp_path, capsys):
    # `show known.<id>` prints sites as path:symbol; passed to show, Planning Tool's site printed the entry and then only
    # word look-alikes, without the field's declaration or the constant's value.
    _, shown = _shown(tmp_path, capsys, CAPACITY)
    query = 'backend/prisma/schema.prisma:ProjectRequest.status'
    assert shown(query)[:4] == [f'show {query}', NOTICE, OPEN, 'declared ProjectRequest.status: String (backend/prisma/schema.prisma:3)']
    query = 'backend/src/utils/capacity-conversion.ts:DAILY_BASELINE_HOURS'
    assert shown(query)[:4] == [f'show {query}', NOTICE, FIX,
                                'const DAILY_BASELINE_HOURS = 8 (backend/src/utils/capacity-conversion.ts:1)']
    # A function or object method site is the map node of that file: its signature, then what concerns the site.
    query = 'backend/src/services/capacity.service.ts:capacityService.updateCalendarEntry'
    lines = shown(query)
    assert lines[:6] == [f'show {query}', NOTICE, ASKED, FIX, f'{query} backend/src/services/capacity.service.ts:5',
                         'async updateCalendarEntry(entryId: string, value: number) '], lines


def test_an_object_method_query_ranks_that_object_s_method_first(tmp_path, capsys):
    # On Planning Tool `show employeeService.update` listed central-employee.service.ts:update and updateAssignmentPsp
    # before employee.service.ts:update, under the known line about employeeService.update.
    _, shown = _shown(tmp_path, capsys, CAPACITY)
    lines = shown('employeeService.update')
    assert lines[:4] == ['show employeeService.update', NOTICE, RENUMBER,
                         'typescript/backend/src/services/employee.service.ts:update backend/src/services/employee.service.ts:7'], lines
    assert shown('EmployeeService.update')[3] == lines[3]
    assert shown('centralEmployeeService.update')[2].startswith('typescript/backend/src/services/central-employee.service.ts:update ')


# Shaped like Planning Tool's flowguard comments (no intent rules, as there): a writers agreement at the top of a
# service file above a constant, a together agreement right above the function it concerns, one inside an object
# literal above its method, and two `same` copies.
AGREEMENTS = {
    'pyproject.toml': '[tool.flowguard]\n',
    'backend/prisma/schema.prisma': '''
        model Project {
          id                String @id
          name              String
          lifecycleStatusId String @map("lifecycle_status_id")
          @@map("projects")
        }

        model Employee {
          id                   String @id
          organizationalUnitId String @map("organizational_unit_id")
          @@map("employees")
        }

        model CentralEmployee {
          id        String  @id
          orgUnitId String? @map("org_unit_id")
          @@map("central_employees")
        }

        model PspElement {
          id             String  @id
          title          String
          parentPspId    String? @map("parent_psp_id")
          hierarchyLevel Int     @map("hierarchy_level")
          @@map("psp_elements")
        }
    ''',
    'backend/src/services/project.service.ts': '''
        import { prisma } from '../lib/prisma';

        // flowguard: writers Project.lifecycleStatusId projectService.create,projectService.update
        const VALID_TRANSITIONS: Record<string, string[]> = {
          PLANNED: ['ACTIVE'],
          ACTIVE: ['FINISHED'],
        };

        export const projectService = {
          async create(name: string, lifecycleStatusId: string) {
            return prisma.project.create({ data: { name, lifecycleStatusId } });
          },
          async update(id: string, lifecycleStatusId: string) {
            if (!VALID_TRANSITIONS[lifecycleStatusId]) throw new Error('invalid transition');
            return prisma.project.update({ where: { id }, data: { lifecycleStatusId } });
          },
        };
    ''',
    'backend/src/services/employee-home-unit.service.ts': '''
        import { prisma } from '../lib/prisma';

        /**
         * Move an employee to another home unit, locally and in Central.
         */
        // flowguard: together CentralEmployee.orgUnitId Employee.organizationalUnitId
        export async function changeEmployeeHomeUnit(employeeId: string, orgUnitId: string) {
          await prisma.centralEmployee.update({ where: { id: employeeId }, data: { orgUnitId } });
          return prisma.employee.update({ where: { id: employeeId }, data: { organizationalUnitId: orgUnitId } });
        }
    ''',
    'backend/src/services/psp-element.service.ts': '''
        import { prisma } from '../lib/prisma';

        export const pspElementService = {
          // flowguard: together PspElement.parentPspId PspElement.hierarchyLevel
          async create(title: string, parentPspId: string, hierarchyLevel: number) {
            return prisma.pspElement.create({ data: { title, parentPspId, hierarchyLevel } });
          },
          async move(id: string, title: string, parentPspId: string, hierarchyLevel: number) {
            return prisma.pspElement.update({ where: { id }, data: { title, parentPspId, hierarchyLevel } });
          },
        };
    ''',
    'backend/src/utils/calendar-iso.ts': CAPACITY['backend/src/utils/calendar-iso.ts'],
    'frontend/src/utils/weeks.ts': CAPACITY['frontend/src/utils/weeks.ts'],
    '.flowguard/known.toml': '''
        [known.renumber-order]
        sites = ["backend/src/services/employee-home-unit.service.ts:changeEmployeeHomeUnit"]
        why   = "The home-unit change gets the employee loaded before the renumbering"
        act   = "leave"
    ''',
}

WRITERS = ('writers Project.lifecycleStatusId projectService.create,projectService.update '
           'backend/src/services/project.service.ts:3')
HOME = ('together CentralEmployee.orgUnitId Employee.organizationalUnitId '
        'backend/src/services/employee-home-unit.service.ts:6')
PSP = 'together PspElement.parentPspId PspElement.hierarchyLevel backend/src/services/psp-element.service.ts:4'
HOME_KNOWN = ('known.renumber-order: left as it is: The home-unit change gets the employee loaded before the renumbering '
              '(python -m flowguard show known.renumber-order)')
AGREED_NOTICE = 'Map: prisma 1/1 parsed; typescript 5/5 parsed; static facts, foreign native-home execution not verified.'


def test_show_lists_the_flowguard_comment_agreements_that_concern_a_function_file_or_field(tmp_path, capsys):
    # Planning Tool has no intent rules and twelve agreements written as flowguard comments; show of projectService.create,
    # of changeEmployeeHomeUnit, of their files and of a together agreement's partner field named none of them.
    _, shown = _shown(tmp_path, capsys, AGREEMENTS)
    # A function: the agreements that name it (a writers function, its last part too) or that sit right above it.
    assert shown('projectService.create')[:3] == ['show projectService.create', AGREED_NOTICE, WRITERS]
    # A function named only through its last part says which function it is, as a known line says its site.
    assert shown('create')[:4] == ['show create', AGREED_NOTICE,
                                   WRITERS + ' (site backend/src/services/project.service.ts:projectService.create)',
                                   PSP + ' (site backend/src/services/psp-element.service.ts:pspElementService.create)']
    lines = shown('typescript/backend/src/services/project.service.ts:create')
    assert lines[lines.index(AGREED_NOTICE) + 1] == WRITERS, lines
    assert shown('changeEmployeeHomeUnit')[:4] == ['show changeEmployeeHomeUnit', AGREED_NOTICE, HOME_KNOWN, HOME]
    assert shown('pspElementService.create')[:3] == ['show pspElementService.create', AGREED_NOTICE, PSP]
    assert PSP not in shown('pspElementService.move')
    assert shown('getIsoWeekCountInYear')[:3] == ['show getIsoWeekCountInYear', AGREED_NOTICE, SAME]
    # A file or folder: the agreements written there.
    assert shown('backend/src/services/project.service.ts')[:4] == [
        'show backend/src/services/project.service.ts', AGREED_NOTICE, WRITERS,
        'module backend/src/services/project.service.ts: 1 file, 2 functions']
    assert shown('backend/src/services/employee-home-unit.service.ts')[:5] == [
        'show backend/src/services/employee-home-unit.service.ts', AGREED_NOTICE, HOME_KNOWN, HOME,
        'module backend/src/services/employee-home-unit.service.ts: 1 file, 1 function']
    assert shown('backend/src/utils/calendar-iso.ts')[:4] == ['show backend/src/utils/calendar-iso.ts', AGREED_NOTICE, SAME,
                                                              'module backend/src/utils/calendar-iso.ts: 1 file, 1 function']
    assert shown('backend/src/services')[:7] == ['show backend/src/services', AGREED_NOTICE, HOME_KNOWN, HOME, WRITERS, PSP,
                                                 'module backend/src/services/: 3 files, 5 functions']
    # A field: every agreement that names it as its field or partner, in either spelling; the anchor view of an
    # agreement's own field lists it once, as before.
    for query in ('Employee.organizationalUnitId', 'employees.organizational_unit_id'):
        assert shown(query)[:3] == [f'show {query}', AGREED_NOTICE, HOME], query
    assert shown('Employee')[:3] == ['show Employee', AGREED_NOTICE, HOME]
    assert shown('CentralEmployee.orgUnitId').count(HOME) == 1
    # A pair an agreement already holds, in either order, is no together candidate of the partner field.
    lines = shown('PspElement.hierarchyLevel')
    assert lines[:3] == ['show PspElement.hierarchyLevel', AGREED_NOTICE, PSP], lines
    candidates = [line for line in lines if line.startswith('together candidate')]
    assert candidates and all('PspElement.parentPspId' not in line for line in candidates), lines
    assert any('PspElement.title is written by 2 of the 2 functions' in line for line in candidates), lines


# Rules named after a constant and agreements with code homes, and a flow (TD1, TD8).
LIMITS = {
    'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/spec.md"]\n',
    'docs/spec.md': 'A share is at most 2.\nA late day costs 2.\nA hire is open or returned.\n',
    'app/__init__.py': '',
    'app/limits.py': '''
        MAX_SHARE = 2


        def share_ok(share):
            return share <= MAX_SHARE
    ''',
    'app/fees.py': '''
        # flowguard: same FEE
        def late_fee(days):
            return 2 * days


        # flowguard: same FEE
        def preview_fee(days):
            return 3 * days
    ''',
    'app/decision.py': '''
        class Hire:
            # flowguard: same HIRE_STATUS(status: status) -> accepted: bool
            def hold(self, status: str) -> bool:
                self.status = status
                return status in ('open', 'returned')
    ''',
    'tests/intent/policies.py': '''
        from flowguard.intent import Node, flow, rule


        @rule('MAX_SHARE', decides='largest share', fields={'share': float}, source='rule.max-share')
        def MAX_SHARE(share):
            return share <= 2


        @rule('FEE', decides='late fee', fields={'days': int}, source='doc docs/spec.md "A late day costs 2."', anchor='FEE')
        def FEE(days):
            return 2 * days


        @rule('HIRE_STATUS', decides='hire status', fields={'status': str},
              source='doc docs/spec.md "A hire is open or returned."', anchor='HIRE_STATUS')
        def HIRE_STATUS(status):
            return status in ('open', 'returned')


        flow('INVOICE', source='assumed: an invoice charges the late fee', nodes=[Node('fee', 'FEE', phase='return')],
             edges=[])
    ''',
    '.flowguard/rules.toml': '''
        [rule.max-share]
        text = "A share is at most 2."
        source = 'doc docs/spec.md "A share is at most 2."'
    ''',
    '.flowguard/known.toml': '''
        [known.share-limit]
        sites = ["app/limits.py:MAX_SHARE"]
        why   = "The frontend allows 2.5"
        act   = "ask"
        ask   = "Is the largest share 2 or 2.5?"

        [known.fee-copies]
        sites   = ["app/fees.py:late_fee", "app/fees.py:preview_fee"]
        why     = "The preview charges 3 per late day, the invoice 2"
        act     = "ask"
        ask     = "Which daily late fee is right, 2 or 3?"
        finding = "same:FEE"

        [known.preview-share]
        sites = ["app/fees.py:preview_fee"]
        why   = "The preview rounds the share before it compares it with MAX_SHARE"
        act   = "leave"

        [known.invoice-order]
        sites   = ["app/fees.py:late_fee"]
        why     = "The invoice flow reads the fee before the discount"
        act     = "leave"
        finding = "flow:INVOICE"
    ''',
}

SHARE = 'known.share-limit: open question for the owner: Is the largest share 2 or 2.5? (python -m flowguard show known.share-limit)'
FEE_COPIES = ('known.fee-copies: open question for the owner: Which daily late fee is right, 2 or 3? '
        '(python -m flowguard show known.fee-copies)')
PREVIEW = ('known.preview-share: left as it is: The preview rounds the share before it compares it with MAX_SHARE '
           '(python -m flowguard show known.preview-share)')
INVOICE = ('known.invoice-order: left as it is: The invoice flow reads the fee before the discount '
           '(python -m flowguard show known.invoice-order)')
HIRE_STATUS = 'rule HIRE_STATUS: hire status'


def test_a_rule_or_flow_view_and_a_python_rule_home_begin_with_what_concerns_them(tmp_path, capsys):
    # A rule named after the constant or the agreement it decides took the RULE branch, which printed no known line.
    _, shown = _shown(tmp_path, capsys, LIMITS)
    # The entry with a site on the constant, then the one whose why names it; the rule's own line is its header.
    lines = shown('MAX_SHARE')
    assert lines[:3] == ['RULE MAX_SHARE: largest share', SHARE, PREVIEW] and lines[3] == 'source: rule.max-share', lines
    # The entry whose finding names the agreement and the flow anchored on it; the copies are the view's anchor lines,
    # not listed again.
    lines = shown('FEE')
    assert lines[:3] == ['RULE FEE: late fee', FEE_COPIES, 'rule INVOICE: flow'] and not [
        line for line in lines if line.startswith('same FEE')], lines
    assert shown('late_fee')[:6] == ['show late_fee', FEE_COPIES, INVOICE, 'rule FEE: late fee', 'rule INVOICE: flow',
                                     'same FEE app/fees.py:2']
    # A flow's view begins after its header with the entries of its anchor and the one whose finding names it, its own
    # line left out.
    lines = shown('INVOICE')
    assert lines[:5] == ['FLOW INVOICE', FEE_COPIES, INVOICE, 'source: assumed: an invoice charges the late fee',
                         'tests/intent/policies.py:20'] and lines[5].startswith('anchor FEE -> ') and \
        'rule INVOICE: flow' not in lines, lines
    # A Python method's exact home view lists its rule once. The module and folder views carry the same rule and site.
    lines = shown('app.decision:Hire.hold')
    assert lines[:2] == ['show app.decision:Hire.hold', HIRE_STATUS] and lines.count(HIRE_STATUS) == 1, lines
    assert shown('app/decision.py')[:4] == ['show app/decision.py', HIRE_STATUS, 'same HIRE_STATUS app/decision.py:3',
                                           'module app/decision.py: 1 file, 1 function']
    for query in ('app', 'app/', './app'):
        assert shown(query)[:12] == [f'show {query}', SHARE, FEE_COPIES, PREVIEW, INVOICE,
                                     'rule FEE: late fee', HIRE_STATUS, 'rule INVOICE: flow', 'same HIRE_STATUS app/decision.py:3',
                                     'same FEE app/fees.py:2', 'same FEE app/fees.py:7', 'module app/: 4 files, 4 functions'], query
    # A file at the repository's root is a PATH query too.
    (tmp_path / 'fees.py').write_text('# flowguard: same FEE\ndef old_fee(days):\n    return 2 * days\n', encoding='utf-8')
    assert shown('fees.py')[:5] == ['show fees.py', 'rule FEE: late fee', 'rule INVOICE: flow', 'same FEE fees.py:2',
                                    'module fees.py: 1 file, 1 function']


def test_a_why_or_ask_names_only_what_the_production_code_declares_in_that_case(tmp_path, capsys):
    # Planning Tool's tests declare SAP, EMPLOYEE_ID and ROUTE: `show SAP` listed the renumbering entry (its why says
    # "awaits the SAP renumbering"), `show EMPLOYEE_ID` the unique-key entry ("employee_id") and `show ROUTE` the
    # project-request entry ("No route approves"), each first, without saying it came from the text.
    known = CAPACITY['.flowguard/known.toml'].replace(
        'why   = "employeeService.update hands the employee it loaded before the renumbering to the home-unit change"',
        'why   = "employeeService.update awaits the SAP renumbering and then hands the employee it loaded before the '
        'renumbering to the home-unit change"') + '''
        [known.member-key]
        sites = ["backend/src/services/employee-utilization.service.ts:updateAssignmentPsp"]
        why   = "The unique key of project_members (project_id, employee_id, role) does not include status"
        act   = "leave"
    '''
    files = dict(CAPACITY, **{'.flowguard/known.toml': known, 'backend/tests/unit/report.test.ts': (
        "const SAP = 'S-1';\nconst EMPLOYEE_ID = 'e-1';\nconst ROUTE = '/api/x';\n\n"
        "test('report', () => {\n  expect([SAP, EMPLOYEE_ID, ROUTE]).toHaveLength(3);\n});\n")})
    _, shown = _shown(tmp_path, capsys, files)
    for query in ('SAP', 'EMPLOYEE_ID', 'ROUTE'):
        lines = shown(query)
        assert lines[0] == f'show {query}' and not [line for line in lines if line.startswith('known.')], lines
    # A constant the production code declares is matched as it is spelled, and only so.
    _commit(tmp_path, {'backend/src/config/keys.ts': "export const SAP = 'SAP';\nexport const EMPLOYEE_ID = 'employee_id';\n"})
    lines = shown('SAP')
    assert lines[2].startswith('known.renumber-order: left as it is: employeeService.update awaits the SAP renumbering'), lines
    for query in ('EMPLOYEE_ID', 'sap', 'ROUTE'):
        assert not [line for line in shown(query) if line.startswith('known.')], query


def test_show_of_a_field_site_as_known_toml_writes_it_lists_what_the_field_s_own_query_lists(tmp_path, capsys):
    # On Planning Tool `show backend/prisma/schema.prisma:PspElement.hierarchyLevel` printed the field's facts without
    # the together agreement on it, and `show backend/prisma/schema.prisma:CapacityCalendarEntry.value` no percent-scale
    # line, while `show PspElement.hierarchyLevel` and `show CapacityCalendarEntry.value` printed them.
    _, shown = _shown(tmp_path, capsys, AGREEMENTS)
    for field, agreement in (('PspElement.hierarchyLevel', PSP), ('Employee.organizationalUnitId', HOME)):
        query = f'backend/prisma/schema.prisma:{field}'
        lines = shown(query)
        assert lines[:3] == [f'show {query}', AGREED_NOTICE, agreement], lines
        assert lines[3].startswith(f'declared {field}: '), lines
    # The pair the agreement holds is no candidate here either.
    lines = shown('backend/prisma/schema.prisma:PspElement.hierarchyLevel')
    assert not [line for line in lines if line.startswith('together candidate') and 'PspElement.parentPspId' in line], lines
    _, shown = _shown(tmp_path / 'capacity', capsys, CAPACITY)
    query = 'backend/prisma/schema.prisma:CapacityCalendarEntry.value'
    assert shown(query)[:4] == [f'show {query}', NOTICE, IGNORE, ASKED]


# Planning Tool's `together Project.leaderId ProjectMember.*` sits right above assignProjectManager; projectService.create
# sets a project's leader without a membership, and pspElementService.move changes the parent but not the level.
MEMBERS = dict(AGREEMENTS, **{
    'backend/prisma/schema.prisma': AGREEMENTS['backend/prisma/schema.prisma'].replace(
        '          lifecycleStatusId String @map("lifecycle_status_id")\n',
        '          lifecycleStatusId String @map("lifecycle_status_id")\n          leaderId          String? @map("leader_id")\n')
    + '''
        model ProjectMember {
          id         String @id
          projectId  String @map("project_id")
          employeeId String @map("employee_id")
          role       String
          @@map("project_members")
        }
    ''',
    'backend/src/services/project.service.ts': AGREEMENTS['backend/src/services/project.service.ts'].replace(
        'async create(name: string, lifecycleStatusId: string) {\n            return prisma.project.create({ data: { name, lifecycleStatusId } });',
        'async create(name: string, lifecycleStatusId: string, leaderId: string) {\n'
        '            return prisma.project.create({ data: { name, lifecycleStatusId, leaderId } });'),
    'backend/src/services/project-member.service.ts': '''
        import { prisma } from '../lib/prisma';

        // flowguard: together Project.leaderId ProjectMember.*
        export async function assignProjectManager(projectId: string, employeeId: string) {
          await prisma.project.update({ where: { id: projectId }, data: { leaderId: employeeId } });
          return prisma.projectMember.create({ data: { projectId, employeeId, role: 'PM' } });
        }
    ''',
    'backend/src/services/psp-element.service.ts': AGREEMENTS['backend/src/services/psp-element.service.ts'].replace(
        'data: { title, parentPspId, hierarchyLevel } });\n          },\n        };',
        'data: { title, parentPspId } });\n          },\n        };'),
})
LEADER = 'together Project.leaderId ProjectMember.* backend/src/services/project-member.service.ts:3'
MEMBERS_NOTICE = AGREED_NOTICE.replace('typescript 5/5', 'typescript 6/6')


def test_an_agreement_on_every_field_of_a_model_concerns_its_table_and_columns_too(tmp_path, capsys):
    # On Planning Tool `show ProjectMember` listed the together line; `show project_members` and
    # `show project_members.employee_id` printed none.
    _, shown = _shown(tmp_path, capsys, MEMBERS)
    for query in ('ProjectMember', 'ProjectMember.employeeId', 'project_members', 'project_members.employee_id',
                  'projects.leader_id'):
        assert shown(query)[1:3] == [MEMBERS_NOTICE, LEADER], query
    assert LEADER not in shown('Employee.organizationalUnitId')


def test_show_of_a_function_or_file_lists_the_last_run_s_lines_placed_there(tmp_path, capsys):
    # On Planning Tool the block called together Project.leaderId at projectService.create and together
    # PspElement.parentPspId at move broken at task start; `show projectService.create`, its map node and `show move`
    # did not say so.
    cfg, shown = _shown(tmp_path, capsys, MEMBERS)
    node = 'typescript/backend/src/services/project.service.ts:create'
    assert not [line for line in shown(node) if '(last run)' in line]          # no run recorded yet
    assert cli.static_check(cfg, everything=True) == 0
    block = capsys.readouterr().out.splitlines()
    leader = ('before (last run): together Project.leaderId at backend/src/services/project.service.ts:create was broken '
              'at task start -> also write ProjectMember in create')
    move = ('before (last run): together PspElement.parentPspId at backend/src/services/psp-element.service.ts:move was '
            'broken at task start -> also write PspElement.hierarchyLevel in move')
    assert any(line.strip().startswith('pair:Project.leaderId>ProjectMember.*') for line in block), block
    current = shown('pair:Project.leaderId>ProjectMember.*')
    assert current[0] == 'pair:Project.leaderId>ProjectMember.*: current structural finding', current
    assert any('backend/src/services/project.service.ts:create' in row for row in current), current
    # After the agreements, one line each with its kind: the node, the object.method, the bare name and the file.
    lines = shown(node)
    assert lines[lines.index(MEMBERS_NOTICE) + 1:lines.index(MEMBERS_NOTICE) + 3] == [WRITERS, leader], lines
    for query in ('projectService.create', 'backend/src/services/project.service.ts'):
        assert leader in shown(query), query
    lines = shown('move')
    assert lines[:3] == ['show move', MEMBERS_NOTICE, move], lines
    assert leader not in shown('pspElementService.create') and move not in shown('update')
    # A folder lists none: the agreements written there, not every old finding under it.
    assert not [line for line in shown('backend/src/services') if '(last run)' in line]


def test_a_site_query_whose_symbol_names_no_function_there_lists_only_what_is_at_that_file(tmp_path, capsys):
    # K2-0 (2026-11): on Planning Tool `show backend/src/services/absence.service.ts:create` (the method there is
    # absenceService.create) and `show backend/prisma/schema.prisma:create` began with the writers agreement of
    # project.service.ts, the together agreement of psp-element.service.ts and the last run's findings at
    # project.service.ts:create: the bare symbol's matches in other files, none of them at the queried file.
    files = dict(MEMBERS, **{'backend/src/services/absence.service.ts': '''
        import { prisma } from '../lib/prisma';

        export const absenceService = {
          async create(title: string) {
            return prisma.project.findMany({ where: { name: title } });
          },
        };
    '''})
    cfg, shown = _shown(tmp_path, capsys, files)
    notice = MEMBERS_NOTICE.replace('typescript 6/6', 'typescript 7/7')
    assert cli.static_check(cfg, everything=True) == 0
    capsys.readouterr()
    leader = ('before (last run): together Project.leaderId at backend/src/services/project.service.ts:create was broken '
              'at task start -> also write ProjectMember in create')
    for query in ('backend/src/services/absence.service.ts:create', 'backend/prisma/schema.prisma:create'):
        lines = shown(query)
        assert lines[:2] == [f'show {query}', notice], lines
        assert not [line for line in lines if line.startswith(('writers ', 'together ', 'before ', 'known.'))], lines
    # In the file that holds the function, its agreement and its last run's lines are still listed.
    lines = shown('backend/src/services/project.service.ts:create')
    assert lines[2:4] == [WRITERS + ' (site backend/src/services/project.service.ts:projectService.create)', leader], lines
    assert PSP not in '\n'.join(lines)


def test_a_site_query_lists_the_agreements_written_in_its_file_that_name_its_symbol(tmp_path, capsys):
    # Z-0 (2026-11): after K2-0, Planning Tool's `show backend/src/services/project-member.service.ts:Project.leaderId`
    # no longer listed `together Project.leaderId ProjectMember.*` written in that file (nor demand.service.ts's together
    # Demand.projectId line, nor sap-number-renumber.service.ts's), and `show backend/src/utils/calendar-iso.ts:
    # ISO_WEEKS_IN_YEAR` dropped known.iso-weeks and the `same ISO_WEEKS_IN_YEAR` copies whose comment sits there: the
    # file declares neither symbol, so every name written without a file was left out, those of its own comments too.
    _, shown = _shown(tmp_path, capsys, MEMBERS)
    for query, agreement in (('backend/src/services/project-member.service.ts:Project.leaderId', LEADER),
                             ('backend/src/services/project-member.service.ts:ProjectMember.role', LEADER),
                             ('backend/src/services/psp-element.service.ts:PspElement.hierarchyLevel', PSP),
                             ('backend/src/services/employee-home-unit.service.ts:Employee.organizationalUnitId', HOME)):
        lines = shown(query)
        assert lines[:3] == [f'show {query}', MEMBERS_NOTICE, agreement], lines
    # An agreement written in another file is not at this file and symbol (K2-0 holds).
    lines = shown('backend/src/services/project.service.ts:Project.leaderId')
    assert not [line for line in lines if line.startswith(('together ', 'writers '))], lines
    assert PSP not in shown('backend/src/services/psp-element.service.ts:Project.leaderId')
    # A `same NAME` agreement with a copy in the file: each copy's line, the rule anchored on it and the known entry
    # whose finding names it with a site there; the file that holds no copy lists none of them.
    _, shown = _shown(tmp_path / 'capacity', capsys, CAPACITY)
    query = 'backend/src/utils/calendar-iso.ts:ISO_WEEKS_IN_YEAR'
    lines = shown(query)
    assert lines[:7] == [f'show {query}', NOTICE, LEAVE, RULE, CITED, SAME,
                         'same ISO_WEEKS_IN_YEAR frontend/src/utils/weeks.ts:2'], lines
    lines = shown('backend/src/services/capacity.service.ts:ISO_WEEKS_IN_YEAR')
    assert not {LEAVE, RULE, CITED, SAME} & set(lines) and not [line for line in lines if line.startswith('same ')], lines


def test_a_rule_s_view_lists_the_entries_of_its_anchors_and_a_class_lists_its_methods_entries(tmp_path, capsys):
    # A rule whose id differs from its anchor (ISO_WEEKS on ISO_WEEKS_IN_YEAR) listed none of the anchor's entries.
    _, shown = _shown(tmp_path, capsys, CAPACITY)
    lines = shown('ISO_WEEKS')
    assert lines[:3] == ['RULE ISO_WEEKS: iso weeks in a year', NOTICE, LEAVE], lines
    # A Python class's map node lists the entries with a site on its methods.
    files = dict(LIMITS, **{'.flowguard/known.toml': LIMITS['.flowguard/known.toml'] + '''
        [known.hire-hold]
        sites = ["app/decision.py:Hire.hold"]
        why   = "A hold keeps the hire open until it is returned"
        act   = "leave"
    '''})
    _, shown = _shown(tmp_path / 'limits', capsys, files)
    hold = ('known.hire-hold: left as it is: A hold keeps the hire open until it is returned '
            '(python -m flowguard show known.hire-hold)')
    lines = shown('app.decision:Hire')
    assert lines[:2] == ['show app.decision:Hire', hold] and any(     # what concerns it, then its node view (gate-4)
        line.startswith('app.decision:Hire app/decision.py:1') for line in lines[2:]), lines
    assert hold not in shown('app.limits:share_ok')


ROLES = ('known.roles: asked the owner on 2026-11-15, no answer yet: Are the four admin roles of docs/notes/admin_roles.md '
         'planned work, or dropped? (python -m flowguard show known.roles)')


def test_a_document_or_a_path_the_map_does_not_read_says_what_it_is_and_lists_the_entries_naming_it(tmp_path, capsys):
    # On Planning Tool `show docs/notes/admin_roles.md` printed `module docs/notes/admin_roles.md: 1 file, 0 functions`
    # only, although known.roles asks about that document, and `show pyproject.toml` told the agent to put an about
    # marker above the text that is its contract.
    files = dict(CAPACITY, **{
        'docs/notes/admin_roles.md': '# Admin roles\n\nHR Admin, Controlling Admin, Project Planning Admin, Self-Planning.\n',
        'frontend/src/types/permissions.ts': "export const APPLICATION_ROLES = ['SYSTEM_ADMIN', 'MANAGEMENT'] as const;\n",
        'docker-compose.yml': 'services:\n  db:\n    image: postgres\n',
        '.flowguard/known.toml': CAPACITY['.flowguard/known.toml'] + '''
        [known.roles]
        sites = ["frontend/src/types/permissions.ts:APPLICATION_ROLES"]
        why   = "The requirements list the roles R1 to R10; docs/notes/admin_roles.md, added later, names HR Admin, Controlling Admin, Project Planning Admin and Self-Planning, which the code's role lists do not have"
        act   = "ask"
        asked = "2026-11-15"
        ask   = "Are the four admin roles of docs/notes/admin_roles.md planned work, or dropped?"
    '''})
    _, shown = _shown(tmp_path, capsys, files)
    def unmapped(query):            # the view without its Map line
        return [line for line in shown(query) if not line.startswith('Map: ')]
    assert unmapped('docs/notes/admin_roles.md') == ['show docs/notes/admin_roles.md', ROLES, 'document docs/notes/admin_roles.md']
    assert unmapped('docs/notes') == ['show docs/notes', ROLES,
                                      'folder docs/notes/: no source file the map reads; 1 Markdown document']
    assert ROLES not in shown('docs/requests.md')
    for path in ('pyproject.toml', 'docker-compose.yml'):
        assert unmapped(path) == [f'show {path}', f'{path}: no source file the map reads, and no Markdown document'], path
    # The repository's root holds every mapped file, and no about marker can name it.
    lines = shown('.')
    assert lines[0] == 'show .' and any(line.startswith('module ./: ') for line in lines) and ROLES in lines \
        and not [line for line in lines if 'about ./' in line], lines


def test_a_known_entry_s_bare_id_is_that_entry_and_words_find_the_entries_sharing_them(tmp_path, capsys):
    # On Planning Tool `show percent-scale`, `show "percent scale"` and `show "ISO weeks in a year"` printed no known line.
    cfg, shown = _shown(tmp_path, capsys, CAPACITY)
    assert cli.show(cfg, 'known.percent-scale') == 0
    whole = capsys.readouterr().out.splitlines()
    assert shown('percent-scale') == whole and whole[0] == 'known.percent-scale: act ask, asked on 2026-11-15', whole
    # an entry that shares a word is the first word match, after the line that says they only share a word
    phrase = shown('percent scale')
    assert phrase[:2] == ['show percent scale', NOTICE]
    assert not any(line.startswith('not on the map:') for line in phrase)
    assert phrase[2:4] == ['word matches: the 2 lines below only share a word with percent scale', ASKED]
    # After the exact matches: here the intent rule that decides 'iso weeks in a year'.
    lines = shown('ISO weeks in a year')
    assert lines[:3] == ['show ISO weeks in a year', NOTICE, RULE + ' A year has 53 ISO weeks when its '
                         '28 December falls in week 53.'] and lines[3].startswith('word matches: the ') and lines[4] == LEAVE, lines
    # Words that no entry's why or ask holds list none.
    assert not [line for line in shown('widget colour') if line.startswith('known.')]


def test_the_repository_keeps_its_rules_in_force_each_quoting_stored_owner_words(capsys):
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    cfg = load_config(root)
    found = sources.catalog(cfg)
    assert found.issues == [] and list(found.rules) == ['regression-role', 'current-rules', 'efficient-use', 'english-skill',
                                                        'chinese-conversation', 'no-harm', 'report-open-matters',
                                                        'upgrade-consent', 'offered-choice', 'session-finish-error',
                                                        'reviewed-legacy-handler', 'named-suppress',
                                                        'standing-backlog', 'onboarding-risk-preview', 'ai-skill-first',
                                                        'practice-pool', 'close-fixed-issues', 'evidence-before-deference',
                                                        'release-6-4-without-asking', 'unique-value',
                                                        'no-final-confirmation', 'major-when-needed',
                                                        'round-reaches-for-the-best', 'useful-tool-for-ai',
                                                        'hard-to-check-focus', 'plain-words',
                                                        'release-7-1-without-asking', 'narrow-but-irreplaceable',
                                                        'no-timing', 'keep-main', 'simple-architecture']
    assert [found.rules[name].source.partition(' ')[0] for name in found.rules] == [
        'R68', 'R80', 'R75', 'R74', 'R58', 'R85', 'R95', 'R95', 'R105', 'R106', 'R106', 'R106', 'R126', 'R126', 'R129',
        'R20261207-6d65', 'R20261207-6d65', 'R20261207-e7ec', 'R20261207-e7ec', 'R20261207-8ef7',
        'R20261207-6e0e', 'R20261207-6e0e', 'R20261208-0c0a', 'R20261208-447e', 'R20261208-b679',
        'R20261208-bc24', 'R20261208-7736', 'R20261208-50cc', 'R20261209-99a2', 'R110', 'R20261217-6cc8',
    ]
    universal = [rule for rule in found.rules.values() if rule.every_task]
    assert [rule.id for rule in universal] == ['chinese-conversation', 'plain-words', 'no-timing', 'keep-main']
    for rule in universal:
        source = sources.parse(rule.source, strict=True)
        request, = source.rids
        assert source.quote and source.quote.encode('utf-8') in (root / '.flowguard/requests' / f'{request}.md').read_bytes()
    no_harm = found.rules['no-harm'].text
    assert "skip_policy turns a skip or expected failure into a failure" in no_harm
    assert "refuses pytest-xdist with workers before tests run" in no_harm
    for rule in found.rules.values():
        assert rule.text.isascii() and sources.catalog_authority(sources.parse(rule.source, strict=True), cfg, None)[0], rule
    # Never drop a trailing exception or condition just to fit the task brief's width.
    assert cli.show(cfg, 'rules') == 0
    compact = [row for row in capsys.readouterr().out.splitlines() if row.startswith('rule.')]
    assert len(compact) == len(found.rules)
    for row, rule in zip(compact, found.rules.values(), strict=True):
        assert row.startswith(f'rule.{rule.id}: ') and row.endswith(rule.text), row
    assert cli.show(cfg, 'rules', full=True) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == 'FlowGuard rules: 31 in .flowguard/rules.toml, 0 known in .flowguard/known.toml, 0 input problems'
    # the owner's pick of an option the agent offered holds as their pick, never as their words (R105)
    assert sum(line.startswith('rule.') for line in lines) == 31
    assert sum('(quote found in R' in line for line in lines) == 27
    picked = [line for line in lines if line.startswith('    source: owner ') and ' picked: "' in line]
    assert len(picked) == 4, lines
    assert all("(the agent's option, the owner's pick) (quote found in the option " in line and line.endswith(' picked)')
               for line in picked), picked

    # These are navigation links. The test names alone do not show which assertions ran.
    sections = {}
    for line in lines[1:]:
        if line.startswith('rule.'):
            section = sections[line[5:-1]] = []
        elif sections:
            section.append(line.strip())
    assert [key for key, rows in sections.items() if 'scope: every task' in rows] == [r.id for r in universal]
    assert 'site flowguard/intent/plugin.py:finish_verified' in sections['session-finish-error']
    assert ('test link tests/intent_engine/test_session_finish.py::'
            'test_flowguard_s_own_error_at_session_finish_is_one_red_line_after_pytests_summary (name only)'
            in sections['session-finish-error'])
    # The worked handoff must be reachable from the code without a keyword search.
    assert cli.show(cfg, 'flowguard/intent/plugin.py:finish_verified') == 0
    linked = capsys.readouterr().out
    assert 'described by docs/intent-guide.md:' in linked
    assert 'rule.session-finish-error governs this: owner R106 picked:' in linked
    assert 'test link tests/intent_engine/test_session_finish.py::' in linked
    backlog = sections['standing-backlog']
    for name in ('standing_backlog', '_remaining_backlog', '_backlog_words', '_standing_line'):
        assert f'site flowguard/intent/signals.py:{name}' in backlog
    for name in ('fresh_and_warm_checks_count_the_same_standing_backlog',
                 'a_new_red_and_standing_backlog_share_the_same_run',
                 'backlog_stays_absent_in_a_clean_project_and_when_no_ledger_is_installed',
                 'vitest_keeps_one_standing_backlog_when_its_static_test_runs_or_is_filtered'):
        assert f'test link tests/intent_engine/test_standing_backlog.py::test_{name} (name only)' in backlog
    assert ('test link tests/intent_engine/test_signals.py::'
            'test_standing_backlog_counts_the_same_inventory_when_findings_are_shown (name only)' in backlog)


FEES = {
    'fees.py': '''
        # flowguard: same FEE
        def late_fee(days: int) -> int:
            if days <= 3:
                return 0
            return (days - 3) * 2


        # flowguard: same FEE
        def preview_fee(days: int) -> int:
            if days <= 3:
                return 0
            return (days - 3) * 3
    ''',
    'tests/test_fees.py': '''
        from fees import late_fee, preview_fee

        def test_fee():
            assert late_fee(5) == 4
            assert preview_fee(2) == 0
    ''',
    '.flowguard/known.toml': '''
        [known.fee-copies]
        sites   = ["fees.py:late_fee", "fees.py:preview_fee"]
        why     = "The preview charges 3 per late day, the invoice 2"
        act     = "ask"
        ask     = "Which daily late fee is right, 2 or 3?"
        finding = "same:FEE"
    ''',
}


@pytest.mark.parametrize('old, new, static_gap', [
    ('    return (days - 3) * ', '    late = days - 3\n    return late * ', True),  # both copies' code, not their answers
    ('        return 0\n', '        return 0  # on time\n', False),                 # a comment in each copy
])
def test_copies_that_disagreed_at_task_start_are_the_known_entry_s_in_pytest_check_and_check_static_alike(
        tmp_path, old, new, static_gap):
    """All runs retain the old known disagreement. Static lists code edits it cannot compare, while pytest and
    check already compared the copies."""
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest
    from tests.intent_engine._cli_fixture import block
    root = _project(tmp_path / 'p', FEES)
    path = root / 'fees.py'
    path.write_text(path.read_text(encoding='utf-8').replace(old, new), encoding='utf-8')
    # The finding's two copies, then the entry's question (Planning Tool's known line gave neither its touched site nor
    # its question).
    known = ('known: known.fee-copies at fees.py:late_fee, fees.py:preview_fee: Which daily late fee is right, 2 or 3? '
             '-> an open question for the owner, not asked yet')
    for run, (result, _) in (('pytest', _pytest(root, '-q')), ('check', _cli(root, 'check')),
                             ('check --static', _cli(root, 'check', '--static'))):
        shown = block(result)
        assert result.returncode == 0 and ': 0 red, 1 known; ' in shown[0], (run, shown)
        expected = [known]
        if run == 'check --static' and static_gap:
            expected.append('not checked in this run: same FEE (fees.py:10) | same FEE (fees.py:2) '
                            '-> the project tests with the FlowGuard plugin compare them')
        assert shown[1:] == expected, (run, result.stdout)


# An invalid entry and one whose site names nothing: input findings, red in every run (D4).
BROKEN_KNOWN = '''
    [known.bad]
    sites = "x"

    [known.ghost]
    sites = ["src/app.py:nosuch"]
    why = "a site that names nothing"
    act = "leave"
'''
BROKEN_REDS = [
    'red: known.bad: missing why; missing act; sites is a non-empty list of path:symbol -> correct [known.bad] in .flowguard/known.toml',
    'red: known.ghost: site src/app.py:nosuch names nothing in src/app.py: name one function, object.method, constant or '
    'Model.field of that file -> correct the sites of [known.ghost] in .flowguard/known.toml']
PLAIN = {
    'src/__init__.py': '',
    'src/app.py': 'def fee(days):\n    return days * 2\n',
    'tests/test_app.py': 'from src.app import fee\n\n\ndef test_fee():\n    assert fee(1) == 2\n',
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n'
                      'addopts = "-p flowguard.intent.plugin"\n',
    '.gitignore': '.flowguard/cache/\n__pycache__/\n',
    '.flowguard/known.toml': BROKEN_KNOWN,
}
NO_BASELINE = {
    'outside Git': 'no baseline: nothing compared',
    'unborn branch': 'no baseline: nothing compared',
    'recorded start missing': ('since bbbbbbb, not in this repository: nothing compared; fetch the branch containing it '
                               'to keep this comparison, or run python -m flowguard new-task to start at HEAD'),
}


def _without_baseline(root, state):
    """`PLAIN` with no commit to compare with: in no repository, on a branch before its first commit, or with a
    recorded task start this repository lacks; or committed, with no source change since."""
    from flowguard.intent import cache
    _write(root, PLAIN)
    if state != 'outside Git':
        _git(root, 'init', '-q', '-b', 'main')
    if state in ('recorded start missing', 'no source change'):
        _commit(root)
    if state == 'recorded start missing':
        cache._record_baseline(load_config(root), 'b' * 40)
    return root


def _assert_broken_known_reports(root, block):
    from tests.intent_engine._cli_fixture import last

    headline, *reds = block
    assert reds == [BROKEN_REDS[0].replace('.flowguard/known.toml', 'known.toml'),
                    BROKEN_REDS[1].replace('.flowguard/known.toml', 'known.toml')], reds
    receipt = last(root).splitlines()
    starts = [index for index, line in enumerate(receipt) if line.startswith('FlowGuard ') and ' last run: ' in line]
    newest = receipt[starts[0] + 1:starts[1] if len(starts) > 1 else len(receipt)]
    assert headline in newest, newest
    assert [line for line in newest if line.startswith('red: ')] == BROKEN_REDS, newest


@pytest.mark.parametrize('state', list(NO_BASELINE))
def test_check_reports_an_invalid_or_unresolvable_known_entry_without_a_baseline_as_check_static_does(tmp_path, state):
    """With nothing to compare (no baseline), nothing is new, but an entry of known.toml that is invalid or names
    nothing is red in check too, also when it runs no pytest batch (no intent items), as in check --static (D4)."""
    from tests.intent_engine.test_unverified_outcome import _cli
    from tests.intent_engine._cli_fixture import block
    root = _without_baseline(tmp_path / 'p', state)
    for arguments in (('check',), ('check', '--static')):
        result, _ = _cli(root, *arguments)
        shown = block(result)
        assert result.returncode == 1 and shown[0].startswith(f'FlowGuard {signals.version()} ({NO_BASELINE[state]}): 2 red; '), (
            arguments, result.stdout + result.stderr)
        _assert_broken_known_reports(root, shown)


@pytest.mark.parametrize('state', ['no source change', *NO_BASELINE])
def test_pytest_without_a_source_change_reports_a_known_site_that_names_nothing_as_check_does(tmp_path, state):
    """A pytest run whose map checks do not run (no source change, or no baseline) still resolves the known sites on
    the map: an entry whose site names nothing is red, as the invalid entry beside it, in check and check --static
    too (D4)."""
    from tests.intent_engine.test_unverified_outcome import _cli, _pytest
    from tests.intent_engine._cli_fixture import block
    root = _without_baseline(tmp_path / 'p', state)
    for run, command, arguments in (('pytest', _pytest, ('-q',)), ('check', _cli, ('check',)),
                                    ('check --static', _cli, ('check', '--static'))):
        result, _ = command(root, *arguments)
        shown = block(result)
        assert result.returncode == 1 and ': 2 red; ' in shown[0], (run, result.stdout + result.stderr)
        _assert_broken_known_reports(root, shown)


def test_copies_that_agree_again_make_their_known_entry_known_fixed_in_pytest_and_check(tmp_path):
    """A real fix: the change makes the copies the entry names agree. pytest compares them sealed on its recorded
    inputs and check on every input it makes for them (which, not a proof, it says in a not compared line); both find
    them agreeing, so the entry may be fixed: `known fixed?`, never `known`. check --static compares no copies: the
    change touches one of the entry's sites, `known`, naming that site, how many the entry has and its question."""
    from tests.intent_engine.test_unverified_outcome import _cli, _project, _pytest
    from tests.intent_engine._cli_fixture import block, last
    root = _project(tmp_path / 'p', FEES)
    path = root / 'fees.py'
    path.write_text(path.read_text(encoding='utf-8').replace('(days - 3) * 3', '(days - 3) * 2'), encoding='utf-8')
    fixed = ('known fixed?: known.fee-copies: copies of FEE now agree -> the owner has not answered known.fee-copies: if this change '
             'settles it, say so in your report')
    for run, (result, _), expected in (
            ('pytest', _pytest(root, '-q'), [fixed]),
            ('check', _cli(root, 'check'), [fixed, 'not compared: same FEE (fees.py:2) (unverified agreements or checks) '
                                                   '-> run the agreement tests or review these copies'])):
        assert result.returncode == 0 and block(result)[1:] == expected, (run, result.stdout + result.stderr)
    shown = last(root).splitlines()
    unverified = shown.index('not compared: same FEE -> run the agreement tests or review these copies')
    reason = ('    numeric classes are not readable here: compared on 9 representative values (boundaries, halves, '
              'negatives, non-finite); agreement on them is not a proof')
    assert shown[unverified + 2:unverified + 5] == [reason, '    at fees.py:2', '    at fees.py:9'], shown
    result, _ = _cli(root, 'check', '--static')
    assert result.returncode == 0 and block(result)[1:] == [
        'known: known.fee-copies at fees.py:preview_fee (1 of 2 places): Which daily late fee is right, 2 or 3? -> an open '
        'question for the owner, not asked yet',
        'not checked in this run: same FEE (fees.py:9) -> the project tests with the FlowGuard plugin compare them',
    ], result.stdout
