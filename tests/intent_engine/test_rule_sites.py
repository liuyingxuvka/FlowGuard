"""A run notices edits to rule sites and carries the source's real words through its report."""
from tests.intent_engine._cli_fixture import report_slot
import json

import pytest

from flowguard.intent import cache, cli, signals, vitest
from flowguard.intent.config import load_config
from flowguard.map.requests import store_choice, store_request

from tests.intent_engine.test_catalog_sites import FILES, _commit, _git, _project, _write, rule_sites


STEP = ('keep to these words; if the code departs from them on purpose, '
        'ask the owner before changing either')
ASCII_QUOTE = 'Keep app/fees.py:late_fee -> 2.'
CJK_QUOTE = '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥天地玄黄'
LONG_QUOTE = 'Each independent checkout must retain the recorded limit even if a later implementation handles invoice imports another way.'


def _rule(root, name, sites, source):
    source = json.dumps(source, ensure_ascii=False)
    _write(root, {'.flowguard/rules.toml': (f'[rule.{name}]\ntext = "The AI summary."\nsource = {source}\n'
                                           f'sites = {json.dumps(sites)}\n')})


def _store_words(root, name, sites, words):
    store_request(root, words.encode('utf-8') + b'\n', identifier='R2')
    _rule(root, name, sites, f'R2 "{words}"')
    _commit(root, 'record the agreement')


def _static(root, capsys, *, exit_code=0):
    status = cli.main(['--root', str(root), 'check', '--static'])
    output = capsys.readouterr().out
    assert status == exit_code, output
    return output, report_slot(load_config(root), cache.STATIC)['lines']


def _find(lines):
    return [line for line in lines if line['kind'] == 'impact' and line['name'].startswith('rule.')]


def _impact(output):
    return next(line for line in output.splitlines() if line.startswith('impact: '))


def _edit_fee(root):
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace('days * 2', 'days * 3')})


def test_edit_inside_site_prints_one_quote_line(tmp_path, capsys, rule_sites):
    governed = ['app/fees.py:late_fee', 'web/service.ts:close']
    root = _project(tmp_path, {'fee': governed, 'other': ['app/fees.py:Order.accept']})
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace("'accepted'", "'pending'")})
    output, saved = _static(root, capsys)
    assert [line['name'] for line in _find(saved)] == ['rule.other'], output
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace('return days * 2', '# calculate\n            return days * 2')})
    output, saved = _static(root, capsys)
    assert 'impact: rule.' not in output and _find(saved) == []
    _edit_fee(root)
    output, saved = _static(root, capsys)
    assert _impact(output) == f'impact: rule.fee at fees.py:late_fee (1 of 2 places): owner R1: "Keep it." -> {STEP}'
    [line] = _find(saved)
    assert line['name'] == 'rule.fee' and line['places'] == [governed[0]]
    assert line['function'] == '' and line['step'] == STEP
    assert '0 red, 1 impact' in output


def test_comment_only_ts_edit_is_quiet(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'limited': ['web/service.ts:close']}, **{
        '.flowguard/known.toml': ('[known.context]\nsites = ["web/service.ts:close"]\n'
                                 'why = "The comment is useful."\nact = "leave"\n')})
    ts = FILES['web/service.ts']
    _write(root, {'web/service.ts': ts.replace('return 2;', '/* closed */ return 2;')})
    output, saved = _static(root, capsys)
    assert _find(saved) == [] and 'impact: rule.' not in output
    [known] = [line for line in saved if line['kind'] == 'known']
    assert known['text'] == 'known.context at web/service.ts:close'
    _write(root, {'web/service.ts': ts.replace('return 1;', 'return 9;')})
    output, saved = _static(root, capsys)
    assert _find(saved) == [] and 'known.context' not in output
    _write(root, {'web/service.ts': ts.replace('return 2;', 'return 3;')})
    output, saved = _static(root, capsys)
    assert _impact(output) == f'impact: rule.limited at service.ts:close: owner R1: "Keep it." -> {STEP}'
    assert len(_find(saved)) == 1


