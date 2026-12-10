"""A ledger tracks explicit entries and never learns new legacy keys from the task baseline."""
from contextlib import closing
from pathlib import Path
import shutil

from flowguard.intent import ledger
from flowguard.intent.config import load_config
from flowguard.structure import build
from tests._pure_helpers import git, write
from tests.intent_engine import _cli_fixture as cli


AUTHORITY = 'A recorded handler explains the result delivered to its caller.'
REASON = 'The caller receives the recorded outcome and stored content remains unchanged.'
ORIGINAL = """\
def drop(path):
    try:
        path.unlink()
    except OSError:
        pass

def choose(path):
    try:
        path.unlink()
    except (OSError, RuntimeError):
        return "missing"

def dispatch(command):
    try:
        return command()
    except Exception:
        return "rejected"
"""


def fixture(root, *, initialized=True):
    write(root, 'policy.py', ORIGINAL)
    write(root, 'AGENTS.md', AUTHORITY + '\n')
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'handler baseline')
    cfg = load_config(root)
    if initialized:
        with closing(build(root, workers=1)) as graph:
            ledger.init(cfg, graph)
    return cfg


def save_named(cfg, file, name, caught):
    target = ledger.path(cfg)
    key = f'{file}:{name}:{caught}'
    entries, red, _, _ = ledger.parse(target.read_text(encoding='utf-8'))
    assert not red, red
    others = [entry for entry in entries.values() if entry.key != key]
    chunks = [*ledger._entry_lines(key, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))]
    for entry in others:
        chunks.extend(ledger._entry_lines(entry.key, entry.count, entry.reason,
                                          ledger.LEGACY_RULE if entry.legacy else dict(zip(('file', 'text'), entry.rule))))
    target.write_text('\n'.join(chunks) + '\n', encoding='utf-8')


def commit(root, message):
    git(root, 'add', '.')
    git(root, 'commit', '-qm', message)
    return git(root, 'rev-parse', 'HEAD').decode().strip()


def evaluate(cfg, baseline=None):
    with closing(build(cfg.root, workers=1)) as graph:
        return ledger.evaluate(cfg, graph, baseline=baseline)


def test_ledger_memo_rechecks_live_rule_documents(tmp_path, monkeypatch):
    from flowguard.intent import cache
    write(tmp_path, 'owner.py', 'def retrieve(read):\n    try:\n        return read()\n    except OSError:\n        return None\n')
    authority = 'When the optional reading is unavailable, its displayed value is empty.'
    write(tmp_path, 'POLICY.md', authority + '\n')
    write(tmp_path, ledger.LEDGER, '\n'.join(ledger._entry_lines('owner.py:retrieve:OSError', 1, REASON,
                                                               dict(file='POLICY.md', text=authority))))
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, workers=1)) as graph:
        full = ledger.evaluate(cfg, graph, memo=False)
        assert full.fallbacks == 1 and not full.red
        assert ledger.evaluate(cfg, graph) == full
        assert cache.map_memo(graph, 'ledger_evaluation')['rules']
        complete, calls = ledger._member_migrations, []

        def capture(*args, **kwargs):
            calls.append(1)
            return complete(*args, **kwargs)

        monkeypatch.setattr(ledger, '_member_migrations', capture)
        assert ledger.evaluate(cfg, graph) == full
        assert not calls
        write(tmp_path, 'POLICY.md', 'The optional value must raise when unavailable.\n')
        changed = ledger.evaluate(cfg, graph)
        assert calls
        assert changed == ledger.evaluate(cfg, graph, memo=False)
        assert len(changed.red) == 1 and 'missing from POLICY.md' in changed.red[0].text

