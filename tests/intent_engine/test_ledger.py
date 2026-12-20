"""The fallback ledger: handlers that may end without raising are counted per function against
`.flowguard/ledger.toml`, each kept with a reason and a written rule whose sentence must still exist."""
from contextlib import closing
from pathlib import Path
import json
import re
import subprocess
import sys
import textwrap
import tomllib

import pytest

from flowguard.intent import ledger
from flowguard.intent.config import load_config
from tests.intent_engine._cli_fixture import last
from flowguard.structure import build
from tests._pure_helpers import git, write
from tests.intent_engine._cli_fixture import display_text

SOURCE = str(Path(__file__).resolve().parents[2])
RULE = 'One route per function: when a step fails, the error reaches the caller or is reported with its text.'
LEGACY_CODE = '''
def old_reader(values, key):
    try:
        return values[key]
    except Exception:
        return None
'''
SWALLOW = '''

def swallow(work):
    try:
        work()
    except Exception:
        pass
'''
LOOKUP = '''

def lookup(values, key, strict):
    try:
        return values[key]
    except KeyError:
        if strict:
            raise
        return None
'''
REASON = 'a missing key in lenient mode is the answer: the caller shows the value as unknown'
LOOSENING_ACTION = "name it in your report; loosening an agreement is the owner's decision"


def evaluate(root, baseline=None):
    cfg = load_config(root)
    with closing(build(root, workers=1)) as graph:
        return ledger.evaluate(cfg, graph, baseline=baseline)


def init(root):
    cfg = load_config(root)
    with closing(build(root, workers=1)) as graph:
        return ledger.init(cfg, graph)


def texts(result):
    return [finding.text for finding in result.red]


def entry(key, count=1, reason=REASON, rule=None):
    rule = dict(file='AGENTS.md', text=RULE) if rule is None else rule
    return '\n' + '\n'.join(ledger._entry_lines(key, count, reason=reason, rule=rule)) + '\n'


def add_entry(root, text):
    path = Path(root) / ledger.LEDGER
    path.write_text(path.read_text(encoding='utf-8') + text, encoding='utf-8')


@pytest.fixture
def shop(tmp_path):
    """A committed project whose ledger init recorded one legacy catch-all handler."""
    root = tmp_path / 'shop'
    write(root, 'src/shop/__init__.py', '')
    write(root, 'src/shop/stock.py', LEGACY_CODE)
    write(root, 'tests/test_stock.py', 'from shop.stock import old_reader\n\ndef test_reader():\n    assert old_reader({"a": 1}, "a") == 1\n')
    write(root, 'AGENTS.md', '# Rules\n\n' + RULE + '\n')
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["src"]\n')
    git(root, 'init', '-q')
    init(root)
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'start the ledger')
    return root


def append(root, text):
    path = Path(root) / 'src/shop/stock.py'
    path.write_text(path.read_text(encoding='utf-8') + text, encoding='utf-8')


def head(root):
    return git(root, 'rev-parse', 'HEAD').decode().strip()


def test_ledger_init_records_existing_handlers_as_legacy_and_they_are_not_reported(shop):
    data = tomllib.loads((shop / ledger.LEDGER).read_text(encoding='utf-8'))
    assert data == {'src/shop/stock.py:old_reader:Exception': dict(count=1, reason=ledger.LEGACY_REASON, rule=ledger.LEGACY_RULE)}
    assert ledger.LEGACY_RULE == 'legacy'
    assert ledger.words(ledger.LEGACY_REASON) >= ledger.MIN_WORDS
    result = evaluate(shop, head(shop))
    assert result.present and result.red == [] and result.grey == []
    assert (result.entries, result.legacy, result.fallbacks) == (1, 1, 1)


def test_production_legacy_counts_exclude_tests_archives_and_reviewed_entries(tmp_path):
    write(tmp_path, 'app.py', LEGACY_CODE + SWALLOW + '''
def inform(work, notify):
    try:
        work()
    except Exception as error:
        notify(str(error))
''')
    for file in ('tests/test_old.py', 'conftest.py', 'record-store/archive.py'):
        write(tmp_path, file, LEGACY_CODE)
    write(tmp_path, 'pyproject.toml', '[tool.flowguard]\narchives = ["record-store"]\n')
    git(tmp_path, 'init', '-q', '-b', 'main')
    cfg = load_config(tmp_path)
    assert ledger.unreviewed_production(cfg)['total'] == 0 and not cfg.cache.exists()
    with closing(build(tmp_path, workers=1)) as graph:
        preview = ledger.fallback_preview(cfg, graph, unregistered=True, include_empty=False)
        assert preview == ['  app.py:5 old_reader (Exception -> substitute)', '  app.py:12 swallow (Exception -> empty)',
                           '  app.py:18 inform (Exception -> other)'], preview
        report = ledger.init(cfg, graph)
        assert report[0].startswith(f'FlowGuard fallback ledger created: {ledger.LEDGER}, 6 legacy entries,')
        assert report[1] == 'Existing production fallbacks are recorded at this baseline and do not fail current tests:'
        assert report[2:] == preview
        assert ledger.fallback_preview(cfg, graph, unregistered=True) == []
        result = ledger.evaluate(cfg, graph)
        assert not result.red and not result.grey
        assert result.production_legacy == dict(total=3, broad=3, substitute=1, log=0, empty=1)
        assert ledger.unreviewed_production(cfg, graph) == result.production_legacy
        assert ledger.summary(result) == ('FlowGuard fallback ledger: 6 entries (6 legacy: 3 in production, 2 in tests, '
                                          '1 archived), 6 code handlers; 0 red, 0 unverified')
    assert ledger.unreviewed_production(cfg) == dict(total=3, broad=0, substitute=0, log=0, empty=0,
                                                    example='app.py:inform')
    file = ledger.path(cfg)
    text = file.read_text(encoding='utf-8')
    key = 'app.py:swallow:Exception'
    original = '\n'.join(ledger._entry_lines(key, 1, reason=ledger.LEGACY_REASON, rule=ledger.LEGACY_RULE))
    file.write_text(text.replace(original, original + '\nreviewed = "The maintainer reviewed this historical handler and its existing contract."'),
                    encoding='utf-8')
    assert ledger.unreviewed_production(cfg)['total'] == 2
    recorded = evaluate(tmp_path)
    assert recorded.production_legacy == dict(total=2, broad=2, substitute=1, log=0, empty=0)
    assert '6 legacy: 3 in production, 2 in tests, 1 archived, 1 of them reviewed' in ledger.summary(recorded)
    write(tmp_path, 'pyproject.toml', '[tool.flowguard]\narchives = []\n')
    assert ledger.unreviewed_production(load_config(tmp_path))['total'] == 3
    no_archives = evaluate(tmp_path)
    assert no_archives.production_legacy == dict(total=3, broad=3, substitute=2, log=0, empty=0)
    assert '6 legacy: 4 in production, 2 in tests, 1 of them reviewed' in ledger.summary(no_archives)


@pytest.mark.parametrize('test_file', ['tests/test_fallback_example.py', 'config/conftest.py'])
def test_ledger_summary_distinguishes_archives_from_production(tmp_path, capsys, test_file):
    from tests.intent_engine._cli_fixture import main

    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    for path in ('src/fallback_example.py', test_file, 'docs/releases/fallback_example.py'):
        write(tmp_path, path, LEGACY_CODE)
    git(tmp_path, 'init', '-q', '-b', 'main')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'Commit three fallback examples')
    assert main(['new-task'], cwd=tmp_path) == 0
    assert main(['ledger', 'init'], cwd=tmp_path) == 0
    capsys.readouterr()
    git(tmp_path, 'add', '--', ledger.LEDGER)
    git(tmp_path, 'commit', '-qm', 'Commit the generated ledger')

    overlap = test_file.partition('/')[0]
    for archives, labels, active in ((None, '1 in production, 1 in tests, 1 archived', '1 unreviewed legacy fallback'),
                                     ([], '2 in production, 1 in tests', '2 unreviewed legacy fallbacks'),
                                     (['src', overlap], '1 in production, 1 in tests, 1 archived', '1 unreviewed legacy fallback')):
        if archives is not None:
            write(tmp_path, 'pyproject.toml', f'[tool.flowguard]\narchives = {archives!r}\n')
        assert main(['ledger', 'check'], cwd=tmp_path) == 0
        out = capsys.readouterr().out.splitlines()
        assert out[0] == f'FlowGuard fallback ledger: 3 entries (3 legacy: {labels}), 3 code handlers; 0 red, 0 unverified'
        if archives is None:
            # The ledger written after the task start adds three entries, each with its own action.
            display_paths = {
                'docs/releases/fallback_example.py': 'releases/fallback_example.py',
                'src/fallback_example.py': 'src/fallback_example.py',
                test_file: Path(test_file).name,
            }
            assert out[1:] == [
                f'loosened: ledger: {display_paths[file]}:old_reader:Exception entry added -> {LOOSENING_ACTION}'
                for file in sorted(display_paths)
            ], out
        else:
            assert out[1:] == [], out
        assert main(['new-task'], cwd=tmp_path) == 0
        assert active in capsys.readouterr().out


def test_legacy_production_previews_bound_terminal_and_keep_all_saved_locations(tmp_path, capsys):
    from tests.intent_engine._cli_fixture import main
    write(tmp_path, 'app.py', '\n'.join(LEGACY_CODE.replace('old_reader', f'lookup{index}') for index in range(8)))
    git(tmp_path, 'init', '-q', '-b', 'main')
    report = init(tmp_path)
    assert report[0].startswith(f'FlowGuard fallback ledger created: {ledger.LEDGER}, 8 legacy entries, 8 handlers')
    assert 'lookup0' in report[2] and 'lookup4' in report[-2] and report[-1] == '  +3 more', report

    assert main(['check', '--static', '--all'], cwd=tmp_path) == 0
    output = capsys.readouterr().out
    keys = [f'ledger:legacy:app.py:lookup{index}:Exception' for index in range(8)]
    assert len(output.encode('utf-8')) <= 8000 and '8 unreviewed legacy' in output, output
    assert all(output.count(key) == 1 for key in keys), output
    saved = last(tmp_path)
    assert all(f'    finding {key}' in saved for key in keys), saved
    assert len(re.findall(r'^    at app\.py:\d+$', saved, re.MULTILINE)) == 8, saved


def test_a_new_catch_all_handler_is_red_and_no_entry_makes_it_green(shop):
    append(shop, SWALLOW)
    found = texts(evaluate(shop, head(shop)))
    assert len(found) == 1 and found[0].startswith('Form cannot be registered: src/shop/stock.py:') and 'swallow:Exception' in found[0]
    add_entry(shop, entry('src/shop/stock.py:swallow:Exception',
                          reason='a background job must never stop the loop, so every error is ignored here'))
    found = texts(evaluate(shop, head(shop)))
    assert len(found) == 1 and 'a ledger entry cannot clear this failure' in found[0]
    # The legacy marker is reserved for ledger init: a hand-written legacy entry stays red.
    text = (shop / ledger.LEDGER).read_text(encoding='utf-8')
    (shop / ledger.LEDGER).write_text(text[:text.index('\n["src/shop/stock.py:swallow')]
                                      + entry('src/shop/stock.py:swallow:Exception', reason=ledger.LEGACY_REASON,
                                              rule=ledger.LEGACY_RULE), encoding='utf-8')
    found = texts(evaluate(shop, head(shop)))
    assert len(found) == 1 and found[0].startswith('Only ledger init may record legacy entries')


def test_a_handler_raising_on_one_branch_is_red_until_its_reason_and_rule_are_listed(shop):
    append(shop, LOOKUP)
    result = evaluate(shop, head(shop))
    assert texts(result) == ['New unregistered fallback: src/shop/stock.py:12 except KeyError can end without raising']
    copy = [line for line in result.red[0].fix if line.startswith(('[', 'count', 'reason', 'rule'))]
    assert copy[0] == '["src/shop/stock.py:lookup:KeyError"]' and copy[1] == 'count = 1'
    # Copied as printed, the placeholders keep it red; with a real reason and rule it turns green.
    add_entry(shop, '\n' + '\n'.join(copy) + '\n')
    assert any('reason is still a placeholder' in text for text in texts(evaluate(shop, head(shop))))
    text = (shop / ledger.LEDGER).read_text(encoding='utf-8')
    text = text.replace(ledger._quote(ledger.PLACEHOLDER_REASON), ledger._quote(REASON))
    text = text.replace(ledger._quote(ledger.PLACEHOLDER_RULE['file']), ledger._quote('AGENTS.md'))
    text = text.replace(ledger._quote(ledger.PLACEHOLDER_RULE['text']), ledger._quote(RULE))
    (shop / ledger.LEDGER).write_text(text, encoding='utf-8')
    assert evaluate(shop, head(shop)).red == []


