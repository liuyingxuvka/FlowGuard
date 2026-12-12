"""One reader of a test's name as `calibrated_by=` spells it, pytest's node id from the project root (8.0 U2b):
`sources.parse_test_name`, which the plugin's match (`Observations._named_test`) and the calibrated test's lookup
(`calibration._context`) both use, and `sources.named_test`, which finds that test on the map. The match keeps 7.0's
meaning, measured against 7.0.0's own `_named_test` read from its release commit: the whole name after the path is
compared exactly, so `test_y` never names `test_y[a]`, and a path names the file it resolves to from the project root,
so `./x`, `a/../b`, `a//b` and an absolute path inside the project keep naming their test. Only a backslash in the path
is refused on every platform: 7.0 matched it on Windows only."""
import ast
import subprocess
import sys
import textwrap
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from _pure_helpers import call, git, write
from flowguard.intent import calibration, sources
from flowguard.intent.plugin import Observations
from flowguard.structure import build

ROOT = Path(__file__).resolve().parents[2]
RELEASE_7_0 = '1978ef770b86001ab427941ea8888c304fefbe3d'      # "Release FlowGuard v7.0.0"
NO_TEST = 'names no test: write path::name, the path relative to the project'
BACKSLASH = 'spells its path with a backslash: write it with forward slashes, as pytest does'
NAME = 'needs a test name after the path: name or Class::name, either with [parameter id]'
ORDERS = '''
    import pytest


    def helper():
        return 1


    @pytest.mark.parametrize('days', [1, 2], ids=['one', 'two'])
    def test_accept(days):
        def inner():
            return days
        assert inner()


    class TestFee:
        def test_late(self):
            assert helper()

        class TestNested:
            def test_deep(self):
                assert True


    def test_local_class():
        class TestInner:
            def test_hidden(self):
                pass
'''
FILES = {
    'pyproject.toml': '[tool.flowguard]\nexclude = ["legacy/**"]\n',
    'tests/test_orders.py': ORDERS,
    'tests/test_broken.py': 'def test_broken(:\n    pass\n',
    # A file pytest collects by a project's `python_files` setting, whose name the map does not read as a test file.
    'checks/verify_fee.py': 'def test_free():\n    assert True\n',
    'legacy/test_old.py': 'def test_old():\n    assert True\n',
    'web/cart.test.ts': 'export function adds() { return 1; }\n',
}


def _project(root):
    for name, text in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')
    return root


@pytest.fixture()
def graph(tmp_path):
    with closing(build(_project(tmp_path), workers=1)) as handle:
        yield handle


def _seven_named_test():
    """`Observations._named_test` of FlowGuard 7.0.0, read from its release commit (CI checks out the whole history)."""
    text = subprocess.run(['git', '-C', str(ROOT), 'show', f'{RELEASE_7_0}:flowguard/intent/plugin.py'], check=True,
                          capture_output=True, timeout=120).stdout.decode('utf-8')
    tree = ast.parse(text)
    observations = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'Observations')
    function = next(node for node in observations.body if isinstance(node, ast.FunctionDef) and node.name == '_named_test')
    scope = {'Path': Path}
    exec(compile(textwrap.dedent(ast.get_source_segment(text, function)), 'plugin.py@7.0.0', 'exec'), scope)
    return scope['_named_test']


def _observations(rootpath, root):
    """What `_named_test` reads of the plugin: pytest's rootpath and the project's root."""
    return SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(rootpath=rootpath)), cfg=SimpleNamespace(root=root))


def _collected(request, root, file, names):
    """Real pytest Function items under one real Module node; nothing is imported or run."""
    module = pytest.Module.from_parent(request.node, path=root / file, nodeid=file)
    return [pytest.Function.from_parent(module, name=name, callobj=lambda: None) for name in names]


