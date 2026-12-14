"""A reference is explicitly about the current checkout. Other prose, examples and history are not."""
from contextlib import closing

import pytest

from flowguard.intent import cache, docs, signals
from flowguard.intent.config import load_config
from flowguard.structure import build
from tests.intent_engine.test_static_check import _commit, _flowguard, _static, _write


COMMENT = '<!-- flowguard: reference -->\n'
STEP = (" -> do not change the code to match this text without the owner's yes; "
        "correct the text when the code is the intended state")
SCHEMA = """model Shelf {
  id Int @id
  bins Bin[]
}

model Bin {
  id Int @id
  fillRate Float @map("fill_rate")
  state State
  shelfId Int @map("shelf_id")
  shelf Shelf @relation(fields: [shelfId], references: [id], onDelete: Cascade)
  @@map("bins")
}

enum State {
  OPEN
  CLOSED
  LOCKED
}
"""
SQL = """CREATE TABLE bins (
  id INTEGER PRIMARY KEY,
  fill_rate REAL NOT NULL CHECK (fill_rate BETWEEN 0 AND 2),
  state TEXT CHECK (state IN ('OPEN', 'CLOSED', 'LOCKED')),
  shelf_id INTEGER NOT NULL
);
"""
TEXT = """| Field | Range | Values | ON DELETE |
| --- | --- | --- | --- |
| `bins.retired` | | | |
| `Bin.fillRate` | 0–1 | | |
| `Bin.state` | | OPEN, CLOSED | |
| `bins.shelf_id` | | | SET NULL |
See `.github/workflows/old.yml` and `old_label()`.
"""


def _project(root):
    _commit(root, {'schema.prisma': SCHEMA, 'schema.sql': SQL,
                   'app.py': 'def old_label(): return 1\n',
                   'guide.md': COMMENT + TEXT, 'history.md': TEXT})
    _write(root, {'app.py': 'def new_label(): return 1\n'})


def _notes(text):
    findings = [line for line in text.splitlines() if 'reference:' in line]
    assert all(line.endswith(STEP) for line in findings), text
    return findings


def test_six_reference_disagreements_are_not_daily_violations(tmp_path):
    _project(tmp_path)
    for flags in [(), ('--all',)]:
        code, out = _static(tmp_path, *flags)
        assert code == 0, out
        notes = _notes(out)
        assert len(notes) == (6 if flags else 0), out
        assert 'history.md:' not in out
    for subject, actual, line in [('bins.retired', 'column', 4), ('Bin.fillRate', '2', 5),
                                  ('Bin.state', 'LOCKED', 6), ('bins.shelf_id', 'Cascade', 7),
                                  ('old.yml', 'missing', 8), ('old_label', 'removed', 8)]:
        assert any(f'guide.md:{line}' in s and subject in s and actual in s for s in notes), notes
    code, view = _flowguard(tmp_path, 'show', 'guide.md', '--full')
    assert code == 0 and len(_notes(view)) == 6, view
    code, brief = _flowguard(tmp_path, 'new-task')
    assert code == 0 and '6 reference discrepancies' in brief and len(brief.splitlines()) <= 8, brief
    assert 'old_label' not in brief
    assert 'check --static --all' in brief


def test_reference_needs_the_first_line_and_exact_evidence(tmp_path):
    _project(tmp_path)
    right = (TEXT.replace('bins.retired', 'bins.id').replace('0–1', '[0.00, 2]')
             .replace('OPEN, CLOSED', 'LOCKED, CLOSED, OPEN').replace('SET NULL', 'CASCADE')
             .replace('old.yml', 'active.yml').replace('old_label()', 'new_label()'))
    _write(tmp_path, {'notes.md': '# Notes\n' + COMMENT + TEXT, 'docs/archive.md': TEXT,
                      'guide.md': COMMENT + right + '\n~~~\n' + TEXT + '~~~\n' +
                      '<!-- `old_label` -->\n',
                      '.github/workflows/active.yml': 'name: active\n'})
    code, out = _static(tmp_path, '--all')
    assert code == 0 and not _notes(out), out
    with closing(build(tmp_path)) as graph:
        for name in ('notes.md', 'docs/archive.md', 'guide.md'):
            assert not _notes('\n'.join(docs.document_lines(graph, name, full=True)))