def test_picked_source_quote_label(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {})
    store_choice(root, b'The first option.\n', b'1. Keep two.\n2. Keep three.\n', ['Keep two.'], identifier='R2')
    _rule(root, 'r', ['app/fees.py:late_fee'], 'R2 picked "Keep two."')
    _commit(root, 'record the option that was picked')
    _edit_fee(root)
    output, saved = _static(root, capsys)
    assert _impact(output) == (f'impact: rule.r at fees.py:late_fee: owner R2 picked: "Keep two." '
                               f"(the agent's option, the owner's pick) -> {STEP}")
    assert 'The AI summary.' not in _find(saved)[0]['text']


def test_cjk_quote_and_step_fit_beside_copy_peer_and_known(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {}, **{'.flowguard/known.toml': ('[known.fee]\nsites = ["a.py:f"]\n'
                                                            'why = "keeps exports consistent"\nact = "leave"\n'),
                                   'a.py': 'def f():\n    return 2\n'})
    assert len(CJK_QUOTE) == 26
    _store_words(root, 'r', ['a.py:f'], CJK_QUOTE)
    _write(root, {'a.py': 'def f():\n    return 3\n'})
    observations = tmp_path / 'observations'
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv('FLOWGUARD_LINES', str(observations / vitest.STATIC))
        assert cli.main(['--root', str(root), 'check', '--static']) == 0
    assert capsys.readouterr().out == ''
    static = vitest.static_lines(observations)
    peer = signals.Line('impact', 'copy-peers:f', text='peer b.py:f', places=('b.py:f',))
    combined = vitest.merged([peer], static['lines'], set())
    rendered = signals.render_block(combined, title='result')
    assert rendered.splitlines() == [
        'result',
        'known: known.fee at a.py:f -> left as it is on purpose; yours to change only if your task is about it',
        f'impact: rule.r at a.py:f: owner R2: "{CJK_QUOTE}" | peer b.py:f -> {STEP}',
    ]
    assert f'"{CJK_QUOTE}"'.encode('utf-8') in rendered.encode('utf-8')
    assert all(len(line.replace('a.py', '').replace('b.py', '')) <= 200 for line in rendered.splitlines())


def test_long_quote_prints_show_pointer_not_a_cut(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {}, **{name: 'def f():\n    return 2\n' for name in ('a.py', 'b.py', 'c.py')})
    places = ['a.py:f', 'b.py:f', 'c.py:f']
    assert len(LONG_QUOTE) >= 120
    words = LONG_QUOTE[:120]
    _store_words(root, 'r', places, words)
    _write(root, {name: 'def f():\n    return 3\n' for name in ('a.py', 'b.py')})
    output, saved = _static(root, capsys)
    pointer = 'owner R2 (quote: python -m flowguard show rule.r)'
    impact = _impact(output)
    assert impact == f'impact: rule.r at a.py:f, b.py:f (2 of 3 places): {pointer} -> {STEP}'
    assert len(impact.replace('a.py', '').replace('b.py', '')) <= 200
    assert words[:20] not in impact
    [line] = _find(saved)
    assert line['places'] == places[:2] and f'"{words}"' in line['text'] and line['step'] == STEP
    assert cli.main(['--root', str(root), 'show', 'rule.r']) == 0
    assert f'owner R2: "{words}"'.encode('utf-8') in capsys.readouterr().out.encode('utf-8')
    assert cli.main(['--root', str(root), 'show', '--last']) == 0
    shown = capsys.readouterr().out
    assert f'(2 of 3 places): owner R2: "{words}" -> {STEP}' in shown