def test_named_test_resolves_class_method_and_param(graph):
    """A function, a method of a class and of a class inside it, each with or without a parameter id, and a test
    function of a file the map reads as code: the parser splits each name, and the map gives that test's node. A
    parameter id is left to the run (pytest makes the ids), so `test_accept[one]` and pytest's empty id `test_accept[]`
    give `test_accept`. A path spelt another way that the run resolves to the same file (`./`, `..` inside the project,
    `//`, an absolute path inside it) names the same test on the map."""
    absolute = graph.root.resolve().as_posix()
    expected = {
        'tests/test_orders.py::test_accept': ('tests/test_orders.py', ('test_accept',), None, 'test_accept', 'test'),
        'tests/test_orders.py::test_accept[one]': ('tests/test_orders.py', ('test_accept',), 'one', 'test_accept', 'test'),
        'tests/test_orders.py::test_accept[]': ('tests/test_orders.py', ('test_accept',), '', 'test_accept', 'test'),
        'tests/test_orders.py::TestFee::test_late': ('tests/test_orders.py', ('TestFee', 'test_late'), None,
                                                     'TestFee.test_late', 'test'),
        'tests/test_orders.py::TestFee::TestNested::test_deep[a::b[1]]': (
            'tests/test_orders.py', ('TestFee', 'TestNested', 'test_deep'), 'a::b[1]', 'TestFee.TestNested.test_deep', 'test'),
        'checks/verify_fee.py::test_free': ('checks/verify_fee.py', ('test_free',), None, 'test_free', 'function'),
        './tests/test_orders.py::TestFee::test_late': ('./tests/test_orders.py', ('TestFee', 'test_late'), None,
                                                       'TestFee.test_late', 'test'),
        'tests/../tests//test_orders.py::test_accept': ('tests/../tests//test_orders.py', ('test_accept',), None,
                                                        'test_accept', 'test'),
        f'{absolute}/tests/test_orders.py::test_accept': (f'{absolute}/tests/test_orders.py', ('test_accept',), None,
                                                          'test_accept', 'test'),
    }
    for name, (path, names, param, qual, kind) in expected.items():
        named, problem = sources.parse_test_name(name)
        assert problem == '' and (named.path, named.names, named.param) == (path, names, param), name
        assert named.member == name.partition('::')[2]          # what the match compares, as 7.0 did
        node, problem = sources.named_test(graph, name)
        assert problem == '' and (node['qual'], node['kind']) == (qual, kind), name
        assert node['file'] == ('checks/verify_fee.py' if name.startswith('checks/') else 'tests/test_orders.py'), name


def test_named_test_missing_function_is_a_problem(graph):
    """Separate a member missing from the map from missing, excluded, or unparsable files."""
    absent = ['tests/test_orders.py::test_gone', 'tests/test_orders.py::test_accept::inner', 'tests/test_orders.py::TestFee',
              'tests/test_orders.py::TestNested::test_deep', 'tests/test_orders.py::TestFee::test_deep',
              'tests/test_orders.py::helper::test_late', 'tests/test_orders.py::test_local_class::TestInner::test_hidden']
    for name in absent:
        assert sources.named_test(graph, name) == (
            None, f'{name} is not declared in the source map (pytest collection may supply it)'), name
    assert sources.named_test(graph, 'tests/test_gone.py::test_x') == (
        None, 'tests/test_gone.py::test_x, which does not exist: tests/test_gone.py is not a file of this repository')
    assert sources.named_test(graph, 'legacy/test_old.py::test_old') == (
        None, 'legacy/test_old.py::test_old: the map reads no legacy/test_old.py (excluded, or no source file)')
    node, problem = sources.named_test(graph, 'tests/test_broken.py::test_broken')
    assert node is None and problem.startswith('tests/test_broken.py::test_broken: tests/test_broken.py does not parse (')
    assert sources.named_test(graph, '../outside.py::test_x') == (None, '../outside.py::test_x names a file outside the project')


def test_named_test_does_not_look_up_what_is_no_function(graph):
    """A doctest (`module.function`) or another collected item whose name is no function name is parsed, so the run
    still compares it as 7.0 did, but the map does not look it up, and says so rather than calling it missing."""
    for name in ('tests/test_orders.py::test_orders.helper', 'tests/test_orders.py::test accept',
                 'tests/test_orders.py::1test'):
        named, problem = sources.parse_test_name(name)
        assert problem == '' and named.member == name.partition('::')[2], name
        assert sources.named_test(graph, name) == (
            None, f'{name} names no function or method of tests/test_orders.py, so the map does not look it up '
                  '(a doctest, or an item a plugin collects)'), name


