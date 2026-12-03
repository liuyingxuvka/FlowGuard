"""Archived bytes protected by actual Git history rather than the mutable worktree."""

import hashlib
import json
import shutil

import pytest

from _pure_helpers import call, git, project, write
from flowguard.map.common import MapError
from flowguard.map.records import integrity_problem
from flowguard.map.requests import REQUEST_DIR, owner_words, retire_request, store_request, validate_request_links


WORDS = b'Keep exactly three stock items.\n'
BODY = REQUEST_DIR / 'R1.md'
META = BODY.with_suffix('.json')


def start(root):
    project(root)
    git(root, 'init', '-qb', 'main')
    commit(root, 'seed project')
    return root


def commit(root, subject):
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', subject)
    return git(root, 'rev-parse', 'HEAD').decode().strip()


def quote(root):
    write(root, '.flowguard/rules.toml',
          '[rule.stock]\ntext = "Keep a stock limit."\nsource = \'R1 "exactly three"\'\n')


def edited_pair(root):
    raw = b'Keep exactly three stock items. Also add ten more.\n'
    (root / BODY).write_bytes(raw)
    meta = json.loads((root / META).read_bytes())
    (root / META).write_text(json.dumps(dict(meta, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())),
                             encoding='utf-8')


def test_intent_to_add_is_an_unstaged_placeholder_but_a_staged_empty_file_is_an_edit(tmp_path, capsys):
    root = start(tmp_path / 'project')
    store_request(root, WORDS, identifier='R1')
    quote(root)
    git(root, 'add', '-N', '--', BODY.as_posix(), META.as_posix())
    assert integrity_problem(root, BODY) is None
    _, shown, _ = call(root, capsys, 'show', 'rules')
    assert '(quote found in R1)' in shown and 'intent-to-add, not staged' in shown and 'checkout --' not in shown
    _, listed, _ = call(root, capsys, 'req', 'list')
    assert 'local first-write receipt only' in listed and 'intent-to-add, not staged' in listed
    assert 'checkout --' not in listed and (root / BODY).read_bytes() == WORDS

    git(root, 'add', '--', BODY.as_posix(), META.as_posix())
    assert integrity_problem(root, BODY) is None
    assert 'intent-to-add' not in call(root, capsys, 'req', 'list')[1]
    (root / BODY).write_bytes(b'')
    git(root, 'add', '--', BODY.as_posix())
    (root / BODY).write_bytes(WORDS)
    assert 'index bytes changed' in integrity_problem(root, BODY)
    assert 'checkout --' not in call(root, capsys, 'req', 'list')[1]


def first_in_merge(tmp_path):
    root = start(tmp_path / 'project')
    git(root, 'branch', 'other')
    write(root, 'main.txt', 'main progress\n')
    commit(root, 'main progress')
    git(root, 'switch', 'other')
    write(root, 'other.txt', 'other progress\n')
    commit(root, 'other progress')
    git(root, 'switch', 'main')
    git(root, 'merge', '--no-commit', 'other')
    store_request(root, WORDS, identifier='R1')
    return root


def test_first_add_in_merge_is_a_first_commit_and_readding_does_not_replace_it(tmp_path, capsys):
    root = first_in_merge(tmp_path)
    assert 'local first-write receipt only' in call(root, capsys, 'req', 'list')[1]
    commit(root, 'merge stores the original')
    clone = tmp_path / 'clone'
    git(tmp_path, 'clone', '-q', str(root), str(clone))
    assert 'stored (Git first commit)' in call(clone, capsys, 'req', 'list')[1]
    edited_pair(clone)
    assert 'immutable file bytes changed' in integrity_problem(clone, BODY)
    raw = (clone / BODY).read_bytes()
    metadata = (clone / META).read_bytes()
    (clone / BODY).unlink()
    (clone / META).unlink()
    commit(clone, 'remove record')
    (clone / BODY).write_bytes(raw)
    (clone / META).write_bytes(metadata)
    commit(clone, 'readd different bytes')
    assert 'immutable file bytes changed' in integrity_problem(clone, BODY)