def test_crowded_impact_keeps_the_pointer_and_step_before_a_real_copy_peer(tmp_path, capsys, rule_sites):
    body = ('export function fee(items: number[], rate: number): number {{\n  let sum = 0;\n'
            '  for (const item of items) {{\n    if (item > {limit}) {{ sum += item * rate; }} else {{ sum += item; }}\n  }}\n'
            '  return Math.round(sum * 100) / 100;\n}}\n')
    root = _project(tmp_path, {}, **{'src/a.ts': body.format(limit=10), 'src/b.ts': body.format(limit=20),
                                    'c.py': 'def f():\n    return 1\n'})
    _store_words(root, 'late-fee', ['src/a.ts:fee', 'src/b.ts:fee', 'c.py:f'], LONG_QUOTE)
    _write(root, {'src/a.ts': body.format(limit=10).replace('* 100) / 100', '* 1000) / 1000'),
                  'c.py': 'def f():\n    return 2\n'})
    output, saved = _static(root, capsys)
    impact = _impact(output)
    assert '0 red, 1 before, 2 impact' in output
    assert impact.startswith('impact: owner R2 (quote: python -m flowguard show rule.late-fee) at a.ts:fee')
    assert impact.endswith(f'(2 of 3 places) -> {STEP} +1 more')
    assert len(impact.replace('a.ts', '').replace('c.py', '')) <= 200
    assert LONG_QUOTE[:20] not in impact
    assert _find(saved)[0]['places'] == ['src/a.ts:fee', 'c.py:f']
    [peer] = [line for line in saved if line['name'].startswith('copy-peers:')]
    assert 'src/b.ts:fee' in peer['text']


@pytest.mark.parametrize('extra', [0, 1])
def test_quoted_path_counts_as_words_inside_the_quote(tmp_path, capsys, rule_sites, extra):
    root = _project(tmp_path, {})
    head = 'impact: rule.r at :late_fee: owner R2: "'
    budget = 200 - len(head + f'" -> {STEP}')
    words = 'app/fees.py stays ' + 'a' * (budget - len('app/fees.py stays ') + extra)
    _store_words(root, 'r', ['app/fees.py:late_fee'], words)
    _edit_fee(root)
    output, _ = _static(root, capsys)
    impact = _impact(output)
    if extra:
        assert words not in impact and 'python -m flowguard show rule.r' in impact
    else:
        assert f'"{words}"' in impact
        assert len(impact.replace('fees.py:', ':', 1)) == 200
    assert impact.endswith(f' -> {STEP}')


def test_unbounded_id_keeps_the_full_pointer_in_the_saved_finding(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {}, **{'a.py': 'def f():\n    return 1\n'})
    identifier = 'a' * 110
    _store_words(root, identifier, ['a.py:f'], LONG_QUOTE)
    _write(root, {'a.py': 'def f():\n    return 2\n'})
    output, saved = _static(root, capsys)
    impact = _impact(output)
    assert len(f'impact: python -m flowguard show rule.{identifier} -> {STEP}') > 200
    assert impact == f'impact: edited rule at a.py:f: quote: python -m flowguard show --last -> {STEP}'
    assert len(impact.replace('a.py:', ':', 1)) <= 200
    [line] = _find(saved)
    assert line['places'] == ['a.py:f'] and LONG_QUOTE in line['text']
    pointer = f'owner R2 (quote: python -m flowguard show rule.{identifier})'
    assert line['detail'] == [pointer]
    assert cli.main(['--root', str(root), 'show', '--last']) == 0
    shown = capsys.readouterr().out
    assert f'owner R2: "{LONG_QUOTE}" -> {STEP}' in shown
    assert pointer in shown


@pytest.mark.parametrize(('name_length', 'expected'), [
    (41, 'a.py:f: python -m flowguard show rule.{identifier}'),
    (51, 'python -m flowguard show rule.{identifier}'),
    (52, 'edited rule at a.py:f: quote: python -m flowguard show --last'),
])
def test_crowded_rule_site_keeps_the_count_after_the_qualified_pointer_or_its_fallback(
        tmp_path, capsys, rule_sites, monkeypatch, name_length, expected):
    root = _project(tmp_path, {}, **{'a.py': 'def f():\n    return 1\n'})
    identifier = 'a' * name_length
    _store_words(root, identifier, ['a.py:f'], LONG_QUOTE)
    _write(root, {'a.py': 'def f():\n    return 2\n'})
    observations = tmp_path / 'observations'
    monkeypatch.setenv('FLOWGUARD_LINES', str(observations / vitest.STATIC))
    assert cli.main(['--root', str(root), 'check', '--static']) == 0
    assert capsys.readouterr().out == ''
    static = vitest.static_lines(observations)
    peer = signals.Line('impact', 'copy-peers:f', text='peer b.py:f', places=('b.py:f',))
    combined = vitest.merged([peer], static['lines'], set())
    impact = _impact(signals.render_block(combined, title='0 red, 2 impact'))
    assert impact == f'impact: {expected.format(identifier=identifier)} -> {STEP} +1 more'
    assert len(impact.replace('a.py:', ':', 1)) <= 200
    minimum = len(f'impact: python -m flowguard show rule.{identifier} -> {STEP} +1 more')
    assert ('show --last' in impact) == (minimum > 200)
    [rule] = [line for line in static['lines'] if line.name == f'rule.{identifier}']
    assert f'owner R2: "{LONG_QUOTE}"' in rule.text
    assert f'owner R2 (quote: python -m flowguard show rule.{identifier})' == rule.rule_site.pointer