def test_calibrated_by_match_is_exact_as_in_7_0(tmp_path):
    """The plugin's match of a node id with a `calibrated_by=` name gives 7.0.0's answer on every pair: the whole name
    after the path compared exactly (a name without its parameter id names no parametrized case, as in 7.0; only the
    ledger's cut `tests` key would have matched every case; pytest's empty id `[]` and a doctest's `module.function` are
    names like any other), the file compared as the same file, whether pytest's rootpath is the project, a folder above
    it or its tests folder, and whether the name spells its path plainly, with `./`, `..` inside the project, `//` or as
    an absolute path. A drive that is no part of the project's path names nothing, as in 7.0."""
    seven = _seven_named_test()
    root = tmp_path / 'project'
    nodeids = ['tests/test_orders.py::test_accept', 'tests/test_orders.py::test_accept[one]',
               'tests/test_orders.py::test_accept[]', 'tests/test_orders.py::test_orders.helper',
               'tests/test_orders.py::TestFee::test_late', 'tests/test_orders.py::test_late',
               'tests/test_other.py::test_accept', 'tests/test_orders.py::test_accept_more']
    # Each name with the node id it names, or None.
    names = {nodeid: nodeid for nodeid in nodeids} | {
        './tests/test_orders.py::test_accept': 'tests/test_orders.py::test_accept',
        'tests/../tests/test_orders.py::test_accept[]': 'tests/test_orders.py::test_accept[]',
        'tests//test_orders.py::test_orders.helper': 'tests/test_orders.py::test_orders.helper',
        '../project/tests/test_orders.py::TestFee::test_late': 'tests/test_orders.py::TestFee::test_late',
        (root / 'tests/test_orders.py').as_posix() + '::test_accept': 'tests/test_orders.py::test_accept',
        'C:/tests/test_orders.py::test_accept': None,
    }
    pairs = 0
    for rootpath in (root, tmp_path, root / 'tests'):
        observations = _observations(rootpath, root)
        for nodeid in nodeids:
            file, _, member = nodeid.partition('::')
            spelt = (root / file).relative_to(rootpath).as_posix() + '::' + member   # as pytest at that rootpath spells it
            for selector, named in names.items():
                new = Observations._named_test(observations, spelt, selector)
                assert new == seven(observations, spelt, selector) == (nodeid == named), (rootpath, spelt, selector)
                pairs += 1
    assert pairs == 3 * len(nodeids) * len(names) == 336


def test_backslash_path_refused(tmp_path, request, graph):
    """A path with a backslash names no test on any platform: 7.0 resolved it as a path, so it named the test on Windows
    only. The parser refuses it and names the backslash; the match, the calibrated test's lookup and the map all give
    that refusal. Every other spelling the run resolves to the project's file keeps its 7.0 meaning in the lookup too."""
    root = graph.root
    backslash = 'tests\\test_orders.py::test_accept'
    assert sources.parse_test_name(backslash) == (None, f'{backslash} {BACKSLASH}')
    assert sources.named_test(graph, backslash) == (None, f'{backslash} {BACKSLASH}')
    observations = _observations(root, root)
    assert Observations._named_test(observations, 'tests/test_orders.py::test_accept', backslash) is False
    assert _seven_named_test()(observations, 'tests/test_orders.py::test_accept', backslash) is (sys.platform == 'win32')
    items = _collected(request, root, 'tests/test_orders.py', ['test_accept', 'test_accept[]', 'test_accept[one]'])
    with calibration.session(SimpleNamespace(root=root), items):
        for name, item in (('tests/test_orders.py::test_accept', items[0]), ('./tests/test_orders.py::test_accept', items[0]),
                           ('tests/../tests/test_orders.py::test_accept[]', items[1]),
                           (root.resolve().as_posix() + '/tests/test_orders.py::test_accept[one]', items[2])):
            assert calibration._context(root, name)[1] is item, name
        with pytest.raises(ValueError) as error:
            calibration._context(root, backslash)
        assert str(error.value) == f'calibration test {backslash} {BACKSLASH}'


def test_vitest_name_parsed_not_resolved(graph):
    """A Vitest name `file::describe > name` is parsed, its path and its whole label, but never looked up on the map,
    even where the map holds a function of that name in that file: the map looks up pytest functions of Python files,
    and the Vitest run checks its own names."""
    assert any(node['qual'] == 'adds' for node in graph.nodes(file='web/cart.test.ts'))
    for label in ('web/cart.test.ts::cart > adds an item', 'web/cart.test.ts::adds'):
        named, problem = sources.parse_test_name(label)
        assert problem == '' and (named.path, named.member) == ('web/cart.test.ts', label.partition('::')[2]), label
        assert sources.named_test(graph, label) == (
            None, f'{label}: web/cart.test.ts is no Python file, so the map does not look the test up'), label


def test_malformed_names_say_what_is_missing():
    """What no pytest node id can be: no `::` or no path before it, no name after it or an empty class or function
    part, a parameter id that does not end the name. pytest's empty parameter id `[]` is a name like any other."""
    for name in ('tests/test_orders.py', '::test_accept'):
        assert sources.parse_test_name(name) == (None, f'{name} {NO_TEST}'), name
    for name in ('tests/test_orders.py::', 'tests/test_orders.py::[one]', 'tests/test_orders.py::TestFee::',
                 'tests/test_orders.py::TestFee::::test_late'):
        assert sources.parse_test_name(name) == (None, f'{name} {NAME}'), name
    for name in ('tests/test_orders.py::test_accept[one', 'tests/test_orders.py::test_accept[one]x'):
        assert sources.parse_test_name(name) == (None, f'{name} opens a [parameter id] that does not end the name'), name
    named, problem = sources.parse_test_name('tests/test_orders.py::test_accept[]')
    assert problem == '' and (named.names, named.param, named.member) == (('test_accept',), '', 'test_accept[]')



