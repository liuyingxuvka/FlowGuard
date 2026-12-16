"""Exact navigation in the same map used by the rest of the public CLI."""

from flowguard.intent import cache, signals
from flowguard.intent.config import load_config
from tests.intent_engine.test_static_check import _commit, _flowguard, _git, _write


def show(root, query, *flags):
    code, text = _flowguard(root, 'show', query, *flags)
    assert code == 0, text
    return text.splitlines()


def test_exact_constants_fields_and_aliases_precede_word_matches(tmp_path):
    root = _commit(tmp_path, {
        'app/settings.py': '''
            from dataclasses import dataclass
            UI_HINTING = 'full'
            LIMIT_DAYS = 5
            EVENT_RULES = ('usable', 'visible')
            def font_options():
                return UI_HINTING
            def grace(age):
                return age > LIMIT_DAYS
            @dataclass
            class Settings:
                hinting: str = UI_HINTING
                reopen_last: bool = True
        ''',
        'app/other.py': 'LIMIT_DAYS = 7\n',
        'app/consumer.py': 'from app.settings import UI_HINTING, grace as time_limit\n',
        'app/text.py': 'def join_text(): pass\ndef render_ui_text(): pass\n',
        'app/panel.py': 'from app.text import join_text, render_ui_text\n',
        'app/cite.py': 'def citation_text(): pass\n',
        'app/runner.py': 'class Runner: pass\n',
        'app/tasks.py': 'from app.runner import Runner as TaskRunner\n',
    })
    limits = show(root, 'LIMIT_DAYS')
    assert any('app/settings.py:3 = 5' in line for line in limits), limits
    assert any('app/other.py:1 = 7' in line for line in limits), limits
    assert any('2 declarations; values differ' in line for line in limits), limits
    assert any('read by grace (app/settings.py:7)' in line for line in limits), limits
    by_path = show(root, 'app/settings.py:LIMIT_DAYS')
    assert any('app/settings.py:3 LIMIT_DAYS = 5' in line for line in by_path), by_path
    assert not any('copies not searched' in line or 'app/other.py' in line for line in by_path), by_path
    hinting = show(root, 'UI_HINTING')
    assert any('UI_HINTING = \'full\'' in line for line in hinting), hinting
    assert any('font_options' in line and 'read by' in line for line in hinting), hinting
    assert any('Settings.hinting' in line and 'default' in line for line in hinting), hinting
    assert any('Settings.reopen_last' in line and 'default True' in line for line in show(root, 'reopen_last'))
    assert any('EVENT_RULES' in line and 'app/settings.py:4' in line for line in show(root, 'EVENT_RULES'))
    citation = show(root, 'citation_text')
    assert any('app/cite.py:1' in line for line in citation), citation
    assert not any('app.panel:join_text' in line for line in citation), citation
    assert any('exact view: python -m flowguard show app.cite:citation_text' in line for line in citation), citation
    citation = show(root, 'citation_text', '--full')
    header = next(i for i, line in enumerate(citation) if line.startswith('word matches:'))
    assert any('app.panel:join_text' in line for line in citation[header + 1:]), citation
    assert show(root, 'Pane.render')[1].startswith('not on the map:')
    exact = show(root, 'TaskRunner')
    assert any('app.tasks:TaskRunner' in line for line in exact if not line.startswith('word matches:')), exact


def test_exact_schema_details_precede_a_test_getter_and_file_queries_are_scoped(tmp_path):
    root = _commit(tmp_path, {
        'prisma/schema.prisma': 'model EntryLink {\n  id String @id\n  @@map("entry_links")\n}\n',
        'other/schema.prisma': 'model EntryLink {\n  id String @id\n  @@map("entry_links")\n}\n',
        'tests/links.test.ts': "export const fixtures = { get entryLink() { return { id: 'fixture' }; } };\n",
    })
    for query in ('EntryLink', 'entry_links', 'prisma/schema.prisma:EntryLink'):
        lines = show(root, query)
        facts = [line for line in lines[1:] if not line.startswith('Map')]
        assert facts[0].startswith('model EntryLink (table entry_links):'), lines
        if ':' in query:
            assert all('other/schema.prisma' not in line and 'tests/links.test.ts' not in line for line in lines), lines
    assert any('tests/links.test.ts:1' in line for line in show(root, 'tests/links.test.ts:fixtures.entryLink'))