def test_move_and_caught_type_change_require_the_new_key_and_preserve_the_written_reason(tmp_path):
    cfg = fixture(tmp_path)
    save_named(cfg, 'policy.py', 'drop', 'OSError')
    save_named(cfg, 'policy.py', 'choose', '(OSError, RuntimeError)')
    start = commit(tmp_path, 'register the named catches')
    write(tmp_path, 'policy.py', ORIGINAL.replace('def drop(', 'def cleanup(')
          .replace('(OSError, RuntimeError)', '(OSError, ValueError, RuntimeError)'))
    result = evaluate(cfg, start)
    assert len(result.red) == 2, result.red
    moved, caught = result.red
    for finding in (moved, caught):
        assert REASON in '\n'.join(finding.fix)
        assert AUTHORITY in '\n'.join(finding.fix)
    assert 'same caught type, count and handler body' in moved.text
    assert 'policy.py:drop:OSError' in moved.text and 'policy.py:cleanup:OSError' in moved.text
    assert 'caught types of policy.py:choose changed from (OSError, RuntimeError) to (OSError, ValueError, RuntimeError)' in caught.text
    write(tmp_path, 'policy.py', ORIGINAL.replace('def drop(', 'def cleanup(').replace('        pass', '        return None'))
    distinct = evaluate(cfg, start)
    assert len(distinct.red) == 2 and not any('moved:' in item.text for item in distinct.red), distinct.red


def test_legacy_rename_is_one_red_and_committing_cannot_authorize_the_new_key(tmp_path, capsys):
    cfg = fixture(tmp_path)
    original = commit(tmp_path, 'first ledger')
    write(tmp_path, 'policy.py', ORIGINAL.replace('def dispatch(', 'def run_command('))
    moved = evaluate(cfg, original)
    assert len(moved.red) == 1, moved.red
    assert 'legacy entry "policy.py:dispatch:Exception" matches policy.py:run_command:Exception' in moved.red[0].text
    assert 'R106' in moved.red[0].text
    assert cli.main(['check', '--static', '--base', original], cwd=tmp_path) == 1
    title, *rows = cli.block(capsys.readouterr().out)
    assert ': 1 red;' in title, title
    step = 'keep it in dispatch, catch named types and list them with their reason and rule, or let the error propagate'
    expected = f'red: ledger: {moved.red[0].text} -> {step}'
    assert [line for line in rows if line.startswith('red: ')] == [expected], rows
    receipt = cli.last(tmp_path)
    assert [line for line in receipt.splitlines() if line.startswith('red: ')] == [expected], receipt
    path = ledger.path(cfg)
    path.write_text(path.read_text(encoding='utf-8').replace('policy.py:dispatch:', 'policy.py:run_command:'), encoding='utf-8')
    refused = evaluate(cfg, original)
    assert len(refused.red) == 1
    assert f'the first commit of .flowguard/ledger.toml ({original[:12]}) records 0' in refused.red[0].text
    changed = commit(tmp_path, 'rename a key without authorization')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    before = evaluate(cfg, changed)
    assert not before.red and len(before.before) == 1
    assert before.before[0].text == refused.red[0].text
    assert cli.main(['check', '--static', '--all'], cwd=tmp_path) == 0
    expected = 'before: ledger was already inconsistent at task start: Only ledger init may record legacy entries:'
    assert expected in capsys.readouterr().out


def test_legacy_init_record_is_only_a_precommit_reference(tmp_path):
    cfg = fixture(tmp_path)
    assert not evaluate(cfg).red
    path = ledger.path(cfg)
    path.write_text(path.read_text(encoding='utf-8').replace('policy.py:dispatch:', 'policy.py:run_command:'), encoding='utf-8')
    write(tmp_path, 'policy.py', ORIGINAL.replace('def dispatch(', 'def run_command('))
    result = evaluate(cfg)
    assert 'ledger-init.json records 0' in result.red[0].text
    shutil.rmtree(cfg.cache)
    result = evaluate(cfg)
    assert not result.red
    assert any('.flowguard/ledger.toml has no commit and .flowguard/cache/ledger-init.json is missing' in item
               for item in result.grey)


