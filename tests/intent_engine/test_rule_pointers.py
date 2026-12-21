"""Explicit decision links survive handoff, without pretending a test ran or a word match was binding."""
import pytest

from flowguard.intent import cli
from tests.intent_engine.test_catalog_sites import _commit, _git, _project, _write
from tests.intent_engine.test_rule_sites import _find, _static


def _entry(name):
    return f'[rule.{name}]\ntext = "Preserve the boundary."\nsource = \'R1 "Keep it."\'\n'


def _tree(root, **files):
    return _project(root, {}, **{'.flowguard/rules.toml': _entry('7-limit') + _entry('sample'), **files})


def _show(root, capsys, name):
    result = cli.main(['--root', str(root), 'show', name])
    output = capsys.readouterr().out
    assert result == 0, output
    return output


def test_bare_pointer_id_and_qualified_id_open_same_decision(tmp_path, capsys):
    root = _tree(tmp_path, **{'store.py': '# flowguard: rule 7-limit\ndef parcel(): return 1\n'})
    named = _show(root, capsys, 'rule.7-limit')
    assert _show(root, capsys, '7-limit') == named
    assert 'site store.py:parcel' in named and 'Keep it.' in named and 'no direct intent citation' in named
    for name in ('store.py:parcel', 'parcel', 'store.py'):
        result = _show(root, capsys, name)
        assert 'rule.7-limit governs this' in result and 'Keep it.' in result, result


def test_deep_edit_in_decorated_method_identifies_the_decisions(tmp_path, capsys):
    start = ('class Stream:\n'
             '    # flowguard: rule 7-limit\n'
             '    # flowguard: rule sample\n'
             '    @staticmethod\n'
             '    def emit(records):\n' + '        # A long function body.\n' * 50 +
             '        return tuple(records)\n')
    root = _tree(tmp_path, **{'stream.py': start, 'other.py': '# flowguard: rule sample\ndef retained(): return 8\n'})
    _write(root, {'stream.py': start.replace('long', 'longer')})
    assert _find(_static(root, capsys)[1]) == []
    _write(root, {'stream.py': start.replace('tuple(records)', 'list(records)')})
    for _ in range(2):
        output, saved = _static(root, capsys)
        changed = _find(saved)
        assert sorted(line['name'] for line in changed) == ['rule.7-limit', 'rule.sample'], output
        assert all(line['places'] == ['stream.py:Stream.emit'] for line in changed)
        assert '1 of 2 places' in next(line['text'] for line in changed if line['name'] == 'rule.sample')
        assert 'Keep it.' in output
        assert 'loosened:' not in output


@pytest.mark.parametrize('ext,source,name', [
    ('ts', 'export function adjust() { return 1; }', 'adjust'),
    ('tsx', 'export const Card = () => <p>{1}</p>;', 'Card'),
    ('mjs', 'export const adjust = () => 1;', 'adjust'),
    ('ts', 'const calc = {\n    // flowguard: rule sample\n    compute() { return 1; }\n};', 'calc.compute'),
    ('js', 'class Calc {\n    // flowguard: rule sample\n    compute() { return 1; }\n}', 'Calc.compute'),
])
def test_real_ecma_links_lead_to_the_declaration(tmp_path, capsys, ext, source, name):
    file = f'ui/range.{ext}'
    content = ('// flowguard: rule sample\n' if '//' not in source else '') + source + '\n'
    root = _tree(tmp_path, **{file: content})
    site = f'{file}:{name}'
    assert f'site {site}' in _show(root, capsys, 'sample')
    assert 'rule.sample governs this' in _show(root, capsys, site)
    _write(root, {file: content.replace('1', '2')})
    output, saved = _static(root, capsys)
    assert [(line['name'], line['places']) for line in _find(saved)] == [('rule.sample', [site])], output


def test_literal_text_including_template_lines_is_inert(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'web.ts': 'const text = `\n// flowguard: rule sample\n`;\nfunction following() {}\n',
        'log.py': 'note = """\n# flowguard: rule sample\n"""\ndef following(): pass\n',
    })
    assert '    site ' not in _show(root, capsys, 'sample')
    assert not _find(_static(root, capsys)[1])


@pytest.mark.parametrize('marker,following', [
    ('# flowguard: rule unknown', 'def calc(): pass'),
    ('# flowguard: rule malformed?', 'def calc(): pass'),
    ('# flowguard: rule sample', 'SENTINEL = 0\ndef calc(): pass'),
    ('// flowguard: rule sample', 'const flag = 1;\nfunction calc() {}'),
    ('// flowguard: rule sample', 'const a = () => 1, b = () => 2;'),
])
def test_new_unbound_comment_names_its_own_place(tmp_path, capsys, marker, following):
    root = _tree(tmp_path)
    file = 'spot.py' if marker.startswith('#') else 'spot.ts'
    _write(root, {file: marker + '\n' + following + '\n'})
    output, lines = _static(root, capsys, exit_code=1)
    assert f'{file}:1' in output and 'flowguard: rule' in output, output
    assert all('governs' not in line['text'] for line in lines if line['kind'] == 'recorded')
    _commit(root)
    _static(root, capsys, exit_code=1)  # A commit alone must not move the task start.
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()
    prefix = '# moved\n' if file.endswith('.py') else '// moved\n'
    _write(root, {file: prefix + marker + '\n' + following + '\n'})
    output, lines = _static(root, capsys)
    assert any(line['kind'] == 'before' and 'spot.' in str(line) for line in lines), output