def test_reference_follows_edits_and_reversions_without_rewriting_the_file(tmp_path):
    _commit(tmp_path, {'guide.md': COMMENT + 'See [details](src/details.md).\n', 'app.py': 'x = 1\n',
                       '.flowguard/ledger.toml': ''})
    original = (tmp_path / 'guide.md').read_bytes()
    for exists in (False, True, False):
        if exists:
            _write(tmp_path, {'src/details.md': 'ok\n'})
        elif (tmp_path / 'src/details.md').exists():
            (tmp_path / 'src/details.md').unlink()
        code, brief = _flowguard(tmp_path, 'new-task')
        assert code == 0 and ('1 reference discrepancy' in brief) == (not exists), brief
        code, view = _flowguard(tmp_path, 'show', 'guide.md')
        assert code == 0 and len(_notes(view)) == int(not exists), view
        code, daily = _static(tmp_path)
        assert code == 0 and not _notes(daily), daily
    assert (tmp_path / 'guide.md').read_bytes() == original
    assert cache.structure_summary(load_config(tmp_path))['references'] == 1


def test_inventory_but_not_an_ordinary_test_run_shows_reference_details(tmp_path):
    from tests.intent_engine.test_session_finish import _pytest

    _commit(tmp_path, {'guide.md': COMMENT + 'See [notes](missing.md).\n', 'app.py': 'value = 42\n',
                       'test_app.py': 'from app import value\n\ndef test_value(): assert value == 42\n'})
    assert _flowguard(tmp_path, 'init')[0] == 0
    run = _pytest(tmp_path)
    assert run.returncode == 0 and '0 red' in run.stdout, run.stdout + run.stderr
    assert 'reference:' not in run.stdout and 'missing.md' not in run.stdout
    code, inventory = _flowguard(tmp_path, 'check', '--all')
    assert code == 0 and len(_notes(inventory)) == 1 and 'missing.md' in inventory, inventory


def test_only_current_explicit_declarations_with_one_answer(tmp_path):
    _write(tmp_path, {
        'migrations/01/migration.sql': SQL,
        'migrations/02/migration.sql': 'ALTER TABLE bins DROP CONSTRAINT old_limits;\n',
        'mode.ts': 'export type Mode = "A" | "B";\n',
        'other.ts': 'export type Mode = "B" | "C";\n',
        'guide.md': COMMENT + """`bins.fill_rate` range 0–1
`Mode` values A, D
`bins.unknown` range 0–1
`bins.id` may hold 1 to 3
A guide at [other site](https://example.invalid/not/here.md)
<!--
See `docs/old.md`.
-->
  > `tmp/draft.md`
<!-- flowguard: generate functions mode.ts -->
`src/sample.ts`
<!-- flowguard: end -->
""",
        'AGENTS.md': COMMENT + '<!-- flowguard:owner-start -->\n`docs/silent.md`\n<!-- flowguard:owner-end -->\n',
    })
    with closing(build(tmp_path)) as graph:
        for name in ('guide.md', 'AGENTS.md'):
            assert not _notes('\n'.join(docs.document_lines(graph, name)))


def test_chinese_tables_inline_intervals_and_path_targets_share_one_index(tmp_path, monkeypatch):
    original = docs._reference_declarations
    calls = []

    def counted(graph):
        calls.append(graph)
        return original(graph)

    monkeypatch.setattr(docs, '_reference_declarations', counted)
    _commit(tmp_path, {'docs/index.md': COMMENT + """| 表 | 字段 | 取值范围 |
| --- | --- | --- |
| bins | fill_rate | [0, 2) |

`bins.state` 可选值：CLOSED、OPEN
[条目](item.md#intro)
""", 'docs/item.md': '# Intro\n', 'guide.md': COMMENT + """`bins.fill_rate` range: 0 to 1
`bins.fill_rate` 范围：0 至 2
`bins.state` values LOCKED,OPEN,CLOSED
""", 'schema.sql': SQL})
    from flowguard.intent.owners import Change
    with closing(build(tmp_path)) as graph:
        found = docs.findings(Change(load_config(tmp_path), graph, 'HEAD'), set(), everything=True)
        assert len(calls) == 1
        assert found.stats['references'] == 3
        assert [(line.places, line.kind) for line in found.lines] == [
            (('docs/index.md:4',), 'impact'), (('docs/index.md:6',), 'impact'), (('guide.md:2',), 'impact')]