def test_changed_registered_handler_body_is_only_impact(tmp_path):
    cfg = fixture(tmp_path)
    save_named(cfg, 'policy.py', 'drop', 'OSError')
    start = commit(tmp_path, 'sign the registered entry')
    write(tmp_path, 'policy.py', ORIGINAL.replace('except OSError:', 'except OSError as error:'))
    assert not evaluate(cfg, start).impacts
    write(tmp_path, 'policy.py', ORIGINAL.replace('        pass', '        return None'))
    changed = evaluate(cfg, start)
    assert not changed.red and len(changed.impacts) == 1
    assert changed.impacts[0].text == ('policy.py:drop:OSError handler body changed since task start. '
                                      'Its recorded reason is unchanged since task start. Check the rationale against the current handler.')
    path = ledger.path(cfg)
    path.write_text(path.read_text(encoding='utf-8').replace(REASON,
                    'The caller receives no alternate outcome and stored content remains unchanged.'), encoding='utf-8')
    changed = evaluate(cfg, start)
    assert not changed.red and len(changed.impacts) == 1
    assert 'Its recorded reason also changed since task start.' in changed.impacts[0].text


def test_changed_legacy_body_reports_the_reason_and_review_against_the_same_baseline(tmp_path, capsys):
    file = 'src/recover.py'
    key = f'{file}:recover:OSError'
    old_code = "def recover(read):\n    try:\n        return read()\n    except OSError:\n        return 'original'\n"
    new_code = old_code.replace("'original'", "'unavailable'")
    reason = 'On an OSError the caller displays the original sentinel to indicate the reading is unavailable.'
    review = 'The previous review confirms original is the only historical sentinel accepted by the display.'
    new_reason = 'On an OSError the caller now displays the unavailable sentinel instead of the original sentinel.'
    new_review = 'This review covers the new unavailable sentinel returned by the modified handler on the same error.'

    def set_record(why, checked, *, spacing=' '):
        value = [*ledger._entry_lines(key, 1, why, ledger.LEGACY_RULE), f'reviewed{spacing}= {ledger._quote(checked)}']
        write(tmp_path, ledger.LEDGER, '\n'.join(value) + '\n')

    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    write(tmp_path, file, old_code)
    git(tmp_path, 'init', '-q', '-b', 'main')
    commit(tmp_path, 'Commit the original handler')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    assert cli.main(['ledger', 'init'], cwd=tmp_path) == 0
    set_record(reason, review)
    commit(tmp_path, 'Commit the documented rationale')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    capsys.readouterr()
    cases = (
        (new_code, reason, review, 'Its recorded reason and review are unchanged since task start.'),
        (new_code, new_reason, review, 'Its recorded reason also changed since task start.'),
        (new_code, reason, new_review, 'Its recorded review also changed since task start.'),
        (new_code, new_reason, new_review, 'Its recorded reason and review also changed since task start.'),
        (old_code, new_reason, new_review, ''),
    )
    for body, why, checked, claim in cases:
        write(tmp_path, file, body)
        set_record(why, checked, spacing='   ')
        for argv in (['ledger', 'check'], ['check', '--static', '--all']):
            assert cli.main(argv, cwd=tmp_path) == 0
            terminal = capsys.readouterr().out
            assert '0 red' in terminal
            impacts = [line for line in terminal.splitlines() if line.startswith('impact: ')]
            if argv[0] == 'check' and (why != reason or checked != review):
                assert not impacts and len([line for line in terminal.splitlines() if line.startswith('loosened: ')]) == 1, terminal
                assert cli.main(['show', '--last'], cwd=tmp_path) == 0
                details = capsys.readouterr().out
                evidence = f'{key} handler body changed since task start.'
                assert bool(claim) == (evidence in details), details
                if claim:
                    assert claim in details
            elif claim:
                assert len(impacts) == 1 and 'handler body changed since task start.' in impacts[0] and claim in impacts[0], terminal
            else:
                assert not impacts, terminal


def test_changed_handler_has_neutral_advice_without_a_readable_baseline_rationale(tmp_path):
    file = 'src/recover.py'
    key = f'{file}:recover:OSError'
    code = 'def recover(read):\n    try:\n        return read()\n    except OSError:\n        return None\n'
    write(tmp_path, file, code)
    write(tmp_path, 'AGENTS.md', AUTHORITY + '\n')
    git(tmp_path, 'init', '-q', '-b', 'main')
    write(tmp_path, ledger.LEDGER, '')
    absent = commit(tmp_path, 'Commit without a rationale entry')
    (tmp_path / ledger.LEDGER).write_bytes(b'\xff\n')
    unreadable = commit(tmp_path, 'Commit an unreadable catalog for the negative control')
    write(tmp_path, file, code.replace('return None', 'return 0'))
    write(tmp_path, ledger.LEDGER, '\n'.join(ledger._entry_lines(key, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))))
    cfg = load_config(tmp_path)
    for baseline in (absent, unreadable):
        result = evaluate(cfg, baseline)
        assert not result.red and len(result.impacts) == 1
        assert 'handler body changed since task start. Its recorded rationale could not be compared with the task baseline.' in result.impacts[0].text
        assert ('invalid start byte' in result.impacts[0].text) == (baseline == unreadable)