def test_dotted_locations_and_python_helpers_in_test_files_use_the_same_nodes(tmp_path):
    root = _commit(tmp_path, {
        'app/documents/rendering.py': 'def _image_key():\n    return "svg"\n',
        'tests/screenshots/capture_demo.py': 'def capture_demo():\n    return "snapshot"\n',
    })
    dotted = show(root, 'app.documents.rendering._image_key')
    assert '(read as app.documents.rendering:_image_key)' in '\n'.join(dotted), dotted
    assert any('app/documents/rendering.py:1' in line for line in dotted), dotted
    direct = show(root, 'tests/screenshots/capture_demo.py:capture_demo')
    assert any('tests/screenshots/capture_demo.py:1' in line for line in direct), direct
    assert not any(line.startswith('word matches:') for line in direct), direct
    overview = show(root, 'tests/screenshots/capture_demo.py')
    assert any('1 test function' in line for line in overview), overview
    _write(root, {'pyproject.toml': '[tool.flowguard]\nexclude = ["tests/screenshots/**"]\n'})
    for query in ('tests/screenshots/capture_demo.py', 'tests/screenshots/capture_demo.py:capture_demo'):
        assert any('is excluded from the map' in line for line in show(root, query))


def test_string_decisions_and_module_readings_use_only_indexed_places(tmp_path):
    root = _commit(tmp_path, {
        'app/commands.py': '''
            COMMANDS = {'open_folder': 1}
            MENU = ('open_folder', 'close_folder')
            PROTECTED = frozenset({'open_folder'})
            def available(command):
                return command == 'open_folder'
            def dispatch(command):
                if command == 'open_folder':
                    return True
            def unrelated():
                local = {'open_folder': True}
                return 'hidden_message'
            def runtime_label():
                return read_name('ENABLE_STOCK_REFRESH')
        ''',
    })
    matched = show(root, 'open_folder')
    assert any("string 'open_folder': compared at app/commands.py:5 available (command ==)" in line for line in matched), matched
    assert any('key of COMMANDS (app/commands.py:1)' in line for line in matched), matched
    assert any('member of MENU (app/commands.py:2)' in line for line in matched), matched
    assert any('member of PROTECTED (app/commands.py:3)' in line for line in matched), matched
    assert not any('unrelated' in line for line in matched), matched
    assert any('not on the map' in line for line in matched), matched
    unindexed = show(root, 'hidden_message')
    assert not any(line.startswith('string ') for line in unindexed), unindexed
    assert any('other string literals and resource text are not searched' in line for line in unindexed), unindexed
    assert any('argument 1 of read_name in runtime_label (app/commands.py:12)' in line
               for line in show(root, 'ENABLE_STOCK_REFRESH'))


def test_outside_deleted_and_moved_paths_report_their_location(tmp_path):
    root = _commit(tmp_path / 'project', {
        'app/old.py': 'def existing(): return 1\n',
        'app/deleted.py': 'def retired(): return 2\n',
    })
    _write(tmp_path, {'elsewhere/notes.md': 'Private notes\n'})
    assert 'lies outside the project root' in '\n'.join(show(root, '../elsewhere/notes.md'))
    code, text = _flowguard(root, 'new-task')
    assert code == 0, text
    _git(root, 'mv', 'app/old.py', 'app/new.py')
    _git(root, 'rm', 'app/deleted.py')
    assert 'app/old.py moved to app/new.py in this change' in show(root, 'app/old.py')
    assert 'app/deleted.py was deleted since the task start' in show(root, 'app/deleted.py')


