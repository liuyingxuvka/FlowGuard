"""A retired source is invisible unless the project still depends on its agreement."""

from contextlib import closing

import pytest

from flowguard.intent import anchors, loader, sources
from flowguard.intent.anchor_syntax import retired_comment_issues
from flowguard.intent.config import load_config
from flowguard.structure import build
from tests.intent_engine.test_excluded_files import _flowguard, _pytest
from tests.intent_engine.test_static_check import _commit, _write


REASON = 'C, C++ and C# support was removed in 8.0'
ACTION = 'keep the agreement in a supported language, or stay on FlowGuard 7.x for that project'
MIGRATION = f'{REASON} -> {ACTION}'


@pytest.mark.parametrize('suffix', ['.c', '.h', '.C', '.cc', '.cpp', '.cxx', '.hh', '.hpp', '.hxx', '.HXX', '.cs', '.CS'])
def test_only_real_directives_in_retired_source_are_refused(suffix):
    name = 'old' + suffix
    if suffix.lower() == '.cs':
        literals = (
            'var verbatim = @"a ""quote""\n// flowguard: same TEXT\n";\n'
            'var raw = """\n/* flowguard: same RAW */\n""";\n'
            'var interpolation = $@"text {Show("a // flowguard: same NESTED")}";\n'
        )
    else:
        literals = (
            r'const char *text = "\"// flowguard: same TEXT";' '\n'
            'const char *continued = "a\\\n// flowguard: same CONTINUED";\n'
        )
        if suffix not in ('.c', '.h'):
            literals += 'auto tagged = u8R"tag(\n// flowguard: same RAW\n)tag";\n'
    literal_bytes = literals.replace('\n', '\r\n').encode('utf-8-sig')
    assert not tuple(retired_comment_issues(name, literal_bytes))
    marked = literals + '/* An explanation\n * flowguard: rule FIRST\n */\nint x; // flowguard: same SECOND\n'
    issues = tuple(retired_comment_issues(name, marked.replace('\n', '\r\n').encode('utf-8-sig')))
    assert [(issue.file, issue.line, issue.name, issue.message) for issue in issues] == [
        (name, literals.count('\n') + 2, 'FIRST', MIGRATION),
        (name, literals.count('\n') + 4, 'SECOND', MIGRATION),
    ]


def test_a_cpp_digit_separator_or_spliced_comment_keeps_the_marker_location():
    source = b"int n = 1'024; /\\\n/ flowguard: same RATE\n"
    issue, = retired_comment_issues('rates.C', source)
    assert (issue.line, issue.name, issue.message) == (2, 'RATE', MIGRATION)


def test_a_physical_splice_inside_a_cpp_raw_string_cannot_close_it():
    literal = b'auto text = R"tag(\n)tag\\\n"\n// flowguard: same RAW_TEXT\n)tag";\n'
    assert not tuple(retired_comment_issues('rates.cpp', literal))
    source = literal + b'/// flowguard: same DOC\n'
    issue, = retired_comment_issues('rates.cpp', source)
    assert (issue.line, issue.name, issue.message) == (6, 'DOC', MIGRATION)


def test_csharp_raw_interpolation_distinguishes_expression_comments_from_text():
    source = (
        b'var raw = $"""\n'
        b'// flowguard: same TEXT\n'
        b'{ Calculate(/* flowguard: same EXPR */ 1) }\n'
        b'""";\n'
        b'/// flowguard: same DOC\n'
    )
    assert [(issue.line, issue.name, issue.message) for issue in retired_comment_issues('rates.cs', source)] == [
        (3, 'EXPR', MIGRATION),
        (5, 'DOC', MIGRATION),
    ]


def test_a_listed_retired_non_file_is_not_opened(tmp_path):
    (tmp_path / 'pipe.c').mkdir()
    assert anchors.retired_source_issues(tmp_path, ['pipe.c']) == ()