def test_adding_then_removing_a_link_is_not_an_edit_of_the_decision(tmp_path, capsys):
    body = 'def collect_items(): return []\n'
    marker = '# flowguard: rule sample\n'
    root = _tree(tmp_path, **{'items.py': body})
    _write(root, {'items.py': marker + body})
    output, _ = _static(root, capsys)
    assert 'recorded: rule.sample now governs items.py:collect_items' in output
    _commit(root)
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()
    _write(root, {'items.py': marker * 2 + body})
    output, _ = _static(root, capsys)
    assert 'loosened:' not in output and 'recorded:' not in output
    _write(root, {'items.py': body})
    output, _ = _static(root, capsys)
    assert 'loosened: rule.sample no longer governs items.py:collect_items' in output
    assert 'site items.py:' not in _show(root, capsys, 'rule.sample')


@pytest.mark.parametrize('mode', ['delete', 'rename', 'exclude'])
def test_changes_to_the_map_do_not_hide_a_detached_link(tmp_path, capsys, mode):
    root = _tree(tmp_path, **{'dropped.py': '# flowguard: rule sample\ndef feature(): pass\n'})
    if mode == 'exclude':
        _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = ["dropped.py"]\n'})
    elif mode == 'delete':
        _git(root, 'rm', '-q', 'dropped.py')
    else:
        _git(root, 'mv', 'dropped.py', 'moved.py')
    output, _ = _static(root, capsys)
    assert 'rule.sample no longer governs dropped.py:feature' in output, output
    if mode == 'rename':
        assert 'rule.sample now governs moved.py:feature' in output


def test_a_test_link_only_names_a_place_to_read(tmp_path, capsys):
    source = '# flowguard: rule sample\ndef test_interval():\n    assert 1 in range(2)\n'
    root = _tree(tmp_path, **{'tests/test_model.py': source})
    shown = _show(root, capsys, 'rule.sample')
    assert 'tests/test_model.py::test_interval' in shown and 'test link' in shown
    assert 'site tests/' not in shown and 'no direct intent citation' in shown
    assert all(word not in shown for word in ('passed', 'failed', 'held on'))
    _write(root, {'tests/test_model.py': source.replace('range(2)', 'range(3)')})
    output, saved = _static(root, capsys)
    assert not _find(saved) and 'loosened:' not in output
    assert 'rule.sample governs this' not in _show(root, capsys, 'tests/test_model.py:test_interval')


def test_exact_selector_is_visible_from_code_and_not_other_functions(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'core.py': '# flowguard: same GATE(n) calibrated_by=tests/test_cases.py::test_cold\n'
                   'def accept(n): return n > 0\n'
                   'def other(n): return n > 0\n',
        'tests/test_cases.py': 'from core import accept\ndef test_cold(): assert not accept(0)\n',
    })
    for query in ('accept', 'core.py:accept'):
        shown = _show(root, capsys, query)
        assert 'calibrated_by=tests/test_cases.py::test_cold' in shown and 'name only' in shown, shown
    assert 'test_cold' not in _show(root, capsys, 'core.py:other')
    reverse = _show(root, capsys, 'tests/test_cases.py::test_cold')
    assert 'test link for GATE at core.py:accept (name only)' in reverse, reverse
    _write(root, {'tests/test_cases.py': 'def test_another(): pass\n'})
    assert 'input problem' in _show(root, capsys, 'core.py:accept')
    stale = _show(root, capsys, 'tests/test_cases.py::test_cold')
    assert 'input problem' in stale and 'test link for GATE at core.py:accept' in stale


