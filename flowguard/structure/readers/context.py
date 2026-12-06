"""Project parser inputs: content identities, not compiler execution or a new config format."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import json
import sys
from flowguard.map.common import content_digest
from .common import GRAMMARS, optional_version
from .registry import ECMA


def config_files(files):
    return sorted(p for p in files if Path(p).name in ('compile_commands.json', 'compile_flags.txt', 'CMakeLists.txt')
                  or Path(p).name.startswith(('tsconfig', 'jsconfig')) and p.endswith('.json')
                  or p.endswith(('.csproj', '.props', '.targets')))


PROPAGATE = ('next', 'reject')          # receive a caught error unchanged: the error is handed on


def propagate_names(root):
    """Names that hand a caught TS/JS error on: the defaults plus `[tool.flowguard] propagate`."""
    path = Path(root) / 'pyproject.toml'
    try:
        stat = path.stat()
    except FileNotFoundError:
        return PROPAGATE
    return _configured(str(root), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=8)
def _configured(root, mtime, size):
    from ..store import project_config          # the map's one reader of [tool.flowguard]
    extra = project_config(Path(root)).get('propagate', [])
    if not isinstance(extra, list) or not all(isinstance(name, str) and name for name in extra):
        raise ValueError('[tool.flowguard] propagate must be a list of function names')
    return tuple(dict.fromkeys((*PROPAGATE, *extra)))


def context_digest(root, files):
    packages = {'tree-sitter', *(item[1] for item in GRAMMARS.values())}
    versions = {name: optional_version(name, missing='not installed') for name in packages}
    inputs = {path: content_digest(root / path) for path in config_files(files)}
    names = propagate_names(root) if any(Path(p).suffix.lower() in ('.js', '.jsx', '.mjs', '.cjs', '.ts', '.mts', '.cts', '.tsx')
                                         for p in files) else ()
    return content_digest(Path(__file__), data=json.dumps([versions, inputs, list(names)], sort_keys=True).encode())


def reader_contexts(root, languages):
    """The runtime inputs to each selected reader, in a JSON-stable representation."""
    readers = {language: {'runtime': sys.version} for language in sorted(set(languages))}
    grammars = {language: GRAMMARS[language] for language in readers if language in GRAMMARS}
    if grammars:
        packages = {'tree-sitter', *(package for _, package, _ in grammars.values())}
        versions = {package: optional_version(package, missing='not installed') for package in sorted(packages)}
        for language, (module, package, entry) in grammars.items():
            readers[language].update(binding=versions['tree-sitter'], grammar=package, version=versions[package],
                                     module=module, entry=entry)
    ecma = readers.keys() & set(ECMA)
    if ecma:
        names = propagate_names(root)
        for language in ecma:
            readers[language]['propagate'] = list(names)
    return readers


@dataclass(frozen=True)
class _TypeScriptConfig:
    path: str = ''
    digest: str = ''
    aliases: tuple[tuple[str, str, str], ...] = ()
    reason: str = ''


_NO_CONFIG = _TypeScriptConfig()


class TypeScriptConfigs:
    """One build's nearest TS/JS configs, shared by its comparison and linker."""

    def __init__(self, root):
        self.root = Path(root)
        self._folders = {}

    def _find(self, importer):
        folder = (self.root / importer).parent
        searched = []
        while folder.is_relative_to(self.root) and folder not in self._folders:
            searched.append(folder)
            for name in ('tsconfig.json', 'jsconfig.json'):
                path = folder / name
                if path.is_file():
                    self._folders[folder] = _read_typescript_config(self.root, path)
                    break
            if folder in self._folders or folder == self.root:
                break
            folder = folder.parent
        config = self._folders.get(folder, _NO_CONFIG)
        self._folders.update(dict.fromkeys(searched, config))
        return config

    def inputs(self, importer):
        """The identity of the selected config, including its interpreted resolution inputs."""
        config = self._find(importer)
        return {'path': config.path, 'digest': config.digest}

    def paths(self, importer):
        config = self._find(importer)
        return list(config.aliases), config.reason


def typescript_paths(root, importer):
    """The closest JSON ts/jsconfig's explicit paths. Unsupported JSONC/extends stays unknown."""
    return TypeScriptConfigs(root).paths(importer)


def _read_typescript_config(root, path):
    rel = path.relative_to(root).as_posix()
    digest = ''
    try:
        raw = path.read_bytes()
        digest = content_digest(path, data=raw)
        source = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
        data = json.loads(source)
    except (ValueError, OSError) as error:
        aliases, reason = (), f'{rel}: cannot read project config as strict JSON: {error}'
    else:
        aliases, reason = _typescript_aliases(root, path.parent, rel, data)
    # Resolved baseUrl can change through a symlink with identical JSON bytes.
    fingerprint = content_digest(path, data=json.dumps([digest, aliases, reason]).encode())
    return _TypeScriptConfig(rel, fingerprint, aliases, reason)


def _typescript_aliases(root, folder, rel, data):
    if not isinstance(data, dict):
        return (), f'{rel}: project config must be a JSON object'
    if 'extends' in data:
        return (), f'{rel}: extended TypeScript configuration requires project semantic context'
    opts = data.get('compilerOptions', {})
    if not isinstance(opts, dict):
        return (), f'{rel}: compilerOptions must be a JSON object'
    base_url, paths = opts.get('baseUrl', '.'), opts.get('paths', {})
    if not isinstance(base_url, str):
        return (), f'{rel}: compilerOptions.baseUrl must be a string'
    if not isinstance(paths, dict):
        return (), f'{rel}: compilerOptions.paths must be a JSON object'
    base = (folder / base_url).resolve()
    if not base.is_relative_to(root):
        return (), f'{rel}: configured baseUrl is outside mapped roots'
    relative = base.relative_to(root).as_posix()
    rows = tuple((key, relative, target) for key, values in paths.items()
                 if isinstance(values, list) for target in values if isinstance(target, str))
    return rows, ''
