"""Rule reports preserve the concrete witness and the source of a failed check."""

from dataclasses import replace

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from flowguard.intent.flow import Capture
from tests.intent_engine._cli_fixture import last
from tests.intent_engine.test_flow_model import source
from tests.intent_engine.test_plugin import run
from tests.intent_engine.test_static_check import _commit, _flowguard, _write


PYTEST = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["."]\n'
SENTINEL = ('def test_flowguard_intent(request):\n'
            '    from flowguard.intent.plugin import sentinel\n'
            '    sentinel(request.config)\n')


def test_decorated_functions_use_their_code_start_for_each_anchor(tmp_path):
    index, module = source(tmp_path, '''\
def identity(fn):
    return fn


# flowguard: event BEFORE(number: int)
@identity
def first(number: int):
    return number


@identity
# flowguard: event BETWEEN(number: int)
def second(number: int):
    return number
''')
    with Capture(tmp_path, index, 'case') as capture:
        for value in (2, 5):
            assert module.first(value) == module.second(value) == value
    assert not capture.issues, capture.issues
    assert [(event.anchor, event.values['number']) for event in capture.events if event.phase == 'call'] == [
        ('BEFORE', 2), ('BETWEEN', 2), ('BEFORE', 5), ('BETWEEN', 5),
    ]


def test_changed_line_counts_raised_to_returned_inputs_both_ways():
    error = {'raises': {'type': 'ValueError', 'message': 'unknown id'}}
    line = signals.changed_line('request', 'shop:request', 'shop.py', 2,
                                [({'ident': 'old'}, error, True), ({'ident': 'future'}, False, error)], 2)
    assert 'raised before and returns now' in line.text
    assert 'returned before and raises now' in line.text


def test_an_unmatched_source_position_is_said_once_per_anchor(tmp_path):
    index, module = source(tmp_path, '''\
# flowguard: event READ(number: int)
def read(number: int):
    return number
''')
    anchor, = index.named('READ')
    index = replace(index, entries=(replace(anchor, target_line=99),))
    with Capture(tmp_path, index, 'case') as capture:
        assert module.read(2) == 2
        assert module.read(5) == 5
    assert not capture.events and len(capture.issues) == 1, capture.issues
    assert capture.issues[0].endswith('runtime source position does not identify one anchor')


def test_static_signature_names_new_defaulted_parameters(tmp_path):
    _commit(tmp_path, {'app.py': '''
        # flowguard: same LIMIT(x)
        def permits(x: int):
            return x > 0
    '''})
    _write(tmp_path, {'app.py': '''
        # flowguard: same LIMIT(x)
        def permits(x: int, *, strict=False):
            return x > int(strict)
    '''})
    code, text = _flowguard(tmp_path, 'check', '--static')
    assert code == 1 and "source adds strict (with defaults); an anchor lists inputs it holds fixed after ';'" in text, text


def test_none_in_the_predicate_is_distinct_from_an_invalid_row_value(tmp_path):
    _commit(tmp_path, {'pyproject.toml': PYTEST, 'tests/test_flowguard_intent.py': SENTINEL, 'tests/intent/decision.py': '''
        from flowguard.intent import row, rule

        @rule('READY', decides='ready', fields={'status': str}, source='assumed: ready work passes')
        def READY(status):
            if status == 'ready':
                return True
            return None

        READY.rows(row(status='unknown', expect=False, why='unknown is not ready'))
    '''})
    result = run(tmp_path)
    text = result.stdout + result.stderr
    assert result.returncode == 1 and 'row is outside the predicate domain (the predicate returned None, which means no opinion)' in text, text


def test_predicate_error_is_owned_by_its_rule_and_does_not_discard_other_receipts(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': PYTEST, 'tests/test_flowguard_intent.py': SENTINEL,
        'tests/intent/ruleset.py': '''
            from flowguard.intent import row, rule

            @rule('TEXT_SIZE', decides='size', fields={'size': (14,)}, source='assumed: one size has a number')
            def TEXT_SIZE(size):
                return size * 2 + 1

            TEXT_SIZE.rows(row(size=14, expect=29, why='the size is doubled and incremented'))

            @rule('HEALTHY', decides='health', fields={'ready': bool}, source='assumed: readiness is preserved')
            def HEALTHY(ready):
                return ready

            HEALTHY.rows(row(ready=True, expect=True, why='readiness is preserved'))
        ''',
    })
    result = run(tmp_path)
    text = result.stdout + result.stderr
    assert result.returncode == 1 and 'session: FlowGuard internal error' not in text, text
    shown = last(tmp_path)
    assert 'red: rule TEXT_SIZE: ' in shown and 'predicate raised TypeError' in shown, shown
    assert "'<other>' stands for any value outside the declared domain (14,)" in shown, shown
    assert 'the rule\'s author decides its value there' in shown and 'Traceback' in shown, shown
    saved = cache.read(load_config(tmp_path))['results']['HEALTHY']['items']
    assert any(value.get('own_contract') is not None for value in saved.values()), saved