def test_test_family_lists_only_declared_cases_without_expanding_authority(tmp_path, capsys):
    parent = 'tests/test_samples.py::TestCard::test_limit'
    cases = ['cold', 'hot', 'mild', 'zero', 'warm']
    selectors = [f'{parent}[{case}]' for case in cases]
    others = ['tests/test_samples.py::Other::test_limit[cold]',
              'tests/test_other.py::TestCard::test_limit[cold]',
              'tests/test_samples.py::TestCard::test_limits[cold]']
    root = _tree(tmp_path, **{
        'core.py': ''.join(f'# flowguard: same C{i}(n) calibrated_by={case}\n'
                           f'def check_{i}(n): return n > 0\n'
                           for i, case in enumerate(selectors + others)),
        'tests/test_samples.py': 'class TestCard:\n    def test_limit(self, sample): pass\n',
    })
    brief = _show(root, capsys, parent)
    assert 'declared case' in brief and '--full' in brief and 'not on the map' not in brief
    assert cli.main(['--root', str(root), 'show', parent, '--full']) == 0
    full = capsys.readouterr().out
    for case in selectors:
        assert f'declared case (name only): {case}' in full
    for output in (brief, full):
        assert not any(other in output for other in others)
        assert all(x not in output for x in ('test link for ', 'passed', 'governs this'))
    named = _show(root, capsys, selectors[0])
    assert 'test link for C0 at core.py:check_0 (name only)' in named
    assert not any(other in named for other in selectors[1:])
    for miss in (parent + '[unknown]', parent + '[]', parent + '[cold', parent.replace('TestCard', 'Missing')):
        text = _show(root, capsys, miss)
        assert 'declared case' not in text and 'test link for C0' not in text


def test_test_case_list_stays_a_lookup_hint_for_a_missing_file(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'core.py': '# flowguard: same LIMIT(n) calibrated_by=tests/gone.py::test_limit[]\n'
                   'def low(n): return n < 0\n',
    })
    shown = _show(root, capsys, 'tests/gone.py::test_limit')
    assert 'declared case (name only): tests/gone.py::test_limit[]' in shown
    assert 'input problem' in shown and 'test link for LIMIT' not in shown
    exact = _show(root, capsys, 'tests/gone.py::test_limit[]')
    assert 'test link for LIMIT' in exact and 'input problem' in exact


def test_declared_cases_keep_their_spelling_only_at_the_same_python_site(tmp_path, capsys):
    test = 'tests/test_cases.py::test_limit'
    cases = [f'{test}[first]', f'./{test}[second]', 'tests//test_cases.py::test_limit[third]']
    other = 'checks/test_cases.py::test_limit[separate]'
    root = _tree(tmp_path, **{
        'core.py': ''.join(f'# flowguard: same V{i}(n) calibrated_by={case}\n'
                           f'def pick_{i}(n): return n > 0\n'
                           for i, case in enumerate(cases + [other])),
        'tests/test_cases.py': 'def test_limit(sample): pass\n',
        'checks/test_cases.py': 'def test_limit(sample): pass\n',
    })
    for family in (test, './' + test):
        text = _show(root, capsys, family)
        assert all(f'declared case (name only): {case}' in text for case in cases)
        assert other not in text and 'test link for' not in text
    assert 'test link for V1' in _show(root, capsys, cases[1])
    assert 'test link for V1' not in _show(root, capsys, test + '[second]')


def test_direct_test_link_still_wins_over_declared_parameters(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'core.py': '# flowguard: same EXACT(n) calibrated_by=tests/test_cases.py::test_limit\n'
                   'def default(n): return n < 0\n'
                   '# flowguard: same HOT(n) calibrated_by=tests/test_cases.py::test_limit[hot]\n'
                   'def high(n): return n > 0\n',
        'tests/test_cases.py': 'def test_limit(sample): pass\n',
    })
    text = _show(root, capsys, 'tests/test_cases.py::test_limit')
    assert 'test link for EXACT' in text
    assert 'declared case' not in text and 'test link for HOT' not in text


@pytest.mark.parametrize('directory', ['rule.v2', 'known.v2'])
def test_can_follow_printed_cases_in_directories_named_like_catalog_entries(directory, tmp_path, capsys):
    family = f'{directory}/test_rules.py::test_range'
    exact = family + '[edge]'
    root = _tree(tmp_path, **{
        'core.py': f'# flowguard: same RANGE(n) calibrated_by={exact}\n'
                   'def compare(n): return n > 1\n',
        f'{directory}/test_rules.py': 'def test_range(n): pass\n',
    })
    for query in (family, './' + family):
        assert f'declared case (name only): {exact}' in _show(root, capsys, query)
    shown = _show(root, capsys, exact)
    assert 'test link for RANGE at core.py:compare (name only)' in shown
    assert 'test link for RANGE' not in _show(root, capsys, family + '[other]')
    assert 'rule.sample' in _show(root, capsys, 'rule.sample')
    assert cli.main(['--root', str(root), 'show', directory]) == 1
    assert directory in capsys.readouterr().out



@pytest.mark.parametrize('selector', ['rule.sample::typo', 'known.unpaid::'])
def test_unsupported_selector_does_not_hide_catalog_errors(selector, tmp_path, capsys):
    root = _tree(tmp_path)
    assert cli.main(['--root', str(root), 'show', selector]) == 1
    assert selector in capsys.readouterr().out


