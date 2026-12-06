"""Retained Git object/path/worktree failures, without target or change-selection owners."""
from __future__ import annotations
import os
import stat
import subprocess
import sys
import pytest
from flowguard.map.common import (GitBatchUnavailable, GitObjects, MapError, git_blob, git_blobs, git_common_directory,
                                  git_files, git_head, git_path_object, git_read_scope, git_renames, git_run)
from test_reported_failures import _failing_git, _git
from _pure_helpers import write

def _committed_shelf_project(tmp_path):
    root = tmp_path / 'repo'
    write(root, 'shelf/loans.py', 'def value(): return 1\n')
    write(root, 'shelf/catalog.py', 'VALUE = 1\n')
    _git(root, 'init', '-q')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-qm', 'base')
    return root

def test_one_live_git_batch_reads_raw_late_paths_from_a_nested_project(tmp_path):
    root = _committed_shelf_project(tmp_path)
    nested = root / 'shelf'
    raw = bytes(range(256)) * 4097
    name = 'late\nrequest\twith space'
    raw_file = tmp_path / 'raw'
    raw_file.write_bytes(raw)
    oid = _git(root, 'hash-object', '-w', str(raw_file)).decode().strip()
    # Git itself can store these bytes in an index path even on Windows.
    _git(root, 'config', 'core.protectNTFS', 'false')
    _git(root, 'update-index', '--add', '--cacheinfo', '100644', oid, f'shelf/{name}')
    write(root, 'loans.py', 'outside the nested project\n')
    _git(root, 'add', '--', 'loans.py')
    _git(root, 'commit', '-qm', 'binary')
    revision = _git(root, 'rev-parse', 'HEAD').decode().strip()

    with GitObjects(nested) as objects:
        try:
            commit = objects.info(revision + '^{commit}')
        except GitBatchUnavailable:
            # Validate the installed Git's fallback path rather than assuming -Z exists.
            assert git_blob(nested, revision, name) == raw
            with pytest.raises(GitBatchUnavailable):
                objects.read(oid)
            return
        assert commit.oid == revision and commit.kind == 'commit' and commit.data is None
        process = objects._process
        assert objects.read(revision + ':./loans.py').data == git_blob(nested, revision, 'loans.py')
        assert objects.read(revision + ':./absent.py') is None
        assert objects.read(revision + ':./' + name).data == raw
        assert objects.read(git_path_object(nested, ':', name)).oid == oid
        assert objects._process is process and process.poll() is None
    assert process.returncode == 0 and process.stdin.closed and process.stdout.closed


@pytest.mark.parametrize('kind, child, expected', [
    (GitBatchUnavailable, "sys.stderr.write(\"error: unknown switch `Z'\\n\"); sys.exit(129)",
     'installed Git does not support NUL-delimited object commands'),
    (MapError, "sys.stdout.buffer.write(b'0' * 40 + b' blob 8\\0short'); "
               "sys.stderr.write('advertised blob is truncated\\n'); sys.exit(72)",
     'incomplete Git object (5 of 8 bytes): advertised blob is truncated'),
])
def test_git_batch_failure_is_reaped_without_restarting_it(tmp_path, monkeypatch, kind, child, expected):
    original = subprocess.Popen
    started = []

    def fake_git(command, **kwargs):
        assert command[-4:] == ['cat-file', '--batch-command', '--buffer', '-Z']
        code = "import sys\nrequest = b'contents HEAD:example\\0flush\\0'\nassert sys.stdin.buffer.read(len(request)) == request\n"
        ran = original([sys.executable, '-c', code + child], **kwargs)
        started.append(ran)
        return ran

    monkeypatch.setattr(subprocess, 'Popen', fake_git)
    with GitObjects(tmp_path) as objects:
        for _ in range(2):
            with pytest.raises(kind) as failure:
                objects.read('HEAD:example')
            assert type(failure.value) is kind and expected in str(failure.value)
    assert len(started) == 1 and started[0].returncode is not None
    assert started[0].stdin.closed and started[0].stdout.closed