@pytest.mark.parametrize('quote', [ASCII_QUOTE, 'Quote one.\nQuote two.'])
def test_source_words_are_not_shortened_or_reflowed(tmp_path, capsys, rule_sites, quote):
    root = _project(tmp_path, {})
    _store_words(root, 'r', ['app/fees.py:late_fee'], quote)
    _edit_fee(root)
    output, saved = _static(root, capsys)
    [line] = _find(saved)
    if '\n' in quote:
        assert _impact(output) == (f'impact: rule.r at fees.py:late_fee: owner R2 (quote: python -m flowguard show rule.r)'
                                   f' -> {STEP}')
        assert line['detail'] == [f'owner R2: "{quote}"']
        assert 'Quote one.' not in output
    else:
        assert _impact(output) == f'impact: rule.r at fees.py:late_fee: owner R2: "{quote}" -> {STEP}'
        assert f'"{quote}"'.encode('utf-8') in output.encode('utf-8')
    assert line['step'] == STEP


def test_document_and_non_function_sites_keep_their_own_source(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {}, **{'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/policy.md"]\n',
                                   'docs/policy.md': 'Keep it.\n'})
    _rule(root, 'r', ['app/fees.py:GRACE_DAYS', 'prisma/schema.prisma:Entry.hours', 'docs/fees.md'],
          'doc docs/policy.md "Keep it."')
    _commit(root, 'record the document source and sites')
    _write(root, {'app/fees.py': FILES['app/fees.py'].replace('GRACE_DAYS = 3', 'GRACE_DAYS = 4'),
                  'prisma/schema.prisma': FILES['prisma/schema.prisma'].replace('hours Int', 'hours BigInt'),
                  'docs/fees.md': '# Fees\n\nOne additional paragraph.\n'})
    output, saved = _static(root, capsys)
    [line] = _find(saved)
    assert line['places'] == ['app/fees.py:GRACE_DAYS', 'prisma/schema.prisma:Entry.hours', 'docs/fees.md']
    assert '(3 of 3 places): doc docs/policy.md: "Keep it."' in line['text']
    assert f'doc docs/policy.md: "Keep it." -> {STEP}' in _impact(output)


def test_source_failure_is_separate_and_never_quotes_the_summary(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'r': ['app/fees.py:late_fee']})
    _rule(root, 'r', ['app/fees.py:late_fee'], 'R1 "Words not stored."')
    _edit_fee(root)
    output, saved = _static(root, capsys, exit_code=1)
    assert _impact(output) == ('impact: rule.r at fees.py:late_fee: its source does not hold -> '
                               'check the source and its scope before relying on this rule')
    assert [(line['kind'], line['name']) for line in saved if line['kind'] == 'red'] == [('red', 'source:rule.r')]
    [line] = _find(saved)
    assert 'Words not stored.' not in line['text'] and 'The AI summary.' not in line['text']


def test_a_broken_site_does_not_hide_the_rules_other_edited_site(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'r': ['app/fees.py:late_fee', 'web/service.ts:close']})
    _edit_fee(root)
    _write(root, {'web/service.ts': FILES['web/service.ts'].replace('function close()', 'function end()')})
    output, saved = _static(root, capsys, exit_code=1)
    assert _impact(output) == f'impact: rule.r at fees.py:late_fee (1 of 2 places): owner R1: "Keep it." -> {STEP}'
    assert [(line['kind'], line['name']) for line in saved if line['kind'] == 'red'] == [
        ('red', 'rule-site:rule.r:web/service.ts:close'),
    ]