def test_finding_id_reads_singular_and_repeated_rows_with_details(tmp_path):
    root = _commit(tmp_path, {'app.py': 'def amount(): return 1\n'})
    cfg = load_config(root)
    first = signals.Line('before', 'copies:amount', text='an earlier duplicate', step='leave it alone', detail=('place A',))
    second = signals.Line('before', 'copies:amount', text='a second duplicate', detail=('place B',))
    unrelated = signals.Line('before', 'copies:elsewhere', text='another finding')
    cache.keep_last(cfg, signals.last_run(
        [first, second, unrelated], 0, scope=cache.STATIC, run='check --static',
        stamp=1720000000, baseline=None, kind='static', title='checked', seconds=0.1))
    lines = show(root, 'copies:amount')
    assert 'before: an earlier duplicate -> leave it alone' in lines and '    place A' in lines, lines
    assert 'before: a second duplicate' in lines and '    place B' in lines, lines
    assert not any('another finding' in line or 'word matches:' in line for line in lines), lines
    missing = show(root, 'copies:nonexistent')
    assert any('finding copies:nonexistent: not in the last run (check --static at ' in line for line in missing), missing


def test_a_spaced_exact_name_beats_import_aliases_and_multiple_fields_are_listed(tmp_path):
    root = _commit(tmp_path, {
        'app/stack.py': 'class ProjectStack:\n    retain_history: bool = True\n\n'
                        'def project_stack(): return ProjectStack()\n',
        'app/other.py': 'class Other:\n    retain_history: bool = False\n',
        'app/view.py': 'from app.stack import ProjectStack as ProjectRecord\n',
    })
    short = show(root, 'project stack')
    assert 'app.stack:ProjectStack app/stack.py:1' in short[1], short
    assert not any('ProjectRecord (app/view.py) ->' in line for line in short), short
    assert not any(line.startswith('app.stack:project_stack ') for line in short), short
    full = show(root, 'project stack', '--full')
    words = next(i for i, line in enumerate(full) if line.startswith('word matches:'))
    assert 'ProjectRecord (app/view.py) ->' in '\n'.join(full[words:]), full
    assert 'app.stack:project_stack app/stack.py:4' in full[words + 1:], full
    fields = show(root, 'retain_history')
    assert 'fields named retain_history:' in fields, fields
    assert any('ProjectStack.retain_history (app/stack.py:2, default True)' in line for line in fields), fields
    assert any('Other.retain_history (app/other.py:2, default False)' in line for line in fields), fields


def test_a_file_qualified_constant_does_not_list_a_same_named_foreign_declaration(tmp_path):
    root = _commit(tmp_path, {
        'app/limits.ts': 'export const LIMIT_MS = 60;\n',
        'app/alternate.ts': 'export const LIMIT_MS = 120;\n',
    })
    lines = show(root, 'app/limits.ts:LIMIT_MS')
    assert 'const LIMIT_MS = 60 (app/limits.ts:1)' in lines, lines
    assert not any('alternate.ts' in line for line in lines), lines


def test_phrase_lookup_keeps_the_difference_between_code_names_and_prose(tmp_path):
    root = _commit(tmp_path, {
        'app/display.py': 'class RainGauge:\n    pass\n\ndef 移动风筝(): return True\n',
        'app/paper stand.py': 'def move_kites(): return 4\n',
    })
    assert 'app.display:RainGauge app/display.py:1' in show(root, 'rain gauge')[1]
    assert 'module app/paper stand.py: 1 file, 1 function' in show(root, 'app/paper stand.py')
    assert show(root, 'unlistedpinwheel')[1].startswith('not on the map:')
    assert any('app.display:移动风筝' in line for line in show(root, '移动风筝'))
    for phrase in ['paper kite stand', '请移动展台旁边的风筝', '请移动展台旁边的风筝。', 'price?', 'price.',
                   'Would you do that for me and then tell me what you did?']:
        lines = show(root, phrase)
        assert not any(line.startswith('not on the map:') or 'may apply' in line for line in lines), lines