@pytest.mark.parametrize('child_tail, expected', [
    ("sys.stderr.write('final object store failure\\n'); sys.exit(72)", 'exit status 72: final object store failure'),
    ("sys.stdout.buffer.write(b'unsolicited\\0'); sys.stdout.buffer.flush()", 'unexpected output after the last object'),
])
def test_batch_exit_checks_the_child_even_after_a_complete_frame(tmp_path, monkeypatch, child_tail, expected):
    original = subprocess.Popen

    def fake_git(command, **kwargs):
        code = ("import sys\nrequest = b'contents HEAD:example\\0flush\\0'\n"
                "assert sys.stdin.buffer.read(len(request)) == request\n"
                "sys.stdout.buffer.write(b'0' * 40 + b' blob 0\\0\\0'); sys.stdout.buffer.flush()\n")
        return original([sys.executable, '-c', code + child_tail], **kwargs)

    monkeypatch.setattr(subprocess, 'Popen', fake_git)
    with pytest.raises(MapError) as failure, GitObjects(tmp_path) as objects:
        assert objects.read('HEAD:example').data == b''
        process = objects._process
    assert expected in str(failure.value)
    assert process.returncode is not None and process.stdin.closed and process.stdout.closed


def test_a_missing_base_tree_stops_the_origin_reader_instead_of_reading_no_file(tmp_path):
    root = _committed_shelf_project(tmp_path)
    assert git_blob(root, 'HEAD', 'shelf/absent.py') is None and git_blob(root, ':', 'shelf/absent.py') is None
    tree = _git(root, 'rev-parse', 'HEAD:shelf').decode().strip()
    tree_object = root / '.git/objects' / tree[:2] / tree[2:]
    # Git objects are read-only on Windows; corrupt the same tree deliberately.
    tree_object.chmod(tree_object.stat().st_mode | stat.S_IWRITE)
    tree_object.unlink()
    loans = root / 'shelf/loans.py'
    assert git_blob(root, ':', 'shelf/catalog.py') is not None
    for read in (lambda: git_blob(root, 'HEAD', 'shelf/loans.py'), lambda: git_blob(root, 'HEAD', 'shelf/absent.py')):
        with pytest.raises(MapError, match=tree):
            read()

def test_static_git_scope_matches_nested_checkout_and_refreshes_changed_index(tmp_path):
    root = _committed_shelf_project(tmp_path)
    nested = root / 'shelf'
    head = git_head(nested)
    old_bytes = git_blob(nested, ':', 'loans.py')
    new_bytes = b'def value(): return 2\n'
    _git(root, 'config', 'core.autocrlf', 'false')
    (nested / 'loans.py').write_bytes(new_bytes)
    write(root, 'shelf/intent file.txt', 'unstaged\n')
    write(root, 'shelf/费用.txt', 'untracked\n')
    _git(root, 'add', '-N', 'shelf/intent file.txt')
    commands = [('ls-files', '-z', '-co', '--exclude-standard'), ('ls-files', '-z'),
                ('ls-files', '--others', '--exclude-standard', '-z'), ('ls-files', '--others', '--exclude-standard'),
                ('diff', '--name-only', '--relative', head, '--'),
                ('diff', '--name-only', '-z', '--relative', '--no-renames', head, '--')]

    def evidence():
        return (git_common_directory(nested), git_head(nested), git_files(nested), git_renames(nested, head),
                git_blob(nested, ':', 'intent file.txt'), git_blob(root, head, 'shelf/loans.py'),
                git_blobs(nested, head, ['loans.py', 'catalog.py', 'missing.txt']),
                tuple(git_run(nested, *command).stdout for command in commands))

    before = evidence()
    assert before[4] == b''  # the intent-to-add placeholder is the staged empty blob
    with git_read_scope(nested):
        assert evidence() == before
        assert evidence() == before
        assert git_blob(nested, ':', 'loans.py') == old_bytes
        _git(root, 'add', 'shelf/loans.py')
        assert git_blob(nested, ':', 'loans.py') == new_bytes

    _git(root, 'mv', 'shelf/catalog.py', 'shelf/catalog moved.py')
    moved = evidence()
    assert moved[3] == {'catalog moved.py': 'catalog.py'}
    with git_read_scope(nested):
        assert evidence() == moved