def test_a_handler_that_raises_on_every_path_is_not_a_fallback(shop):
    append(shop, '\n\ndef strict(values, key):\n    try:\n        return values[key]\n    except KeyError as error:\n'
                 '        if key:\n            raise LookupError(key) from error\n        raise\n')
    assert evaluate(shop, head(shop)).red == []


def test_code_removed_while_its_entry_stays_is_red(shop):
    append(shop, LOOKUP)
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError'))
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'Record the matching lookup handler')
    baseline = head(shop)
    assert evaluate(shop, baseline).red == []
    write(shop, 'src/shop/stock.py', LEGACY_CODE)
    assert texts(evaluate(shop, baseline)) == [
        'Code disappeared: ledger entry "src/shop/stock.py:lookup:KeyError" records 1 handler, but none remain in the code']


def test_a_rule_sentence_missing_from_its_file_is_red(shop):
    append(shop, LOOKUP)
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError'))
    write(shop, 'AGENTS.md', '# Rules\n\nErrors reach the caller.\n')
    found = texts(evaluate(shop, head(shop)))
    assert found == ['Fallback ledger entry "src/shop/stock.py:lookup:KeyError": rule sentence ' + ledger._quote(RULE) + ' is missing from AGENTS.md']
    write(shop, 'AGENTS.md', '# Rules\n\nOne route per function: when a step fails,\nthe error reaches the caller or is reported with its text.\n')
    assert evaluate(shop, head(shop)).red == []  # white space is normalised, as in the owners' lists


@pytest.mark.parametrize('rule, problem', [
    (dict(file='missing.md', text=RULE), 'rule file missing.md does not exist'),
    (dict(file='../outside.md', text=RULE),
     'rule file ../outside.md lies outside this Git working tree ({root}); documents are read from it'),
    (dict(file=ledger.LEDGER, text='count = 1'), 'rule cannot refer to the ledger itself'),
])
def test_a_rule_must_quote_a_written_rule_inside_the_project(shop, rule, problem):
    append(shop, LOOKUP)
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError', rule=rule))
    assert texts(evaluate(shop, head(shop))) == [
        f'Fallback ledger entry "src/shop/stock.py:lookup:KeyError": {problem.format(root=shop.resolve())}']


def test_counts_must_be_equal_in_both_directions(shop):
    append(shop, LOOKUP + LOOKUP.replace('def lookup', 'def lookup_again'))
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError') + entry('src/shop/stock.py:lookup_again:KeyError'))
    assert evaluate(shop, head(shop)).red == []
    # A second handler of the same kind in one function needs the count raised.
    write(shop, 'src/shop/stock.py', LEGACY_CODE + LOOKUP.rstrip() + '\n    try:\n        return values[key.lower()]\n'
          '    except KeyError:\n        return None\n')
    result = evaluate(shop, head(shop))
    assert texts(result)[0] == 'More fallbacks: src/shop/stock.py:12,18 except KeyError now has 2 handlers; the ledger records 1'
    assert 'count = 2' in result.red[0].fix and ledger._quote(REASON) in ' '.join(result.red[0].fix)
    assert texts(result)[1] == ('Ledger entry has no matching fallback: ledger entry "src/shop/stock.py:lookup_again:KeyError" '
                                'records 1 handler, but no matching handler was found in the current code')
    write(shop, ledger.LEDGER, (shop / ledger.LEDGER).read_text(encoding='utf-8').replace(
        'count = 1\nreason = ' + ledger._quote(REASON), 'count = 3\nreason = ' + ledger._quote(REASON), 1))
    assert 'Fewer fallbacks: "src/shop/stock.py:lookup:KeyError" records 3 handlers, but only 2 remain (src/shop/stock.py:12,18)' in texts(evaluate(shop, head(shop)))


@pytest.mark.parametrize('reason, problem', [
    ('swallows the error', 'reason has 3 words; at least 8 are required'),
    ('吞掉错误', 'reason has 2 words; at least 8 are required'),
    (ledger.PLACEHOLDER_REASON, 'reason is still a placeholder'),
    ('换成真实的理由：这处做了什么、为什么可以留（不少于 8 个词）', 'reason is still a placeholder'),
])
def test_a_reason_states_what_the_handler_does_in_at_least_eight_words(shop, reason, problem):
    append(shop, LOOKUP)
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError', reason=reason))
    found = texts(evaluate(shop, head(shop)))
    assert len(found) == 1 and found[0].startswith('Fallback ledger entry "src/shop/stock.py:lookup:KeyError": ') and problem in found[0]


@pytest.mark.parametrize('rule', [
    ledger.PLACEHOLDER_RULE,
    dict(file='成文规矩所在的文件', text='该文件里必须出现的一句话'),
])
def test_old_and_current_rule_placeholders_stay_invalid_even_when_the_file_exists(shop, rule):
    append(shop, LOOKUP)
    write(shop, rule['file'], rule['text'])
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError', rule=rule))
    found = texts(evaluate(shop, head(shop)))
    assert found == ['Fallback ledger entry "src/shop/stock.py:lookup:KeyError": '
                     'rule is still a placeholder: name the file containing the written rule and quote an exact sentence']


REMOVED_SECTIONS = {
    'structure': ('[structure."writers:Job.status"]\ndecision = "close owns the status; hold and reopen will call close later"\n'
                  'source = "R1"\n', 'ledger.toml: [structure] was removed in 5.0 -> delete the section and record each decision in '
                  '.flowguard/known.toml: python -m flowguard known add NAME --act leave|ignore --why TEXT'),
    'unverified': ('[unverified]\nLIMIT = "the judgment writes an audit file, so replay is refused; test_limit checks it"\n',
                   "ledger.toml: [unverified] was removed in 5.0 -> delete the section; nothing replaces it: restore each rule's "
                   'observability so it is checked again'),
}


@pytest.mark.parametrize('section', sorted(REMOVED_SECTIONS))
def test_a_section_5_0_removed_is_one_red_input_line_naming_its_replacement_and_its_contents_are_not_read(shop, capsys, section):
    text, line = REMOVED_SECTIONS[section]
    add_entry(shop, '\n' + text)
    result = evaluate(shop, head(shop))
    # one red for the section, whatever it holds: no entry is read from it, no deprecation notice is printed
    assert (result.red, result.grey, result.sections, result.entries) == ([], [], [section], 1), result
    assert capsys.readouterr().err == ''
    checked = cli(shop, 'ledger', 'check')
    assert checked.returncode == 1 and checked.stdout.splitlines() == [
        'FlowGuard fallback ledger: 1 entry (1 legacy), 1 code handler; 1 red, 0 unverified', 'red: .flowguard/' + line], checked.stdout
    static = cli(shop, 'check', '--static')
    assert static.returncode == 1 and 'red: ' + line in static.stdout.splitlines(), static.stdout + static.stderr
    assert 'deprecated: ' not in static.stdout + static.stderr
    # a pytest session says the same line in its block
    session = pytest_run(shop)
    assert session.returncode == 1 and 'red: ' + line in session.stdout.splitlines(), session.stdout + session.stderr
    # an empty section is still the section
    (shop / ledger.LEDGER).write_text((shop / ledger.LEDGER).read_text(encoding='utf-8').replace(text, '[' + section + ']\n'),
                                      encoding='utf-8')
    assert evaluate(shop, head(shop)).sections == [section]


def test_the_sentinel_counts_the_ledger_reds_it_lists_and_leaves_a_removed_section_to_the_block(shop):
    # The sentinel's message counted a 5.0-removed section as one more red than the lines it listed; the section is
    # the block's red input line, which the sentinel does not judge.
    sentinel(shop)
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'sentinel')
    append(shop, LOOKUP)
    text, line = REMOVED_SECTIONS['structure']
    add_entry(shop, '\n' + text)
    failed = pytest_run(shop)
    output = failed.stdout + failed.stderr
    assert failed.returncode == 1 and 'FAILED tests/test_flowguard_intent.py::test_flowguard_intent' in output, output
    lines = output.splitlines()
    start = next(index for index, said in enumerate(lines) if said.startswith('FlowGuard fallback ledger: '))
    listed = [said for said in lines[start + 1:start + 3] if said.startswith('red: ')]
    assert lines[start] == ('FlowGuard fallback ledger: 1 entry (1 legacy), 2 code handlers; 1 red, 0 unverified -> run '
                            'python -m flowguard ledger check for all differences and entries to copy'), output
    assert len(listed) == 1 and listed[0].startswith('red: New unregistered fallback: '), output
    from tests.intent_engine._cli_fixture import block

    title, *rows = block(failed)
    # the appended `lookup` is no agreement: the title counts the two reds alone
    assert re.search(r': 2 red; \d+\.\d s$', title), title
    step = 'python -m flowguard ledger check prints what to change'
    fallback = f'red: ledger: {listed[0].removeprefix("red: ")} -> {step}'
    assert [said for said in rows if said.startswith('red: ')] == [
        fallback.replace('src/shop/stock.py', 'stock.py'), 'red: ' + line], rows
    report = last(shop)
    assert [said for said in report.splitlines() if said.startswith('red: ')] == [
        fallback, 'red: .flowguard/' + line], report


def test_word_count_reads_latin_words_and_cjk_characters():
    assert ledger.words('the caller shows the value as unknown here') == 8
    assert ledger.words('调用方把缺失值显示为未知') == 6
    assert ledger.words('(finding, ...) os.path') == 2


def test_malformed_entries_are_red_without_a_second_report_for_their_key(shop):
    append(shop, LOOKUP)
    add_entry(shop, '\n["src/shop/stock.py:lookup:KeyError"]\ncount = 0\nreason = 3\nwhy = "x"\n\n[options]\nx = 1\n')
    assert texts(evaluate(shop, head(shop))) == [
        'Fallback ledger entry "src/shop/stock.py:lookup:KeyError": unknown field why; missing rule; count must be a positive integer; reason must be a string',
        'Fallback ledger item "options" is not an entry: the key must be "file:function:caught type" and the value a table']
    write(shop, ledger.LEDGER, 'not toml = = 1\n')
    found = texts(evaluate(shop, head(shop)))
    assert len(found) == 1 and found[0].startswith('Cannot read fallback ledger .flowguard/ledger.toml: ')


FORMS = '''
import contextlib as cl
import warnings
from contextlib import suppress as quiet
import pytest

hush = cl.suppress


def forms(work):
    try:
        work()
    except:
        pass
    try:
        work()
    except BaseException:
        return None
    try:
        work()
    except (OSError, Exception):
        return None
    with quiet(OSError):
        work()
    with hush(KeyError):
        work()
    with getattr(cl, 'suppress')(ValueError):
        work()
    with cl.suppress(OSError, Exception):
        work()
    with quiet():
        work()
    warnings.simplefilter('ignore')
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore')
    for item in work():
        try:
            work()
        finally:
            continue


@pytest.mark.filterwarnings('ignore')
def test_quiet():
    try:
        return 1
    finally:
        return 2


class Swallow:
    def __exit__(self, *details):
        return True


class Lambda:
    __exit__ = lambda self, *details: True


class Closing:
    def __exit__(self, *details):
        self.close()
        return False
'''


# The suppress forms that name their types, under each alias the map resolves: listed as `except T: pass` is (R106, 3A).
NAMED_SUPPRESS = {'forms.py:forms:suppress(OSError)', 'forms.py:forms:suppress(KeyError)', 'forms.py:forms:suppress(ValueError)'}


