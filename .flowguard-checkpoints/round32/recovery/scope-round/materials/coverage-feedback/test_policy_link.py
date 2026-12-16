"""Policy link wins over parent parameter suggestions without certifying the test."""
from tests.intent_engine.test_rule_pointers import _tree, _show


def test_policy_link_priority(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'model.py': '# flowguard: rule sample\ndef operation(): return 3\n'
                    '# flowguard: same RANGE(n) calibrated_by=tests/test_policy.py::test_rule[limit]\n'
                    'def compare(n): return n > 1\n',
        'tests/test_policy.py': '# flowguard: rule sample\ndef test_rule(n): pass\n',
    })
    exact = 'tests/test_policy.py::test_rule'
    parent = _show(root, capsys, exact)
    assert 'test link for rule.sample (name only)' in parent, parent
    assert all(x not in parent for x in ('test link for RANGE', 'declared case', 'passed', 'governs this'))
    child = _show(root, capsys, exact + '[limit]')
    assert 'test link for RANGE' in child and 'passed' not in child
    assert 'test link for rule.sample' not in child
    unknown = _show(root, capsys, exact + '[unlisted]')
    assert 'declared case' not in unknown and 'test link for' not in unknown

