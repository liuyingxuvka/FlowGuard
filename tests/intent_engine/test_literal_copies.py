"""Static copy agreements and review leads use source facts, without running a candidate."""

from tests.intent_engine.test_static_check import _block, _commit, _flowguard, _write


def test_marked_constants_compare_across_types_and_keep_baseline_history(tmp_path):
    root = _commit(tmp_path, {
        'app/package.py': '# flowguard: same DEVFILES\nDEVELOPER_FILES = ("tests", ".git", ".venv")\n',
        'app/scan.py': '# flowguard: same DEVFILES\nDEVELOPER_FILES = {".git", "tests", ".venv"}\n',
    })
    code, shown = _flowguard(root, 'check', '--static', '--all')
    assert code == 0 and '0 red' in shown, shown
    code, shown = _flowguard(root, 'show', 'DEVFILES')
    assert code == 0 and 'same DEVFILES' in shown and 'app/package.py:2' in shown and 'app/scan.py:2' in shown, shown
    changed = {'app/scan.py': '# flowguard: same DEVFILES\nDEVELOPER_FILES = {".git", "tests", ".venv", ".agents"}\n'}
    _write(root, changed)
    code, shown = _flowguard(root, 'check', '--static', '--all', '--base', 'HEAD')
    assert code == 1 and 'red: same DEVFILES' in shown and 'package.py' in shown and 'scan.py' in shown, shown
    _commit(root, changed)
    code, shown = _flowguard(root, 'check', '--static', '--all', '--base', 'HEAD')
    assert code == 0 and 'before: same DEVFILES' in shown, shown
    _write(root, {'app/scan.py': 'DEVELOPER_FILES = {".git", "tests", ".venv", ".agents"}\n'})
    code, shown = _flowguard(root, 'check', '--static', '--base', 'HEAD')
    assert code == 0 and (
        'loosened: same DEVFILES removed from scan.py:DEVELOPER_FILES; '
        'same DEVFILES still marks 1 constant: app/package.py:DEVELOPER_FILES -> ' in shown
    ), shown
    _write(root, {'app/package.py': 'DEVELOPER_FILES = ("tests", ".git", ".venv")\n'})
    code, shown = _flowguard(root, 'check', '--static', '--base', 'HEAD')
    assert code == 0 and ': 0 red, 2 loosened;' in shown.splitlines()[0], shown
    assert _block(shown) == [
        'loosened: same DEVFILES removed from package.py:DEVELOPER_FILES; '
        'same DEVFILES still marks 0 constants -> name it in your report +1 more: python -m flowguard show --last'], shown
    code, receipt = _flowguard(root, 'show', '--last', '--full')
    assert code == 0 and [line for line in receipt.splitlines() if line.startswith('loosened: ')] == [
        f'loosened: same DEVFILES removed from app/{file}:DEVELOPER_FILES; same DEVFILES still marks 0 constants '
        "-> name it in your report; loosening an agreement is the owner's decision"
        for file in ('package.py', 'scan.py')], receipt


def test_nonliteral_assignment_cannot_hold_a_same_agreement(tmp_path):
    root = _commit(tmp_path, {'app/settings.py': '# flowguard: same SETTINGS\nSETTINGS = load_settings()\n'
                                                'set = load_settings\n'
                                                '# flowguard: same OPTIONS\nOPTIONS = set()\n'})
    code, shown = _flowguard(root, 'check', '--static', '--all')
    assert code == 1 and shown.count('anchor has no following function') == 2, shown


def test_dict_keys_and_mixed_collections_follow_their_static_agreements(tmp_path):
    root = _commit(tmp_path, {
        'app/first.py': '# flowguard: same OPTIONS\nCHOICES = {"one": 1}\n'
                        '# flowguard: same FLAGS\nFLAGS = ("off", "on")\n',
        'app/second.py': '# flowguard: same OPTIONS\nOPTIONS: dict[str, int] = {"one": 2}\n'
                         '# flowguard: same FLAGS\nFLAGS = frozenset(["on", "off"])\n',
    })
    code, shown = _flowguard(root, 'check', '--static', '--all')
    assert code == 0 and '0 red' in shown, shown
    _write(root, {'app/third.py': '# flowguard: same FLAGS\nFLAGS = ("on", "off")\n'})
    code, shown = _flowguard(root, 'check', '--static')
    assert code == 1 and 'red: same FLAGS' in shown and 'first.py:FLAGS' in shown and 'third.py:FLAGS' in shown, shown


def test_new_short_enum_member_is_a_declaration_change(tmp_path):
    common = 'from enum import Enum\n\nclass FlagChoice(Enum):\n    A = "active"\n    B = "blocked"\n'
    root = _commit(tmp_path, {'app/editor.py': common, 'app/preview.py': common})
    _write(root, {'app/editor.py': common + '    C = "complete"\n'})
    code, shown = _flowguard(root, 'check', '--static')
    assert code == 0 and 'impact: declarations FlagChoice' in shown and 'complete' in shown, shown