def test_a_long_task_is_not_a_filename(tmp_path):
    root = _commit(tmp_path, {'app/catalog.py': 'def title(): return "catalog"\n'})
    words = 'Please keep each display legible. ' * 12
    lines = show(root, words)
    assert not any(line.startswith('not on the map:') for line in lines), lines


def test_prose_can_name_a_catalog_entry_or_a_file_without_becoming_an_exact_query(tmp_path, capsys):
    from flowguard.intent import cli

    root = _commit(tmp_path, {'.flowguard/rules.toml': '', 'app/marked cards.py': 'def serve(): return 1\n'})
    cfg = load_config(root)
    assert cli.show(cfg, 'rule.unknown') == 1
    assert 'rule.unknown is not in' in capsys.readouterr().out
    assert cli.show(cfg, 'app/marked cards.py:serve') == 0
    assert 'app/marked cards.py:1' in capsys.readouterr().out
    for words in ('rule.unknown: update price', 'known.unpaid needs price accounting', 'test: update price',
                  'app/marked cards.py: update price', '修复UI显示', 'app.' + 'list prices ' * 4200):
        assert cli.show(cfg, words) == 0
        view = capsys.readouterr().out
        assert view.startswith('show ') and 'not on the map:' not in view, view[:140]


def test_lookup_preserves_the_diagnostic_of_an_invalid_but_present_id(tmp_path, capsys):
    from flowguard.intent import cli

    root = _commit(tmp_path, {
        '.flowguard/rules.toml': '[rule."bad.key"]\ntext = "Keep the original"\n',
        '.flowguard/known.toml': '[known."space key"]\nwhy = "Unknown"\n',
    })
    for query, key in [('rule.bad.key', 'bad.key'), ('known.space key', 'space key')]:
        assert cli.show(load_config(root), query) == 1
        assert f"the id '{key}' is letters, digits, - and _" in capsys.readouterr().out


def test_unresolved_calls_keep_their_callers_in_any_script(tmp_path, capsys):
    from flowguard.intent import cli

    root = _commit(tmp_path, {'app/runner.py': '''
        def issue(shop): return shop.收费_金额(5)
        def total(shop): return shop.计算总额()
        def print_it(shop): return shop.régler_prix()
    '''})
    cfg = load_config(root)
    for name, caller in [('计算总额', 'total'), ('收费_金额', 'issue'), ('régler_prix', 'print_it')]:
        assert cli.show(cfg, name) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[1].startswith('not on the map:'), lines
        assert f'call by name: app/runner.py:{caller}' in lines


def test_missing_qualified_names_are_not_sentences_even_when_a_word_matches(tmp_path, capsys):
    from flowguard.intent import cli

    cfg = load_config(_commit(tmp_path, {
        'app/费用.py': 'def issue(): return 2\n',
        '.flowguard/rules.toml': '',
    }))
    for name in ('不存在.py:issue', '发票.税额', '应付_金额'):
        assert cli.show(cfg, name, full=True) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[1].startswith('not on the map:'), lines
        if name.endswith(':issue'):
            assert 'app/费用.py:1' in '\n'.join(lines[2:])
    for name in ('rule.missing.part', 'known.旧决定'):
        assert cli.show(cfg, name) == 1
        assert f'{name} is not in' in capsys.readouterr().out


def test_a_quoted_chinese_task_is_not_a_missing_identifier(tmp_path, capsys):
    from flowguard.intent import cli

    cfg = load_config(_commit(tmp_path, {'app/fees.py': 'def price(): return 2\n'}))
    assert cli.show(cfg, '调整“收据”颜色') == 0
    assert 'not on the map:' not in capsys.readouterr().out


