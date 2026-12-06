"""Language selection and delivery metadata; no grammar is imported here."""
from functools import lru_cache
from pathlib import Path

from flowguard.map.common import MapError


SUFFIXES = {
    '.py':'python', '.js':'javascript', '.jsx':'javascript', '.mjs':'javascript', '.cjs':'javascript',
    '.ts':'typescript', '.mts':'typescript', '.cts':'typescript', '.tsx':'tsx',
    '.c':'c', '.h':'c', '.cpp':'cpp', '.cc':'cpp', '.cxx':'cpp', '.hpp':'cpp', '.hh':'cpp', '.hxx':'cpp',
    '.cs':'csharp', '.prisma':'prisma', '.sql':'sql',
}
SCHEMA_LANGUAGES = ('prisma', 'sql')        # read by FlowGuard's own text readers, no grammar package
ECMA = ('javascript', 'typescript', 'tsx')
OTHER_SOURCE = {'.go', '.rs', '.java', '.kt', '.swift', '.m', '.rb', '.php'}


@lru_cache(maxsize=1 << 16)
def language_for(path):
    """The reader language of a path by its suffix (None for none); a path's answer is kept, as every check asks
    again for the same files."""
    suffix = Path(path).suffix
    return 'cpp' if suffix == '.C' else SUFFIXES.get(suffix.lower())


def module_name(rel):
    return language_for(rel) + '/' + rel


def extract(root, rel, data, module, is_test):
    language = language_for(rel)
    if language in ECMA:
        from .ecma import extract as read
    elif language == 'prisma':
        from .prisma import extract as read
    elif language == 'sql':
        from .sql import extract as read
    elif language in ('c', 'cpp'):
        from .cfamily import extract as read
    elif language == 'csharp':
        from .csharp import extract as read
    else:
        raise ValueError('no source reader for ' + rel)
    return read(root, rel, data, module, is_test)


class OptionalReaderUnavailable(MapError):
    """The selected source reader needs an optional dependency."""


def extract_source(root: Path, rel: str, data: bytes, module: str, is_test: bool) -> dict:
    """One file-fact interface; Python remains native and grammars load on demand."""
    language = language_for(rel)
    if language != 'python':
        from importlib.metadata import PackageNotFoundError
        from .common import GRAMMARS
        try:
            return extract(root, rel, data, module, is_test)
        except (PackageNotFoundError, ModuleNotFoundError) as error:
            missing = getattr(error, 'name', None)
            if missing not in {'tree-sitter', 'tree_sitter', *GRAMMARS[language][:2]}:
                raise
            raise OptionalReaderUnavailable(f'{rel}: {language} reader unavailable: missing {missing} -> pip install '
                                            '"flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git", '
                                            'or list it in [tool.flowguard] exclude') from error
    from ..extract import _extract_python
    facts = _extract_python(root, rel, data, module, is_test)
    facts['language'] = 'python'
    import sys
    facts['parser'] = dict(engine='stdlib ast', version=sys.version.split()[0])
    return facts


def available():
    """Installed delivery, without importing any foreign parser or grammar."""
    from .common import GRAMMARS, optional_version
    result = {'python': dict(installed=True, grammar='stdlib ast', native_home=True, suffixes=['.py'], queries=query_support('python'))}
    for language, (_, package, _) in GRAMMARS.items():
        installed = optional_version(package)
        reader = 'ecma' if language in ('javascript','typescript','tsx') else 'cfamily' if language in ('c','cpp') else 'csharp'
        result[language] = dict(queries=query_support(language), installed=installed is not None and Path(__file__).with_name(reader+'.py').is_file(),
            grammar=package, grammar_version=installed, native_home=False,
            suffixes=sorted(suffix for suffix, value in SUFFIXES.items() if value == language))
    return result               # prisma/sql need no optional package: their readers ship with FlowGuard


QUERIES = ('nodes','functions','keys','handlers','literal_sets','assignments','calls','symbol_reads','imports','tests',
           'writes','literals','schema')
SUPPORT = {
    'python': set(QUERIES),     # writes: attribute assignments and SQL write statements in string literals
    **{language: {'nodes','functions','keys','assignments','calls','imports','handlers','writes','literals'}
       for language in ECMA},
    # A schema file has no code: its empty code facts are complete. `schema` is what it declares.
    **{language: set(QUERIES) for language in SCHEMA_LANGUAGES},
}


def query_support(language):
    """A grammar's existence never grants unimplemented fixed-query coverage."""
    implemented = SUPPORT.get(language, {'nodes','functions','keys','assignments','calls','imports'}
                              if language in SUFFIXES.values() else set())
    return {name: name in implemented for name in QUERIES}