def test_inline_typescript_import_type_suggests_an_alias_but_leaves_the_ledger_unverified(tmp_path, capsys):
    probe = 'tests/probe.test.ts'
    inline = """\
export async function read(original: <T>() => Promise<T>) {
  return await original<typeof import('./module')>();
}
"""
    alias = "type Module = typeof import('./module');\n" + inline.replace("typeof import('./module')", 'Module')
    write(tmp_path, ledger.LEDGER, '')
    write(tmp_path, 'tests/module.ts', 'export const value = 42;\n')
    write(tmp_path, probe, inline)
    git(tmp_path, 'init', '-q', '-b', 'main')
    commit(tmp_path, 'TypeScript grammar sample')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    capsys.readouterr()

    prefix = f'not checked: {probe} is unverified: source parse failed: grammar contains '
    assert cli.main(['ledger', 'check'], cwd=tmp_path) == 0
    summary, issue = capsys.readouterr().out.splitlines()
    assert summary.endswith('0 red, 1 unverified')
    assert issue.startswith(prefix + 'ERROR at 2:50 (">()"); tree-sitter-typescript ')
    hint = 'Try declaring `type Module = typeof import("...")` and calling with `<Module>()`.'
    assert issue.endswith(f'facts are partial syntax only. {hint}')

    write(tmp_path, probe, alias)
    assert cli.main(['ledger', 'check'], cwd=tmp_path) == 0
    assert capsys.readouterr().out.splitlines() == [
        'FlowGuard fallback ledger: 0 entries (0 legacy), 0 code handlers; 0 red, 0 unverified']

    write(tmp_path, probe, alias + 'function fallback(work: () => number) { try { return work(); } catch { return 0; } }\n')
    assert cli.main(['ledger', 'check'], cwd=tmp_path) == 1
    checked = capsys.readouterr().out
    assert '1 code handler; 1 red, 0 unverified' in checked
    assert f'{probe}:fallback:any' in checked

    unrelated = ((inline.replace("'./module'", 'path'), 'ERROR at 2:44 (">()")'),
                 ('const invalid = ;\n// ' + inline.splitlines()[1] + '\n', 'ERROR at 1:15 ("=")'))
    for broken, diagnostic in unrelated:
        write(tmp_path, probe, broken)
        assert cli.main(['ledger', 'check'], cwd=tmp_path) == 0
        summary, issue = capsys.readouterr().out.splitlines()
        assert summary.endswith('0 red, 1 unverified')
        assert issue.startswith(prefix + diagnostic + '; tree-sitter-typescript ')
        assert issue.endswith('; facts are partial syntax only')