def test_a_missing_source_locator_can_contain_a_space(tmp_path, capsys):
    from flowguard.intent import cli

    cfg = load_config(_commit(tmp_path, {
        'app/费用.py': 'def issue(): return 2\n',
        'app/收款 记录.py': 'def grab(): return 3\n',
    }))
    for name in ('收款 记录.py:issue', 'file name.ts:Router.send', 'file name.ts:Router.$send'):
        assert cli.show(cfg, name) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[1].startswith('not on the map:'), lines
    assert cli.show(cfg, 'app/收款 记录.py:grab') == 0
    assert 'app/收款 记录.py:1' in capsys.readouterr().out
    for text in ('app/收款 记录.py: 请调整金额', 'alert today:issue', '文件 名.ts:请更新金额？'):
        assert cli.show(cfg, text) == 0
        assert 'not on the map:' not in capsys.readouterr().out


def test_lookup_orders_synthetic_tasks_without_promoting_similar_but_different_rules(tmp_path, capsys):
    import json
    from pathlib import Path
    from flowguard.intent import cli, sources

    samples = Path(__file__).parent / 'fixtures' / 'rule_lookup.json'
    for sample in json.loads(samples.read_text(encoding='utf-8')):
        target = sample['target']
        entries = []
        for name, text in sample['rules'].items():
            quoted = json.dumps(text)
            source = json.dumps('doc policy.txt ' + quoted)
            entries.append(f'[rule.{name}]\ntext = {quoted}\nsource = {source}\n')
        cfg = load_config(_commit(tmp_path / target, {
            'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
            'policy.txt': '\n'.join(sample['rules'].values()),
            '.flowguard/rules.toml': '\n'.join(entries),
            'app/cards.py': 'def make_card(): return 2\n',
        }))
        found = sources.catalog(cfg)
        assert not found.issues and list(found.rules) == list(sample['rules'])
        data = cache.read(cfg)

        def lookup(words):
            assert cli.show(cfg, words, full=True) == 0
            lines = capsys.readouterr().out.splitlines()
            proposed = [line for line in lines if 'may apply' in line]
            assert all('python -m flowguard show rule.' in line and 'AI summary' in line for line in proposed)
            assert not any(line.startswith('not on the map:') for line in lines)
            names = [line.split()[0] for line in proposed]
            brief = cli._brief(cfg, data, '', '', runs=(), task=words, parsed_catalog=found)
            rules = [line for line in brief if line.startswith('rule.')]
            assert [line.split()[0] for line in rules if 'may apply' in line] == names[:len(rules)]
            assert len(rules) == min(len(found.rules), cli.BRIEF_RULES)
            return names

        for words in sample['tasks']:
            ids = lookup(words)
            assert ids[:1] == ['rule.' + target], (words, ids)
        for alternative, words in sample['other']:
            ids = lookup(words)
            assert ids[:1] == ['rule.' + alternative] and 'rule.' + target not in ids, (words, ids)
        for words in sample['independent']:
            assert 'rule.' + target in lookup(words)[:3]
        # Rewording can lose the subject. Never invent a guarantee for paraphrases.
        # Only the first three rewrites still name the subject of the rule.
        for words in sample['rewrite'][:3]:
            assert 'rule.' + target in lookup(words)[:3]
        for words in sample['rewrite'][3:]:
            assert lookup(words) == []
        assert lookup('Would you do that for me and then tell me what you did?') == []
        assert lookup('Move the paper kite stand beside the ceramics counter.') == []