def test_retired_comments_reach_static_check_and_native_pytest_without_a_reader(tmp_path):
    root = _commit(tmp_path, {
        '.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\nignored/\n',
        'pyproject.toml': '[tool.flowguard]\nexclude = ["excluded/**"]\n'
                          '[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n',
        'app.py': 'def price(value):\n    return value + 1\n',
        'tests/test_app.py': 'def test_price():\n    assert 2 + 1 == 3\n',
        'legacy/old.cc': 'int fee(int value) { return value + 1; }\n',
        'legacy/string.cs': 'class Quote { string Text = "// flowguard: same TEXT"; }\n',
        'excluded/skip.c': '// flowguard: same EXCLUDED\n',
        'ignored/skip.h': '// flowguard: same IGNORED\n',
        'ordinary.txt': '// flowguard: same NOT_A_SOURCE\n',
    })
    assert anchors.retired_source_issues(root) == ()
    with closing(build(root)) as graph:
        files = {file for file, in graph.con.execute('SELECT path FROM file')}
        assert 'app.py' in files and not files.intersection({'legacy/old.cc', 'legacy/string.cs'})
        assert not anchors.collect(graph).issues
    assert _flowguard(root, 'check', '--static').returncode == 0
    _write(root, {'legacy/marked.C': 'int fee(int x) { return x + 1; } // flowguard: same FEE\n'})
    for runner, arguments in ((_flowguard, ('check', '--static')), (_flowguard, ('check',)), (_pytest, ())):
        run = runner(root, *arguments)
        assert run.returncode == 1, run.stdout + run.stderr
        assert [line for line in run.stdout.splitlines() if line.startswith('red: ')] == [
            f'red: comment marked.C:1: {MIGRATION}',
        ], run.stdout
    unchecked = _pytest(root, '-p', 'no:flowguard.intent.plugin')
    assert unchecked.returncode == 0 and '1 passed' in unchecked.stdout


def test_retired_saved_sites_report_migration_and_historical_input_remains_readable(tmp_path):
    root = _commit(tmp_path, {
        '.flowguard/known.toml': '[known.old-site]\nsites = ["old/skip.CS:Quote.Keep"]\n'
                                 'why = "An open question with an old site"\nact = "ask"\nask = "Move the check?"\n',
        'app.py': 'def price(value):\n    return value + 1\n',
    })
    cfg = load_config(root)
    assert tuple(sources.catalog(cfg, 'HEAD').known) == ('old-site',)
    active = sources.catalog(cfg)
    assert not active.known
    issue, = active.issues
    assert (issue.name, issue.step) == ('known-entry:known.old-site', ACTION)
    assert issue.parts[0][2] == f'site old/skip.CS:Quote.Keep: {REASON}'
    run = _flowguard(root, 'check', '--static')
    assert run.returncode == 1, run.stdout + run.stderr
    assert f'known.old-site: site old/skip.CS:Quote.Keep: {MIGRATION}' in run.stdout


@pytest.mark.parametrize('escaped', [False, True], ids=['ordinary-literal', 'escaped-literal'])
def test_retired_rule_and_flow_locations_use_the_same_migration(tmp_path, escaped):
    declaration = '''
        from flowguard.intent import Node, flow, rule

        @rule('FEE', decides='fee', fields={'value': int}, source='assumed: use the approved fee',
              anchor='old/calc.cc:fee')
        def fee(value):
            return value + 1

        flow('CHECKOUT', source='assumed: use the approved fee',
             nodes=[Node('fee', 'old/worker.HXX:fee')], edges=[])
    '''
    root = _commit(tmp_path, {
        'app.py': 'def price(value):\n    return value + 1\n',
        'tests/intent/policy.py': declaration.replace(':fee', r'\x3afee') if escaped else declaration,
    })
    model = loader.load(load_config(root))
    assert [error['msg'] for error in model.errors] == [
        f'FEE: site old/calc.cc:fee: {MIGRATION}',
        f'CHECKOUT: site old/worker.HXX:fee: {MIGRATION}',
    ]
    static = _flowguard(root, 'check', '--static')
    expected = set(error['msg'] for error in model.errors)
    assert static.returncode == 1, static.stdout + static.stderr
    shown = [line for line in static.stdout.splitlines() if line.startswith('red: load ')]
    assert len(shown) == 2 and all(any(line.endswith(message) for line in shown) for message in expected), static.stdout