@pytest.mark.parametrize('same_bytes', [False, True])
def test_incomparable_originals_must_agree_in_bytes(tmp_path, same_bytes):
    root = start(tmp_path / 'project')
    git(root, 'branch', 'other')
    git(root, 'switch', 'other')
    path = root / BODY
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / '.gitattributes').write_text('*.md -text\n', encoding='utf-8')
    path.write_bytes(WORDS if same_bytes else b'A second version.\n')
    other = commit(root, 'other original')
    git(root, 'switch', 'main')
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / '.gitattributes').write_text('*.md -text\n', encoding='utf-8')
    path.write_bytes(WORDS)
    primary = commit(root, 'main original')
    git(root, 'merge', '-X', 'ours', '--no-edit', 'other')
    if same_bytes:
        assert integrity_problem(root, BODY) is None
    else:
        with pytest.raises(MapError, match='two originals of') as error:
            integrity_problem(root, BODY)
        assert primary in str(error.value) and other in str(error.value)


def test_original_at_a_shallow_boundary_is_reported_as_unverifiable(tmp_path, capsys):
    root = start(tmp_path / 'project')
    store_request(root, WORDS, identifier='R1')
    quote(root)
    commit(root, 'store original and quote')
    clone = tmp_path / 'shallow'
    git(tmp_path, 'clone', '-q', '--depth', '1', root.as_uri(), str(clone))
    _, listed, _ = call(clone, capsys, 'req', 'list')
    assert 'stored, unverifiable here: the history is shallow' in listed
    _, rules, _ = call(clone, capsys, 'show', 'rules')
    assert '(quote found in R1; original unverifiable here)' in rules and '(quote found in R1)' not in rules


def test_duplicate_id_explains_the_owner_and_leaves_existing_bytes(tmp_path, capsys):
    root = start(tmp_path / 'project')
    store_request(root, WORDS, identifier='R1')
    message = tmp_path / 'message.txt'
    message.write_bytes(WORDS)
    code, _, errors = call(root, capsys, 'req', 'add', str(message), '--id', 'R1')
    assert code == 2 and 'the same bytes are stored as R1' in errors and 'R2 is free' in errors
    message.write_bytes(b'Other words.\n')
    code, _, errors = call(root, capsys, 'req', 'add', str(message), '--id', 'R1')
    assert code == 2 and '.flowguard/requests/R1.md' in errors and 'same bytes' not in errors
    assert (root / BODY).read_bytes() == WORDS
    (root / BODY).unlink()
    (root / META).unlink()
    code, _, errors = call(root, capsys, 'req', 'add', str(message), '--id', 'R1')
    assert code == 2 and 'first-write receipt of the deleted .flowguard/requests/R1.md' in errors
    assert not (root / BODY).exists() and not (root / META).exists()


def test_deleted_local_retirement_of_other_bytes_does_not_retire_merged_original(tmp_path, capsys):
    root = start(tmp_path / 'project')
    incoming = tmp_path / 'incoming'
    git(tmp_path, 'clone', '-q', str(root), str(incoming))
    store_request(incoming, WORDS, identifier='R1')
    commit(incoming, 'store the owner words')
    store_request(root, b'Local draft that the owner never said.\n', identifier='R1')
    retire_request(root, 'R1')
    shutil.rmtree(root / REQUEST_DIR)
    git(root, 'fetch', str(incoming), 'main')
    git(root, 'merge', '--ff-only', 'FETCH_HEAD')
    reason = 'stored; a retire record for other bytes of R1 existed only in this checkout (deleted, receipt only)'
    assert reason in call(root, capsys, 'req', 'list')[1]
    assert 'OWNER R1' in call(root, capsys, 'show', 'R1')[1]
    validate_request_links(root, [dict(id='R1', part=False)])
    moved = tmp_path / 'moved'
    root.rename(moved)
    assert reason in call(moved, capsys, 'req', 'list')[1]
    assert not owner_words(moved)['rows'][0]['retired']


def test_a_listing_reads_one_additions_log_for_all_archived_paths(tmp_path, capsys, monkeypatch):
    from flowguard.map import records

    root = start(tmp_path / 'project')
    store_request(root, WORDS, identifier='R1')
    store_request(root, b'Keep the item count visible.\n', identifier='R2')
    commit(root, 'commit two originals')
    calls = []
    real_git_run = records.git_run

    def recorded(root, *args, **kwargs):
        if args[0] == 'log' and '--diff-filter=A' in args:
            calls.append(args)
        return real_git_run(root, *args, **kwargs)

    monkeypatch.setattr(records, 'git_run', recorded)
    code, listed, errors = call(root, capsys, 'req', 'list')
    assert code == 0 and not errors
    assert '2 Git first commit' in listed
    assert len(calls) == 1 and '-m' in calls[0] and calls[0][-1] == REQUEST_DIR.as_posix()