def test_lookup_keeps_quotation_boundaries_and_never_searches_unquoted_requests(tmp_path, capsys):
    from flowguard.intent import cli
    from flowguard.map.requests import store_request

    quote = 'Use apricot glaze for the upper shelf.'
    root = tmp_path / 'studio'
    root.mkdir()
    store_request(root, (quote + ' Reserve the violet cord for another display.').encode(), identifier='R1')
    cfg = load_config(_commit(root, {
        'app/items.py': 'def glaze(): return 4\n',
        '.flowguard/rules.toml': f"""
            [rule.shelf]
            text = "Protect the ceramics."
            source = 'R1 "{quote}"'
            [rule.coating]
            text = "{quote}"
            source = 'R1 "{quote}"'
        """,
    }))
    for full in (False, True):
        assert cli.show(cfg, 'change the apricot glaze', full=full) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines[1].startswith('rule.shelf (may apply) (AI summary)'), lines
        assert lines[2].startswith(f'rule.coating (may apply): "{quote}"'), lines
        assert cli.show(cfg, 'check the violet cord', full=full) == 0
        assert 'may apply' not in capsys.readouterr().out
    (root / '.flowguard/requests/R1.md').unlink()
    assert cli.show(cfg, 'change the apricot glaze') == 0
    broken = capsys.readouterr().out
    assert 'source R1 does not hold' in broken and quote not in broken


def test_lookup_uses_distinct_content_and_one_piece_of_evidence_at_a_time(tmp_path):
    from flowguard.intent.sources import CatalogRule, catalog_matches

    cfg = load_config(_commit(tmp_path, {
        'policy.txt': 'Keep the balcony covered.',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
    }))
    rule = CatalogRule('air', 'Hang jade curtains.', 'doc policy.txt "Keep the balcony covered."', 1)
    assert catalog_matches([rule], 'jade jade jade', cfg) == []
    assert catalog_matches([rule], 'jade balcony', cfg) == []
    for words in ('hang all the jade curtains', 'please keep the balcony covered'):
        assert [said.rule for said in catalog_matches([rule], words, cfg)] == [rule]


def test_task_words_after_a_location_or_finding_prefix_are_still_looked_up(tmp_path, capsys):
    from flowguard.intent import cli

    cfg = load_config(_commit(tmp_path, {
        'app/fees.py': 'def charge(): return 2\n',
        'policy.txt': 'Charge apricot glaze. 更改发票金额',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        '.flowguard/rules.toml': """
            [rule.price]
            text = "Charge apricot glaze. 更改发票金额"
            source = 'doc policy.txt "Charge apricot glaze."'
        """,
    }))
    for text in ('app/fees.py:charge apricot glaze', 'app/fees.py:更改发票金额。', 'test:charge apricot glaze',
                 '更改发票金额,出错了', '更改发票金额(app/fees.py)', '更改发票金额`charge`'):
        assert cli.show(cfg, text) == 0
        assert 'rule.price (may apply)' in capsys.readouterr().out, text
    for exact in ('app/fees.py:charge', 'test:charge'):
        assert cli.show(cfg, exact) == 0
        assert 'may apply' not in capsys.readouterr().out


def test_invalid_sources_cannot_suppress_a_weaker_live_match(tmp_path, capsys):
    from flowguard.intent import cli
    from flowguard.map.requests import store_request

    root = tmp_path / 'studio'
    root.mkdir()
    store_request(root, b'Preserve apricot glaze.', identifier='R1')
    cfg = load_config(_commit(root, {
        'app/items.py': 'def glaze(): return 4\n',
        'policy.txt': 'This policy has changed.',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["policy.txt"]\n',
        '.flowguard/rules.toml': """
            [rule.gone]
            text = "Apply apricot glaze in summer."
            source = 'R2 "Apply apricot glaze in summer."'
            [rule.old]
            text = "Apply apricot glaze in summer."
            source = 'doc policy.txt "Apply apricot glaze in summer."'
            [rule.live]
            text = "Preserve apricot glaze."
            source = 'R1 "Preserve apricot glaze."'
        """,
    }))
    assert cli.show(cfg, 'Apply apricot glaze in summer') == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith('rule.live (may apply): "Preserve apricot glaze."'), lines
    assert 'source R2 does not hold' in lines[2] and 'source policy.txt does not hold' in lines[3]
    assert not any('may apply' in line or 'Apply apricot' in line for line in lines[2:4])