def test_a_repository_git_cannot_give_a_work_tree_is_an_error_not_a_folder_without_git(tmp_path, capsys):
    from flowguard.__main__ import main
    from flowguard.map.common import git_common_directory
    root = _committed_shelf_project(tmp_path)
    _git(root, 'config', 'core.bare', 'true')
    with pytest.raises(MapError, match='must be run in a work tree'):
        git_common_directory(root)
    capsys.readouterr()
    assert main(['req', 'list', '--root', str(root)]) == 2
    assert 'must be run in a work tree' in capsys.readouterr().err

@pytest.mark.skipif(os.name == 'nt', reason='a POSIX shell script stands in for a failing git')
def test_a_failing_git_tree_listing_stops_the_origin_reader_with_gits_own_message(tmp_path, monkeypatch):
    root = _committed_shelf_project(tmp_path)
    _git(root, 'tag', 'v1.0.0')
    _failing_git(tmp_path, monkeypatch, 'ls-tree')
    with pytest.raises(MapError, match='git ls-tree failed in .*simulated ls-tree failure'):
        git_blob(root, 'v1.0.0', 'shelf/loans.py')

@pytest.mark.parametrize('literal', ['0', '1'])
def test_the_path_probe_reads_names_literally_whatever_the_pathspec_setting(tmp_path, monkeypatch, literal):
    """A name with glob characters is that one file, in a commit and in the index, also under GIT_LITERAL_PATHSPECS."""
    from flowguard.map.common import git_blob
    root = tmp_path / 'repo'
    root.mkdir()
    _git(root, 'init', '-q')
    (root / 'axb.py').write_bytes(b'x\n')
    _git(root, 'add', '-A')
    # Git can store this literal path on Windows, whose filesystem cannot.
    source = tmp_path / 'star-blob'
    source.write_bytes(b'star\n')
    blob = _git(root, 'hash-object', '-w', str(source)).decode().strip()
    _git(root, 'config', 'core.protectNTFS', 'false')
    _git(root, 'update-index', '--add', '--cacheinfo', '100644', blob, 'a*b.py')
    _git(root, 'commit', '-qm', 'base')
    monkeypatch.setenv('GIT_LITERAL_PATHSPECS', literal)
    for revision in ('HEAD', ':'):
        assert git_blob(root, revision, 'a*b.py') == b'star\n', revision
        assert git_blob(root, revision, 'a?b.py') is None, revision