def test_every_refused_form_is_found_and_none_can_be_listed(tmp_path):
    # 5.1 (R106, option 3A): a suppress that names its types and none of them broad is no refused form any longer; it
    # was before. suppress of Exception and a suppress that names no type stay refused.
    write(tmp_path, 'forms.py', FORMS)
    cfg = load_config(tmp_path)
    with closing(build(tmp_path, workers=1)) as graph:
        found, unread = ledger.fallbacks(cfg, graph)
    assert unread == {}
    assert {key: len(items) for key, items in found.items()} == {
        'forms.py:forms:BARE': 1, 'forms.py:forms:BaseException': 1, 'forms.py:forms:(OSError, Exception)': 1,
        'forms.py:forms:suppress(OSError)': 1, 'forms.py:forms:suppress(KeyError)': 1, 'forms.py:forms:suppress(ValueError)': 1,
        'forms.py:forms:suppress(OSError, Exception)': 1, 'forms.py:forms:suppress()': 1,
        'forms.py:forms:warnings.simplefilter': 1, 'forms.py:forms:warnings.catch_warnings': 1,
        'forms.py:forms:warnings.filterwarnings': 1, 'forms.py:forms:finally exits': 1,
        'forms.py:<module>:pytest.mark.filterwarnings': 1, 'forms.py:test_quiet:finally exits': 1,
        'forms.py:Swallow.__exit__:may return true': 1, 'forms.py:Lambda:__exit__ may return true': 1}
    assert all(bool(items[0].refused) == (key not in NAMED_SUPPRESS) and items[0].language == 'python'
               for key, items in found.items())
    assert found['forms.py:forms:suppress(OSError, Exception)'][0].refused == (
        'contextlib.suppress of Exception hides unrelated programming errors together')
    assert found['forms.py:forms:suppress()'][0].refused == (
        'contextlib.suppress names no error type, so what it swallows is not visible')
    write(tmp_path, ledger.LEDGER, ledger.HEADER + ''.join(entry(key) for key in found))
    write(tmp_path, 'AGENTS.md', RULE + '\n')
    result = evaluate(tmp_path)
    assert len(result.red) == len(found) - len(NAMED_SUPPRESS)
    assert all(text.startswith('Form cannot be registered: ') and not any(key in text for key in NAMED_SUPPRESS)
               for text in texts(result))


def test_ledger_init_also_covers_refused_forms_and_round_trips_its_toml(tmp_path):
    write(tmp_path, 'forms.py', FORMS)
    for text in ('tab\there "quoted" \\ back', 'delete\x7f and \x01', '中文：键'):
        assert tomllib.loads('key = ' + ledger._quote(text))['key'] == text
    report = init(tmp_path)
    assert report[0].startswith('FlowGuard fallback ledger created: .flowguard/ledger.toml, 16 legacy entries, 16 handlers (13 forms cannot be newly registered)')
    data = tomllib.loads((tmp_path / ledger.LEDGER).read_text(encoding='utf-8'))
    assert len(data) == 16 and all(value['rule'] == ledger.LEGACY_RULE for value in data.values())
    assert json.loads((tmp_path / '.flowguard/cache' / ledger.INIT_RECORD).read_text(encoding='utf-8'))['legacy'] == {
        key: 1 for key in data}
    assert evaluate(tmp_path).red == []           # Outside Git the init record verifies the legacy entries.
    with pytest.raises(ValueError, match='already exists'):
        init(tmp_path)


def test_a_legacy_entry_can_shrink_but_never_grow(shop):
    (shop / '.flowguard/cache' / ledger.INIT_RECORD).unlink()  # Only the first ledger commit vouches for legacy entries.
    baseline = head(shop)
    assert evaluate(shop, baseline).red == []
    original = (shop / ledger.LEDGER).read_text(encoding='utf-8')
    # A second catch-all in the legacy function cannot be hidden by raising the legacy count.
    write(shop, 'src/shop/stock.py', LEGACY_CODE.rstrip() + '\n    try:\n        return values[key.lower()]\n'
          '    except Exception:\n        return None\n')
    assert texts(evaluate(shop, baseline))[0].startswith('Form cannot be registered: src/shop/stock.py:5,9 except Exception')
    write(shop, ledger.LEDGER, original.replace('count = 1', 'count = 2'))
    assert texts(evaluate(shop, baseline))[0].startswith(
        'Only ledger init may record legacy entries: "src/shop/stock.py:old_reader:Exception" claims 2 legacy handlers; the first commit of .flowguard/ledger.toml (' + baseline[:12] + ') records 1')
    # A new function cannot borrow the legacy marker either.
    write(shop, 'src/shop/stock.py', LEGACY_CODE + SWALLOW)
    write(shop, ledger.LEDGER, original + entry('src/shop/stock.py:swallow:Exception', reason=ledger.LEGACY_REASON,
                                               rule=ledger.LEGACY_RULE))
    assert texts(evaluate(shop, baseline))[0].startswith('Only ledger init may record legacy entries: "src/shop/stock.py:swallow:Exception"')
    # Fixing the legacy handler shrinks the ledger: the stale entry is red until it is removed.
    write(shop, 'src/shop/stock.py', 'def old_reader(values, key):\n    return values.get(key)\n')
    write(shop, ledger.LEDGER, original)
    assert texts(evaluate(shop, baseline)) == [
        'Code disappeared: ledger entry "src/shop/stock.py:old_reader:Exception" records 1 handler, but none remain in the code']
    write(shop, ledger.LEDGER, ledger.HEADER)
    assert evaluate(shop, baseline).red == []



OFFER = ('Question 1: may FlowGuard catch every error at its own session finish?\n'
         'A. Yes, only there: its error is one red line after pytest\'s summary.\n'
         'B. No: fix each route as it is found.\n')
FINISH = '''
def finish_verified(session):
    try:
        session.verdict()
    except Exception as error:
        session.report(error)
'''


def test_only_the_broad_handler_the_owner_picked_can_be_listed_and_only_with_his_pick(tmp_path):
    # R106, option 1A: FlowGuard's own session finish may catch Exception; the ledger refused every such form before.
    from flowguard.map.requests import store_choice
    write(tmp_path, 'flowguard/intent/plugin.py', FINISH)
    write(tmp_path, 'AGENTS.md', RULE + '\n')
    git(tmp_path, 'init', '-q')
    store_choice(tmp_path, 'A'.encode(), OFFER.encode(), ["A. Yes, only there: its error is one red line after pytest's summary."],
                 identifier='R106')
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'the owner picked A')
    key = 'flowguard/intent/plugin.py:finish_verified:Exception'
    picked = dict(file='.flowguard/requests/offers/R106.md', text="its error is one red line after pytest's summary.")
    reason = "FlowGuard's own error at the session finish is one red line after pytest's summary, and the run fails"
    write(tmp_path, ledger.LEDGER, ledger.HEADER + entry(key, reason=reason, rule=picked))
    assert evaluate(tmp_path).red == []
    # Words of the option they did not pick, a rule of another file, or the same form anywhere else stay refused.
    for rule, why in [(dict(picked, text='fix each route as it is found.'), 'is in the options R106 offered, not in one the owner picked'),
                      (dict(file='AGENTS.md', text=RULE), 'its rule must quote the options R106 offered (.flowguard/requests/offers/R106.md)')]:
        write(tmp_path, ledger.LEDGER, ledger.HEADER + entry(key, reason=reason, rule=rule))
        found = texts(evaluate(tmp_path))
        assert len(found) == 1 and found[0].startswith('Form cannot be registered: flowguard/intent/plugin.py:5 except Exception')
        assert '; the owner allowed this handler (OWNER_ALLOWED), but ' in found[0] and why in found[0], found
    write(tmp_path, 'flowguard/intent/plugin.py', FINISH.replace('finish_verified', 'report'))
    write(tmp_path, ledger.LEDGER, ledger.HEADER + entry(key.replace('finish_verified', 'report'), reason=reason, rule=picked))
    found = texts(evaluate(tmp_path))
    assert len(found) == 1 and found[0].endswith('hides unrelated programming errors together; a ledger entry cannot clear this failure')


def test_without_a_baseline_or_init_record_legacy_entries_stay_unverified(tmp_path):
    write(tmp_path, 'app.py', LEGACY_CODE)
    init(tmp_path)
    (tmp_path / '.flowguard/cache' / ledger.INIT_RECORD).unlink()
    result = evaluate(tmp_path)
    assert result.red == [] and result.grey == ['1 legacy entry is unverified: .flowguard/ledger.toml has no commit and .flowguard/cache/ledger-init.json is missing']


def test_deleting_the_ledger_is_red_while_the_baseline_commit_still_has_it(shop):
    (shop / ledger.LEDGER).unlink()
    result = evaluate(shop, head(shop))
    assert not result.present and texts(result) == [
        'Fallback ledger .flowguard/ledger.toml existed at the baseline but is now missing: deleting the ledger cannot clear a fallback failure']
    # Commits keep a task's baseline, so the step names the command that starts the next task there.
    assert result.red[0].fix[0].endswith('if the ledger is intentionally retired, commit its removal and start a new task with python -m flowguard new-task')
    git(shop, 'commit', '-qam', 'stop using the ledger')
    assert evaluate(shop, head(shop)).red == []           # Once the deletion is the baseline, nothing is checked.