def test_punctuation_in_an_exact_anonymous_location_does_not_open_a_text_search(tmp_path, capsys):
    from flowguard.intent import cli

    cfg = load_config(_commit(tmp_path, {
        'app/card.ts': '// prices\nconst s = [1,2,3].map(x=>x*2);\n',
        'app/unrelated.ts': '// other\nconst s = [1,2,3].map(y=>y*9);\n',
    }))
    assert cli.show(cfg, 'app/card.ts:<anonymous@2,23>') == 0
    out = capsys.readouterr().out
    assert 'x=>' in out and 'app/card.ts:2' in out and 'unrelated.ts' not in out, out


def test_file_view_lists_exact_ledger_citations_before_and_after_an_edit(tmp_path):
    def citation(name, path, words):
        return (f'["service.py:{name}:ValueError"]\ncount = 1\n'
                'reason = "The caller handles unusable input without using a fabricated value."\n'
                f'rule = {{file = "{path}", text = "{words}"}}\n')

    line = 'Keep invalid input visible.'
    root = _commit(tmp_path, {
        'docs/input form.md': line,
        'archive/input form.md': line,
        'AGENTS.md': 'Explain failures.',
        'service.py': ''.join(
            f'def {name}(text):\n    try:\n        return int(text)\n    except ValueError:\n        return None\n'
            for name in ('read', 'write', 'old', 'init')),
        '.flowguard/ledger.toml': (
            citation('read', './docs/input form.md', line) + citation('write', 'docs/../docs/input form.md', 'Keep   invalid input visible.')
            + citation('old', 'archive/input form.md', line) + citation('init', 'AGENTS.md', 'Explain failures.')),
    })
    summary = 'ledger citations: 2 entries cite 1 passage'
    short = show(root, 'docs/input form.md')
    assert f'{summary} -> show "docs/input form.md" --full' in short
    assert not any('service.py:write:ValueError' in row for row in short)
    for replacement in (line, 'Edited without the cited words.'):
        _write(root, {'docs/input form.md': replacement})
        code, text = _flowguard(root, 'ledger', 'check')
        if replacement == line:
            assert code == 0 and '0 red' in text, text
        else:
            assert code == 1 and 'is missing from ./docs/input form.md' in text, text
        rows = show(root, './docs/input form.md', '--full')
        assert summary in rows
        assert rows.count(f'  "{line}"') == 1
        assert '    service.py:read:ValueError' in rows and '    service.py:write:ValueError' in rows
        assert not any('service.py:old:ValueError' in row for row in rows)
    preview = show(root, 'AGENTS.md', '--full')
    assert '    service.py:init:ValueError' in preview and any('init paths:' in row for row in preview)
    assert not any('ledger citations:' in row for row in show(root, 'docs', '--full'))
    ledger = '.flowguard/ledger.toml'
    valid = (root / ledger).read_text(encoding='utf-8')
    _write(root, {'docs/input form.md': line, ledger: valid.replace('archive/input form.md', r'bad\u0000name.md')})
    rows = show(root, 'docs/input form.md', '--full')
    assert summary in rows and 'ledger citations: incomplete -> flowguard ledger check' in rows
    assert any('cannot resolve' in row and 'bad' in row for row in rows)
    code, text = _flowguard(root, 'ledger', 'check')
    assert code == 1 and '1 red' in text and 'cannot resolve' in text and 'service.py:old:ValueError' in text, text
    _write(root, {ledger: '[invalid]\n' + valid})
    partial = show(root, 'docs/input form.md', '--full')
    assert 'ledger citations: incomplete -> flowguard ledger check' in partial
    assert summary in partial and '    service.py:read:ValueError' in partial
    _write(root, {ledger: '[broken'})
    assert 'ledger citations: incomplete -> flowguard ledger check' in show(root, 'docs/input form.md', '--full')