def test_failed_lower_predicate_leaves_its_peers_and_dependents_unverified(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': PYTEST, 'tests/test_flowguard_intent.py': SENTINEL,
        'policy.py': '''
            # flowguard: same PEER_CHECK(ready)
            def peer(ready: bool) -> bool:
                return ready

            # flowguard: same PARENT_CHECK(health)
            def parent(health: bool) -> bool:
                return health
        ''',
        'tests/intent/ruleset.py': '''
            from flowguard.intent import row, rule

            @rule('BAD', decides='health', fields={'ready': bool}, source='assumed: BAD')
            def BAD(ready):
                if ready:
                    raise RuntimeError('broken lower input')
                return False

            @rule('PEER', decides='health', fields={'ready': bool}, anchor='PEER_CHECK', source='assumed: PEER')
            def PEER(ready):
                return ready

            PEER.rows(row(ready=True, expect=True, why='readiness is preserved'))

            @rule('PARENT', decides='opinion', fields={'health': bool}, uses=[BAD],
                  anchor='PARENT_CHECK', source='assumed: PARENT')
            def PARENT(health):
                return health
        ''',
    })
    result = run(tmp_path)
    text = result.stdout + result.stderr
    assert result.returncode == 1 and 'session: FlowGuard internal error' not in text, text
    shown = last(tmp_path)
    assert 'red: rule BAD:' in shown and 'RuntimeError: broken lower input' in shown, shown
    assert 'red: rule PEER:' not in shown and 'red: rule PARENT:' not in shown, shown
    saved = cache.read(load_config(tmp_path))['results']
    for identifier, reason in [('PEER', 'shared decision is unverified'), ('PARENT', 'BAD lower outcomes are unverified')]:
        items = saved[identifier]['items'].values()
        rules, = [value for value in items if value['kind'] == 'rules']
        assert rules['verdict'] == 'grey' and any(reason in message for message in rules['grey']), rules
        assert rules['own_contract']['verdict'] == 'grey', rules
        assert all(value['verdict'] != 'red' for value in items), items


def test_fields_mismatch_names_the_other_test_and_data_only_change(tmp_path):
    app = '''
        import json
        from pathlib import Path

        LABELS = json.loads(Path('resources/labels.json').read_text(encoding='utf-8'))

        # flowguard: same LABEL fields word=term calibrated_by=tests/test_manual.py::test_real
        def label(term: str) -> str:
            return LABELS[term]
    '''
    _commit(tmp_path, {
        'pyproject.toml': PYTEST, 'tests/test_flowguard_intent.py': SENTINEL, 'app.py': app,
        'resources/labels.json': '{"real": "Known", "en empirical": "Known"}\n',
        'tests/test_manual.py': '''
            from app import label

            def test_real():
                assert label('real') == 'Known'

            def test_synthetic_catalogue():
                assert label('en empirical') in ('Known', 'Unknown')
        ''',
        'tests/intent/label_rule.py': '''
            from flowguard.intent import rule

            @rule('LABEL_RULE', decides='label', fields={'word': str}, anchor='LABEL', source='assumed: these words are known')
            def LABEL_RULE(word):
                return 'Known' if word in ('real', 'en empirical') else None
        ''',
    })
    assert _flowguard(tmp_path, 'new-task')[0] == 0
    _write(tmp_path, {'resources/labels.json': '{"real": "Known", "en empirical": "Unknown"}\n'})
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    shown = last(tmp_path)
    assert "at the call of tests/test_manual.py::test_synthetic_catalogue (word='en empirical')" in shown, shown
    assert 'not the calibrated_by test' in shown, shown
    assert 'app.py:label is unchanged since the task start; this change edits resources/labels.json' in shown, shown
    _write(tmp_path, {'app.py': app.replace('return LABELS[term]', 'return LABELS[term].strip()')})
    assert run(tmp_path).returncode == 1
    shown = last(tmp_path)
    assert 'change the code so app.py:label follows rule LABEL_RULE' in shown, shown


def test_home_import_shadow_names_the_loaded_module_and_map_root(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': PYTEST, 'tests/test_flowguard_intent.py': SENTINEL,
        'tools/manual/pluggy.py': '# flowguard: same LABEL\ndef citation(ref: str) -> str:\n    return ref\n',
        'tests/test_tool.py': '''
            import sys

            sys.path.insert(0, 'tools/manual')

            def test_synthetic():
                assert sys.modules['pluggy'].__file__
        ''',
        'tests/intent/citation.py': '''
            from flowguard.intent import rule

            @rule('LABEL_RULE', decides='label', fields={'ref': str}, anchor='LABEL', source='assumed: keep the label')
            def LABEL_RULE(ref):
                return ref
        ''',
    })
    result = run(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    shown = last(tmp_path)
    assert 'pluggy was imported from ' in shown and 'site-packages' in shown, shown
    assert 'the map names tools/manual/pluggy.py pluggy through sys.path in tests/test_tool.py:3' in shown, shown
    assert 'pluggy is shadowed' in shown, shown