def test_missing_ledger_reports_the_failed_baseline_read_without_claiming_deletion(shop, monkeypatch, capsys):
    from flowguard.intent import cli
    from flowguard.map.common import MapError

    baseline = head(shop)
    (shop / ledger.LEDGER).unlink()

    def unreadable(root, revision, relative):
        assert root == shop and revision == baseline and relative == ledger.LEDGER
        raise MapError('Git could not open the baseline tree')

    monkeypatch.setattr(ledger, 'git_blob', unreadable)
    cfg = load_config(shop)
    result = ledger.absent(cfg, baseline)
    expected = f'Cannot read baseline commit {baseline[:12]}: Git could not open the baseline tree'
    assert not result.present and not result.red and result.grey == [expected]
    capsys.readouterr()
    assert cli.main(['--root', str(shop), 'ledger', 'check']) == 0
    assert 'not checked: ' + expected in capsys.readouterr().out
    assert cli.main(['--root', str(shop), 'check', '--static']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any('not compared: ' in line and 'Git could not open the baseline tree' in line for line in lines), lines
    assert not any(line.startswith('red:') for line in lines), lines


def test_missing_task_baseline_does_not_invalidate_the_first_committed_ledger(shop):
    missing = 'f' * 40
    assert evaluate(shop, missing).red == []              # The first committed ledger vouches for the legacy entry.
    (shop / '.flowguard/cache' / ledger.INIT_RECORD).unlink()
    result = evaluate(shop, missing)
    assert result.red == [] and result.grey == []
    note, = result.notes
    assert note.startswith('Cannot read baseline commit ffffffffffff: ')


OWN_LIST = '''
import ast

NON_RAISING_HANDLERS = {
    "app/cli.py:main:ValueError": ("exit-codes", "the command boundary prints the message and exits 2"),
}


def test_handlers():
    found = [node for node in ast.walk(ast.parse("")) if isinstance(node, ast.ExceptHandler)]
    assert found == []
'''


def test_ledger_init_refuses_when_the_project_keeps_its_own_handler_list(tmp_path):
    write(tmp_path, 'tests/test_my_handlers.py', OWN_LIST)
    with pytest.raises(ValueError, match=r'already keeps its own handler list in tests/test_my_handlers.py.*Choose one'):
        init(tmp_path)
    assert not (tmp_path / ledger.LEDGER).exists()
    # Neither the key strings alone nor an AST handler scan alone is such a list.
    write(tmp_path, 'tests/test_my_handlers.py', OWN_LIST.replace('ast.ExceptHandler', 'ast.Try'))
    write(tmp_path, 'tests/test_scan.py', 'import ast\nKINDS = (ast.ExceptHandler,)\nNAMES = {"f:suppress(OSError)": 1}\n')
    assert init(tmp_path)[0].startswith('FlowGuard fallback ledger created')


MAP_LIST = '''
from contextlib import closing
from pathlib import Path
from flowguard.structure import build

ALLOWED = {"app.py:lookup:KeyError": 1}

def test_allowed():
    with closing(build(Path(__file__).parents[1])) as graph:
        keys = [f"{r['file']}:{r['node'].split(':')[-1]}:{r['type']}"
                for r in graph.handlers() if r["non_raising"]]
    assert {key: keys.count(key) for key in keys} == ALLOWED
'''

MAP_LIST_WITH_REASONS = '''
from contextlib import closing
from pathlib import Path

ALLOWED = {"app.py:lookup:KeyError": (1, "missing keys return None unless strict")}

def inventory():
    from flowguard.structure import build as scan
    found = {}
    with closing(scan(Path(__file__).parents[1])) as source:
        for row in source.handlers():
            if row["non_raising"]:
                key = f"{row['file']}:{row['node'].partition(':')[2]}:{row['type']}"
                found[key] = found.get(key, 0) + 1
    return found

def test_counts():
    actual = inventory()
    expected = {key: count for key, (count, reason) in ALLOWED.items()}
    assert actual == expected
'''


@pytest.mark.parametrize('policy', [MAP_LIST, MAP_LIST_WITH_REASONS], ids=['direct', 'helper'])
def test_ledger_init_leaves_an_existing_map_handler_inventory_alone(tmp_path, policy):
    write(tmp_path, 'app.py', LOOKUP)
    write(tmp_path, 'tests/test_policy.py', policy)
    started = cli(tmp_path, 'ledger', 'init')
    assert started.returncode == 2, started.stdout + started.stderr
    assert 'already keeps its own handler list in tests/test_policy.py' in started.stderr
    assert not (tmp_path / ledger.LEDGER).exists()
    assert not (load_config(tmp_path).cache / ledger.INIT_RECORD).exists()
    assert (tmp_path / 'tests/test_policy.py').read_text(encoding='utf-8') == policy


@pytest.mark.parametrize('policy', [
    MAP_LIST.split('def test_allowed')[0],
    MAP_LIST.replace('{"app.py:lookup:KeyError": 1}', '{}'),
    MAP_LIST.replace('from flowguard.structure import build', 'from events import build'),
    MAP_LIST.replace('graph.handlers()', 'events.handlers()'),
    MAP_LIST.replace('        keys =', '        graph = events\n        keys ='),
    MAP_LIST.replace('if r["non_raising"]', 'if r["file"]'),
    MAP_LIST.replace('''f"{r['file']}:{r['node'].split(':')[-1]}:{r['type']}"''', '"app.py:lookup:KeyError"'),
    MAP_LIST_WITH_REASONS.replace('found[key] = found.get(key, 0) + 1', 'found["app.py:lookup:KeyError"] = row["line"] + 1'),
    MAP_LIST_WITH_REASONS.replace('found[key] =', 'key = "app.py:lookup:KeyError"\n                found[key] ='),
    MAP_LIST.replace('keys.count(key) for key in keys', 'keys.count("unknown") for key in ALLOWED'),
    MAP_LIST.replace(' == ALLOWED', ' == {}'),
    MAP_LIST.replace('{key: keys.count(key) for key in keys} == ALLOWED', 'set(keys) == set(ALLOWED)'),
], ids=['list-only', 'no-list', 'unrelated-builder', 'unrelated-handlers', 'reassigned', 'other-rows',
        'total-only', 'different-metric', 'constant-key', 'different-count', 'unused-list', 'keys-only'])
def test_ledger_init_requires_a_map_scan_and_count_check_against_the_list(tmp_path, policy):
    write(tmp_path, 'app.py', LOOKUP)
    write(tmp_path, 'tests/test_policy.py', policy)
    init(tmp_path)
    assert tomllib.loads((tmp_path / ledger.LEDGER).read_text(encoding='utf-8'))['app.py:lookup:KeyError']['count'] == 1
    assert json.loads((load_config(tmp_path).cache / ledger.INIT_RECORD).read_text(encoding='utf-8')) == {
        'legacy': {'app.py:lookup:KeyError': 1}}


TUPLE_POLICY = '''
import ast
from collections import Counter
from pathlib import Path

ALLOWED = {("app.py", "lookup", "KeyError"): (1, "missing key")}

def counts():
    tree = ast.parse(Path("src/app.py").read_text())
    return [("app.py", fn.name, h.type.id) for fn in tree.body for node in ast.walk(fn)
            if isinstance(node, ast.Try) for h in node.handlers]

def problems(rows, allowed):
    found = Counter(rows)
    expected = Counter({key: count for key, (count, reason) in allowed.items()})
    return [key for key in found.keys() | expected.keys() if found[key] != expected[key]]

def test_allowed():
    assert problems(counts(), ALLOWED) == []
'''

SHARED_POLICY = '''
from collections import Counter, namedtuple

Entry = namedtuple("Entry", ("reason", "count"))

ALLOWED = {"src/app.py:lookup:KeyError": Entry("missing key", count=1)}

def key(row):
    return f"{row['file']}:{row['node'].partition(':')[2]}:{row['type']}"

def rows(graph):
    return [r for r in graph.handlers() if r["non_raising"]]

def counts(graph):
    return dict(Counter(key(r) for r in rows(graph)))
'''

SHARED_TEST = '''
from contextlib import closing
from pathlib import Path
from flowguard.structure import build
from tests.policy import ALLOWED, counts

def inventory():
    with closing(build(Path(__file__).parents[1])) as graph:
        return counts(graph)

def test_allowed():
    found = inventory()
    assert found == {key: entry.count for key, entry in ALLOWED.items()}
'''


@pytest.mark.parametrize('policy,test,overlap', [
    (TUPLE_POLICY, '', True),
    (SHARED_POLICY, SHARED_TEST, True),
    (TUPLE_POLICY.replace('found = Counter(rows)', 'found = Counter(allowed.keys())'), '', False),
    (SHARED_POLICY.replace('Counter(key(r) for r in rows(graph))', 'Counter(ALLOWED.keys())'), SHARED_TEST, False),
    (TUPLE_POLICY.replace('isinstance(node, ast.Try)', 'isinstance(node, Event)').replace('node.handlers]', 'node.handlers()]'), '', False),
], ids=['tuple', 'imported', 'ignores-rows', 'ignores-map', 'unrelated-method'])
def test_ledger_init_only_blocks_a_counter_using_the_scanned_rows(tmp_path, policy, test, overlap):
    write(tmp_path, 'src/app.py', LOOKUP)
    write(tmp_path, 'tests/__init__.py', '')
    file = 'tests/policy.py' if test else 'tests/test_policy.py'
    write(tmp_path, file, policy)
    if test:
        write(tmp_path, 'tests/test_policy.py', test)
    if not overlap:
        init(tmp_path)
        assert list(tomllib.loads((tmp_path / ledger.LEDGER).read_text(encoding='utf-8'))) == ['src/app.py:lookup:KeyError']
        return
    # Some handlers can fall outside the native list. Do not claim identical scope.
    write(tmp_path, 'tests/support.py', SWALLOW)
    with pytest.raises(ValueError, match=file) as exc:
        init(tmp_path)
    assert 'scope' in str(exc.value)
    assert not (tmp_path / ledger.LEDGER).exists()
    assert not (load_config(tmp_path).cache / ledger.INIT_RECORD).exists()


def test_ledger_init_keeps_a_separate_scope_independent(tmp_path):
    write(tmp_path, 'app.py', LOOKUP)
    write(tmp_path, 'other.py', LOOKUP)
    write(tmp_path, 'tests/test_policy.py', MAP_LIST.replace('if r["non_raising"]', 'if r["non_raising"] and r["file"] == "app.py"'))
    write(tmp_path, 'pyproject.toml', '[tool.flowguard.ledger]\npaths = ["other.py"]\n')
    init(tmp_path)
    assert list(tomllib.loads((tmp_path / ledger.LEDGER).read_text(encoding='utf-8'))) == ['other.py:lookup:KeyError']


def test_the_scan_scope_is_every_mapped_file_unless_configured(tmp_path):
    write(tmp_path, 'app.py', LOOKUP)
    write(tmp_path, 'scripts/tool.py', LOOKUP)
    write(tmp_path, 'tests/test_app.py', LOOKUP)
    write(tmp_path, 'tests/fixtures/sample.py', LOOKUP)
    write(tmp_path, ledger.LEDGER, ledger.HEADER)
    files = lambda: sorted(text.removeprefix('New unregistered fallback: ').split()[0].split(':')[0] for text in texts(evaluate(tmp_path)))
    assert files() == ['app.py', 'scripts/tool.py', 'tests/fixtures/sample.py', 'tests/test_app.py']
    write(tmp_path, 'pyproject.toml', '[tool.flowguard.ledger]\npaths = ["app.py", "tests"]\nexclude = ["tests/fixtures/**"]\n')
    assert files() == ['app.py', 'tests/test_app.py']
    write(tmp_path, ledger.LEDGER, ledger.HEADER + entry('scripts/tool.py:lookup:KeyError'))
    write(tmp_path, 'AGENTS.md', RULE + '\n')
    assert 'File for fallback ledger entry "scripts/tool.py:lookup:KeyError" is outside the ledger scan scope' in texts(evaluate(tmp_path))
    write(tmp_path, 'pyproject.toml', '[tool.flowguard.ledger]\nfiles = ["app.py"]\n')
    with pytest.raises(ValueError, match=r'\[tool.flowguard.ledger\] takes only paths and exclude'):
        load_config(tmp_path)


def test_an_unreadable_source_is_not_checked_rather_than_read_as_empty(tmp_path):
    write(tmp_path, 'app.py', LOOKUP)
    write(tmp_path, '_tmp_x.py', 'def broken(:\n')
    write(tmp_path, ledger.LEDGER, ledger.HEADER + entry('app.py:lookup:KeyError') + entry('_tmp_x.py:broken:KeyError'))
    write(tmp_path, 'AGENTS.md', RULE + '\n')
    result = evaluate(tmp_path)
    assert result.red == []
    assert len(result.grey) == 1 and result.grey[0].startswith('_tmp_x.py:broken:KeyError is unverified: source parse failed')


def test_unreadable_file_step_names_reader(tmp_path):
    write(tmp_path, 'app/broken.py', 'def broken(:\n')
    write(tmp_path, ledger.LEDGER, '')
    result = evaluate(tmp_path)
    [line] = ledger.extra_lines(result)
    assert line.step == ('FlowGuard could not read this file\'s handlers: review its exceptional paths by reading the code')
    assert line.places[0] == 'app/broken.py'
    assert any('source parse failed' in reason for reason in line.detail), line.detail
    assert 'source parse failed' not in line.text


def test_ledger_impact_folds_into_loosened():
    first, second = 'app.py:read:OSError', 'app.py:read:ValueError'
    same = f'{first} handler body changed since task start. The reason changed too.'
    different = f'{second} handler body changed since task start. Its reason is unchanged.'
    result = ledger.Result(present=True, loosened=[ledger.LedgerChange(first, 'entry changed')],
                           impacts=[ledger.Finding(same, file='app.py', key=first),
                                    ledger.Finding(different, file='app.py', key=second)])
    loosened, impact = ledger.extra_lines(result)
    assert loosened.kind == 'loosened' and loosened.detail == (same,)
    assert impact.kind == 'impact' and impact.text == f'ledger: {different}'
    assert ledger.lines(result) == [f'impact: {same}', f'impact: {different}']


def test_other_languages_supply_rows_through_the_same_fields(tmp_path):
    """A foreign reader's handler rows get the same key and their language; no Python-only refusal applies.
    A JS/TS row names its enclosing named function, so an anonymous callback's line never enters the key."""
    class Rows:
        def reset_query_coverage(self):
            pass

        def handlers(self):
            return [dict(node='typescript/src/employee.service.ts:<anonymous@2178>', file='src/employee.service.ts',
                         line=2180, kind='catch', type='any', function='syncEmployee', non_raising=True, ends='log'),
                    dict(node='typescript/src/employee.service.ts:forward', file='src/employee.service.ts', line=9,
                         kind='catch', type='any', function='forward', non_raising=False, ends='handed')]

        def python_calls(self):
            return []

        def query_coverage(self):
            return dict(queried=['handlers'], complete=True, issues=[])

    found, unread = ledger.fallbacks(load_config(tmp_path), Rows())
    assert found == {'src/employee.service.ts:syncEmployee:any': [ledger.Fallback(
        'src/employee.service.ts:syncEmployee:any', 'src/employee.service.ts', 'syncEmployee', 'any', 2180, 'catch',
        'typescript', '', 'log', node='typescript/src/employee.service.ts:<anonymous@2178>')]} and unread == {}


@pytest.mark.parametrize('extension', ['ts', 'js'])
def test_member_catches_refuse_a_committed_old_group_until_upgraded(tmp_path, extension):
    source = """
        export function ordinary() { try { work(); } catch (error) { return 0; } }
        export const service = {
          remove: async () => { try { work(); } catch (error) { return 0; } },
          archive: async function () { try { work(); } catch (error) { return 0; } },
          async rename() { try { work(); } catch (error) { return 0; } },
        };
        export const team = {
          remove: () => { try { work(); } catch (error) { return 0; } },
        };
        try { work(); } catch (error) { log(error); }
    """
    file = f'src/service.{extension}'
    write(tmp_path, file, textwrap.dedent(source).lstrip())
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    git(tmp_path, 'init', '-q')
    original = ledger.HEADER
    for function, count in (('<module>', 4), ('ordinary', 1), ('rename', 1)):
        original += '\n' + '\n'.join(ledger._entry_lines(f'{file}:{function}:any', count, reason=ledger.LEGACY_REASON,
                                                       rule=ledger.LEGACY_RULE)) + '\n'
        if function == '<module>':
            original += 'reviewed = "a temporary service failure is displayed as an empty result"\n'
    write(tmp_path, ledger.LEDGER, original)
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', '5.x ledger')
    with closing(build(tmp_path, workers=1)) as graph:
        found, unread = ledger.fallbacks(load_config(tmp_path), graph)
    fields = ('service.remove', 'service.archive', 'team.remove')
    assert set(found) == {f'{file}:{name}:any' for name in ('<module>', 'ordinary', 'rename', *fields)} and not unread, found
    result = evaluate(tmp_path, baseline=head(tmp_path))
    prior = f'{file}:<module>:any'
    assert result.sections == [prior] and not result.red, result
    [refusal] = [line for line in ledger.lines(result) if line.startswith('red:')]
    assert all(term in refusal for term in (prior, '5.x', '7.x', 'ledger check'))
    assert 'reviewed =' not in refusal and '1 red' in ledger.summary(result)
    if extension == 'ts':
        sentinel(tmp_path)
        # The saved static slot is visible only when newer than the last complete pytest run.
        for report in (cli(tmp_path, 'ledger', 'check'), pytest_run(tmp_path), cli(tmp_path, 'check', '--static')):
            assert report.returncode == 1, report.stdout + report.stderr
            assert all(term in report.stdout for term in (prior, '5.x', '7.x', 'ledger check')), report.stdout
    assert original == (tmp_path / ledger.LEDGER).read_text(encoding='utf-8')
    assert evaluate(tmp_path, baseline=head(tmp_path)).sections == [prior]
    for bad_count in ('3', '5', '"bad"'):
        write(tmp_path, ledger.LEDGER, original.replace('count = 4', f'count = {bad_count}'))
        invalid = evaluate(tmp_path, baseline=head(tmp_path))
        assert not invalid.sections and invalid.red, invalid
    migrated = ledger.HEADER
    for function in ('<module>', 'ordinary', 'rename', *fields):
        migrated += '\n' + '\n'.join(ledger._entry_lines(f'{file}:{function}:any', 1, reason=ledger.LEGACY_REASON,
                                                       rule=ledger.LEGACY_RULE)) + '\n'
    write(tmp_path, ledger.LEDGER, migrated)
    current = evaluate(tmp_path, baseline=head(tmp_path))
    assert not current.red and not current.sections
    if extension == 'ts':
        git(tmp_path, 'add', ledger.LEDGER)
        git(tmp_path, 'commit', '-qm', 'review the split member entries')
        brief = cli(tmp_path, 'new-task')
        assert brief.returncode == 0, brief.stdout + brief.stderr
        assert '1 ledger red' in brief.stdout and 'current ledger recheck: 0 red' in brief.stdout, brief.stdout
    write(tmp_path, ledger.LEDGER, migrated.replace(f'["{file}:<module>:any"]\ncount = 1',
                                                    f'["{file}:<module>:any"]\ncount = 4'))
    assert any('Only ledger init may record legacy entries' in line for line in texts(evaluate(tmp_path, baseline=head(tmp_path))))


def test_member_keys_keep_containing_function_and_class_scope(tmp_path):
    write(tmp_path, 'src/shapes.ts', """
        export function make() {
          const svc = { go: async () => { try { work(); } catch (error) { return 0; } } };
          class Inner { go = () => { try { work(); } catch (error) { return 0; } } }
          return [svc, Inner];
        }
        export class Panel {
          handle = () => Promise.resolve().then(() => { try { work(); } catch (error) { return 0; } });
          open() { try { work(); } catch (error) { return 0; } }
        }
        const flags = { go() { try { work(); } catch (error) { return 0; } } };
        const formats = { go() { try { work(); } catch (error) { return 0; } } };
        let mutable = { run: () => { try { work(); } catch (error) { return 0; } } };
        const nested = { wrapped: { run: () => { try { work(); } catch (error) { return 0; } } } };
        export default { run: () => { try { work(); } catch (error) { return 0; } } };
    """)
    with closing(build(tmp_path, workers=1)) as graph:
        found, unread = ledger.fallbacks(load_config(tmp_path), graph)
    assert {key.split(':')[1]: len(items) for key, items in found.items()} == {
        'make.svc.go': 1, 'make.Inner.go': 1, 'Panel.handle': 1, 'Panel.open': 1, 'go': 2, '<module>': 3,
    }, found
    assert not unread, unread


def test_named_property_functions_keep_their_earlier_legacy_reference(tmp_path):
    source = '''
        export const service = {
          load: function* legacyName() { try { yield item(); } catch (error) { return 0; } },
        };
        export class Panel {
          handle = function original() { try { work(); } catch (error) { return 0; } };
        }
    '''
    file = 'src/functions.js'
    write(tmp_path, file, textwrap.dedent(source).lstrip())
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    git(tmp_path, 'init', '-q')
    recorded = ledger.HEADER
    for function in ('legacyName', 'Panel.original'):
        recorded += '\n' + '\n'.join(ledger._entry_lines(f'{file}:{function}:any', 1, reason=ledger.LEGACY_REASON,
                                                       rule=ledger.LEGACY_RULE)) + '\n'
    write(tmp_path, ledger.LEDGER, recorded)
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', '5.x ledger')
    result = evaluate(tmp_path, baseline=head(tmp_path))
    assert set(result.sections) == {f'{file}:legacyName:any', f'{file}:Panel.original:any'}, result
    assert not result.red and '2 red' in ledger.summary(result)
    write(tmp_path, ledger.LEDGER, recorded.replace('legacyName', 'service.load').replace('Panel.original', 'Panel.handle'))
    assert not evaluate(tmp_path, baseline=head(tmp_path)).red


@pytest.mark.parametrize('extension', ['ts', 'tsx'])
def test_typescript_partial_grammar_names_location_and_ledger_keeps_handlers(tmp_path, extension):
    examples = {
        'partial1': ('  f<typeof import("m")>();', 'ERROR at 2:23'),
        'partial2': ("const m = await importOriginal<typeof import('./x')>();", 'ERROR at 1:52'),
        'partial3': ("export type { A, B }\nfrom './types';", "MISSING ';' at 2:5"),
        'partial4': ('const r = await client.tag<unknown>`select ${x}`;', "MISSING '!' at 1:36"),
        'partial5': ('interface Box<in out T> { value: T }', 'ERROR at 1:18'),
        'invalid': ('const x = ;', 'ERROR at 1:9'),
    }
    for name, (source, _) in examples.items():
        if name == 'partial1':
            source = 'export function read() { try {\n' + source + '\n} catch (error) { return 0; } }'
        write(tmp_path, f'src/{name}.{extension}', source + '\n')
    controls = ('type T = typeof import("m"); f<T>();', "export type { A, B } from './types';",
                'const r = await client.tag`select ${x}`;')
    for number, source in enumerate(controls, start=1):
        write(tmp_path, f'src/control{number}.{extension}', source + '\n')
    git(tmp_path, 'init', '-q')
    init(tmp_path)
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'partial grammar inputs')
    result = evaluate(tmp_path, baseline=head(tmp_path))
    assert result.entries == result.fallbacks == 1 and not result.red, result
    for name, (_, reason) in examples.items():
        prefix = f'src/{name}.{extension} is unverified: '
        assert any(line.startswith(prefix) and reason in line and 'tree-sitter-typescript 0.23.2' in line
                   for line in result.grey), result.grey
    assert len(result.grey) == len(examples) and not any('control' in line for line in result.grey), result.grey