def test_identical_name_elsewhere_or_parse_error_is_not_evidence_of_removal(tmp_path):
    _project(tmp_path)
    for body in ('def old_label(): return 2\n', 'def old_label(:\n', 'old_label = 2\n'):
        _write(tmp_path, {'elsewhere.py': body})
        with closing(build(tmp_path)) as graph:
            notes = _notes('\n'.join(docs.document_lines(graph, 'guide.md')))
            assert len(notes) == 5 and all('old_label' not in line for line in notes), notes


@pytest.mark.parametrize('with_git', [False, True])
def test_reference_count_only_requires_an_opted_in_document(tmp_path, with_git):
    (_commit if with_git else _write)(tmp_path, {
        'app.py': 'x = 1\n', 'guide.md': COMMENT + 'See [notes](details.md).\n'})
    for view in ('new-task', 'inventory', 'new-task'):
        code, out = _flowguard(tmp_path, view) if view == 'new-task' else _static(tmp_path, '--all')
        assert code == 0, out
        if view == 'new-task':
            assert '1 reference discrepancy' in out and 'details.md' not in out, out
        else:
            assert len(_notes(out)) == 1, out


def test_reference_paths_never_follow_a_text_supplied_location(tmp_path, monkeypatch):
    from pathlib import Path

    long_name = 'x' * 300 + '.md'
    _commit(tmp_path, {'guide.md': COMMENT + f"""[loop](loop/missing.md)
[long](docs/{long_name})
[excluded](node_modules/notes.md)
[other](../outside.md)
"""})
    original = Path.resolve

    def guarded(path, *args, **kwargs):
        assert path.name not in ('missing.md', long_name, 'notes.md', 'outside.md')
        return original(path, *args, **kwargs)

    with closing(build(tmp_path)) as graph:
        monkeypatch.setattr(Path, 'resolve', guarded)
        notes = _notes('\n'.join(docs.document_lines(graph, 'guide.md')))
        assert len(notes) == 2 and 'loop/missing.md' in notes[0] and long_name in notes[1], notes


def test_reference_avoids_retired_or_ambiguous_declarations(tmp_path):
    _commit(tmp_path, {'schema.sql': SQL, 'app.py': 'def old_label(): return 1\n',
                       'guide.md': COMMENT + """`fill_rate` range 0–1
`bins.state` values OLD, NEW
`old_label`
`other.fill_rate` range 0–1
"""})
    _write(tmp_path, {'app.py': 'old_label = 1\n'})
    for change in (
        'DROP TABLE bins;\nCREATE TABLE bins(fill_rate REAL, state TEXT);',
        'ALTER TABLE bins DROP COLUMN state;\nALTER TABLE bins ADD COLUMN state TEXT;',
        'ALTER TABLE bins RENAME TO other;',
    ):
        _write(tmp_path, {'schema.sql': SQL + 'CREATE TABLE misc(fill_rate REAL);\n' + change})
        with closing(build(tmp_path)) as graph:
            notes = _notes('\n'.join(docs.document_lines(graph, 'guide.md')))
            assert len(notes) == int('RENAME' in change), notes
            if notes:
                assert 'other.fill_rate' in notes[0] and 'schema.sql:3' in notes[0]