@pytest.mark.parametrize('directory', ['rule.v2', 'known.v2'])
def test_rule_prefix_still_allows_an_exact_code_search(directory, tmp_path, capsys):
    root = _tree(tmp_path, **{f'{directory}/model.py': '# flowguard: rule sample\ndef edge(): pass\n'})
    shown = _show(root, capsys, f'{directory}/model.py:edge')
    assert 'rule.sample governs this' in shown
    assert cli.main(['--root', str(root), 'show', f'{directory}/model.py', '--full']) == 0
    assert 'rule.sample' in capsys.readouterr().out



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
    assert f'test function {exact} links to rule.sample (name only; check this input separately)' in child
    unknown = _show(root, capsys, exact + '[unlisted]')
    assert 'declared case' not in unknown and 'test link for' not in unknown


def test_exact_parameter_links_do_not_mix_test_inputs_or_hand_out_authority(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'core.py': '# flowguard: same COLD(n) calibrated_by=tests/test_cases.py::test_limit[cold]\n'
                   'def low(n): return n < 0\n'
                   '# flowguard: same HOT(n) calibrated_by=tests/test_cases.py::test_limit[hot]\n'
                   'def high(n): return n > 0\n',
        'tests/test_cases.py': 'def test_limit(sample): pass\n',
    })
    shown = _show(root, capsys, 'tests/test_cases.py::test_limit[cold]')
    assert 'test link for COLD at core.py:low (name only)' in shown, shown
    assert 'test link for HOT' not in shown and 'passed' not in shown
    assert 'test link for COLD' not in _show(root, capsys, 'tests/test_cases.py::test_limit[other]')


def test_ambiguous_name_is_not_a_shared_decision(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'left.py': '# flowguard: rule sample\ndef submit(): return 1\n',
        'right.py': 'def submit(): return 1\n',
    })
    assert 'rule.sample governs this' in _show(root, capsys, 'left.py:submit')
    assert 'rule.sample governs this' not in _show(root, capsys, 'right.py:submit')
    shown = _show(root, capsys, 'submit')
    assert [line.partition(': rule.')[0] for line in shown.splitlines()
            if 'rule.sample governs this' in line] == ['left.py:submit']


def test_rule_comment_can_spot_an_unknown_id_even_without_a_catalog(tmp_path, capsys):
    root = _project(tmp_path, {})
    _git(root, 'rm', '-q', '.flowguard/rules.toml')
    _commit(root)
    _write(root, {'export.py': '# flowguard: rule unseen\ndef emit(): pass\n'})
    output, _ = _static(root, capsys, exit_code=1)
    assert 'export.py:1' in output and 'unseen' in output


def test_an_ordinary_test_name_cannot_take_the_place_of_the_governed_code(tmp_path, capsys):
    root = _tree(tmp_path)
    _write(root, {
        '.flowguard/rules.toml': _entry('7-limit') + _entry('sample') + _entry('new'),
        'tests/test_filter.py': '# flowguard: rule new\ndef test_edge(): pass\n',
    })
    output, saved = _static(root, capsys)
    assert 'flowguard: rule new' in output, saved
    assert 'site tests/' not in _show(root, capsys, 'rule.new')


def test_ordinary_vitest_title_is_a_lookup_hint_only(tmp_path, capsys):
    root = _tree(tmp_path, **{'web/x.spec.ts': '''
        import { describe, test } from 'vitest'
        describe('writes', () => {
            // flowguard: rule sample
            test('blank input', () => {})
        })
    '''})
    shown = _show(root, capsys, 'rule.sample')
    assert 'test link web/x.spec.ts::writes > blank input (name only)' in shown, shown
    assert 'site web/' not in shown and 'no direct intent citation' in shown
    reverse = _show(root, capsys, 'web/x.spec.ts::writes > blank input')
    assert 'test link for rule.sample (name only)' in reverse, reverse
    assert all(label not in reverse for label in ('input problem', 'not on the map', 'governs this', 'passed'))
    other = _show(root, capsys, 'web/x.spec.ts::reads > blank input')
    assert 'test link for rule.sample' not in other


def test_historical_guidance_does_not_override_the_current_decision(tmp_path, capsys):
    from flowguard.map.requests import store_request

    code = '# flowguard: rule sample\ndef available(): return 3\n'
    root = _tree(tmp_path, **{'app.py': code})
    _write(root, {'app.py': code.replace('3', '4')})
    output, _ = _static(root, capsys)
    assert 'Keep it.' in output
    store_request(root, b'Apply the new rule.', identifier='R2', supersedes=['R1'])
    shown = _show(root, capsys, 'app.py:available')
    assert 'rule.sample governs this: its source does not hold' in shown, shown
    assert 'R1 is superseded by R2 -> review replacements and their scope' in shown, shown
    assert 'Keep it.' not in shown and 'keep to these words' not in shown, shown
    assert 'rule.sample' in shown and 'show --last' in shown
    assert 'Keep it.' in _show(root, capsys, '--last')
    store_request(root, b'Apply a different change.', identifier='R3', supersedes=['R1'])
    for query in ('app.py', 'available', 'app.py:available'):
        shown = _show(root, capsys, query)
        assert shown.count('R1 is superseded by R2, R3 -> review replacements and their scope') == 1, shown
        assert 'Apply the new rule.' not in shown and 'Apply a different change.' not in shown, shown


