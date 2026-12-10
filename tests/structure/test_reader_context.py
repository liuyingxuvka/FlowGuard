"""Inputs a reader or the TypeScript resolver actually consumes."""

import json
from pathlib import Path
import sys

from flowguard.map.common import git_run
from flowguard.map.inventory import list_files
from flowguard.structure.readers import context
from flowguard.structure.readers.link import resolve_module


def _config(path, target, *, base='.'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'compilerOptions': {'baseUrl': base, 'paths': {'@/*': [target]}}}), encoding='utf-8')


def test_reader_runtime_grammar_and_propagation_follow_the_using_languages(tmp_path, monkeypatch):
    requested = []
    versions = {'tree-sitter': '0.25.2', 'tree-sitter-typescript': '0.23.2'}

    def version(package, *, missing):
        requested.append(package)
        return versions.get(package, missing)

    monkeypatch.setattr(context, 'optional_version', version)
    config = tmp_path / 'pyproject.toml'
    config.write_text('[tool.flowguard]\npropagate = ["notify"]\n', encoding='utf-8')
    languages = ('python', 'javascript', 'typescript', 'tsx', 'sql', 'prisma')
    first = context.reader_contexts(tmp_path, languages)
    assert first['python'] == {'runtime': sys.version}
    assert first['typescript']['binding'] == '0.25.2'
    assert first['typescript']['entry'] == 'language_typescript'
    assert first['tsx']['entry'] == 'language_tsx'
    assert first['javascript']['version'] == 'not installed'
    assert first['tsx']['propagate'] == ['next', 'reject', 'notify']
    assert len(requested) == len(set(requested))
    assert requested.count('tree-sitter-typescript') == 1

    versions['tree-sitter-typescript'] = '0.23.3'
    newer_grammar = context.reader_contexts(tmp_path, languages)
    assert {name for name in languages if first[name] != newer_grammar[name]} == {'typescript', 'tsx'}

    config.write_text('[tool.flowguard]\npropagate = ["notify_owner"]\n', encoding='utf-8')
    newer_config = context.reader_contexts(tmp_path, languages)
    assert {name for name in languages if newer_config[name] != newer_grammar[name]} == {'javascript', 'typescript', 'tsx'}


def test_reader_digest_uses_the_same_context_from_an_existing_path_listing(tmp_path, monkeypatch):
    from flowguard.structure import store

    (tmp_path / 'a.ts').write_text('export const pay = 5;\n', encoding='utf-8')
    _config(tmp_path / 'tsconfig.json', 'src/*')
    expected = store.reader_digest(tmp_path)

    def repeat_inventory(_):
        raise AssertionError('caller already listed the project files')

    monkeypatch.setattr(store, 'list_files', repeat_inventory)
    assert store.reader_digest(tmp_path, paths=['a.ts', 'tsconfig.json']) == expected


def test_resolver_snapshot_picks_tracked_and_new_nearer_ignored_configs_once(tmp_path, monkeypatch):
    git_run(tmp_path, 'init', '-q')
    (tmp_path / '.gitignore').write_text('app/*config.json\n', encoding='utf-8')
    first_file, second_file, sibling = 'app/first.ts', 'app/sub/second.ts', 'other/third.ts'
    files = {'shared/owner.ts', 'local/owner.ts', first_file, second_file, sibling}
    for file in files:
        path = tmp_path / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('export const owner = 1;\n', encoding='utf-8')
    no_config = context.TypeScriptConfigs(tmp_path)
    assert no_config.inputs(first_file) == {'path': '', 'digest': ''}

    tracked = tmp_path / 'tsconfig.json'
    _config(tracked, 'shared/*')
    git_run(tmp_path, 'add', '.gitignore', 'tsconfig.json')
    assert no_config.inputs(second_file) == {'path': '', 'digest': ''}
    assert 'tsconfig.json' in list_files(tmp_path)

    reads = []
    read_bytes = Path.read_bytes

    def read(path):
        reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, 'read_bytes', read)
    shared = context.TypeScriptConfigs(tmp_path)
    original = shared.inputs(first_file)
    assert original['path'] == 'tsconfig.json'
    assert resolve_module(tmp_path, files, '@/owner', second_file, typescript_configs=shared) == 'shared/owner.ts'
    assert shared.inputs(sibling) == original
    assert reads == [tracked]

    ignored = tmp_path / 'app/jsconfig.json'
    _config(ignored, 'local/*', base='..')
    assert 'app/jsconfig.json' not in list_files(tmp_path)
    assert shared.inputs(first_file) == original
    newer = context.TypeScriptConfigs(tmp_path)
    assert newer.inputs(first_file)['path'] == 'app/jsconfig.json'
    assert newer.inputs(second_file) == newer.inputs(first_file) != original
    assert resolve_module(tmp_path, files, '@/owner', second_file, typescript_configs=newer) == 'local/owner.ts'
    assert newer.inputs(sibling) == original
    assert reads.count(ignored) == 1 and reads.count(tracked) == 2

    preferred = tmp_path / 'app/tsconfig.json'
    _config(preferred, 'shared/*', base='..')
    newest = context.TypeScriptConfigs(tmp_path)
    assert newest.inputs(first_file)['path'] == 'app/tsconfig.json'
    assert resolve_module(tmp_path, files, '@/owner', first_file, typescript_configs=newest) == 'shared/owner.ts'
    preferred.unlink()
    assert context.TypeScriptConfigs(tmp_path).inputs(first_file) == newer.inputs(first_file)


def test_unreadable_selected_config_retains_the_actual_diagnostic(tmp_path, monkeypatch):
    config = tmp_path / 'tsconfig.json'
    _config(config, 'src/*')
    ready = context.TypeScriptConfigs(tmp_path).inputs('app.ts')
    read_bytes = Path.read_bytes

    def read(path):
        if path == config:
            raise PermissionError('config denied')
        return read_bytes(path)

    monkeypatch.setattr(Path, 'read_bytes', read)
    blocked = context.TypeScriptConfigs(tmp_path)
    expected = [], 'tsconfig.json: cannot read project config as strict JSON: config denied'
    assert blocked.inputs('app.ts') != ready
    assert blocked.inputs('app.ts')['path'] == 'tsconfig.json'
    assert blocked.paths('app.ts') == context.typescript_paths(tmp_path, 'app.ts') == expected


def test_config_identity_includes_the_resolved_base_url(tmp_path, monkeypatch):
    _config(tmp_path / 'tsconfig.json', 'src/*', base='via')
    resolve = Path.resolve
    target = tmp_path / 'first'

    def resolved(path, *args, **kwargs):
        return target if path == tmp_path / 'via' else resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'resolve', resolved)
    before = context.TypeScriptConfigs(tmp_path)
    assert before.paths('app.ts') == ([('@/*', 'first', 'src/*')], '')
    target = tmp_path / 'second'
    after = context.TypeScriptConfigs(tmp_path)
    assert after.paths('app.ts') == ([('@/*', 'second', 'src/*')], '')
    assert before.inputs('app.ts')['path'] == after.inputs('app.ts')['path'] == 'tsconfig.json'
    assert before.inputs('app.ts')['digest'] != after.inputs('app.ts')['digest']