def test_the_batch_blob_reader_gives_each_path_what_the_single_reader_gives(tmp_path):
    """`git_blobs` reads many paths of one commit in one batch: the same bytes or None per path as `git_blob`, by
    the path as given, also for a name with glob characters, a link and a folder below the repository's top; after
    a new commit it reads that commit's bytes. A path it cannot read as `git_blob` does (a folder, also one another
    path lies in, a missing blob, every path of a missing commit or tree) is left out, so that `git_blob` reads it
    alone where its caller reads it: None for a folder, which is no file there, else Git's message."""
    from flowguard.map.common import git_blobs
    root = _committed_shelf_project(tmp_path)
    write(root, 'shelf/a*b.py', 'star\n') if os.name != 'nt' else None
    write(root, 'shelf/twin.py', 'VALUE = 1\n')
    if os.name != 'nt':
        os.symlink('loans.py', root / 'shelf/link.py')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-qm', 'more')
    paths = ['shelf/loans.py', 'shelf/catalog.py', 'shelf/twin.py', 'shelf/absent.py', 'shelf/a*b.py', 'shelf/a?b.py',
             'shelf/link.py', 'shelf/loans.py', 'absent/deep.py', 'shelf/../shelf/twin.py']
    for revision in ('HEAD', 'HEAD~1'):
        read = git_blobs(root, revision, paths)
        assert read == {path: git_blob(root, revision, path) for path in paths if '..' not in path}, revision
    assert git_blobs(root / 'shelf', 'HEAD', ['loans.py', 'catalog.py']) == {
        name: git_blob(root / 'shelf', 'HEAD', name) for name in ('loans.py', 'catalog.py')} == {
        'loans.py': b'def value(): return 1\n', 'catalog.py': b'VALUE = 1\n'}
    write(root, 'shelf/loans.py', 'def value(): return 2\n')
    _git(root, 'commit', '-qam', 'edit')
    assert git_blobs(root, 'HEAD', ['shelf/loans.py']) == {'shelf/loans.py': b'def value(): return 2\n'}
    assert git_blobs(root, 'HEAD', []) == {}
    assert git_blobs(root, 'HEAD', ['shelf/catalog.py', 'shelf']) == {'shelf/catalog.py': b'VALUE = 1\n'}
    assert git_blobs(root, 'HEAD', ['shelf']) == {}
    assert git_blob(root, 'HEAD', 'shelf') is None        # a folder is no file there (5.0; 4.3 failed in cat-file)
    assert git_blobs(root, 'f' * 40, ['shelf/loans.py']) == {}
    with pytest.raises(MapError, match='is not in the Git repository'):
        git_blob(root, 'f' * 40, 'shelf/loans.py')
    blob = _git(root, 'rev-parse', 'HEAD:shelf/catalog.py').decode().strip()
    blob_object = root / '.git/objects' / blob[:2] / blob[2:]
    blob_object.chmod(blob_object.stat().st_mode | stat.S_IWRITE)
    blob_object.unlink()
    assert git_blobs(root, 'HEAD', ['shelf/loans.py', 'shelf/catalog.py']) == {'shelf/loans.py': b'def value(): return 2\n'}
    with pytest.raises(MapError, match=blob):
        git_blob(root, 'HEAD', 'shelf/catalog.py')
    tree = _git(root, 'rev-parse', 'HEAD:shelf').decode().strip()
    tree_object = root / '.git/objects' / tree[:2] / tree[2:]
    tree_object.chmod(tree_object.stat().st_mode | stat.S_IWRITE)
    tree_object.unlink()
    assert git_blobs(root, 'HEAD', ['shelf/loans.py', 'shelf/absent.py']) == {}
    with pytest.raises(MapError, match=tree):
        git_blob(root, 'HEAD', 'shelf/absent.py')


def test_a_folder_or_a_submodule_where_a_file_is_asked_is_no_file_there(tmp_path):
    """Planning Tool (2026-11-17), FlowGuard 5.0: a component folder of the task-start commit, read as a file, ended
    the frontend tests before they ran: `git cat-file failed ...: fatal: git cat-file <tree id>: bad file`. At a
    commit or in the index, a folder or a submodule where a file is asked is no file there (None), as for a path Git
    does not list; a tree or blob Git cannot read still stops the reader with Git's message (the tests above)."""
    from flowguard.map.common import git_blobs, git_path_object
    root = _committed_shelf_project(tmp_path)
    commit = _git(root, 'rev-parse', 'HEAD').decode().strip()
    _git(root, 'update-index', '--add', '--cacheinfo', '160000', commit, 'shelf/vendor')      # a submodule's commit
    _git(root, 'commit', '-qm', 'submodule')
    for revision in ('HEAD', ':'):
        assert git_path_object(root, revision, 'shelf') is None and git_blob(root, revision, 'shelf') is None, revision
        assert git_path_object(root, revision, 'shelf/vendor') is None, revision
        assert git_blob(root, revision, 'shelf/vendor') is None, revision
        assert git_blob(root, revision, 'shelf/loans.py') == b'def value(): return 1\n', revision
    assert git_blobs(root, 'HEAD', ['shelf/vendor', 'shelf/loans.py']) == {'shelf/loans.py': b'def value(): return 1\n'}


def test_scoped_head_attachment_uses_the_same_git_launch_as_the_commit(tmp_path, monkeypatch):
    from flowguard.map import common

    root = _committed_shelf_project(tmp_path)
    scope = root / 'shelf'
    launches = []
    run = common._run_git

    def counted(path, args, **kwargs):
        launches.append(args)
        return run(path, args, **kwargs)

    monkeypatch.setattr(common, '_run_git', counted)
    for attached in (True, False):
        if not attached:
            _git(root, 'checkout', '--detach', '-q')
        assert common.git_symbolic_head(scope) is attached
        launches.clear()
        with common.git_read_scope(scope):
            assert common.git_head(scope)
            assert common.git_symbolic_head(scope) is attached
        assert len(launches) == 1 and launches[0][0] == 'rev-parse'