def test_compact_scope_is_current_on_first_lookup_and_after_removal(tmp_path, capsys):
    root = _tree(tmp_path, **{'task.py': '# flowguard: rule sample\ndef emit(): return 8\n'})
    assert 'rule.sample: [1 place]' in _show(root, capsys, 'rules')
    _write(root, {'task.py': 'def emit(): return 8\n'})
    assert 'rule.sample: [1 place]' not in _show(root, capsys, 'rules')
    assert cli.main(['--root', str(root), 'ledger', 'check']) == 0
    assert 'rule.sample no longer governs task.py:emit' in capsys.readouterr().out


@pytest.mark.parametrize('name,source', [
    ('reuse.py', '# flowguard: rule sample\ndef bind(): return 2\nbind = 1\n'),
    ('shadow.py', 'def wrap(flag):\n    def go(): return 0\n    if flag:\n'
                  '        # flowguard: rule sample\n        def go(): return 1\n    return go()\n'),
    ('pair.ts', 'class Box { static save() {}\n  // flowguard: rule sample\n  save() {}\n}'),
    ('scope.py', 'def setup(flag):\n    if flag:\n        # flowguard: rule sample\n        def deep(): pass\n'),
    ('tests/test_inner.py', 'def TestFactory():\n    # flowguard: rule sample\n    def test_deep(): pass\n'),
    ('conftest.py', '# flowguard: rule sample\ndef helper(): pass\n'),
])
def test_a_pointer_needs_a_distinct_declaration(tmp_path, capsys, name, source):
    root = _tree(tmp_path)
    _write(root, {name: source})
    output, saved = _static(root, capsys, exit_code=1)
    assert 'flowguard: rule' in output and name.rpartition('/')[2] + ':' in output, output
    assert any(line['kind'] == 'red' and name + ':' in line['text'] for line in saved)
    assert not [line for line in saved if line['kind'] == 'recorded' and 'governs' in line['text']]
    assert cli.main(['--root', str(root), 'show', 'rule.sample']) == 1
    shown = capsys.readouterr().out
    assert '    site ' not in shown and '    test link ' not in shown and 'flowguard: rule' in shown


def test_changing_collection_cannot_silently_unbind_a_production_function(tmp_path, capsys):
    root = _tree(tmp_path, **{'app.py': '# flowguard: rule sample\ndef test_cost(): return 8\n'})
    _write(root, {'pyproject.toml': '[tool.pytest.ini_options]\npython_files = ["app.py"]\n'})
    output, _ = _static(root, capsys)
    assert 'rule.sample no longer governs app.py:test_cost' in output
    assert 'test link app.py::test_cost' in _show(root, capsys, 'rule.sample')
    _commit(root)
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()
    _git(root, 'rm', '-q', 'app.py')
    output, _ = _static(root, capsys)
    assert 'rule.sample no longer governs' not in output


def test_owner_record_id_and_catalog_id_can_coexist(tmp_path, capsys):
    root = _tree(tmp_path, **{'.flowguard/rules.toml': _entry('R1')})
    shown = _show(root, capsys, 'R1')
    assert 'OWNER R1' in shown and 'show rule.R1' in shown
    assert 'rule.R1:' in _show(root, capsys, 'rule.R1')


def test_broken_current_source_is_not_a_rule_removal(tmp_path, capsys):
    code = '# flowguard: rule sample\ndef submit(): return 9\n'
    root = _tree(tmp_path, **{'commit.py': code})
    _write(root, {'commit.py': code + 'def incomplete(\n'})
    status = cli.main(['--root', str(root), 'check', '--static'])
    output = capsys.readouterr().out
    assert status in (0, 1) and 'no longer governs' not in output, output
    assert cli.main(['--root', str(root), 'show', '--last', '--full']) == 0
    shown = capsys.readouterr().out
    assert 'rule links in commit.py' in shown and 'cannot parse' in shown and 'no longer governs' not in shown


def test_an_old_bad_comment_does_not_hide_a_second_one(tmp_path, capsys):
    bad = '# flowguard: rule sample\nx = 1\n'
    root = _tree(tmp_path, **{'flags.py': bad})
    _write(root, {'flags.py': bad + bad.replace('x', 'y')})
    output, rows = _static(root, capsys, exit_code=1)
    assert any(line['kind'] == 'red' and 'flags.py:3' in line['text'] for line in rows), output
    assert any(line['kind'] == 'before' and 'flags.py:1' in line['text'] for line in rows), output