def test_shallow_history_does_not_turn_stored_bytes_into_verified_original(tmp_path, capsys, rule_sites):
    origin = _project(tmp_path / 'origin', {})
    _store_words(origin, 'r', ['a.py:f'], 'Keep two.')
    _write(origin, {'a.py': 'def f():\n    return 2\n'})
    _commit(origin, 'add a synthetic site')
    root = tmp_path / 'shallow'
    _git(tmp_path, 'clone', '-q', '--depth', '1', origin.as_uri(), str(root))
    _write(root, {'a.py': 'def f():\n    return 3\n'})
    output, saved = _static(root, capsys)
    assert 'stored quote R2; original unverifiable here' in _impact(output)
    assert 'owner R2:' not in _find(saved)[0]['text']


def _show_site(root, capsys, query):
    status = cli.main(['--root', str(root), 'show', query])
    output = capsys.readouterr().out
    assert status == 0, output
    return output.splitlines()


def test_show_path_symbol_lists_governing_rule(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'fee': ['app/fees.py:late_fee', 'web/service.ts:close'],
                               'constant': ['web/service.ts:LIMIT'],
                               'partial': ['app/fees.py:late_fee', 'app/fees.py:missing']}, **{
        'other/fees.py': 'def late_fee(days):\n    return days * 5\n',
    })
    fee = 'rule.fee governs this (1 of 2 places): owner R1: "Keep it."'
    for query in ('app/fees.py', 'app/fees.py:late_fee', './app/fees.py:late_fee'):
        shown = _show_site(root, capsys, query)
        assert [line for line in shown if line.startswith('rule.fee')] == [fee], shown
    for query in ('app/fees.py:Order.accept', 'other/fees.py:late_fee'):
        assert not any('rule.fee' in line for line in _show_site(root, capsys, query))
    assert ('rule.partial governs this (1 of 2 places): owner R1: "Keep it."'
            in _show_site(root, capsys, 'app/fees.py:late_fee'))
    cli.main(['--root', str(root), 'show', 'app/fees.py:missing'])
    assert 'rule.partial governs this' not in capsys.readouterr().out
    shown = _show_site(root, capsys, 'web/service.ts:LIMIT')
    assert 'rule.constant governs this: owner R1: "Keep it."' in shown
    held = _show_site(root, capsys, 'rule.fee')
    assert '    site app/fees.py:late_fee' in held and '    site web/service.ts:close' in held
    assert '    no direct intent citation found (an edit of governed code names this rule)' in held
    _write(root, {'.flowguard/rules.toml': (root / '.flowguard/rules.toml').read_text().replace('R1 "Keep it."', 'R1 "Missing"')})
    assert 'rule.fee governs this (1 of 2 places): its source does not hold' in _show_site(root, capsys, 'app/fees.py')


def test_governing_document_does_not_repeat_old_source_listing(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {}, **{
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/fees.md"]\n',
        'docs/fees.md': '# Fees\nKeep the rate.\n'})
    _rule(root, 'fees', ['docs/fees.md'], 'doc docs/fees.md "Keep the rate."')
    shown = _show_site(root, capsys, 'docs/fees.md')
    assert [line for line in shown if line.startswith('rule.fees')] == [
        'rule.fees governs this: doc docs/fees.md: "Keep the rate."'
    ]


def test_governing_site_keeps_executable_citation_without_duplicate_catalog_rule(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'limit': ['window.py:available']}, **{
        'window.py': '''
            # flowguard: same WINDOW
            def available(days):
                return days <= 3
        ''',
        'tests/intent/window.py': '''
            from flowguard.intent import rule

            @rule('LIMIT', decides='availability', source='rule.limit', fields={'days': int}, anchor='WINDOW')
            def LIMIT(days):
                return days <= 3
        ''',
    })
    shown = _show_site(root, capsys, 'window.py:available')
    assert 'rule LIMIT: availability' in shown, shown
    assert [line for line in shown if line.startswith('rule.limit')] == [
        'rule.limit governs this: owner R1: "Keep it."'
    ]
    held = _show_site(root, capsys, 'rule.limit')
    assert any('cited by tests/intent/window.py:' in line for line in held)
    assert not any('no direct intent citation found' in line for line in held)