def test_static_receipt_names_each_unverified_ledger_source(tmp_path, capsys):
    from flowguard.intent import cache, signals

    first, second = 'first/source.py', 'second/source.py'
    write(tmp_path, ledger.LEDGER, '')
    for file in (first, second):
        write(tmp_path, file, 'def broken(:\n')
    git(tmp_path, 'init', '-q', '-b', 'main')
    commit(tmp_path, 'two independently unreadable ledger sources')

    assert cli.main(['check', '--static', '--all'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    expected = [file for file in (first, second) if f'ledger {file} (unverified agreements or checks)' in output]
    assert expected == [first, second], output
    receipt, = cache.read_runs(load_config(tmp_path))
    saved = [line for line in receipt['lines'] if signals.not_compared_details(line['detail'])[0] == 'needs_review']
    assert [line['places'][0] for line in saved] == [first, second], saved
    assert all('source parse failed' in ' '.join(line['detail']) for line in saved), saved

    assert cli.main(['show', '--last'], cwd=tmp_path) == 0
    last = capsys.readouterr().out
    assert all(f'ledger {file}' in last for file in (first, second)), last
    assert "FlowGuard could not read this file's handlers: review its exceptional paths by reading the code" in last, last
    assert 'flowguard:not-compared:' not in last, last

    write(tmp_path, first, 'def restored():\n    return 1\n')
    assert cli.main(['check', '--static', '--all'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    assert f'ledger {first}' not in output and f'ledger {second}' in output, output


def test_definitely_raising_same_file_helpers_are_not_fallbacks(tmp_path):
    cfg = fixture(tmp_path, initialized=False)
    write(tmp_path, 'policy.py', """\
def fail(message):
    raise ValueError(message)

def handle(work):
    try:
        work()
    except OSError:
        fail("bad state")

def handle_shadowed(work, fail):
    try:
        work()
    except OSError:
        fail("bad state")
""")
    write(tmp_path, 'handlers.ts', """\
function failWithError(id: string): never { throw new Error(id); }
function canReturn(id: string): never { if (id) throw new Error(id); return null as never; }
export function first(id: string, work: () => void) {
  try { work(); } catch (error) { failWithError(id); }
}
export function second(id: string, work: () => void) {
  try { work(); } catch (error) { return failWithError(id); }
}
export async function third(id: string, work: () => void) {
  try { work(); } catch (error) { return await failWithError(id); }
}
export function fourth(id: string, work: () => void) {
  try { work(); } catch (error) { return canReturn(id); }
}
export function fifth(work: () => void) {
  try { work(); } catch (error) { return null; }
}
export function shadowed(work: () => void, failWithError: (id: string) => unknown) {
  try { work(); } catch (error) { return failWithError("test"); }
}
export function Panel() {
  const update = useCallback(async () => { try { updateRecord(); } catch(error) { return null; } }, []);
  return update;
}
""")
    with closing(build(tmp_path, workers=1)) as graph:
        found, unread = ledger.fallbacks(cfg, graph)
    assert not unread
    assert set(found) == {'handlers.ts:fourth:any', 'handlers.ts:fifth:any', 'handlers.ts:Panel:any',
                          'handlers.ts:shadowed:any', 'policy.py:handle_shadowed:OSError'}
    assert found['handlers.ts:Panel:any'][0].callback == ('update', 'useCallback')
    keys = ['policy.py:handle:OSError', *[f'handlers.ts:{name}:any' for name in ('first', 'second', 'third')]]
    entries = [key for key in found] + keys
    write(tmp_path, ledger.LEDGER, '\n'.join(line for key in entries
          for line in ledger._entry_lines(key, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))))
    result = evaluate(cfg)
    assert len(result.red) == len(keys)
    assert all('always raises through' in finding.text for finding in result.red)
    write(tmp_path, ledger.LEDGER, '\n'.join(line for key in found
          for line in ledger._entry_lines(key, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))))
    assert not evaluate(cfg).red


def test_callback_diagnostics_keep_the_enclosing_function_key(tmp_path):
    cfg = fixture(tmp_path, initialized=False)
    write(tmp_path, 'panel.ts', """\
export function Panel() {
  const update = useCallback(async () => { try { updateRecord(); } catch (error) { return null; } }, []);
  return update;
}
""")
    right, wrong = 'panel.ts:Panel:any', 'panel.ts:update:any'
    where = 'in the callback useCallback receives for const update; handlers in a callback count for the enclosing named function Panel'
    write(tmp_path, ledger.LEDGER, ledger.HEADER)
    result = evaluate(cfg)
    new = next(finding for finding in result.red if 'panel.ts' in finding.text)
    assert 'New unregistered fallback:' in new.text and where in new.text
    write(tmp_path, ledger.LEDGER, '\n'.join(ledger._entry_lines(wrong, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))))
    result = evaluate(cfg)
    unmatched, = [finding for finding in result.red if finding.text.startswith('Ledger entry has no matching fallback:')]
    assert where in unmatched.text and wrong in unmatched.text
    write(tmp_path, ledger.LEDGER, '\n'.join(ledger._entry_lines(right, 1, REASON, dict(file='AGENTS.md', text=AUTHORITY))))
    result = evaluate(cfg)
    assert all('panel.ts' not in finding.text for finding in result.red)


def test_ledger_distinguishes_unmatched_new_entry_from_proven_fallback_removal(tmp_path, capsys):
    file = 'src/counter.ts'
    key = f'{file}:readCounter:any'
    no_catch = 'export function readCounter(read: () => number) { return read(); }\n'
    catch = 'export function readCounter(read: () => number) { try { return read(); } catch { return 0; } }\n'
    raises = 'export function readCounter(read: () => number) { try { return read(); } catch (error) { throw error; } }\n'
    partial = catch.replace('return 0;', 'return @;')
    rule = 'The optional counter falls back to zero when its data is unavailable.'
    listing = '\n'.join(ledger._entry_lines(key, 1, rule, dict(file='policy.md', text=rule))) + '\n'
    cases = (
        ('new-unmatched', no_catch, '', '0 code handlers; 0 red, 0 unverified', 'Ledger entry has no matching fallback'),
        ('removed', catch, listing, '1 code handler; 0 red, 0 unverified', 'Code disappeared'),
        ('partial-history', partial, listing, '1 code handler; 0 red, 1 unverified', 'Ledger entry has no matching fallback'),
    )
    for name, old, registration, initial, heading in cases:
        root = tmp_path / name
        write(root, '.gitignore', '.flowguard/cache/\n')
        write(root, file, old)
        write(root, ledger.LEDGER, registration)
        write(root, 'policy.md', rule + '\n')
        git(root, 'init', '-q', '-b', 'main')
        commit(root, 'Commit the TypeScript baseline')
        assert cli.main(['new-task'], cwd=root) == 0
        capsys.readouterr()
        if not registration:
            write(root, file, raises)
        assert cli.main(['ledger', 'check'], cwd=root) == 0
        assert initial in capsys.readouterr().out

        write(root, file, raises if not registration else no_catch)
        write(root, ledger.LEDGER, listing)
        assert cli.main(['ledger', 'check'], cwd=root) == 1
        output = capsys.readouterr().out
        assert f'red: {heading}: ledger entry "{key}"' in output
        assert 'remove this entry from .flowguard/ledger.toml' in output

        if name == 'removed':
            write(root, file, 'export function readCounter(read: () => number) { @\n')
            assert cli.main(['ledger', 'check'], cwd=root) == 0
            output = capsys.readouterr().out
            assert f'not checked: {key} is unverified: source parse failed' in output
            assert '0 code handlers; 0 red, 1 unverified' in output and 'Code disappeared' not in output


def test_shallow_history_cannot_turn_boundary_keys_into_legacy(tmp_path):
    source, shallow = tmp_path / 'history', tmp_path / 'shallow'
    fixture(source)
    commit(source, 'first ledger')
    write(source, 'notes.txt', 'Later commit\n')
    commit(source, 'advance branch')
    git(tmp_path, 'clone', '--quiet', '--depth=1', source.as_uri(), str(shallow))
    result = evaluate(load_config(shallow))
    assert not result.red
    assert any('the history is shallow; the first commit of .flowguard/ledger.toml is not known here (fetch-depth 0)' in item
               for item in result.grey)


def test_legacy_markers_preserve_mixed_current_entries_and_original_history(tmp_path, capsys):
    cfg = fixture(tmp_path, initialized=False)
    path = ledger.path(cfg)
    assert cli.main(['ledger', 'check'], cwd=tmp_path) == 0
    assert cli.main(['check', '--static', '--all'], cwd=tmp_path) == 0
    assert not path.exists()
    assert cli.main(['ledger', 'init'], cwd=tmp_path) == 0
    capsys.readouterr()
    fresh = path.read_text(encoding='utf-8')
    assert '# New handlers' in fresh and fresh.count('\nrule = "legacy"\n') == 3
    assert 'rule = "旧账"' not in fresh

    old_reason = 'The original importer labels this empty result as 旧账 for operators during the daily report.'
    review = 'The reviewer checked the historical importer and confirmed that the 旧账 label remains meaningful.'
    quoted = '旧账'
    write(tmp_path, 'policy.md', quoted + '\n')
    historical = fresh.replace('\nrule = "legacy"\n', '\nrule = "旧账"\n')
    historical = historical.replace(ledger._quote(ledger.LEGACY_REASON), ledger._quote(old_reason))
    path.write_text(historical, encoding='utf-8', newline='\n')
    first = commit(tmp_path, 'Record the three legacy keys with the original Chinese marker')
    assert evaluate(cfg, first).red == []

    drop, choose, dispatch = 'policy.py:drop:OSError', 'policy.py:choose:(OSError, RuntimeError)', 'policy.py:dispatch:Exception'
    named_rule = dict(file='policy.md', text=quoted)
    current = '\n\n'.join((
        '\n'.join(ledger._entry_lines(drop, 1, old_reason, 'legacy')),
        '\n'.join(ledger._entry_lines(choose, 1, old_reason, named_rule)),
        f'["{dispatch}"]\ncount = 1\nrule = "旧账"\nreason = {ledger._quote(old_reason)}\nreviewed = {ledger._quote(review)}',
    )) + '\n'
    path.write_text(current, encoding='utf-8', newline='\n')
    assert git(tmp_path, 'show', f'{first}:{ledger.LEDGER}').decode() == historical
    entries, red, _, _ = ledger.parse(current)
    assert not red and entries[drop].legacy and entries[dispatch].legacy and not entries[choose].legacy
    assert entries[dispatch].rule == quoted and entries[choose].rule == ('policy.md', quoted)
    assert all(entry.reason == old_reason for entry in entries.values()) and entries[dispatch].reviewed == review
    assert ledger._entry_lines(dispatch, 1, old_reason, quoted)[-1] == 'rule = "legacy"'

    result = evaluate(cfg, first)
    assert not result.red and not result.grey and not result.impacts and not result.before
    assert (result.entries, result.legacy, result.reviewed, result.fallbacks) == (3, 2, 1, 3)
    assert result.production_legacy['total'] == 1
    assert cli.main(['ledger', 'check'], cwd=tmp_path) == 0
    assert '3 entries (2 legacy, 1 of them reviewed), 3 code handlers; 0 red, 0 unverified' in capsys.readouterr().out
    assert path.read_bytes() == current.encode('utf-8')

    write(tmp_path, 'policy.md', 'legacy\n')
    changed = evaluate(cfg, first)
    assert len(changed.red) == 1 and 'rule sentence "旧账" is missing from policy.md' in changed.red[0].text
    write(tmp_path, 'policy.md', quoted + '\n')
    write(tmp_path, 'policy.py', ORIGINAL + ORIGINAL[ORIGINAL.index('def dispatch('):].replace('dispatch(', 'new_dispatch('))
    extra = '\n'.join(ledger._entry_lines('policy.py:new_dispatch:Exception', 1, old_reason, 'legacy'))
    path.write_text(current + '\n' + extra + '\n', encoding='utf-8')
    expanded = evaluate(cfg, first)
    assert len(expanded.red) == 1 and expanded.red[0].text.startswith('Only ledger init may record legacy entries:')
    assert f'the first commit of {ledger.LEDGER} ({first[:12]}) records 0' in expanded.red[0].text


def test_separate_first_additions_vouch_for_the_larger_count(tmp_path):
    cfg = fixture(tmp_path, initialized=False)
    initial = git(tmp_path, 'rev-parse', 'HEAD').decode().strip()
    original = 'def notify(work):\n    try: work()\n    except OSError: pass\n'
    write(tmp_path, 'original.py', original)
    with closing(build(tmp_path, workers=1)) as graph:
        ledger.init(cfg, graph)
    path = ledger.path(cfg)
    old = path.read_text(encoding='utf-8').replace('\nrule = "legacy"\n', '\nrule = "旧账"\n')
    path.write_text(old, encoding='utf-8', newline='\n')
    left = commit(tmp_path, 'initialize on main')
    git(tmp_path, 'switch', '-qc', 'second', initial)
    write(tmp_path, 'extra.py', 'def notify(work):\n    try: work()\n    except OSError: pass\n')
    with closing(build(tmp_path, workers=1)) as graph:
        ledger.init(cfg, graph)
    right = commit(tmp_path, 'initialize independently')
    git(tmp_path, 'merge', '-q', '--no-ff', '-s', 'ours', 'main', '-m', 'combine independent histories')
    write(tmp_path, 'original.py', original)
    current = path.read_text(encoding='utf-8')
    restored = '\n'.join(ledger._entry_lines('original.py:notify:OSError', 1, ledger.LEGACY_REASON, 'legacy'))
    path.write_text(current + '\n' + restored + '\n', encoding='utf-8', newline='\n')
    result = evaluate(cfg)
    assert not result.red and not result.grey
    note, = result.notes
    assert 'was first added twice' in note and left[:12] in note and right[:12] in note
    assert 'legacy entries are compared with both' in note


def test_reinitializing_a_deleted_ledger_cannot_expand_first_committed_legacy(tmp_path):
    cfg = fixture(tmp_path)
    original = commit(tmp_path, 'first ledger')
    ledger.path(cfg).unlink()
    commit(tmp_path, 'drop ledger')
    write(tmp_path, 'policy.py', ORIGINAL + """
def another(operation):
    try:
        operation()
    except Exception:
        return None
""")
    with closing(build(tmp_path, workers=1)) as graph:
        ledger.init(cfg, graph)
    result = evaluate(cfg)
    red, = result.red
    assert 'policy.py:another:Exception' in red.text
    assert f'the first commit of .flowguard/ledger.toml ({original[:12]}) records 0' in red.text


def test_a_removed_legacy_handler_cannot_be_restored_in_a_later_task(tmp_path, capsys):
    cfg = fixture(tmp_path)
    path = ledger.path(cfg)
    original = path.read_text(encoding='utf-8')
    commit(tmp_path, 'first ledger')
    key = 'policy.py:dispatch:Exception'
    entry = '\n'.join(ledger._entry_lines(key, 1, ledger.LEGACY_REASON, ledger.LEGACY_RULE)) + '\n'
    assert entry in original
    write(tmp_path, 'policy.py', ORIGINAL.partition('\ndef dispatch(')[0])
    write(tmp_path, ledger.LEDGER, original.replace(entry, ''))
    baseline = commit(tmp_path, 'remove a broad handler and its entry')
    assert cli.main(['new-task'], cwd=tmp_path) == 0
    assert not evaluate(cfg, baseline).red
    capsys.readouterr()

    write(tmp_path, 'policy.py', ORIGINAL)
    write(tmp_path, ledger.LEDGER, original)
    assert cli.main(['check', '--static'], cwd=tmp_path) == 1
    red, = [line for line in capsys.readouterr().out.splitlines() if line.startswith('red: ledger:')]
    assert key in red and f'the task baseline ({baseline[:12]}) records 0' in red


def test_a_reduced_legacy_count_cannot_grow_back_to_its_original_size(tmp_path):
    cfg = fixture(tmp_path, initialized=False)
    extra_catch = '        pass\n    try:\n        path.unlink()\n    except OSError:\n        pass\n'
    twice = ORIGINAL.replace('        pass\n', extra_catch)
    write(tmp_path, 'policy.py', twice)
    with closing(build(tmp_path, workers=1)) as graph:
        ledger.init(cfg, graph)
    path = ledger.path(cfg)
    original = path.read_text(encoding='utf-8')
    commit(tmp_path, 'first ledger lists both handlers')
    key = 'policy.py:drop:OSError'
    heading = f'["{key}"]\ncount = '
    assert heading + '2' in original
    reduced = original.replace(heading + '2', heading + '1')
    write(tmp_path, 'policy.py', ORIGINAL)
    write(tmp_path, ledger.LEDGER, reduced)
    baseline = commit(tmp_path, 'shrink a legacy entry to one handler')
    assert not evaluate(cfg, baseline).red

    write(tmp_path, 'policy.py', twice)
    write(tmp_path, ledger.LEDGER, original)
    red, = evaluate(cfg, baseline).red
    assert key in red.text and f'the task baseline ({baseline[:12]}) records 1' in red.text

    # The remaining narrow handler can still be registered with a reason and a written rule.
    write(tmp_path, 'policy.py', ORIGINAL)
    save_named(cfg, 'policy.py', 'drop', 'OSError')
    assert not evaluate(cfg, baseline).red