def test_a_typescript_catch_that_ends_quietly_is_red_and_one_that_hands_the_error_on_is_not(tmp_path):
    write(tmp_path, 'web/read.ts', 'function read(){ try { work(); } catch (error) { return 0; } }\n')
    write(tmp_path, 'web/route.ts', 'function route(req, res, next){ try { work(); } catch (err) { next(err); } }\n'
          'function load(){ return new Promise((resolve, reject) => { try { work(); } catch (e) { reject(e); } }); }\n'
          'function again(){ try { work(); } catch (e) { throw e; } }\n')
    write(tmp_path, ledger.LEDGER, ledger.HEADER)
    result = evaluate(tmp_path)
    assert result.grey == []
    reds = [finding for finding in result.red if 'web/' in finding.text]
    assert len(reds) == 1 and 'web/read.ts:1' in reds[0].text
    assert any('web/read.ts:read:any' in line for line in reds[0].fix)
    add_entry(tmp_path, entry('web/read.ts:read:any', reason='a failed optional read shows zero and the page '
                              'explains that the value could not be loaded'))
    write(tmp_path, 'AGENTS.md', '# Rules\n\n' + RULE + '\n')
    assert evaluate(tmp_path).red == []


# ---- ordinary pytest and the CLI --------------------------------------------------------------------------


def shown(result):
    """A console that cannot encode the text (Windows cp1252) gets the supported escaped display; read it back."""
    result.stdout, result.stderr = display_text(result.stdout), display_text(result.stderr)
    return result


def pytest_run(root, *arguments):
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))'
    return shown(subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '-q', '-p', 'flowguard.intent.plugin', *arguments],
                                cwd=root, capture_output=True, text=True, timeout=120))


def cli(root, *arguments):
    bootstrap = 'import sys; sys.path.insert(0,sys.argv.pop(1)); from flowguard.__main__ import main; raise SystemExit(main(sys.argv[1:]))'
    return shown(subprocess.run([sys.executable, '-c', bootstrap, SOURCE, '--root', str(root), *arguments],
                                cwd=root, capture_output=True, text=True, timeout=120))


def sentinel(root):
    write(root, 'tests/test_flowguard_intent.py', 'def test_flowguard_intent(request):\n'
          '    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n')


def attempt(root):
    import sqlite3
    with closing(sqlite3.connect(root / '.flowguard/cache/task.sqlite')) as connection:
        return json.loads(connection.execute("SELECT v FROM meta WHERE k='intent_attempt'").fetchone()[0])


def test_ordinary_pytest_fails_on_a_new_fallback_and_prints_the_entry_to_copy(shop):
    sentinel(shop)
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'sentinel')
    passed = pytest_run(shop)
    assert passed.returncode == 0 and '2 passed' in passed.stdout, passed.stdout + passed.stderr
    append(shop, LOOKUP)
    failed = pytest_run(shop)
    output = failed.stdout + failed.stderr
    assert failed.returncode == 1, output
    assert 'FAILED tests/test_flowguard_intent.py::test_flowguard_intent' in output and '1 failed, 1 passed' in output
    assert ('red: ledger: New unregistered fallback: stock.py:12 except KeyError can end without raising '
            '-> python -m flowguard ledger check prints what to change') in output.splitlines(), output
    # The entry to copy is the red's detail: show --last prints it under the line, as ledger check does.
    shown_last = last(shop)
    block = shown_last[shown_last.index('    to retain this handler, in .flowguard/ledger.toml add:'):]
    assert block.splitlines()[1:5] == ['    ["src/shop/stock.py:lookup:KeyError"]', '    count = 1',
                                      '    reason = ' + ledger._quote(ledger.PLACEHOLDER_REASON),
                                      '    rule = { file = "file containing the written rule", text = "an exact sentence that must occur in that file" }']
    assert 'old_reader' not in output                       # The legacy entry is not reported.
    assert attempt(shop)['sentinel'] == 'ok'                # The intent collection itself stayed complete.
    # The plugin route also fails a run that does not collect the sentinel.
    partial = pytest_run(shop, 'tests/test_stock.py')
    assert partial.returncode == 1 and 'red: ledger: New unregistered fallback' in partial.stdout, partial.stdout + partial.stderr
    add_entry(shop, entry('src/shop/stock.py:lookup:KeyError'))
    green = pytest_run(shop)
    assert green.returncode == 0 and '2 passed' in green.stdout and not re.search(r'^red: ', green.stdout, re.M), green.stdout + green.stderr
    (shop / ledger.LEDGER).unlink()                         # Deleting the ledger does not turn it off.
    deleted = pytest_run(shop)
    assert deleted.returncode == 1 and 'red: ledger: Fallback ledger ledger.toml existed at the baseline but is now missing' in deleted.stdout, \
        deleted.stdout + deleted.stderr