def test_site_removed_is_loosened(tmp_path, capsys, rule_sites):
    here, there, stays = 'app/fees.py:late_fee', 'web/service.ts:close', 'app/fees.py:GRACE_DAYS'
    root = _project(tmp_path, {'fee': [here, there, stays]})
    store_request(root, b'Keep it again.\n', identifier='R2')
    _commit(root, 'record the other original without changing the rule')
    _rule(root, 'fee', [stays], 'R2 "Keep it again."')
    output, saved = _static(root, capsys)
    loosening = [line for line in saved if line['kind'] == 'loosened']
    assert {line['text'] for line in loosening} == {
        f'rule.fee no longer governs {here}', f'rule.fee no longer governs {there}', 'rule.fee changed source'
    }
    assert len({line['name'] for line in loosening}) == 3
    assert len([line for line in output.splitlines() if line.startswith('loosened: ')]) == 3
    assert '0 red' in output
    assert all('loosening an agreement is the owner\'s decision' in line['step'] for line in loosening)


def test_rule_with_a_home_needs_no_instruction_to_add_a_home(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {})
    _rule(root, 'fee', ['app/fees.py:late_fee'], 'R1 "Keep it."')
    _, saved = _static(root, capsys)
    added, = [item for item in saved if item['name'] == 'recorded:rule.fee']
    assert not added['step']
    _commit(root, 'keep the rule with its site')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()
    path = root / '.flowguard/rules.toml'
    path.write_text(path.read_text(encoding='utf-8').replace('The AI summary.', 'Keep the charge.'), encoding='utf-8')
    _, saved = _static(root, capsys)
    changed, = [item for item in saved if item['name'] == 'rules:rule.fee']
    assert not changed['step']


def test_site_added_is_recorded(tmp_path, capsys, rule_sites):
    stays, first, second = 'app/fees.py:late_fee', 'web/service.ts:close', 'app/fees.py:GRACE_DAYS'
    root = _project(tmp_path, {'fee': [stays]})
    _rule(root, 'fee', [first, stays, second, second], 'R1 "Keep it."')
    output, saved = _static(root, capsys)
    notices = [line for line in saved if line['kind'] in ('recorded', 'loosened')]
    assert [line['text'] for line in notices] == [
        f'rule.fee now governs {first}', f'rule.fee now governs {second}'
    ]
    assert len({line['name'] for line in notices}) == 2
    assert '0 red' in output and '2 recorded' in output
    recorded = next(line for line in output.splitlines() if line.startswith('recorded: '))
    assert 'rule.fee now governs service.ts:close' in recorded
    assert 'rule.fee now governs fees.py:GRACE_DAYS' in recorded
    assert 'loosened: ' not in output
    _commit(root, 'keep both new sites')
    assert cli.main(['--root', str(root), 'new-task']) == 0
    capsys.readouterr()
    # No entry change is counted when only list order and duplicate spelling change.
    _rule(root, 'fee', [stays, second, first], 'R1 "Keep it."')
    _, saved = _static(root, capsys)
    assert not [line for line in saved if line['kind'] in ('recorded', 'loosened')]


