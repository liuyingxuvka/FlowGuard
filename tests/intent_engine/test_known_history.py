"""Follow complete ask records through real Git history and its existing pulled views."""
from contextlib import closing
import sqlite3
import tomllib

from _pure_helpers import call, git, write
from flowguard.intent import cache, cli, history, sources
from flowguard.intent.config import load_config


RECORDS = '.flowguard/known.toml'
SITE = 'fees.py:charge'


def _question(why='Choose the charge.', site=SITE, name='charge'):
    return (f'[known.{name}]\nact = "ask"\nwhy = "{why}"\n'
            f'ask = "Which behavior should stay?"\nsites = ["{site}"]\n')


def _code(value):
    return f'def charge(cents):\n    return cents + {value}\n'


def _commit(root, label):
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', label)
    return git(root, 'rev-parse', 'HEAD').decode().strip()


def _project(root, record):
    root.mkdir()
    git(root, 'init', '-q')
    write(root, '.gitignore', '.flowguard/cache/\n')
    write(root, 'fees.py', _code(2))
    write(root, RECORDS, record)
    return _commit(root, 'Record a question against the first source')


def _view(root, capsys, *args, status=0):
    code, out, err = call(root, capsys, *args)
    assert code == status, (out, err)
    return out


def _pin_keys(root, prefix):
    path = root / '.flowguard/cache/map.sqlite'
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute('SELECT k, v FROM meta WHERE k LIKE ? ORDER BY k', (prefix + '%',)).fetchall()


def test_known_history_distinguishes_code_changes_and_record_edits(tmp_path, capsys):
    root = tmp_path / 'project'
    first_question = _question() + '\n' + _question('Independent question.', name='independent')
    initial = _project(root, first_question)
    assert f'code still matches this question at {initial[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert 'code changed' not in _view(root, capsys, 'new-task')

    write(root, 'fees.py', '# A source comment only\n' + _code(2))
    _commit(root, 'Explain the charge')
    assert f'code still matches this question at {initial[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert 'code changed' not in _view(root, capsys, 'new-task')

    write(root, 'fees.py', _code(5))
    _commit(root, 'Change the charge calculation')
    expected = f'recorded question may be stale: {SITE} changed since this question was recorded at {initial[:7]}'
    assert expected in _view(root, capsys, 'show', 'known.charge')
    assert expected in _view(root, capsys, 'check', '--static', '--all')
    assert expected in _view(root, capsys, 'show', '--last')
    for args in (('check', '--static'), ('check',), ('show', 'rules'), ()):
        report = _view(root, capsys, *args)
        assert 'recorded question may be stale' not in report and 'code changed' not in report
    brief = _view(root, capsys, 'new-task')
    assert 'recorded question may be stale' not in brief
    assert [line for line in brief.splitlines() if 'code changed' in line] == [
        'known.charge: open question for the owner: Which behavior should stay? (code changed)',
        'known.independent: open question for the owner: Which behavior should stay? (code changed)',
    ]

    administrative = _question().replace('why =', 'asked = "2026-01-02"\nwhy =')
    write(root, RECORDS, _question('Updated unrelated question.', name='independent') + '\n' + administrative)
    _commit(root, 'Move the original table and note the date it was asked')
    assert expected in _view(root, capsys, 'show', 'known.charge')

    replacement = _question('The question now concerns the new calculation.')
    write(root, 'fees.py', _code(7))
    write(root, RECORDS, replacement)
    assert 'not pinned: this question has no matching committed record' in _view(root, capsys, 'show', 'known.charge')
    assert 'code changed' not in _view(root, capsys, 'new-task')
    moved = _commit(root, 'Record new words alongside the code they concern')
    assert f'code still matches this question at {moved[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert 'code changed' not in _view(root, capsys, 'new-task')