def test_strong_shared_sites_are_reviewed_in_check_all_and_bare_show(tmp_path):
    guards = '''
        def BOUNDARY(item):
            if item.region == 'west': return 1
            if item.coverage_category == 'insured': return 2
            if item.workflow_phase == 'awaiting': return 3
            if item.origin == 'external': return 4
            if item.epoch == 'last_week': return 5
            return 0
    '''
    extra = guards.replace('BOUNDARY', 'extended_availability').replace('    return 0',
        "    if item.lineage == 'new': return 6\n            if item.frequency == 'daily': return 7\n            return 0")
    root = _commit(tmp_path, {'app/setup.py': guards.replace('BOUNDARY', 'setup_availability'),
                              'app/backend.py': guards.replace('BOUNDARY', 'backend_availability').replace('return 0', 'return None'),
                              'app/extended.py': extra,
                              'app/points.py': 'def point_seconds(month):\n    return month / 1e-05\n',
                              'app/passes.py': 'def pass_seconds(month):\n    return range(round(month * 1e-05))\n'})
    code, default = _flowguard(root, 'check', '--static')
    assert code == 0 and 'copies-by-sites' not in default, default
    code, shown = _flowguard(root, 'check', '--static', '--all')
    assert code == 0 and shown.count('before: copies-by-sites:') == 1 and 'setup_availability' in shown and 'backend_availability' in shown, shown
    code, detail = _flowguard(root, 'show', '--last')
    assert code == 0 and 'region' in detail and 'last_week' in detail, detail
    code, bare = _flowguard(root, 'show', 'setup_availability')
    assert code == 0 and 'app/backend.py:1' in bare and 'same decision sites' in bare and ':?:' not in bare, bare
    assert 'extended_availability' not in bare, bare
    _, bare = _flowguard(root, 'show', 'point_seconds', '--full')
    assert 'shared number 1e-05' not in bare, bare


def test_show_lists_equal_named_tables_in_other_production_files(tmp_path):
    root = _commit(tmp_path, {
        'app/rules.py': 'EVENT_RULES = ("start", "stop", "pause")\n',
        'app/text.py': 'EVENT_NAMES = ("start", "stop", "pause")\n',
        'app/more.py': 'EVENT_MORE = ("start", "stop", "pause", "resume")\n',
        'tests/test_setup.py': 'EVENT_FIXTURE = ("start", "stop", "pause")\n',
    })
    code, shown = _flowguard(root, 'show', 'EVENT_RULES')
    assert code == 0 and 'same value as app/text.py:1 EVENT_NAMES' in shown and 'EVENT_FIXTURE' not in shown, shown
    _, more = _flowguard(root, 'show', 'EVENT_MORE')
    assert 'same value as' not in more, more


def test_numeric_only_look_alikes_require_rare_numbers_and_come_after_shape(tmp_path):
    from contextlib import closing

    from flowguard.intent.owners import _look_alikes, _rare_numbers
    from flowguard.structure import build

    def candidate(name, shape, constants):
        return dict(id=name, simple=['item'], shape=shape, constants=constants)

    root = _commit(tmp_path, {'app/bounds.py': 'def bounds(): return 1300, 1700\n',
                              'app/peer.py': 'def peer(x): return x * 1300\n',
                              'app/methods.py': 'class Choices:\n' + ''.join(
                                  f'    def choice{number}(self): return 1700\n' for number in range(5))})
    with closing(build(root)) as graph:
        rare = _rare_numbers(graph)
    assert 1300 in rare and 1700 not in rare
    home = candidate('home', {1, 2}, {1300, 1700})
    shape = candidate('shape', {1, 2}, set())
    numbers = candidate('numbers', {3}, {1300})
    noisy = candidate('noisy', {3}, {1700})
    assert [row['id'] for _, row, _ in _look_alikes([noisy, numbers, shape], home, set(), rare)] == ['shape', 'numbers']


def test_new_function_with_same_decision_body_points_to_existing_implementation(tmp_path):
    body = 'def NAME(days):\n    if days > 4:\n        return days * 8\n    return days\n'
    root = _commit(tmp_path, {'app/fees.py': body.replace('NAME', 'member_fee')})
    _write(root, {'app/preview.py': body.replace('NAME', 'preview_price').replace('(days)', '(days: int)'),
                  'app/options.py': body.replace('NAME', 'option_price').replace('> 4', '> 5').replace('* 8', '* 7')})
    code, shown = _flowguard(root, 'check')
    assert code == 0 and shown.count('is new; its body matches') == 1, shown
    assert 'preview.py:preview_price' in shown and 'fees.py:member_fee' in shown and 'structural similarity 1.00' in shown, shown
    assert 'option_price is new; its body matches' not in shown, shown