def test_ledger_check_and_check_list_the_differences_without_running_tests(shop):
    absent = cli(shop.parent, 'ledger', 'check')
    assert absent.returncode == 0 and 'no .flowguard/ledger.toml' in absent.stdout
    clean = cli(shop, 'ledger', 'check')
    assert clean.returncode == 0, clean.stdout + clean.stderr
    assert clean.stdout.splitlines() == ['FlowGuard fallback ledger: 1 entry (1 legacy), 1 code handler; 0 red, 0 unverified']
    append(shop, SWALLOW)
    red = cli(shop, 'ledger', 'check')
    assert red.returncode == 1 and 'red: Form cannot be registered: src/shop/stock.py:' in red.stdout, red.stdout + red.stderr
    checked = cli(shop, 'check')
    assert checked.returncode == 1 and 'red: ledger: Form cannot be registered: stock.py:12 except Exception' in checked.stdout, \
        checked.stdout + checked.stderr
    again = cli(shop, 'ledger', 'init')
    assert again.returncode == 2 and 'already exists' in again.stderr
    (shop / ledger.LEDGER).unlink()
    deleted = cli(shop, 'ledger', 'check')
    assert deleted.returncode == 1 and 'is now missing' in deleted.stdout, deleted.stdout + deleted.stderr


def test_check_base_compares_the_ledger_with_the_named_commit_in_a_project_without_rules(shop):
    """check --base X without intent rules reads the ledger against X, like check --static --base X, not against the
    task baseline: a ledger deleted after X stays red."""
    (shop / ledger.LEDGER).unlink()
    git(shop, 'commit', '-qam', 'stop using the ledger')
    cli(shop, 'new-task')                                   # the task baseline is the commit without a ledger
    assert cli(shop, 'check').returncode == 0
    for command in (('check', '--base', 'HEAD~1'), ('check', '--static', '--base', 'HEAD~1')):
        run = cli(shop, *command)
        assert run.returncode == 1 and 'is now missing' in run.stdout, (command, run.stdout + run.stderr)
        title, *findings = run.stdout.splitlines()
        note = '' if '--static' in command else 'no project tests run; '
        assert re.fullmatch(rf'FlowGuard \d+\.\d+ \(since --base HEAD~1\): 1 red; {note}\d+\.\d s', title), run.stdout
        assert findings == [
            'red: ledger: Fallback ledger ledger.toml existed at the baseline but is now missing: '
            'deleting the ledger cannot clear a fallback failure -> python -m flowguard ledger check prints what to change',
        ], run.stdout


def test_ledger_init_says_when_pytest_does_not_load_the_plugin(tmp_path):
    write(tmp_path, 'app.py', LOOKUP)
    started = cli(tmp_path, 'ledger', 'init')
    assert started.returncode == 0, started.stdout + started.stderr
    assert started.stdout.splitlines()[-1].startswith('pytest does not load the FlowGuard plugin yet')
    write(tmp_path / 'other', 'app.py', LOOKUP)
    write(tmp_path / 'other', 'tests/conftest.py', 'pytest_plugins = ["flowguard.intent.plugin"]\n')
    started = cli(tmp_path / 'other', 'ledger', 'init')
    assert 'pytest does not load' not in started.stdout, started.stdout + started.stderr


def test_junit_xml_has_the_ledger_red_once_with_or_without_the_sentinel(shop, tmp_path):
    import xml.etree.ElementTree as ET

    def failed(path):
        suite = ET.parse(path).getroot().find('testsuite')
        return suite.get('failures'), sorted(case.get('classname') + '::' + case.get('name')
                                             for case in suite.iter('testcase') if case.find('failure') is not None)
    sentinel(shop)
    git(shop, 'add', '-A')
    git(shop, 'commit', '-qm', 'sentinel')
    append(shop, LOOKUP)
    whole = pytest_run(shop, f'--junitxml={tmp_path / "whole.xml"}')
    assert whole.returncode == 1 and 'red: ledger: New unregistered fallback' in whole.stdout, whole.stdout + whole.stderr
    # The sentinel test fails on the ledger: the session adds no second failure for the same red.
    assert failed(tmp_path / 'whole.xml') == ('1', ['tests.test_flowguard_intent::test_flowguard_intent'])
    partial = pytest_run(shop, 'tests/test_stock.py', f'--junitxml={tmp_path / "partial.xml"}')
    assert partial.returncode == 1 and 'red: ledger: New unregistered fallback' in partial.stdout, partial.stdout + partial.stderr
    assert failed(tmp_path / 'partial.xml') == ('1', ['flowguard::session'])


ENDINGS_TS = '''export function allowedRoles(code: string) {
  try { return readRoles(code); } catch (error) { return DEFAULTS[code] ?? []; }
}
export function syncAll(items: string[]) {
  for (const item of items) { try { sync(item); } catch { /* skip the item */ } }
}
export function notify(id: string) {
  try { send(id); } catch (error) { console.error('notify failed', id); this.logger.warn('again'); }
}
export function load(setError: (text: string) => void) {
  try { fetchAll(); } catch (error) { setError(String(error)); }
}
export function maybe(flag: boolean) {
  try { work(); } catch (error) { if (flag) { throw error; } }
}
let cached: string[] = [];
export function scopes() { try { cached = readScopes(); } catch { cached = defaultScopes(); } return cached; }
'''
ENDINGS_PY = '''def old_reader(values, key):
    try:
        return values[key]
    except KeyError:
        return None


def quiet(work, log):
    try:
        work()
    except ValueError:
        log.warning('work failed')


def nothing(work):
    try:
        work()
    except OSError:
        pass


def told(work, show):
    try:
        work()
    except LookupError as error:
        show(str(error))
'''


def test_full_legacy_inventory_keeps_each_production_key_and_its_live_endings(tmp_path):
    from flowguard.intent import cache

    write(tmp_path, 'web/roles.ts', ENDINGS_TS)
    write(tmp_path, 'src/stock.py', ENDINGS_PY + '''
def mixed(load, log, optional):
    if optional:
        try:
            return load()
        except Exception:
            return 0
    try:
        load()
    except Exception:
        log.error('load failed')
''')
    write(tmp_path, 'tests/example.test.ts', 'export function example() { try { run(); } catch { } }\n')
    write(tmp_path, 'docs/archive/old.py', ENDINGS_PY)
    git(tmp_path, 'init', '-q', '-b', 'main')
    init(tmp_path)
    explanation = 'The maintainer checked that the deliberately shorter display keeps its labels understandable.'
    reviewed(tmp_path, 'web/roles.ts:notify:any', explanation)
    cfg = load_config(tmp_path)

    with closing(build(tmp_path, workers=1)) as graph:
        cold = ledger.evaluate(cfg, graph, inventory=True, memo=False)
        warm = ledger.evaluate(cfg, graph, inventory=True)
        assert warm == cold == ledger.evaluate(cfg, graph, inventory=True)
        assert not cold.red and not cold.grey
        assert cold.legacy_inventory == ledger.legacy_inventory(cfg, graph)
        assert ledger.evaluate(cfg, graph).legacy_inventory == ()
        assert 'legacy_inventory' not in cache.map_memo(graph, 'ledger_evaluation')['result']

        inventory = {item.key: item for item in cold.legacy_inventory}
        assert len(inventory) == len(cold.legacy_inventory) == 11
        assert {item.ending for item in inventory.values()} == {'log', 'substitute', 'callback', 'empty', 'other'}
        assert [item.name for item in cold.legacy_inventory[:3]] == [
            'ledger:legacy:src/stock.py:mixed:Exception', 'ledger:legacy:src/stock.py:quiet:ValueError',
            'ledger:legacy:web/roles.ts:notify:any']
        mixed = inventory['src/stock.py:mixed:Exception']
        assert mixed.broad and mixed.count == 2 and mixed.locations == ('src/stock.py:32', 'src/stock.py:36')
        assert mixed.ending == 'log' and mixed.endings == ('substitute', 'log')
        callback = inventory['web/roles.ts:maybe:any']
        assert callback.ending == 'callback' and callback.endings == ('handed',) and callback.locations == ('web/roles.ts:14',)
        notice = inventory['web/roles.ts:notify:any']
        assert notice.reviewed == explanation and notice.reason == ledger.LEGACY_REASON
        assert ledger.legacy_inventory(cfg, graph, key=notice.key) == (notice,)
        assert ledger.legacy_inventory(cfg, graph, key='tests/example.test.ts:example:any') == ()
        assert cold.production_legacy == dict(total=10, broad=1, substitute=4, log=1, empty=2)


def test_legacy_inventory_keeps_uncertain_registrations_without_inventing_source_lines(tmp_path):
    write(tmp_path, 'bad.py', LEGACY_CODE)
    write(tmp_path, 'removed.py', LEGACY_CODE)
    write(tmp_path, 'added.py', 'def use(): return 2\n')
    git(tmp_path, 'init', '-q', '-b', 'main')
    init(tmp_path)
    explanation = 'The maintainer accepts the former importer behavior for missing historical input records.'
    bad_key = 'bad.py:old_reader:Exception'
    reviewed(tmp_path, bad_key, explanation)
    write(tmp_path, 'bad.py', 'def unreadable(\n')
    (tmp_path / 'removed.py').unlink()
    write(tmp_path, 'added.py', SWALLOW)
    cfg = load_config(tmp_path)

    with closing(build(tmp_path, workers=1)) as graph:
        evaluated = ledger.evaluate(cfg, graph, inventory=True)
        regular = ledger.evaluate(cfg, graph)
        assert evaluated.red == regular.red and evaluated.grey == regular.grey
        assert any('Ledger entry has no matching fallback' in message and 'removed.py' in message for message in texts(evaluated))
        assert any('Form cannot be registered' in message and 'added.py' in message for message in texts(evaluated))
        bad, removed = ledger.legacy_inventory(cfg, graph)
        assert evaluated.legacy_inventory == (bad, removed)
        assert bad.key == bad_key and bad.ending == removed.ending == 'unclear'
        assert bad.reviewed == explanation and removed.reviewed == ''
        assert not bad.locations and not removed.locations and not bad.endings and not removed.endings
        assert 'never closed' in bad.problem
        assert removed.problem == 'no current non-propagating handler matches this recorded key'
        assert ledger.legacy_inventory(cfg, graph, key=bad_key) == (bad,)
        assert evaluated.production_legacy == dict(total=1, broad=0, substitute=0, log=0, empty=0)
        assert ledger.open_legacy(cfg, graph, structured=True) == {}

        broken = ledger.path(cfg)
        broken.write_text('[bad\n', encoding='utf-8')
        with pytest.raises(ValueError, match='Cannot read fallback ledger'):
            ledger.legacy_inventory(cfg, graph, key=bad_key)
        assert ledger.evaluate(cfg, graph).red[0].text.startswith('Cannot read fallback ledger')