def test_calibration_input_follows_a_renamed_test_only_in_explicit_review(tmp_path, capsys):
    selector = 'tests/test_fee.py::test_fee'
    source = (f'# flowguard: same FEE(days: int) -> cents: int calibrated_by={selector}\n'
              'def fee(days: int) -> int:\n    return 2 * days\n')
    write(tmp_path, 'fees.py', source)
    test = 'def test_fee():\n    assert True\n'
    write(tmp_path, 'tests/test_fee.py', test)
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'calibrated test fixture')
    code, clean, _ = call(tmp_path, capsys, 'check', '--static', '--all')
    assert code == 0 and 'calibration input' not in clean

    write(tmp_path, 'tests/test_fee.py', test.replace('test_fee', 'test_charge'))
    code, daily, _ = call(tmp_path, capsys, 'check', '--static')
    assert code == 0 and 'calibration input' not in daily
    problem = f'{selector} is not declared in the source map (pytest collection may supply it)'
    code, review, _ = call(tmp_path, capsys, 'check', '--static', '--all')
    assert code == 0 and f'not compared: calibration input at fees.py:1: {problem}' in review
    assert 'Historical findings' not in review and 'standing backlog' not in review
    code, receipt, _ = call(tmp_path, capsys, 'show', '--last', '--full')
    assert code == 0 and problem in receipt
    code, detail, _ = call(tmp_path, capsys, 'show', 'FEE')
    assert code == 0 and f'input problem at fees.py:1: calibrated_by {problem}' in detail

    write(tmp_path, 'fees.py', source.replace('::test_fee', '::test_charge'))
    code, repaired, _ = call(tmp_path, capsys, 'check', '--static', '--all')
    assert code == 0 and 'calibration input' not in repaired


def test_static_review_allows_a_collected_inherited_calibration_test(tmp_path, capsys):
    file = 'tests/test_fee.py'
    write(tmp_path, file, """import pytest

class FeeCases:
    @pytest.mark.parametrize('days', [2], ids=['late'])
    def test_charge(self, days):
        assert days == 2

class TestInherited(FeeCases):
    pass

class TestDirect:
    @pytest.mark.parametrize('days', [2], ids=['late'])
    def test_charge(self, days):
        assert days == 2
""")
    inherited = f'{file}::TestInherited::test_charge[late]'
    direct = f'{file}::TestDirect::test_charge[late]'
    for module, selector in (('inherited', inherited), ('direct', direct)):
        write(tmp_path, module + '.py',
              f'# flowguard: same {module.upper()}(days: int) -> cents: int calibrated_by={selector}\n'
              'def fee(days: int) -> int:\n    return 2 * days\n')
    run = subprocess.run([sys.executable, '-I', '-m', 'pytest', '-p', 'no:flowguard_optional',
                          '--collect-only', '-q', file], cwd=tmp_path, check=True, capture_output=True, text=True,
                         timeout=120)
    assert {inherited, direct} <= set(run.stdout.splitlines())
    code, text, _ = call(tmp_path, capsys, 'check', '--static', '--all')
    rows = [line for line in text.splitlines() if line.startswith('not compared: calibration input')]
    assert code == 0 and len(rows) == 1
    assert f'{inherited} is not declared in the source map (pytest collection may supply it)' in rows[0]
    assert direct not in rows[0] and 'does not exist' not in rows[0]



def test_a_looped_calibration_file_outside_the_map_is_an_unresolved_input(tmp_path, capsys):
    # The map omits this alias, but an anchor can still name it and ask the input check to resolve it.
    write(tmp_path, 'pyproject.toml', '[tool.flowguard]\nexclude = ["tests/test_loop.py"]\n')
    path = tmp_path / 'tests/test_loop.py'
    path.parent.mkdir()
    path.symlink_to(path.name)
    try:
        write(tmp_path, 'fees.py',
              '# flowguard: same FEE(days: int) -> cents: int calibrated_by=tests/test_loop.py::test_fee\n'
              'def fee(days: int) -> int:\n    return 2 * days\n')
        for command, prefix in ((('check', '--static', '--all'), 'not compared: calibration input at fees.py:1:'),
                                (('show', 'FEE'), 'input problem at fees.py:1: calibrated_by')):
            code, review, _ = call(tmp_path, capsys, *command)
            assert code == 0 and prefix in review
            assert 'tests/test_loop.py is not a file of this repository' in review
    finally:
        path.unlink()
