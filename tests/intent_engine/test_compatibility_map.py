"""Small consumers of the map, plugin and init interfaces used outside FlowGuard."""
import ast
import importlib
import inspect
from contextlib import closing

import pytest

from flowguard.intent import cli, plugin
from flowguard.structure import build
from flowguard.structure.query import handler_outcome


def test_project_helpers_belong_in_the_consumers_tests():
    with pytest.raises(ModuleNotFoundError, match=r'flowguard\.testing.*your own tests') as error:
        importlib.import_module('flowguard.testing')
    assert error.value.name == 'flowguard.testing'


def test_external_map_readers_and_plugin_entry(tmp_path, monkeypatch):
    root = tmp_path / 'project'
    src = root / 'src'
    src.mkdir(parents=True)
    body = """import math

LIMIT = 3

def total(value):
    try:
        result = math.floor(value)
    except ValueError:
        return 0
    return result
"""
    (src / 'amount.py').write_text(body)
    (src / 'test_amount.py').write_text('from amount import total\n\ndef test_total(): assert total(1) == 1\n')
    store = tmp_path / 'explicit.sqlite'
    with closing(build(root, store_path=store, roots=['src'])) as graph:
        assert store.is_file()
        common = {'file', 'kind', 'line', 'module', 'qual'}
        assert any(common <= row.keys() and row['qual'] == 'total' for row in graph.nodes(file='src/amount.py'))
        assert any(common <= row.keys() and row['qual'] == 'total' for row in graph.functions().values())
        assert any(common <= row.keys() and row['qual'] == 'test_total' for row in graph.tests())
        calls = graph.calls(include_reads=True)
        assert any(row.get('read') and row['text'] == 'result' for row in calls)
        assert any({'file', 'line', 'node', 'resolved', 'text', 'positional_arg_count', 'keyword_count',
                    'boolop_or_nonfinal'} <= row.keys() and row['positional_arg_count'] == 1
                   and row['text'] == 'math.floor' for row in calls)
        assert any({'file', 'kind', 'line', 'module', 'name', 'node'} <= row.keys()
                   and row['module'] == 'math' for row in graph.imports(declarations=True))
        assert any({'file', 'field', 'line', 'node'} <= row.keys() and not row['literal']
                   and row['field'] == 'amount:result' for row in graph.assignments(include_unknown=True))
        [handler] = graph.handlers()
        assert {'file', 'kind', 'line', 'name', 'node', 'non_raising', 'type'} <= handler.keys()
        assert (handler['line'], handler['type']) == (8, 'ValueError')
        assert handler['file'] == 'src/amount.py' and handler['non_raising']
    assert handler_outcome(ast.parse(body).body[-1].body[0].handlers[0].body) == (False, True)
    assert handler_outcome(ast.parse("raise").body) == (False, False)

    assert importlib.import_module('flowguard.intent.plugin').sentinel is plugin.sentinel
    assert tuple(inspect.signature(plugin.sentinel).parameters) == ('config',)
    received = []
    monkeypatch.setattr(plugin, 'sentinel', received.append)
    request = type('Request', (), {'config': object()})()
    for source in (cli.SENTINEL, *cli.EARLIER_SENTINELS):
        namespace = {}
        exec(source, namespace)
        namespace['test_flowguard_intent'](request)
        assert received == [request.config]
        received.clear()


def test_init_reports_the_retired_helper_without_hiding_the_test_folder(tmp_path, capsys):
    test = tmp_path / 'tests/actual/test_sample.py'
    test.parent.mkdir(parents=True)
    text = 'from flowguard.testing import helper\n'
    test.write_text(text)
    (test.parent / 'test_other.py').write_text('import flowguard.map.facts\nimport flowguard.intent.flow_paths\n')
    from flowguard.intent.config import load_config
    assert cli.init(load_config(tmp_path)) == 0
    out = capsys.readouterr().out
    assert 'flowguard.testing' in out and 'your own tests' in out
    assert 'flowguard.map.facts' in out and 'flowguard.intent.flow_paths' in out and 'exercise' in out
    assert 'norecursedirs' not in out
    assert test.read_text() == text


@pytest.mark.parametrize('statement', [
    'from flowguard.intent.flow_paths import analyze_paths as check',
    'import flowguard.intent.flow_paths as paths',
    'from flowguard.intent import flow_paths',
    'from flowguard.intent.flow import static_check',
])
def test_obsolete_static_path_import_names_the_supported_flow_alternative(statement):
    from flowguard.intent.loader import literal_problems
    [problem] = literal_problems(ast.parse(statement), 'sample.py')
    assert problem['line'] == 1
    assert 'removed in 8.0' in problem['msg'] and 'exercise' in problem['msg'] and 'tests' in problem['msg']
    assert not literal_problems(ast.parse('from other.flow import static_check'), 'sample.py')


def test_check_flow_obsolete_argument_refuses_even_an_empty_static_report():
    from flowguard.intent.api import IntentError
    from flowguard.intent.flow import check_flow

    with pytest.raises(IntentError, match=r'check_flow.*static=.*removed in 8\.0.*exercise.*tests'):
        check_flow(None, None, static=None)
