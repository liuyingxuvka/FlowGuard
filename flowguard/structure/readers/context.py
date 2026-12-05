"""Project parser inputs: content identities, not compiler execution or a new config format."""
from functools import lru_cache
from pathlib import Path
import json
from flowguard.map.common import content_digest
from .common import GRAMMARS, optional_version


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


def typescript_paths(root, importer):
    """The closest JSON ts/jsconfig's explicit paths. Unsupported JSONC/extends stays unknown."""
    folder = (root / importer).parent
    while folder.is_relative_to(root):
        for name in ('tsconfig.json', 'jsconfig.json'):
            path = folder / name
            if path.is_file():
                rel = path.relative_to(root).as_posix()
                try:
                    data = json.loads(path.read_text(encoding='utf-8-sig'))
                except (ValueError, OSError) as error:
                    return [], f'{rel}: cannot read project config as strict JSON: {error}'
                if not isinstance(data, dict):
                    return [], f'{rel}: project config must be a JSON object'
                if 'extends' in data:
                    return [], f'{rel}: extended TypeScript configuration requires project semantic context'
                opts = data.get('compilerOptions', {})
                if not isinstance(opts, dict):
                    return [], f'{rel}: compilerOptions must be a JSON object'
                base_url, paths = opts.get('baseUrl', '.'), opts.get('paths', {})
                if not isinstance(base_url, str):
                    return [], f'{rel}: compilerOptions.baseUrl must be a string'
                if not isinstance(paths, dict):
                    return [], f'{rel}: compilerOptions.paths must be a JSON object'
                base = (folder / base_url).resolve()
                if not base.is_relative_to(root):
                    return [], f'{rel}: configured baseUrl is outside mapped roots'
                rows = [(key, target) for key, values in paths.items()
                        if isinstance(values, list) for target in values if isinstance(target, str)]
                return [(key, base.relative_to(root).as_posix(), target) for key, target in rows], ''
        if folder == root:
            break
        folder = folder.parent
    return [], ''
