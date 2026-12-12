#!/usr/bin/env python3
"""Write synthetic R6 inputs and their expected locations without running a checker."""

import argparse
import json
from pathlib import Path


SUFFIXES = (
    ('c-source', '.c', 'c'),
    ('c-header', '.h', 'c'),
    ('cpp-uppercase-c', '.C', 'cpp'),
    ('cpp-source', '.cpp', 'cpp'),
    ('cpp-cc', '.cc', 'cpp'),
    ('cpp-cxx', '.cxx', 'cpp'),
    ('cpp-hpp', '.hpp', 'cpp'),
    ('cpp-hh', '.hh', 'cpp'),
    ('cpp-hxx', '.hxx', 'cpp'),
    ('csharp-source', '.cs', 'csharp'),
    ('mixed-case-header', '.HXX', 'cpp'),
    ('uppercase-csharp', '.CS', 'csharp'),
)

C_LITERALS = r'''static const char *ordinary = "é // flowguard: same ORDINARY";
static const char *escaped = "\"/* flowguard: same ESCAPED */";
static const char quote = '\'';
static const char *continued = "escape before the newline \
// flowguard: same CONTINUED";
'''

CPP_LITERALS = '''static const auto tagged = u8R"seen(
// flowguard: same RAW_TAGGED
)seen";
static const auto plain = R"(
/* flowguard: same RAW_EMPTY */
)";
'''

CSHARP_LITERALS = r'''public static class LexicalControl {
    private const string Ordinary = "é // flowguard: same ORDINARY";
    private const string Escaped = "\"/* flowguard: same ESCAPED */";
    private const char Quote = '\'';
    private const string Verbatim = @"a ""quote""
// flowguard: same VERBATIM
";
    private const string Raw = """
/* flowguard: same RAW_BLOCK */
// flowguard: same RAW_LINE
""";
    private static string Decorated(int value) => $@"{value}
// flowguard: same INTERPOLATED
";
    private static string DecoratedOtherOrder(int value) => @$"{value}
/* flowguard: same INTERPOLATED_OTHER_ORDER */
";
    public static int Keep(int value) => value + 1;
}
'''

NATIVE_SOURCES = {
    'main.py': 'def python_control(value: int) -> int:\n    return value + 1\n',
    'tests/test_main.py': ('from main import python_control\n\n\n'
                           'def test_python_control():\n    assert python_control(4) == 5\n'),
    'web/control.ts': 'export function tsControl(value: number): number {\n  return value * 2;\n}\n',
}

UPGRADE_SOURCES = {
    'retired/upgrade_c.c': 'int upgrade_c(int value) { return value + 1; }\n',
    'retired/upgrade_cpp.cpp': 'int upgrade_cpp(int value) { return value + 2; }\n',
    'retired/UpgradeCs.cs': ('public static class UpgradeCs {\n'
                             '    public static int Keep(int value) => value + 3;\n}\n'),
}

IGNORE = '.flowguard/cache/\n.pytest_cache/\n__pycache__/\nnode_modules/\ngitignored/\n'
SETTINGS = '[tool.flowguard]\nexclude = ["excluded/**"]\n'
REFUSAL = ('C, C++ and C# support was removed in 8.0 -> '
           'keep the agreement in a supported language, or stay on FlowGuard 7.x for that project')


def write(root, relative, text, *, bom_crlf=False):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if bom_crlf:
        path.write_bytes(text.replace('\n', '\r\n').encode('utf-8-sig'))
    else:
        path.write_bytes(text.encode('utf-8'))


def write_controls(root):
    write(root, '.gitignore', IGNORE)
    write(root, 'pyproject.toml', SETTINGS)
    for path, body in NATIVE_SOURCES.items():
        write(root, path, body)


def literals(language):
    if language == 'csharp':
        return CSHARP_LITERALS
    if language == 'cpp':
        return C_LITERALS + CPP_LITERALS + "static int marker_case(int value) { return value + 1'024; }\n"
    return C_LITERALS + 'static int marker_case(int value) { return value + 1; }\n'


def mark(body, marker_kind, name):
    marker = f'flowguard: same {name}'
    if marker_kind == 'standalone':
        result = f'{body}// {marker}\n'
    elif marker_kind == 'trailing':
        result = f'{body.rstrip()} // {marker}\n'
    elif marker_kind == 'block':
        result = f'{body.rstrip()} /* {marker} */\n'
    else:
        marker = f'flowguard: rule {name}'
        result = f'{body}/* A saved rule pointer\n * {marker}\n */\n'
    return result, result[:result.index(marker)].count('\n') + 1


def write_matrix(destination):
    literal_root = destination / 'literal-only'
    marked_root = destination / 'marked'
    off_scope = {
        'notes.txt': '// flowguard: same NOT_SOURCE\n',
        'excluded/foreign.c': '// flowguard: same EXCLUDED\nint excluded(void) { return 1; }\n',
        'gitignored/foreign.cpp': '// flowguard: same GIT_IGNORED\nint ignored() { return 1; }\n',
    }
    for root in (literal_root, marked_root):
        write_controls(root)
        for path, body in off_scope.items():
            write(root, path, body)

    findings = []
    kinds = ('standalone', 'trailing', 'block', 'multiline-block')
    for index, (label, suffix, language) in enumerate(SUFFIXES):
        marker_kind = kinds[index % len(kinds)]
        name = f'RETIRED_{index + 1:02d}'
        relative = f'retired/{label}/snippet{suffix}'
        bom_crlf = label in ('c-header', 'csharp-source', 'uppercase-csharp')
        body = literals(language)
        marked, line = mark(body, marker_kind, name)
        write(literal_root, relative, body, bom_crlf=bom_crlf)
        write(marked_root, relative, marked, bom_crlf=bom_crlf)
        findings.append({'path': relative, 'line': line, 'marker': name, 'form': marker_kind,
                         'encoding': 'UTF-8 BOM with CRLF' if bom_crlf else 'UTF-8 with LF'})

    return {'literal_only_reds': [], 'marked_reds': findings, 'off_scope_paths': list(off_scope)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='A new directory outside a working repository')
    args = parser.parse_args()
    destination = args.destination.resolve()
    if any((path / '.git').exists() for path in (destination, *destination.parents)):
        parser.error('use a destination outside a working repository')
    destination.mkdir()

    upgrade_root = destination / 'upgrade'
    write_controls(upgrade_root)
    for path, body in UPGRADE_SOURCES.items():
        write(upgrade_root, path, body)

    expected = {
        'refusal': REFUSAL,
        'active_map_controls': ['main.py', 'web/control.ts'],
        'upgrade_active_in_7': list(UPGRADE_SOURCES),
        'upgrade_active_in_8': [],
        'upgrade_reds_in_8': [],
        **write_matrix(destination),
    }
    write(destination, 'expected.json', json.dumps(expected, indent=2) + '\n')


if __name__ == '__main__':
    main()