def test_entering_the_map_is_a_new_link(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'pyproject.toml': '[tool.flowguard]\nexclude = ["included.py"]\n',
        'included.py': '# flowguard: rule sample\ndef feature(): pass\n',
    })
    _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = []\n'})
    output, _ = _static(root, capsys)
    assert 'rule.sample now governs included.py:feature' in output


def test_unsupported_old_test_configuration_reports_the_gap(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'pyproject.toml': '[tool.pytest]\nini_options = false\n',
        'cost.py': '# flowguard: rule sample\ndef price(): return 7\n',
    })
    _write(root, {'pyproject.toml': '[tool.pytest.ini_options]\n'})
    output, lines = _static(root, capsys)
    assert 'now governs' not in output
    assert any(line['kind'] == 'not compared' and 'ini_options' in str(line) for line in lines), lines


def test_no_earlier_authority_for_file_out_of_scope_at_task_start(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'pyproject.toml': '[tool.flowguard]\nexclude = ["outside.py"]\n',
        'outside.py': '# flowguard: rule sample\ndef feature(): pass\n',
    })
    _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = []\n',
                  'outside.py': 'def feature(): pass\n'})
    output, _ = _static(root, capsys)
    assert 'rule.sample no longer governs' not in output


def test_test_scope_separates_helpers_and_production(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths = ["checks"]\npython_files = ["*.py"]\n',
        'app.py': '# flowguard: rule sample\ndef test_cost(): return 8\n',
        'checks/ordinary.py': '# flowguard: rule sample\ndef test_edge(): pass\n',
    })
    text = _show(root, capsys, 'sample')
    assert 'site app.py:test_cost' in text
    assert 'test link checks/ordinary.py::test_edge' in text
    _write(root, {'checks/helpers.py': '# flowguard: rule sample\ndef helper(): return 4\n'})
    output, _ = _static(root, capsys, exit_code=1)
    assert 'no statically named test' in output, output
    assert 'helpers.py:helper' not in output


def test_governed_function_and_test_name_can_be_followed_both_ways(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'lib.py': '# flowguard: rule sample\ndef edges(): return 2\n',
        'tests/test_card.py': 'class TestCard:\n    # flowguard: rule sample\n    def test_edges(self): pass\n',
    })
    for q in ('edges', 'lib.py:edges', 'rule.sample'):
        text = _show(root, capsys, q)
        assert 'test link tests/test_card.py::TestCard::test_edges (name only)' in text, text
    reverse = _show(root, capsys, 'tests/test_card.py:TestCard.test_edges')
    assert 'test link for rule.sample' in reverse
    assert 'rule.sample governs this' not in reverse
    copied = _show(root, capsys, 'tests/test_card.py::TestCard::test_edges')
    assert 'test link for rule.sample (name only)' in copied, copied
    assert 'rule.sample governs this' not in copied
    for wrong in ('tests/test_card.py::Other::test_edges', 'other.py::TestCard::test_edges'):
        assert 'test link for rule.sample' not in _show(root, capsys, wrong)


def test_an_executable_citation_shows_no_superseded_summary_at_the_function(tmp_path, capsys):
    from flowguard.map.requests import store_request

    root = _tree(tmp_path, **{
        'window.py': '# flowguard: same WINDOW\ndef available(days): return days <= 3\n',
        'tests/intent/window.py': '''
            from flowguard.intent import rule

            @rule('LIMIT', decides='availability', source='rule.sample', fields={'days': int}, anchor='WINDOW')
            def LIMIT(days):
                return days <= 3
        ''',
    })
    before = _show(root, capsys, 'window.py:available')
    assert 'rule.sample (AI summary): Preserve the boundary.' in before, before
    store_request(root, b'Use the new boundary.', identifier='R2', supersedes=['R1'])
    for query in ('window.py:available', 'window.py', 'WINDOW'):
        shown = _show(root, capsys, query)
        assert 'rule.sample (source R1 does not hold)' in shown, shown
        assert 'python -m flowguard show rule.sample' in shown
        assert 'Preserve the boundary.' not in shown
    assert 'R1 is superseded by R2' in _show(root, capsys, 'rule.sample')


def test_function_selector_survives_a_field_with_the_same_spelling(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'data.py': 'class Record:\n    close: int = 1\n',
        'ops.py': '# flowguard: same FINISH(n) calibrated_by=tests/test_ops.py::test_close\n'
                  'def close(n): return n > 0\n',
        'tests/test_ops.py': 'from ops import close\ndef test_close(): assert close(2)\n',
    })
    text = _show(root, capsys, 'close')
    assert 'calibrated_by=tests/test_ops.py::test_close (name only)' in text and 'ops.py' in text, text
    assert 'Record.close' in text, text
    assert 'test_close' not in _show(root, capsys, 'Record.close')