def test_identical_blob_reintroduction_cannot_keep_the_old_record_pin(tmp_path, capsys):
    root = tmp_path / 'project'
    record = _question()
    initial = _project(root, record)
    original_blob = git(root, 'rev-parse', f'{initial}:{RECORDS}')
    assert f'code still matches this question at {initial[:7]}' in _view(root, capsys, 'show', 'known.charge')
    original_record_keys = _pin_keys(root, 'known_pin_record:')
    assert len(original_record_keys) == 1

    write(root, 'fees.py', _code(19))
    write(root, RECORDS, _question('A distinct intervening proposal.'))
    _commit(root, 'Replace the question and calculation')
    write(root, RECORDS, record)
    revived = _commit(root, 'Reintroduce the original words at the new calculation')
    assert original_blob == git(root, 'rev-parse', f'{revived}:{RECORDS}')
    assert f'code still matches this question at {revived[:7]}' in _view(root, capsys, 'show', 'known.charge')
    current_record_keys = _pin_keys(root, 'known_pin_record:')
    assert len(current_record_keys) == 1
    assert current_record_keys[0][0] == original_record_keys[0][0]
    assert current_record_keys[0][1] != original_record_keys[0][1]


def test_real_shallow_boundary_does_not_become_a_root_pin(tmp_path, capsys):
    root = tmp_path / 'origin'
    initial = _project(root, _question())
    write(root, 'fees.py', _code(8))
    cutoff = _commit(root, 'Change the source after recording')
    full = _view(root, capsys, 'show', 'known.charge')
    assert f'changed since this question was recorded at {initial[:7]}' in full

    target = tmp_path / 'shallow'
    git(tmp_path, 'clone', '-q', '--depth', '1', root.as_uri(), str(target))
    before = git(target, 'rev-parse', 'HEAD', f'HEAD:{RECORDS}')
    expected = f'not pinned (history ends at {cutoff[:7]})'
    assert expected in _view(target, capsys, 'show', 'known.charge')
    assert expected in _view(target, capsys, 'check', '--static', '--all')
    assert 'still matches' not in _view(target, capsys, 'show', 'known.charge')

    git(target, 'fetch', '-q', '--unshallow')
    assert git(target, 'rev-parse', 'HEAD', f'HEAD:{RECORDS}') == before
    assert f'changed since this question was recorded at {initial[:7]}' in _view(target, capsys, 'show', 'known.charge')


def test_known_history_uses_the_historical_sql_field_alias(tmp_path, capsys):
    root = tmp_path / 'project'
    _project(root, _question(site='schema.sql:Invoice.charge'))
    write(root, 'schema.prisma', '''\
model Invoice {
  id Int @id
  charge Int @map("charge_before")
  @@map("invoices")
}
''')
    write(root, 'schema.sql', 'CREATE TABLE invoices (charge_before INT, charge_now BIGINT);\n')
    old = _commit(root, 'Establish the original alias')
    # The original record was written before the source existed and cannot attest that source.
    assert 'has no comparable recorded source' in _view(root, capsys, 'show', 'known.charge')
    write(root, RECORDS, _question('The database charge is open.', site='schema.sql:Invoice.charge'))
    recording = _commit(root, 'Record the mapped field against its original SQL type')
    assert recording != old
    assert f'code still matches this question at {recording[:7]}' in _view(root, capsys, 'show', 'known.charge')
    write(root, 'schema.prisma', (root / 'schema.prisma').read_text().replace('charge_before', 'charge_now'))
    _commit(root, 'Move the field binding without editing SQL')
    assert f'changed since this question was recorded at {recording[:7]}' in _view(root, capsys, 'show', 'known.charge')