def test_check_all_lists_unreviewed_legacy_fallbacks_of_production_code_by_how_they_end(tmp_path):
    # Planning Tool 0.6.28 kept 232 legacy entries, all "旧账，未审", the permission read that falls back to the
    # code's default table among test-script catches, with nothing that told them apart.
    root = tmp_path / 'shop'
    write(root, 'web/roles.ts', ENDINGS_TS)
    write(root, 'src/shop/__init__.py', '')
    write(root, 'src/shop/stock.py', ENDINGS_PY)
    write(root, 'tests/roles.test.ts', "export function probe() { try { run(); } catch { } }\n")
    write(root, 'docs/archive/old.ts', "export function old() { try { run(); } catch { } }\n")
    write(root, 'AGENTS.md', '# Rules\n\n' + RULE + '\n')
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["src"]\n')
    git(root, 'init', '-q')
    cfg = load_config(root)
    with closing(build(root, workers=1)) as graph:
        ends = sorted((row['file'], row['line'], row['ends']) for row in graph.handlers() if row['file'] != 'docs/archive/old.ts')
        assert ends == [('src/shop/stock.py', 4, 'substitute'), ('src/shop/stock.py', 11, 'log'), ('src/shop/stock.py', 18, 'empty'),
                        ('src/shop/stock.py', 25, 'other'), ('tests/roles.test.ts', 1, 'empty'),
                        ('web/roles.ts', 2, 'substitute'), ('web/roles.ts', 5, 'empty'), ('web/roles.ts', 8, 'log'),
                        ('web/roles.ts', 11, 'other'), ('web/roles.ts', 14, 'handed'), ('web/roles.ts', 17, 'substitute')], ends
        ledger.init(cfg, graph)
    # A reviewed entry (a real reason and rule) is no longer legacy and is not listed.
    path = root / ledger.LEDGER
    text = path.read_text(encoding='utf-8')
    legacy = '\n'.join(ledger._entry_lines('src/shop/stock.py:quiet:ValueError', 1, reason=ledger.LEGACY_REASON, rule=ledger.LEGACY_RULE))
    assert legacy in text
    path.write_text(text.replace(legacy, entry('src/shop/stock.py:quiet:ValueError').strip()), encoding='utf-8')
    expected = [
        '6 legacy production handlers do not propagate errors (.flowguard/ledger.toml, rule = "legacy", unreviewed; grouped by handler body):',
        '   returns or substitutes another value: 3 handlers: src/shop/stock.py:4 old_reader, web/roles.ts:2 allowedRoles, web/roles.ts:17 scopes',
        '   only logs: 1 handler: web/roles.ts:8 notify',
        '   empty body: 2 handlers: src/shop/stock.py:18 nothing, web/roles.ts:5 syncAll',
        '   Next: review each handler. If callers need the error, let it raise or propagate; otherwise make reason explain what it does, why it may remain, and point rule to a written rule']
    with closing(build(root, workers=1)) as graph:
        assert ledger.open_legacy(cfg, graph) == expected
        groups = ledger.open_legacy(cfg, graph, structured=True)
    # check --all still presents these early review groups. The grouped static checklist uses the complete inventory.
    from flowguard.intent.cli import _legacy_lines, _owner_findings
    legacy = lambda found: [line for line in found.lines if line.name.startswith('ledger:legacy:')]
    assert legacy(_owner_findings(cfg, everything=True)) == _legacy_lines(groups) and not legacy(_owner_findings(cfg))
    assert [(line.kind, line.text, line.step) for line in _legacy_lines(groups)] == [
        ('before', f'ledger legacy: {text}', expected[-1].strip().removeprefix('Next: ')) for text in (
            'returns or substitutes another value: 3 handlers: src/shop/stock.py:4 old_reader, web/roles.ts:2 allowedRoles, web/roles.ts:17 scopes',
            'only logs: 1 handler: web/roles.ts:8 notify', 'empty body: 2 handlers: src/shop/stock.py:18 nothing, web/roles.ts:5 syncAll')]


def test_a_catch_that_only_leaves_is_empty_and_one_that_logs_and_leaves_only_logs(tmp_path):
    # Planning Tool 0.6.28's auth.routes.ts revokePrevious ends `catch { return; }`: a bare return, continue or break
    # leaves without a value or a word, like an empty block, so check --all lists it with the empty ones.
    root = tmp_path / 'shop'
    write(root, 'web/leave.ts', '''export function revoke(token: string) {
  try { verify(token); } catch { return; }
  revokeAll(token);
}
export function each(items: string[]) {
  for (const item of items) { try { sync(item); } catch (error) { console.warn('skipped', item); continue; } }
  outer: for (const item of items) { try { sync(item); } catch { break outer; } }
}
export function stop() { try { halt(); } catch { return /* already stopped */; } }
''')
    write(root, 'src/shop/__init__.py', '')
    write(root, 'src/shop/leave.py', '''def each(items, log):
    for item in items:
        try:
            item.sync()
        except KeyError:
            continue


def first(items, log):
    try:
        items[0].sync()
    except IndexError:
        log.warning('nothing to sync')
        return
''')
    with closing(build(root, workers=1)) as graph:
        ends = sorted((row['file'], row['line'], row['ends']) for row in graph.handlers())
    assert ends == [('src/shop/leave.py', 5, 'empty'), ('src/shop/leave.py', 12, 'log'),
                    ('web/leave.ts', 2, 'empty'), ('web/leave.ts', 6, 'log'), ('web/leave.ts', 7, 'empty'),
                    ('web/leave.ts', 9, 'empty')], ends     # a comment is not a returned value


def test_a_catch_that_returns_its_answer_to_the_request_answers_it_and_a_python_return_stays_a_substitute(tmp_path):
    # An Express or Fastify route that ends `catch (error) { return res.status(500).json({...}); }` answers the
    # request with the error, so check --all does not list it with the substitutes, the way the same call without
    # `return` already was not. A value besides the answer, or a fetched body read another way, is still one.
    # Python cannot tell a response it answers with from a stand-in value: every returned value is a substitute.
    root = tmp_path / 'shop'
    write(root, 'web/routes.ts', '''export async function list(req: any, res: any) {
  try { res.json(await all()); } catch (error) { return res.status(500).json({ error: 'LIST_FAILED' }); }
}
export async function one(request: any, reply: any) {
  try { return await find(request.id); } catch (error) { return await reply.code(500).send({ error: String(error) }); }
}
export async function edit(req: any, res: any) {
  try { await save(req.body); } catch (error: any) {
    console.error('save failed', error);
    if (error.code === 'P2025') return res.status(404).json({ error: 'NOT_FOUND' });
    return res.sendStatus(500);
  }
}
export async function close(req: any, res: any) { try { await stop(); } catch { return res.end(); } }
export async function hono(ctx: any) { try { await work(); } catch (error) { return ctx.json({ error: 'FAILED' }, 500); } }
export async function guess(req: any, res: any) {
  try { await save(req.body); } catch (error) { if (req.quiet) return null; return res.status(500).json({}); }
}
export async function body(res: Response) { try { return await res.json(); } catch { return res.text(); } }
''')
    write(root, 'src/shop/__init__.py', '')
    write(root, 'src/shop/routes.py', '''def read(request, load, JSONResponse):
    try:
        return load(request)
    except LookupError:
        return JSONResponse(status_code=404, content={'error': 'NOT_FOUND'})
''')
    with closing(build(root, workers=1)) as graph:
        ends = sorted((row['file'], row['line'], row['ends']) for row in graph.handlers())
    assert ends == [('src/shop/routes.py', 4, 'substitute'),
                    ('web/routes.ts', 2, 'other'), ('web/routes.ts', 5, 'other'), ('web/routes.ts', 8, 'other'),
                    ('web/routes.ts', 14, 'other'), ('web/routes.ts', 15, 'other'), ('web/routes.ts', 17, 'substitute'),
                    ('web/routes.ts', 19, 'substitute')], ends


def test_a_catch_that_returns_its_answer_under_void_answers_the_request(tmp_path):
    # Round 24 review: `return void res.status(500).json(...)`, the Express 5 + TypeScript way to keep a handler's
    # Promise<void> type, was listed with the substitutes, while the same answer without `void` was not. Under `void`
    # a status without an answer, or a local named res, still returns a stand-in.
    root = tmp_path / 'shop'
    write(root, 'web/r.ts', '''export async function a(req: any, res: any) { try { await x(); } catch (e) { return void res.status(500).json({ error: 'X' }); } }
export async function b(req: any, res: any) { try { await x(); } catch (e) { return void (res.status(500).json({ error: 'X' })); } }
export async function c(request: any, reply: any) { try { await x(); } catch (e) { return void await reply.code(500).send({ error: 'X' }); } }
export async function d(req: any, res: any) { try { await x(); } catch (e) { return void res.status(500); } }
export async function e(db: any) { const res = await db.query('q'); try { return res.rows; } catch { return void res.json({}); } }
''')
    with closing(build(root, workers=1)) as graph:
        ends = sorted((row['line'], row['ends']) for row in graph.handlers())
    assert ends == [(1, 'other'), (2, 'other'), (3, 'other'), (4, 'substitute'), (5, 'substitute')], ends


def test_a_returned_read_through_a_response_name_or_a_response_value_stays_a_substitute(tmp_path):
    # Only method calls made one on another directly on a parameter named res, reply, response or ctx, the last one
    # sending the answer, answer the request. A query result or a fetched response kept under such a name, a
    # property on the way, a read (a header, a context value), a status without an answer, and a returned or assigned
    # response value return a stand-in: check --all lists them with the substitutes.
    root = tmp_path / 'shop'
    write(root, 'web/data.ts', '''export async function loadRows(db: any) {
  const res = await db.query('SELECT * FROM item');
  try { return res.rows.map(toItem); } catch (error) { return res.rows.filter(Boolean); }
}
export async function fetchConfig(url: string) {
  const response = await fetch(url);
  try { return await response.json(); } catch { return response.headers.get('x-default-config'); }
}
export async function user(ctx: any) { try { return await load(ctx); } catch { return ctx.get('cachedUser'); } }
export async function kind(req: any, res: any) { try { await save(req.body); } catch { return res.get('Content-Type'); } }
export async function page(req: any, res: any) { try { await save(req.body); } catch (error) { return res.app.render('error', { error }); } }
export async function hold(req: any, res: any) { try { await save(req.body); } catch { return res.status(500); } }
export async function stale(key: string) { const res = cache.read(key); try { return decode(res); } catch { return res.json({ stale: true }); } }
export async function hono(c: any) { try { return await work(); } catch (error) { return c.json({ error: 'FAILED' }, 500); } }
export async function GET(request: Request) { try { return Response.json(await load()); } catch { return Response.json({ error: 'FAILED' }, { status: 500 }); } }
export async function koa(ctx: any, next: any) { try { await next(); } catch (err: any) { ctx.status = 500; ctx.body = { error: 'FAILED' }; } }
export async function list(req: any, res: any) { try { res.json(await all()); } catch { return res.status(500).json({ error: 'LIST_FAILED' }); } }
''')
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\n')
    git(root, 'init', '-q')
    cfg = load_config(root)
    with closing(build(root, workers=1)) as graph:
        ends = sorted((row['line'], row['ends']) for row in graph.handlers())
        assert ends == [(3, 'substitute'), (7, 'substitute'), (9, 'substitute'), (10, 'substitute'), (11, 'substitute'),
                        (12, 'substitute'), (13, 'substitute'), (14, 'substitute'), (15, 'substitute'), (16, 'substitute'),
                        (17, 'other')], ends
        ledger.init(cfg, graph)
    with closing(build(root, workers=1)) as graph:
        listed = ledger.open_legacy(cfg, graph)
    assert listed[1] == ('   returns or substitutes another value: 10 handlers: web/data.ts:15 GET, web/data.ts:7 fetchConfig, web/data.ts:12 hold, web/data.ts:14 hono, web/data.ts:10 kind, web/data.ts:16 koa, web/data.ts:3 loadRows, web/data.ts:11 page, web/data.ts:13 stale, web/data.ts:9 user'), listed


def test_a_comment_before_the_returned_or_thrown_value_or_the_handed_error_is_not_that_value(tmp_path):
    # `return /* to the error middleware */ next(error)` hands the error on like `return next(error)`; a comment
    # inside the call or before a rethrown error does not hide it either.
    root = tmp_path / 'shop'
    write(root, 'web/forward.ts', '''export async function plain(req: any, res: any, next: any) { try { await work(); } catch (error) { return next(error); } }
export async function noted(req: any, res: any, next: any) { try { await work(); } catch (error) { return /* to the error middleware */ next(error); } }
export async function inside(req: any, res: any, next: any) { try { await work(); } catch (error) { next(/* to the error middleware */ error); } }
export async function again() { try { await work(); } catch (error) { throw /* as it came */ error; } }
''')
    with closing(build(root, workers=1)) as graph:
        rows = sorted((row['line'], row['ends'], row['non_raising'], row['hands_on'], row['reraise']) for row in graph.handlers())
    assert rows == [(1, 'handed', False, ['next'], False), (2, 'handed', False, ['next'], False),
                    (3, 'handed', False, ['next'], False), (4, 'handed', False, ['throw'], True)], rows


# PEMEL Studio (2026-11-23): a Qt slot shows every error in a dialog, since an error that escapes it would leave the
# event loop; a worker's top level logs what stopped it; a cleanup skips a staging file that is already gone.
PEMEL_WINDOW = '''import logging

log = logging.getLogger(__name__)


class MainWindow:
    def __init__(self, dialogs, export):
        self.dialogs = dialogs
        self.export = export

    def on_export_clicked(self):
        try:
            self.export()
        except Exception as error:
            self.dialogs.critical("Export failed", str(error))


def run_worker(task):
    try:
        task()
    except BaseException:
        log.exception("worker stopped")
'''
PEMEL_STAGING = '''import contextlib


def cleanup_staging(path):
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def cleanup_plain(path):
    try:
        path.unlink()
    except FileNotFoundError:
        pass
'''
POLICY = 'A Qt slot shows every error in a dialog, so that no error escapes the event loop.'
SLOT = 'src/pemel/window.py:MainWindow.on_export_clicked:Exception'
WORKER = 'src/pemel/window.py:run_worker:BaseException'
REVIEW = 'a Qt slot: every export error is shown in a dialog, so none escapes the event loop'


