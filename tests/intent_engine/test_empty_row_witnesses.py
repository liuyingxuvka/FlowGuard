"""An empty set of literal rows runs no parent calls and still checks the lower contracts."""
from tests.intent_engine.test_joint_composition import native, project, source_sessions


def test_empty_rows_do_not_invent_or_require_a_verified_parent_call(tmp_path, monkeypatch):
    model, engine = project(tmp_path, coupled=True, nested=True)
    rule = model.rules['FIRST']
    home, = rule.homes
    assert not rule.live_rows and set(home.argument_plan['children']) == {'LEFT'}
    call = engine.call

    def lower_only(binding, *args, **kwargs):
        assert binding is not home, 'empty rows must not call the parent'
        return call(binding, *args, **kwargs)

    monkeypatch.setattr(engine, 'call', lower_only)
    with native(engine):
        result = engine.run_home(rule, home, 'rows')
    assert result['verdict'] == 'ok', result
    assert result['n'] == result['composition']['parent_calls'] == 0
    assert not result['entered']
    assert not engine._used_witnesses.get((rule.id, home.target))
    assert result['contracts']['LEFT']['verdict'] == 'ok'


def test_empty_rows_keep_a_rejected_lower_contract_unavailable(tmp_path):
    model, engine = project(tmp_path, nested=True, unreadable=True)
    rule = model.rules['FIRST']
    home, = rule.homes
    assert not rule.live_rows and set(home.argument_plan['children']) == {'LEFT'}
    with native(engine):
        result = engine.run_home(rule, home, 'rows')
    assert result['n'] == result['composition']['parent_calls'] == 0
    assert result['verdict'] == 'grey', result
    # This real fixture's nonlinear rule rejects detail >= 2, while its code
    # returns flag unchanged: the lower contract is red, never reusable.
    assert result['contracts']['LEFT']['verdict'] == 'red'
    assert any('LEFT lower contract is red' in reason for reason in result['grey'])