def test_known_history_reuses_blame_and_sites_when_explicitly_requested(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    initial = _project(root, _question())
    real, context = history.git_run, history._known_pin_context
    commands, provenance_reads = [], []

    def observed(root, *args, **kwargs):
        commands.append(args[0])
        return real(root, *args, **kwargs)

    def context_read(root, **kwargs):
        provenance_reads.append(root)
        return context(root, **kwargs)

    monkeypatch.setattr(history, 'git_run', observed)
    monkeypatch.setattr(history, '_known_pin_context', context_read)
    _view(root, capsys, 'check')
    _view(root, capsys, 'check', '--static')
    _view(root, capsys)
    assert provenance_reads == []
    assert 'blame' not in commands and 'log' not in commands

    assert f'code still matches this question at {initial[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert commands.count('blame') == 1
    old_record_keys = _pin_keys(root, 'known_pin_record:')
    old_site_keys = _pin_keys(root, 'known_pin_sites:')
    assert len(old_record_keys) == len(old_site_keys) == 1
    commands.clear()
    assert f'code still matches this question at {initial[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert 'blame' not in commands and 'log' not in commands
    assert _pin_keys(root, 'known_pin_record:') == old_record_keys
    assert _pin_keys(root, 'known_pin_sites:') == old_site_keys
    provenance_reads.clear()
    assert 'code changed' not in _view(root, capsys, 'new-task')
    assert provenance_reads == [root, root]
    assert 'blame' not in commands and 'log' not in commands


def test_real_git_blame_error_survives_both_pulled_views(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    _project(root, _question())
    real = history.git_run

    def failed_path(root, *args, **kwargs):
        if args[0] == 'blame':
            return real(root, 'blame', 'HEAD', '--', 'not-recorded.toml')
        return real(root, *args, **kwargs)

    monkeypatch.setattr(history, 'git_run', failed_path)
    for args in (('show', 'known.charge'), ('check', '--static', '--all')):
        report = _view(root, capsys, *args)
        assert 'not pinned: git blame failed' in report
        assert 'no such path not-recorded.toml' in report
        assert 'code still matches' not in report
    assert _pin_keys(root, 'known_pin_record:') == []
    assert _pin_keys(root, 'known_pin_sites:') == []


def test_non_ask_and_reviewed_entries_never_read_pin_provenance(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    _project(root, '''\
[known.charge]
act = "leave"
why = "An established owner decision."
sites = ["fees.py:charge"]

[known.review]
act = "reviewed"
why = "An established structural review."
sites = ["fees.py:charge"]
finding = "copies:charge"
evidence = "Maintain separate charge calculations."
reviewed_at = "2026-10-02T15:00:00Z"
fingerprint = "structure-v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
''')

    def forbidden(*args, **kwargs):
        raise AssertionError('An ineligible known entry opened its provenance reader')

    monkeypatch.setattr(history, '_known_pin_context', forbidden)
    assert 'known.charge' in _view(root, capsys, 'show', 'known.charge')
    assert 'not pinned' not in _view(root, capsys, 'check', '--static', '--all')
    assert 'known.charge: left as it is: An established owner decision.' in _view(root, capsys, 'new-task')


def test_new_task_compares_only_visible_asks_and_keeps_the_existing_fold(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    long_question = '账单规则是否应该保持一致？' * 25

    def question(name):
        return _question(name=name).replace('Which behavior should stay?', long_question)

    asked = question('asked').replace('why =', 'asked = "2026-01-02"\nwhy =')
    hidden = question('hidden').replace('why =', 'asked = "2026-01-03"\nwhy =')
    _project(root, '\n'.join((asked, question('unasked'), hidden)))
    write(root, 'fees.py', _code(3))
    _commit(root, 'Change the agreed charge')
    compared = []
    compare = history.known_pins

    def observe(cfg, graph, entries, **kwargs):
        compared.append([entry.id for entry in entries])
        return compare(cfg, graph, entries, **kwargs)

    monkeypatch.setattr(history, 'known_pins', observe)
    original = _view(root, capsys)
    lines = _view(root, capsys, 'new-task').splitlines()
    known = [line for line in lines if line.startswith('known.')]
    assert compared == [['unasked', 'asked']]
    assert len(lines) <= 8
    assert [line.split(':', 1)[0] for line in known] == ['known.unasked', 'known.asked']
    assert known[0].endswith('... (code changed)')
    assert known[1].endswith('... (code changed); +1 more: python -m flowguard show rules')
    assert all(len(line) == 200 for line in known)
    original_known = [line for line in original.splitlines() if line.startswith('known.')]
    added = sum(len(line.encode('utf-8')) for line in known) - sum(len(line.encode('utf-8')) for line in original_known)
    assert added <= 40

    def forbidden(*args):
        raise AssertionError('A hidden question cannot open its provenance reader')

    cfg = load_config(root)
    head = git(root, 'rev-parse', 'HEAD').decode().strip()
    brief = cli._brief(cfg, cache.read(cfg), head, '', runs=(), budget=1, compare_questions=forbidden)
    assert len(brief) == 1 and '3 known (python -m flowguard show rules)' in brief[0]


def test_new_task_leaves_an_ask_without_git_history_unmarked_and_unmapped(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    root.mkdir()
    git(root, 'init', '-q')
    write(root, 'fees.py', _code(2))
    write(root, RECORDS, _question())

    def forbidden(*args, **kwargs):
        raise AssertionError('An uncommitted project cannot prove that a recorded question is stale')

    monkeypatch.setattr(cli, 'build', forbidden)
    monkeypatch.setattr(history, '_known_pin_context', forbidden)
    brief = _view(root, capsys, 'new-task')
    assert 'baseline none (no Git commit)' in brief
    assert 'known.charge: open question for the owner: Which behavior should stay?\n' in brief
    assert 'code changed' not in brief
    assert not (root / '.flowguard/cache/map.sqlite').exists()


def test_new_task_shares_one_proved_map_without_rebuilding_a_held_preview(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    _project(root, _question())
    write(root, 'fees.py', _code(9))
    _commit(root, 'Change the charge after the question')
    _view(root, capsys, 'check', '--static')
    calls = []
    build, proof = cli.build, cli._task_preview_proof

    def count_build(*args, **kwargs):
        calls.append('build')
        return build(*args, **kwargs)

    def observe_proof(*args, **kwargs):
        calls.append('proof')
        return proof(*args, **kwargs)

    monkeypatch.setattr(cli, 'build', count_build)
    monkeypatch.setattr(cli, '_task_preview_proof', observe_proof)
    line = 'known.charge: open question for the owner: Which behavior should stay? (code changed)'
    assert line in _view(root, capsys, 'new-task')
    assert calls == ['build', 'proof', 'proof']
    path = root / '.flowguard/cache/map.sqlite'
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM meta WHERE k LIKE 'known_pin_%' OR k LIKE 'baseline_facts:%'")
    assert _pin_keys(root, 'known_pin_record:') == _pin_keys(root, 'baseline_facts:') == []
    calls.clear()
    assert line in _view(root, capsys, 'new-task')
    assert calls == ['proof']
    assert _pin_keys(root, 'known_pin_record:') == _pin_keys(root, 'baseline_facts:') == []

    git(root, 'commit', '--allow-empty', '-qm', 'Keep the same tree at a new baseline')
    calls.clear()
    assert line in _view(root, capsys, 'new-task')
    assert calls == ['proof']


def test_new_task_cannot_mark_stale_from_a_prisma_alias_changed_mid_read(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    _project(root, _question(site='pricing.sql:Quote.fee'))
    schema = '''\
model Quote {
  fee Int @map("recorded_amount")
  @@map("quotes")
}
'''
    write(root, 'models.prisma', schema)
    write(root, 'pricing.sql', 'CREATE TABLE quotes (recorded_amount INT, current_amount BIGINT);\n')
    write(root, RECORDS, _question('Decide the mapped quote format.', site='pricing.sql:Quote.fee'))
    _commit(root, 'Record the question and its mapped field')
    write(root, 'models.prisma', schema.replace('recorded_amount', 'current_amount'))
    _commit(root, 'Move the Prisma alias to the other SQL column')
    _view(root, capsys, 'check', '--static')
    assert 'code changed' in _view(root, capsys, 'new-task')

    # The saved map really still describes the stale binding when this proved preview is opened.
    pins = history._compare_known
    mutations = []

    def change_after_proof(cfg, graph, *args):
        assert graph._read_only
        write(root, 'models.prisma', schema)
        mutations.append(1)
        return pins(cfg, graph, *args)

    monkeypatch.setattr(history, '_compare_known', change_after_proof)
    report = _view(root, capsys, 'new-task')
    assert mutations == [1]
    assert 'known.charge:' in report and 'code changed' not in report


def test_known_spans_prove_escaped_header_and_reject_fake_multiline_header():
    text = '''\
[known."ch\\u0061rge"]
act = "ask"
why = """A literal reason
[known.fake]
who said this?"""
ask = "What applies?"
sites = ["fees.py:charge"]

# Separator
[known.leave]
act = "leave"
why = "Retained as recorded"
sites = ["fees.py:charge"]
'''
    raw = b'\xef\xbb\xbf' + text.replace('\n', '\r\n').encode()
    decoded = tomllib.loads(text)['known']
    assert set(decoded) == {'charge', 'leave'}
    assert sources.known_spans(raw, decoded) == {'charge': (1, 7), 'leave': (10, 13)}



def test_known_history_compares_to_the_complete_parent_record_after_merge(tmp_path, capsys):
    root = tmp_path / 'project'
    _project(root, _question())
    main = git(root, 'branch', '--show-current').decode().strip()
    git(root, 'switch', '-qc', 'question')
    write(root, RECORDS, _question('A complete question from one parent.'))
    recorded = _commit(root, 'Record the branch question')
    write(root, 'fees.py', _code(19))
    _commit(root, 'Change the branch source after recording')

    git(root, 'switch', '-q', main)
    write(root, 'notes.txt', 'Independent notes.\n')
    _commit(root, 'Parallel unrelated notes')
    git(root, 'merge', '-q', '--no-ff', '-m', 'Merge the branch question and code', 'question')
    assert f'changed since this question was recorded at {recorded[:7]}' in _view(root, capsys, 'show', 'known.charge')


def test_known_history_cannot_borrow_a_same_name_after_a_path_move(tmp_path, capsys):
    root = tmp_path / 'project'
    _project(root, _question())
    write(root, 'unrelated.py', _code(2))
    _commit(root, 'Add independent function with the same name')
    git(root, 'mv', 'fees.py', 'billing.py')
    _commit(root, 'Move the recorded code without rewriting the record')
    out = _view(root, capsys, 'show', 'known.charge', status=1)
    assert 'input known-entry:known.charge' in out
    assert f'{SITE} has no comparable current source' in out
    assert 'code still matches' not in out


def test_known_history_cannot_save_evidence_across_an_edited_record(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    _project(root, _question())
    real = history.git_run

    def changed_record(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            write(root, RECORDS, _question('The question changed during attribution.'))
        return result

    monkeypatch.setattr(history, 'git_run', changed_record)
    out = _view(root, capsys, 'show', 'known.charge')
    assert 'not pinned: Git or the question changed during comparison' in out
    assert _pin_keys(root, 'known_pin_record:') == []
    assert _pin_keys(root, 'known_pin_sites:') == []


def test_known_history_keeps_a_multiline_value_ending_on_a_comment_like_line(tmp_path, capsys):
    root = tmp_path / 'project'
    record = '''\
[known.charge]
act = "ask"
ask = "Which behavior should stay?"
sites = ["fees.py:charge"]
why = """A genuine multiline reason.
# This line belongs to the value."""

# This separator does not belong to the record.
'''
    recorded = _project(root, record)
    entries = tomllib.loads(record)['known']
    assert sources.known_spans(record.encode(), entries) == {'charge': (1, 6)}
    assert f'code still matches this question at {recorded[:7]}' in _view(root, capsys, 'show', 'known.charge')


def test_known_history_rechecks_live_source_identity_after_the_map_was_built(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    site = 'fees.py:Invoice.charge'
    _project(root, _question(site=site))
    source = 'class Invoice:\n    def charge(self, cents):\n        return cents + 2\n'
    write(root, 'fees.py', source)
    write(root, RECORDS, _question('A question about the invoice.', site=site))
    _commit(root, 'Record the class method')
    real = history.git_run

    def changed_source(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            write(root, 'fees.py', source.replace('+ 2', '+ 9'))
        return result

    monkeypatch.setattr(history, 'git_run', changed_source)
    out = _view(root, capsys, 'show', 'known.charge')
    assert f'not pinned: {site} has no comparable current source' in out
    assert 'code still matches' not in out


def test_known_history_verifies_live_prisma_inputs_when_sql_needs_an_alias(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    alias = 'pricing.sql:Quote.fee'
    _project(root, _question(site=alias))
    schema = '''\
model Quote {
  fee Int @map("recorded_amount")
  @@map("quotes")
}
'''
    sql = 'CREATE TABLE quotes (recorded_amount INT, current_amount BIGINT);\n'
    write(root, 'schema.prisma', schema)
    write(root, 'pricing.sql', sql)
    questions = _question('Compare the mapped fee.', site=alias)
    write(root, RECORDS, questions)
    recorded = _commit(root, 'Record the alias against its SQL source')
    real = history.git_run
    edits = []

    def changed_alias(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            assert (root / 'schema.prisma').read_text() == schema
            write(root, 'schema.prisma', schema.replace('recorded_amount', 'current_amount'))
            edits.append(1)
        return result

    with monkeypatch.context() as during_read:
        during_read.setattr(history, 'git_run', changed_alias)
        report = _view(root, capsys, 'show', 'known.charge')
        assert f'not pinned: {alias} has no comparable current source' in report
        assert 'code still matches' not in report

    assert len(edits) == 1
    assert (root / 'pricing.sql').read_text() == sql
    assert (root / RECORDS).read_text() == questions
    assert git(root, 'rev-parse', 'HEAD').decode().strip() == recorded
    report = _view(root, capsys, 'show', 'known.charge')
    assert f'{alias} changed since this question was recorded at {recorded[:7]}' in report


def test_known_history_cannot_assume_a_literal_sql_spelling_stays_unambiguous(tmp_path, capsys, monkeypatch):
    root = tmp_path / 'project'
    literal = 'pricing.sql:quotes.recorded_amount'
    _project(root, _question(site=literal))
    schema = '''\
model Dormant {
  recorded_amount Int @map("copy_amount")
  @@map("archive")
}
'''
    sql = 'CREATE TABLE quotes (recorded_amount INT);\nCREATE TABLE archive (copy_amount BIGINT);\n'
    write(root, 'alternate.prisma', schema)
    write(root, 'pricing.sql', sql)
    question = _question('Compare the named SQL column.', site=literal)
    write(root, RECORDS, question)
    recorded = _commit(root, 'Record the literal column while its name is unique')
    real = history.git_run

    def new_competing_alias(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            assert (root / 'alternate.prisma').read_text() == schema
            write(root, 'alternate.prisma', schema.replace('model Dormant', 'model quotes'))
        return result

    with monkeypatch.context() as during_read:
        during_read.setattr(history, 'git_run', new_competing_alias)
        report = _view(root, capsys, 'show', 'known.charge')
        assert f'not pinned: {literal} has no comparable current source' in report
        assert 'code still matches' not in report

    assert (root / 'pricing.sql').read_text() == sql
    assert (root / RECORDS).read_text() == question
    assert git(root, 'rev-parse', 'HEAD').decode().strip() == recorded
    report = _view(root, capsys, 'show', 'known.charge', status=1)
    assert 'names 2 declarations' in report
    assert 'code still matches' not in report


_LITERAL_SQL_SITE = 'pricing.sql:quotes.recorded_amount'
_INVENTORY_SQL = 'CREATE TABLE quotes (recorded_amount INT);\nCREATE TABLE archive (copy_amount BIGINT);\n'
_COMPETING_PRISMA = '''\
model quotes {
  recorded_amount Int @map("copy_amount")
  @@map("archive")
}
'''


def _sql_inventory_project(tmp_path, site=_LITERAL_SQL_SITE, other=None):
    root = tmp_path / 'project'
    _project(root, _question(site=site))
    write(root, 'pricing.sql', _INVENTORY_SQL)
    write(root, '.gitignore', '.flowguard/cache/\nignored.prisma\n')
    write(root, 'pyproject.toml', '[tool.flowguard]\nexclude = ["excluded/**"]\n')
    write(root, RECORDS, _question('Compare this SQL site.', site=site) + (other or ''))
    return root, _commit(root, 'Bind the asked records and SQL source')


def test_known_history_requires_a_new_eligible_prisma_file_in_its_map(tmp_path, capsys, monkeypatch):
    root, recorded = _sql_inventory_project(tmp_path)
    known = (root / RECORDS).read_text()
    real = history.git_run

    def added_schema(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            assert not (root / 'competitor.prisma').exists()
            write(root, 'competitor.prisma', _COMPETING_PRISMA)
        return result

    with monkeypatch.context() as during_read:
        during_read.setattr(history, 'git_run', added_schema)
        report = _view(root, capsys, 'show', 'known.charge')
        assert f'not pinned: {_LITERAL_SQL_SITE} has no comparable current source' in report
        assert 'code still matches' not in report

    assert (root / 'pricing.sql').read_text() == _INVENTORY_SQL
    assert (root / RECORDS).read_text() == known
    assert git(root, 'rev-parse', 'HEAD').decode().strip() == recorded
    report = _view(root, capsys, 'show', 'known.charge', status=1)
    assert 'names 2 declarations' in report
    assert 'code still matches' not in report


def test_known_history_requires_deleted_prisma_input_to_leave_the_map(tmp_path, capsys, monkeypatch):
    site = 'pricing.sql:Quote.fee'
    root, _ = _sql_inventory_project(tmp_path, site)
    write(root, 'schema.prisma', '''\
model Quote {
  fee Int @map("recorded_amount")
  @@map("quotes")
}
''')
    write(root, RECORDS, _question('Compare the fee named by the alias.', site=site))
    _commit(root, 'Record the alias against its mapped SQL column')
    real = history.git_run

    def removed_schema(root, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if args[0] == 'blame':
            (root / 'schema.prisma').unlink()
        return result

    with monkeypatch.context() as during_read:
        during_read.setattr(history, 'git_run', removed_schema)
        report = _view(root, capsys, 'show', 'known.charge')
        assert f'not pinned: {site} has no comparable current source' in report
        assert 'code still matches' not in report

    report = _view(root, capsys, 'show', 'known.charge', status=1)
    assert 'names nothing' in report
    assert 'code still matches' not in report


def test_pulled_sql_history_shares_one_inventory_and_ignores_unmapped_additions(tmp_path, capsys, monkeypatch):
    from flowguard.map import inventory

    other = '\n' + _question('Compare the archive column.', site='pricing.sql:archive.copy_amount', name='archive')
    root, recorded = _sql_inventory_project(tmp_path, other=other)
    real_inventory, real_git = inventory.list_files, history.git_run
    refreshed = []

    def observed(root, **kwargs):
        if kwargs.get('fresh'):
            refreshed.append(kwargs['suffixes'])
        return real_inventory(root, **kwargs)

    def added_unmapped_paths(root, *args, **kwargs):
        result = real_git(root, *args, **kwargs)
        if args[0] == 'blame':
            write(root, 'ignored.prisma', _COMPETING_PRISMA)
            write(root, 'excluded/competitor.prisma', _COMPETING_PRISMA)
            write(root, 'unrelated.ts', 'export const value = 2;\n')
            write(root, '.prisma', _COMPETING_PRISMA)
        return result

    monkeypatch.setattr(inventory, 'list_files', observed)
    monkeypatch.setattr(history, 'git_run', added_unmapped_paths)
    _view(root, capsys, 'check')
    _view(root, capsys, 'check', '--static')
    assert refreshed == []
    assert 'not pinned' not in _view(root, capsys, 'check', '--static', '--all')
    assert refreshed == [('.prisma',)]
    assert len(_pin_keys(root, 'known_pin_record:')) == 2
    assert f'code still matches this question at {recorded[:7]}' in _view(root, capsys, 'show', 'known.charge')
    assert refreshed == [('.prisma',), ('.prisma',)]