@pytest.fixture
def pemel(tmp_path):
    """A committed project whose ledger init recorded a Qt slot's `except Exception` and a worker's `except BaseException`."""
    root = tmp_path / 'pemel'
    write(root, 'src/pemel/__init__.py', '')
    write(root, 'src/pemel/window.py', PEMEL_WINDOW)
    write(root, 'POLICY.md', '# Policy\n\n' + POLICY + '\n')
    write(root, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["src"]\n')
    git(root, 'init', '-q')
    init(root)
    git(root, 'add', '-A')
    git(root, 'commit', '-qm', 'start the ledger')
    return root


def reviewed(root, key, review):
    path = root / ledger.LEDGER
    legacy = '\n'.join(ledger._entry_lines(key, 1, reason=ledger.LEGACY_REASON, rule=ledger.LEGACY_RULE))
    text = path.read_text(encoding='utf-8')
    assert legacy in text
    path.write_text(text.replace(legacy, legacy + '\nreviewed = ' + ledger._quote(review)), encoding='utf-8')


def test_a_reviewed_legacy_entry_of_a_qt_slot_is_counted_as_reviewed_and_its_form_stays_refused(pemel):
    # PEMELPM-6 (R106, option 2B): a reviewed broad handler could only keep `Legacy, unreviewed`, since a reason and a
    # rule made it red. A legacy entry now says it was reviewed; the form still cannot be newly listed.
    cfg = load_config(pemel)
    with closing(build(pemel, workers=1)) as graph:
        assert [line.split(':')[0] for line in ledger.open_legacy(cfg, graph)[1:-1]] == ['   only logs']
    reviewed(pemel, SLOT, REVIEW)
    reviewed(pemel, WORKER, 'a worker thread logs what stopped it, and its task reports the failure to the window')
    result = evaluate(pemel, head(pemel))
    assert (result.red, result.legacy, result.reviewed) == ([], 2, 2)
    assert ledger.summary(result) == ('FlowGuard fallback ledger: 2 entries (2 legacy, 2 of them reviewed), 2 code handlers; '
                                      '0 red, 0 unverified')
    with closing(build(pemel, workers=1)) as graph:
        assert ledger.open_legacy(cfg, graph) == []            # a reviewed handler is no longer listed as unreviewed
    checked = cli(pemel, 'ledger', 'check')
    assert checked.returncode == 0 and ledger.summary(result) in checked.stdout.splitlines(), checked.stdout
    assert [row for row in checked.stdout.splitlines() if row.startswith('loosened: ')] == [
        f'loosened: ledger: {key.removeprefix("src/pemel/")} entry changed (review changed) -> {LOOSENING_ACTION}'
        for key in (SLOT, WORKER)
    ], checked.stdout
    assert [(item.key, item.text) for item in result.loosened] == [
        (key, 'entry changed (review changed)') for key in (SLOT, WORKER)]
    # It stays legacy: the count cannot grow, and a second catch-all in the slot is red.
    write(pemel, 'src/pemel/window.py', PEMEL_WINDOW.replace('            self.dialogs.critical("Export failed", str(error))\n',
          '            self.dialogs.critical("Export failed", str(error))\n        try:\n            self.export()\n'
          '        except Exception:\n            return None\n'))
    assert texts(evaluate(pemel, head(pemel)))[0].startswith('Form cannot be registered: src/pemel/window.py:14,18 except Exception')
    write(pemel, 'src/pemel/window.py', PEMEL_WINDOW)
    # A reason and a rule still cannot list the form; the step names the reviewed legacy entry ledger init allows.
    path = pemel / ledger.LEDGER
    text = path.read_text(encoding='utf-8')
    slot = '\n'.join(ledger._entry_lines(SLOT, 1, reason=ledger.LEGACY_REASON, rule=ledger.LEGACY_RULE)) + '\nreviewed = ' + ledger._quote(REVIEW)
    path.write_text(text.replace(slot, entry(SLOT, reason=REVIEW, rule=dict(file='POLICY.md', text=POLICY)).strip()), encoding='utf-8')
    found = evaluate(pemel, head(pemel)).red
    assert [finding.text for finding in found] == [
        f'Form cannot be registered: src/pemel/window.py:14 except Exception ({SLOT}): catching Exception hides unrelated '
        'programming errors together; a ledger entry cannot clear this failure']
    assert found[0].fix == ('catch specific error types, or re-raise on every path; then remove this ledger entry',
                            'or, since ledger init recorded it, keep rule = "legacy" and state the review in reviewed = "why it may stay"')
    # reviewed belongs to a legacy entry only, and says why in at least eight words.
    path.write_text(text.replace(slot, entry(SLOT, reason=REVIEW, rule=dict(file='POLICY.md', text=POLICY)).strip()
                                 + '\nreviewed = ' + ledger._quote(REVIEW)), encoding='utf-8')
    assert texts(evaluate(pemel, head(pemel))) == [
        f'Fallback ledger entry "{SLOT}": reviewed belongs to a legacy entry (rule = "legacy"); the reason and rule of a listed entry are its review']
    for review, problem in (('kept on purpose', 'reviewed has 3 words; at least 8 are required: state why this handler may stay'),
                            (ledger.LEGACY_REASON, 'reviewed repeats a text FlowGuard wrote: state why this handler may stay')):
        path.write_text(text.replace(slot, slot.replace(ledger._quote(REVIEW), ledger._quote(review))), encoding='utf-8')
        assert texts(evaluate(pemel, head(pemel))) == [f'Fallback ledger entry "{SLOT}": {problem}']


def test_a_named_suppress_is_listed_as_except_pass_is_and_a_broad_or_untyped_one_stays_refused(pemel):
    # PEMELPM-7 (R106, option 3A): `with contextlib.suppress(FileNotFoundError)` was refused whatever it named, while
    # the same handler written `except FileNotFoundError: pass` is listed.
    write(pemel, 'src/pemel/staging.py', PEMEL_STAGING)
    found = texts(evaluate(pemel, head(pemel)))
    assert found == ['New unregistered fallback: src/pemel/staging.py:12 except FileNotFoundError can end without raising',
                     'New unregistered fallback: src/pemel/staging.py:5 suppress(FileNotFoundError) can end without raising']
    reason = 'removing a staging file that is already gone leaves nothing to clean up, so the call carries on'
    rule = dict(file='POLICY.md', text=POLICY)
    add_entry(pemel, entry('src/pemel/staging.py:cleanup_staging:suppress(FileNotFoundError)', reason=reason, rule=rule)
              + entry('src/pemel/staging.py:cleanup_plain:FileNotFoundError', reason=reason, rule=rule))
    result = evaluate(pemel, head(pemel))
    assert texts(result) == []
    assert [(item.key, item.text) for item in result.loosened] == [
        ('src/pemel/staging.py:cleanup_plain:FileNotFoundError', 'entry added'),
        ('src/pemel/staging.py:cleanup_staging:suppress(FileNotFoundError)', 'entry added')]
    checked = cli(pemel, 'ledger', 'check')
    assert checked.returncode == 0 and (
        'FlowGuard fallback ledger: 4 entries (2 legacy), 4 code handlers; 0 red, 0 unverified'
    ) in checked.stdout.splitlines(), checked.stdout
    assert [row for row in checked.stdout.splitlines() if row.startswith('loosened: ')] == [
        f'loosened: ledger: staging.py:{handler} entry added -> {LOOSENING_ACTION}'
        for handler in ('cleanup_plain:FileNotFoundError', 'cleanup_staging:suppress(FileNotFoundError)')
    ], checked.stdout
    # The same count, reason and rule as an except entry: a second one in the function is red until the count says 2.
    write(pemel, 'src/pemel/staging.py', PEMEL_STAGING.replace('        path.unlink()\n\n\ndef cleanup_plain',
          '        path.unlink()\n    with contextlib.suppress(FileNotFoundError):\n        path.with_suffix(".tmp").unlink()\n\n\ndef cleanup_plain'))
    assert texts(evaluate(pemel, head(pemel))) == [
        'More fallbacks: src/pemel/staging.py:5,7 suppress(FileNotFoundError) now has 2 handlers; the ledger records 1']
    # suppress of Exception, or of no named type, is refused as except Exception is.
    for code, caught, refused in (('Exception', 'suppress(Exception)', 'contextlib.suppress of Exception hides unrelated programming errors together'),
                                  ('OSError, BaseException', 'suppress(OSError, BaseException)', 'contextlib.suppress of BaseException hides unrelated programming errors together'),
                                  ('*ERRORS', 'suppress(*ERRORS)', 'contextlib.suppress names no error type, so what it swallows is not visible')):
        write(pemel, 'src/pemel/staging.py', PEMEL_STAGING.replace('suppress(FileNotFoundError)', f'suppress({code})'))
        write(pemel, ledger.LEDGER, (pemel / ledger.LEDGER).read_text(encoding='utf-8').split('\n["src/pemel/staging.py')[0]
              + entry(f'src/pemel/staging.py:cleanup_staging:{caught}', reason=reason, rule=rule)
              + entry('src/pemel/staging.py:cleanup_plain:FileNotFoundError', reason=reason, rule=rule))
        assert texts(evaluate(pemel, head(pemel))) == [
            f'Form cannot be registered: src/pemel/staging.py:5 {caught} (src/pemel/staging.py:cleanup_staging:{caught}): '
            f'{refused}; a ledger entry cannot clear this failure'], caught


def test_moving_a_current_handler_to_a_member_is_not_an_old_ledger(tmp_path):
    file = 'src/operands.ts'
    handler = 'try { work(); } catch (error) { log(error); }'
    write(tmp_path, file, handler)
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    git(tmp_path, 'init', '-q')
    init(tmp_path)
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'register one top-level fallback')
    write(tmp_path, file, 'export const job = { run: () => { ' + handler + ' } };')
    result = evaluate(tmp_path, head(tmp_path))
    assert not result.sections and result.red, result
    assert any('job.run' in line for line in texts(result)), result
    # Changing only the spelling cannot transfer an existing legacy allowance.
    path = tmp_path / ledger.LEDGER
    original = path.read_text(encoding='utf-8')
    assert 'src/operands.ts:<module>:any' in original
    path.write_text(original.replace(':<module>:', ':job.run:'), encoding='utf-8')
    rebound = evaluate(tmp_path, head(tmp_path))
    assert not rebound.sections
    assert any('Only ledger init may record legacy entries' in line for line in texts(rebound)), rebound

    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'commit an unauthorized legacy rename')
    inherited = evaluate(tmp_path, head(tmp_path))
    assert not inherited.red and inherited.before == rebound.red, inherited


@pytest.mark.parametrize('original_count', [1, 2])
def test_a_split_member_cannot_take_the_enclosing_legacy_allowance(tmp_path, original_count):
    file = 'src/ops.js'
    clause = 'try { work(); } catch (error) { log(error); }'
    member = 'export const job = { run: () => { ' + clause + ' } };'
    write(tmp_path, file, clause + '\n' + member)
    write(tmp_path, '.gitignore', '.flowguard/cache/\n')
    git(tmp_path, 'init', '-q')

    def save(*groups):
        text = ledger.HEADER
        for name, count in groups:
            text += '\n' + '\n'.join(ledger._entry_lines(f'{file}:{name}:any', count, reason=ledger.LEGACY_REASON,
                                                         rule=ledger.LEGACY_RULE)) + '\n'
        write(tmp_path, ledger.LEDGER, text)

    save(('<module>', original_count))
    git(tmp_path, 'add', '-A')
    git(tmp_path, 'commit', '-qm', 'older grouping')
    save(('<module>', 1), ('job.run', 1))
    split = evaluate(tmp_path, head(tmp_path))
    assert len(split.red) == (original_count == 1) and not split.sections, split
    git(tmp_path, 'add', ledger.LEDGER)
    git(tmp_path, 'commit', '-qm', 'review each member')
    write(tmp_path, file, member.replace(clause, clause + ' ' + clause))
    save(('job.run', 2))
    changed = evaluate(tmp_path, head(tmp_path))
    assert not changed.sections and len(changed.red) == 1, changed
    assert 'Legacy count grew' in changed.red[0].text and 'job.run' in changed.red[0].text
    assert 'records 1' in changed.red[0].text
