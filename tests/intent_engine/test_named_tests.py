"""One reader of a test's name as `calibrated_by=` spells it, pytest's node id from the project root (8.0 U2b):
`sources.parse_test_name`, which the plugin's match (`Observations._named_test`) and the calibrated test's lookup
(`calibration._context`) both use, and `sources.named_test`, which finds that test on the map. The match keeps 7.0's
meaning, measured against 7.0.0's own `_named_test` read from its release commit: the whole name after the path is
compared exactly, so `test_y` never names `test_y[a]`. A path is spelt as a site's, so a backslash is refused on every
platform (7.0 matched it on Windows only)."""
import ast
import subprocess
import sys
import textwrap
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from flowguard.intent import calibration, sources
from flowguard.intent.plugin import Observations
from flowguard.structure import build

ROOT = Path(__file__).resolve().parents[2]
RELEASE_7_0 = '1978ef770b86001ab427941ea8888c304fefbe3d'      # "Release FlowGuard v7.0.0"
PATH = 'needs a project-relative path before :: (forward slashes, no ..)'
NAME = 'needs a pytest test name after the path: name or Class::name, either with [parameter id]'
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
    parameter id is left to the run (pytest makes the ids), so `test_accept[one]` gives `test_accept`."""
    expected = {
        'tests/test_orders.py::test_accept': ('tests/test_orders.py', ('test_accept',), '', 'test_accept', 'test'),
        'tests/test_orders.py::test_accept[one]': ('tests/test_orders.py', ('test_accept',), 'one', 'test_accept', 'test'),
        'tests/test_orders.py::TestFee::test_late': ('tests/test_orders.py', ('TestFee', 'test_late'), '',
                                                     'TestFee.test_late', 'test'),
        'tests/test_orders.py::TestFee::TestNested::test_deep[a::b[1]]': (
            'tests/test_orders.py', ('TestFee', 'TestNested', 'test_deep'), 'a::b[1]', 'TestFee.TestNested.test_deep', 'test'),
        'checks/verify_fee.py::test_free': ('checks/verify_fee.py', ('test_free',), '', 'test_free', 'function'),
    }
    for name, (path, names, param, qual, kind) in expected.items():
        named, problem = sources.parse_test_name(name)
        assert problem == '' and (named.path, named.names, named.param) == (path, names, param), name
        assert named.member == name.partition('::')[2]          # what the match compares, as 7.0 did
        node, problem = sources.named_test(graph, name)
        assert problem == '' and (node['file'], node['qual'], node['kind']) == (path, qual, kind), name


def test_named_test_missing_function_is_a_problem(graph):
    """A name whose file holds no such test is `NAME, which does not exist`: a renamed function, a nested function,
    a class, a method under the wrong class, a class held by a function; a missing file, an excluded file and a file
    that does not parse say why."""
    absent = ['tests/test_orders.py::test_gone', 'tests/test_orders.py::test_accept::inner', 'tests/test_orders.py::TestFee',
              'tests/test_orders.py::TestNested::test_deep', 'tests/test_orders.py::TestFee::test_deep',
              'tests/test_orders.py::helper::test_late', 'tests/test_orders.py::test_local_class::TestInner::test_hidden']
    for name in absent:
        assert sources.named_test(graph, name) == (None, f'{name}, which does not exist'), name
    assert sources.named_test(graph, 'tests/test_gone.py::test_x') == (
        None, 'tests/test_gone.py::test_x, which does not exist: tests/test_gone.py is not a file of this repository')
    assert sources.named_test(graph, 'legacy/test_old.py::test_old') == (
        None, 'legacy/test_old.py::test_old: the map reads no legacy/test_old.py (excluded, or no source file)')
    node, problem = sources.named_test(graph, 'tests/test_broken.py::test_broken')
    assert node is None and problem.startswith('tests/test_broken.py::test_broken: tests/test_broken.py does not parse (')


def test_calibrated_by_match_is_exact_as_in_7_0(tmp_path):
    """The plugin's match of a node id with a `calibrated_by=` name gives 7.0.0's answer on every pair: the whole name
    after the path compared exactly (a name without its parameter id names no parametrized case, as in 7.0; only the
    ledger's cut `tests` key would have matched every case), the file compared as the same file, whether pytest's
    rootpath is the project, a folder above it or its tests folder."""
    seven = _seven_named_test()
    root = tmp_path / 'project'
    names = ['tests/test_orders.py::test_accept', 'tests/test_orders.py::test_accept[one]',
             'tests/test_orders.py::TestFee::test_late', 'tests/test_orders.py::test_late',
             'tests/test_other.py::test_accept', 'tests/test_orders.py::test_accept_more']
    pairs = 0
    for rootpath in (root, tmp_path, root / 'tests'):
        observations = _observations(rootpath, root)
        for nodeid in names:
            file, _, member = nodeid.partition('::')
            spelt = (root / file).relative_to(rootpath).as_posix() + '::' + member   # as pytest at that rootpath spells it
            for selector in names:
                new = Observations._named_test(observations, spelt, selector)
                assert new == seven(observations, spelt, selector) == (nodeid == selector), (rootpath, spelt, selector)
                pairs += 1
    assert pairs == 3 * len(names) ** 2


def test_backslash_path_refused(tmp_path, request, graph):
    """A path with a backslash names no test on any platform: 7.0 resolved it as a path, so it named the test on Windows
    only. The parser refuses it with the site's spelling rule, as it refuses an absolute path, a drive, `.` and `..`
    parts; the match, the calibrated test's lookup and the map all give that refusal."""
    root = graph.root
    for name in ('tests\\test_orders.py::test_accept', '/tests/test_orders.py::test_accept', 'C:/tests/test_orders.py::test_accept',
                 './tests/test_orders.py::test_accept', 'tests/../tests/test_orders.py::test_accept',
                 'tests//test_orders.py::test_accept'):
        assert sources.parse_test_name(name) == (None, f'{name} {PATH}'), name
        assert sources.named_test(graph, name) == (None, f'{name} {PATH}'), name
    backslash = 'tests\\test_orders.py::test_accept'
    observations = _observations(root, root)
    assert Observations._named_test(observations, 'tests/test_orders.py::test_accept', backslash) is False
    assert _seven_named_test()(observations, 'tests/test_orders.py::test_accept', backslash) is (sys.platform == 'win32')
    items = _collected(request, root, 'tests/test_orders.py', ['test_accept'])
    with calibration.session(SimpleNamespace(root=root), items):
        assert calibration._context(root, 'tests/test_orders.py::test_accept')[1] is items[0]
        with pytest.raises(ValueError) as error:
            calibration._context(root, backslash)
        assert str(error.value) == f'calibration test {backslash} {PATH}'


def test_vitest_name_is_refused_not_resolved(graph):
    """calibrated_by is read in the pytest run only, so a Vitest test is never looked up on the map, even where the map
    holds a function of that name in that file: a `file::describe > name` label is no pytest name, and a name in a
    .ts file is no pytest test."""
    assert any(node['qual'] == 'adds' for node in graph.nodes(file='web/cart.test.ts'))
    label = 'web/cart.test.ts::cart > adds an item'
    assert sources.parse_test_name(label) == (None, f'{label} {NAME}')
    assert sources.named_test(graph, label) == (None, f'{label} {NAME}')
    named, problem = sources.parse_test_name('web/cart.test.ts::adds')
    assert problem == '' and (named.path, named.names) == ('web/cart.test.ts', ('adds',))
    assert sources.named_test(graph, 'web/cart.test.ts::adds') == (
        None, 'web/cart.test.ts::adds is no pytest test: calibrated_by names a test of a .py file')


def test_malformed_names_say_what_is_missing():
    """No `::`, no name after it, a name that is no identifier and an empty or unclosed parameter id."""
    assert sources.parse_test_name('tests/test_orders.py') == (
        None, 'tests/test_orders.py names no test: write path::name, the path relative to the project')
    for name in ('tests/test_orders.py::', 'tests/test_orders.py::[one]', 'tests/test_orders.py::TestFee::',
                 'tests/test_orders.py::test accept', 'tests/test_orders.py::test_accept[]',
                 'tests/test_orders.py::test_accept[one', 'tests/test_orders.py::1test'):
        assert sources.parse_test_name(name) == (None, f'{name} {NAME}'), name