@pytest.mark.parametrize('scope', ['.', '**/checks', 'pkg/**/checks', 'p[k]g/checks'])
def test_previous_collection_uses_the_same_root_patterns(tmp_path, capsys, scope):
    root = _tree(tmp_path, **{
        'pyproject.toml': f'[tool.pytest.ini_options]\ntestpaths = ["{scope}"]\npython_files = ["*.py"]\n',
        'app.py': '# flowguard: rule sample\ndef test_cost(): return 8\n',
        'pkg/checks/selection.py': '# flowguard: rule sample\ndef test_none(): pass\n',
    })
    output, _ = _static(root, capsys)
    assert 'now governs' not in output and 'no longer governs' not in output, output


def test_unknown_prior_scope_never_claims_a_removal(tmp_path, capsys):
    root = _tree(tmp_path, **{
        'pyproject.toml': '[tool.flowguard]\nexclude = false\n',
        'start.py': '# flowguard: rule sample\ndef restart(): pass\n',
    })
    _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = []\n',
                  'start.py': 'def restart(): pass\n'})
    for command in (['check', '--static'], ['ledger', 'check']):
        assert cli.main(['--root', str(root), *command]) == 0
        out = capsys.readouterr().out
        assert 'no longer governs' not in out and 'exclude' in out, out


@pytest.mark.parametrize('before,after', [
    ('[tool.pytest]\nini_options = false\n', '[tool.pytest.ini_options]\n'),
    ('[tool.flowguard]\nexclude = false\n', '[tool.flowguard]\nexclude = []\n'),
])
@pytest.mark.parametrize('filename', ['start.py', 'test_start.py'])
def test_broken_previous_scope_does_not_hide_a_new_typo(tmp_path, capsys, before, after, filename):
    code = '# flowguard: rule sample\ndef scan(): pass\n'
    root = _tree(tmp_path, **{
        'pyproject.toml': before,
        filename: code,
    })
    _write(root, {'pyproject.toml': after,
                  filename: code + '# flowguard: rule typo\ndef save(): pass\n'})
    output, lines = _static(root, capsys, exit_code=1)
    assert any(line['kind'] == 'red' and f'{filename}:3' in line['text'] for line in lines), output
    if 'ini_options = false' in before:
        assert any(line['kind'] == 'not compared' and filename in line['places']
                   and 'ini_options' in str(line['detail']) for line in lines), output


def test_function_selector_does_not_bind_a_reassigned_js_name(tmp_path, capsys):
    root = _tree(tmp_path, **{'calc.js': 'function turn() { return 1; }\nvar turn = 2;\n'})
    _write(root, {'calc.js': '// flowguard: rule sample\nfunction turn() { return 1; }\nvar turn = 2;\n'})
    out, _ = _static(root, capsys, exit_code=1)
    assert 'calc.js:1' in out and 'now governs' not in out, out
    assert cli.main(['--root', str(root), 'show', 'sample']) == 1
    shown = capsys.readouterr().out
    assert 'site calc.js:turn' not in shown and shown.count('calc.js:1') == 1 and 'also assigned' in shown, shown


@pytest.mark.parametrize('configuration', [
    {'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths = ["checks"]\n'},
    {'pytest.ini': '[pytest]\ntestpaths = checks\n',
     'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths = ["app"]\n'},
    {'setup.cfg': '[tool:pytest]\npython_files = spec_*.py\n'},
    {'tox.ini': '[pytest]\nnorecursedirs = app\n'},
])
@pytest.mark.parametrize('filename', ['test_series.py', 'load_test.py'])
def test_data_loader_outside_collection_keeps_its_production_link(tmp_path, capsys, configuration, filename):
    path = 'app/' + filename
    code = '# flowguard: rule sample\ndef read_series(): return 7\n'
    site = f'{path}:read_series'
    root = _tree(tmp_path, **configuration, **{path: code, 'checks/test_ok.py': 'def test_ok(): pass\n'})
    assert f'site {site}' in _show(root, capsys, 'rule.sample')
    assert 'rule.sample governs this' in _show(root, capsys, site)
    _write(root, {path: code.replace('7', '8')})
    output, lines = _static(root, capsys)
    assert [row['places'] for row in _find(lines)] == [[site]], output
    assert 'now governs' not in output and 'no longer governs' not in output
    _write(root, {path: 'def read_series(): return 8\n'})
    _, removed = _static(root, capsys)
    assert any(row['kind'] == 'loosened' and f'rule.sample no longer governs {site}' in row['text']
               for row in removed), removed


def test_rule_link_follows_the_collection_configuration_at_each_revision(tmp_path, capsys):
    path = 'app/test_data.py'
    root = _tree(tmp_path, **{'pytest.ini': '[pytest]\ntestpaths = checks\n',
                              'checks/test_ok.py': 'def test_ok(): pass\n',
                              path: '# flowguard: rule sample\ndef test_batch(): return 4\n'})
    _git(root, 'rm', '-q', 'pytest.ini')
    _, removed = _static(root, capsys)
    assert any(row['kind'] == 'loosened' and f'rule.sample no longer governs {path}:test_batch' in row['text']
               for row in removed), removed
    assert f'test link {path}::test_batch' in _show(root, capsys, 'rule.sample')