def test_model_and_database_names_and_values_can_differ(tmp_path):
    models, enum = SCHEMA.split('enum State')
    _write(tmp_path, {'schema.prisma': models, 'state.prisma': 'enum State' + enum.replace('  OPEN', '  OPEN @map("open")'),
                      'guide.md': COMMENT + """| Field | Values |
| ---- | ---- |
| Bin.retired | |
| bins.retired | |
| Bin.fillRate | |
| bins.fill_rate | |
| bins.state | open, CLOSED, LOCKED |
| Bin.state | OPEN, CLOSED, LOCKED |
| bins.state | open, CLOSED |
| Bin.state | OPEN, CLOSED |
| state | OPEN, CLOSED, LOCKED |
"""})
    with closing(build(tmp_path)) as graph:
        notes = _notes('\n'.join(docs.document_lines(graph, 'guide.md')))
        assert len(notes) == 4, notes
        assert 'Bin.retired' in notes[0] and 'bins.retired' in notes[1]
        assert 'open' in notes[2] and 'OPEN' in notes[3]


@pytest.mark.parametrize('encoding', ['utf-8', 'utf-8-sig', 'utf-16'])
def test_reference_probe_does_not_load_unmarked_bodies(tmp_path, monkeypatch, encoding):
    _write(tmp_path, {'notes.md': '# Not current\n' + 'z' * 65536, 'guide.md': 'see below\n'})
    (tmp_path / 'guide.md').write_bytes((COMMENT + 'See [test](gone.md)').encode(encoding))
    original = docs.document
    reads = []

    def decoded(name, data):
        reads.append(name)
        return original(name, data)

    monkeypatch.setattr(docs, 'document', decoded)
    assert docs.documents(tmp_path, references=True) == ['guide.md']
    assert reads == ['guide.md']


def test_a_rebound_typescript_identifier_does_not_prove_a_removal(tmp_path):
    _commit(tmp_path, {'src.ts': 'export function route() { return 1 }\n',
                       'guide.md': COMMENT + '`route`\n'})
    for replacement, removed in [('export const route = 1;\n', False), ('export const nextRoute = 1;\n', True)]:
        _write(tmp_path, {'src.ts': replacement})
        with closing(build(tmp_path)) as graph:
            assert len(_notes('\n'.join(docs.document_lines(graph, 'guide.md')))) == int(removed)


def test_incomplete_model_is_not_evidence_of_a_missing_column(tmp_path):
    _write(tmp_path, {'schema.prisma': 'model Bin {\n  id Int @id\n',
                      'guide.md': COMMENT + '| Field |\n| --- |\n| Bin.missing |\n'})
    with closing(build(tmp_path)) as graph:
        assert not _notes('\n'.join(docs.document_lines(graph, 'guide.md')))


def test_adding_a_column_in_the_same_statement_never_masks_a_constraint_drop(tmp_path):
    create = SQL.replace('REAL NOT NULL CHECK', 'REAL NOT NULL CONSTRAINT old_limits CHECK')
    _write(tmp_path, {'schema.sql': create + 'ALTER TABLE bins DROP CONSTRAINT old_limits, ADD COLUMN label TEXT;\n',
                      'guide.md': COMMENT + '`bins.fill_rate` range 0–1\n'})
    with closing(build(tmp_path)) as graph:
        assert not _notes('\n'.join(docs.document_lines(graph, 'guide.md')))


def test_a_large_inventory_keeps_the_decision_boundary_and_the_full_detail(tmp_path):
    from flowguard.intent.owners import Change

    _commit(tmp_path, {'schema.sql': SQL + 'ALTER TABLE bins ADD COLUMN label TEXT;\n',
                       'guide.md': COMMENT + '`bins.state` values OPEN, CLOSED\n`bins.fill_rate` range 0–1\n'
                       + ''.join(f'See `notes/{i}.md`\n' for i in range(80))})
    with closing(build(tmp_path)) as graph:
        found = docs.findings(Change(load_config(tmp_path), graph, 'HEAD'), set(), everything=True)
        assert len(found.lines) == 82
        assert len(_notes('\n'.join(docs.document_lines(graph, 'guide.md', full=True)))) == 82
        out = signals.render_health_block(found.lines, title='Review')
        assert len(out.encode()) <= signals.HEALTH_WIDTH and 'more:' in out
        assert 0 < len(_notes(out)) < 82 and 'docs:reference:' not in out