def test_one_hop_rule_and_known_navigation_stays_out_of_reports(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {
        'caller': ['entry.py:submit'], 'callee': ['worker.py:perform', 'worker.py:preview'],
        'distant': ['detail.py:compute'], 'local': ['focus.py:work'], 'guess': ['shadow.py:perform'],
    }, **{
        'entry.py': 'from focus import work\n\ndef submit(days):\n    return work(days)\n',
        'focus.py': '''
            from worker import perform, preview

            def work(days):
                return perform(days) + preview(days)

            def ambiguous(receiver, days):
                return receiver.perform(days)
        ''',
        'worker.py': '''
            from detail import compute

            def perform(days):
                return compute(days)

            def preview(days):
                return compute(days) + 1
        ''',
        'detail.py': 'def compute(days):\n    return days * 2\n',
        'shadow.py': 'def perform(days):\n    return days * 9\n',
        '.flowguard/known.toml': '''
            [known.review]
            act = "leave"
            why = "Settled before this task."
            sites = ["worker.py:perform", "worker.py:preview"]
        ''',
    })
    expected = [
        'nearby rule.caller: called by entry.py:submit (python -m flowguard show rule.caller)',
        'nearby rule.callee: calls worker.py:perform, worker.py:preview (python -m flowguard show rule.callee)',
        'nearby known.review: calls worker.py:perform, worker.py:preview (python -m flowguard show known.review)',
    ]
    for query in ('focus.py', 'focus.py:work'):
        shown = _show_site(root, capsys, query)
        assert [line for line in shown if line.startswith('nearby ')] == expected, shown
        assert 'rule.local governs this: owner R1: "Keep it."' in shown
    shown = _show_site(root, capsys, 'focus.py:ambiguous')
    assert not any(line.startswith('nearby ') for line in shown), shown
    _write(root, {'focus.py': (root / 'focus.py').read_text().replace('preview(days)', 'preview(days + 1)')})
    for flags in (['--static'], ['--static', '--all']):
        assert cli.main(['--root', str(root), 'check', *flags]) == 0
        output = capsys.readouterr().out
        assert 'impact: rule.local' in output
        assert 'nearby ' not in output


def test_one_hop_typescript_uses_bound_imported_members_only(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'approved': ['web/approve.ts:service.approve']}, **{
        'web/approve.ts': 'export const service = { approve(days: number) { return days; } };\n',
        'web/entry.ts': '''
            import { service } from './approve.js';
            export function lookup(days: number) { return service.approve(days); }
            export function ambiguous(other: { approve(days: number): number }, days: number) { return other.approve(days); }
        ''',
    })
    found = 'nearby rule.approved: calls web/approve.ts:service.approve (python -m flowguard show rule.approved)'
    assert found in _show_site(root, capsys, 'web/entry.ts:lookup')
    shown = _show_site(root, capsys, 'web/entry.ts:ambiguous')
    assert not any(line.startswith('nearby ') for line in shown), shown


def test_a_field_is_not_a_call_neighbor_of_its_writer(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'state': ['order.py:Order.status'], 'accept': ['order.py:Order.accept']}, **{
        'order.py': '''
            class Order:
                def accept(self):
                    self.status = "accepted"

                def approve(self):
                    return self.accept()
        ''',
    })
    assert 'rule.state governs this: owner R1: "Keep it."' in _show_site(root, capsys, 'order.py:Order.status')
    shown = _show_site(root, capsys, 'order.py:Order.approve')
    assert [line for line in shown if line.startswith('nearby ')] == [
        'nearby rule.accept: calls order.py:Order.accept (python -m flowguard show rule.accept)'
    ], shown


def test_broken_known_entry_is_not_a_proved_call_neighbor(tmp_path, capsys, rule_sites):
    root = _project(tmp_path, {'valid': ['worker.py:perform']}, **{
        'focus.py': 'from worker import perform\n\ndef focus(days):\n    return perform(days)\n',
        'worker.py': 'def perform(days):\n    return days * 2\n',
        '.flowguard/known.toml': '''
            [known.broken]
            act = "leave"
            why = "Past behavior."
            sites = ["worker.py:perform", "worker.py:missing"]
        ''',
    })
    shown = _show_site(root, capsys, 'focus.py:focus')
    assert [line for line in shown if line.startswith('nearby ')] == [
        'nearby rule.valid: calls worker.py:perform (python -m flowguard show rule.valid)'
    ], shown
    output, saved = _static(root, capsys, exit_code=1)
    assert 'red: known.broken: site worker.py:missing names nothing' in output
    assert [line['name'] for line in saved if line['kind'] == 'red'] == ['known-entry:known.broken']