@pytest.mark.parametrize('name', ['checks/test_batch.py', 'checks/tests/helper.py', 'conftest.py'])
def test_collectable_files_and_test_helpers_never_become_production_links(tmp_path, capsys, name):
    root = _tree(tmp_path, **{'pytest.ini': '[pytest]\ntestpaths = checks\n',
                              'checks/test_ok.py': 'def test_ok(): pass\n'})
    _write(root, {name: '# flowguard: rule sample\ndef read_series(): return 7\n'})
    output, _ = _static(root, capsys, exit_code=1)
    assert 'no statically named test' in output


def test_moving_a_loader_into_and_out_of_pytest_rebuilds_only_its_role(tmp_path, capsys):
    from contextlib import closing
    from flowguard.structure import build

    path = 'app/test_cases.py'
    root = _tree(tmp_path, **{'pytest.ini': '[pytest]\ntestpaths = checks\n',
                              'checks/test_ok.py': 'def test_ok(): pass\n',
                              path: '# flowguard: rule sample\ndef read_batch(): return 4\n'})
    def kinds():
        with closing(build(root)) as graph:
            return {n['qual']: n['kind'] for n in graph.nodes(file=path) if n['qual'] == 'read_batch'}

    assert kinds() == {'read_batch': 'function'}
    assert 'rule.sample governs this' in _show(root, capsys, f'{path}:read_batch')
    _write(root, {'pytest.ini': '[pytest]\ntestpaths = checks app\n'})
    assert kinds() == {'read_batch': 'test'}
    assert 'no statically named test' in _static(root, capsys, exit_code=1)[0]
    _write(root, {'pytest.ini': '[pytest]\ntestpaths = checks\n'})
    assert kinds() == {'read_batch': 'function'}
    text, lines = _static(root, capsys)
    assert not any(row['kind'] in {'loosened', 'recorded'} for row in lines), text
    assert 'rule.sample governs this' in _show(root, capsys, f'{path}:read_batch')


def test_historical_loader_has_the_same_role_and_fingerprint_as_the_original(tmp_path):
    from contextlib import closing
    from flowguard.intent.config import load_config
    from flowguard.intent.owners import Change
    from flowguard.intent.sources import historical_site_pin, site_pin
    from flowguard.structure import build

    path = 'app/test_data.py'
    site = f'{path}:load_batch'
    root = _tree(tmp_path, **{'pytest.ini': '[pytest]\ntestpaths = checks\n',
                              'checks/test_ok.py': 'def test_ok(): pass\n',
                              path: '# flowguard: rule sample\ndef load_batch(): return 5\n'})
    with closing(build(root)) as graph:
        saved = site_pin(graph, site)
        assert saved
    _git(root, 'rm', '-q', 'pytest.ini', 'checks/test_ok.py')
    _write(root, {path: 'def test_one(): pass\n'})
    with closing(build(root)) as graph:
        baseline = Change(load_config(root), graph, 'HEAD')
        assert historical_site_pin(graph, baseline.baseline, site, baseline.module(path), {}) == saved
        for record in (baseline.old_record(path, ['nodes']), baseline.old_facts(path)):
            assert [(node['kind'], node['fp']) for node in record['nodes'] if node['qual'] == 'load_batch'] == [
                ('function', saved)]


@pytest.mark.parametrize('settings', [
    'testpaths = checks\npython_files = checks/test_*.py',
    'testpaths = checks/test_series.py\npython_files = spec_*.py',
])
def test_pytest_path_selection_never_promotes_a_test_helper(tmp_path, capsys, settings):
    path = 'checks/test_series.py'
    root = _tree(tmp_path, **{'pytest.ini': f'[pytest]\n{settings}\n'})
    test = '# flowguard: rule sample\ndef test_data(): assert True\n'
    _write(root, {path: test})
    assert f'test link {path}::test_data' in _show(root, capsys, 'sample')
    _write(root, {path: '# flowguard: rule sample\ndef load_series(): return 7\n\n' + test})
    assert 'no statically named test' in _static(root, capsys, exit_code=1)[0]


def test_imported_helper_in_explicit_test_directory_is_not_a_production_owner(tmp_path, capsys):
    root = _tree(tmp_path, **{'pytest.ini': '[pytest]\ntestpaths = checks\npython_files = spec_*.py\n',
                              'checks/spec_one.py': 'from test_series import load_series\ndef test_it(): assert load_series()\n'})
    _write(root, {'checks/test_series.py': '# flowguard: rule sample\ndef load_series(): return 7\n'})
    assert 'no statically named test' in _static(root, capsys, exit_code=1)[0]
