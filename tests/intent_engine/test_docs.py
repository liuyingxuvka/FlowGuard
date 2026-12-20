"""Documents tied to code (design 4.4; R91, R92): a Markdown text marked `<!-- flowguard: about SITE -->` is named
in the block when a change edits that site and leaves the text as it was, never red; a marker this change writes
with a site that names nothing is red; a known.toml site may be a whole document.

Planning Tool's docs had 40 of 91 checkable claims out of date: they were true once, and nobody was told when the
code they describe changed.
"""
import codecs
import json
import os

import pytest

from flowguard.intent import cache, cli, docs
from flowguard.intent.config import load_config
from flowguard.map.requests import store_choice, store_request
from tests.intent_engine.test_installation_preview import _snapshot
from tests.intent_engine.test_static_check import (
    _block, _commit, _daily_red_receipt, _flowguard, _git, _last, _static, _static_details, _write,
)
from tests.test_public_docs import _link_directory, _tree_contents

OWNER_HEADER = ('FlowGuard writes this list from .flowguard/rules.toml: change a rule there, not here. '
                "Each line is an AI summary of the quoted words; a quote marked owner is the owner's own words, "
                'one marked doc comes from that document.')
OWNER_START = '<!-- flowguard:owner-start -->'
OWNER_END = '<!-- flowguard:owner-end -->'


def _owner_rules(*rules, every_task=True):
    return ''.join(f'[rule.{identifier}]\ntext = {json.dumps(text, ensure_ascii=False)}\n'
                   f'source = {json.dumps(source, ensure_ascii=False)}\n'
                   + ('every_task = true\n\n' if every_task else '\n')
                   for identifier, text, source in rules)


@pytest.mark.parametrize('bom,encoding,ending', [(b'', 'utf-8', '\n'), (codecs.BOM_UTF16_LE, 'utf-16-le', '\r\n')])
def test_new_every_task_rules_report_the_size_of_the_generated_region(tmp_path, bom, encoding, ending):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.md"]\n',
        'docs/team.md': 'Keep receipts.\nReview charges.\n',
        'AGENTS.md': 'Project notes.\n',
    })
    notes = tmp_path / 'AGENTS.md'
    original = bom + ('Project notes.' + ending).encode(encoding)
    notes.write_bytes(original)
    rules = _owner_rules(('keep', 'Keep receipts.', 'doc docs/team.md "Keep receipts."'),
                         ('review', '复核费用。', 'doc docs/team.md "Review charges."'))
    _write(tmp_path, {'.flowguard/rules.toml': rules})
    status, output = _static(tmp_path)
    assert status == 0 and notes.read_bytes() == original, output
    records = [line for line, _ in _last(tmp_path, 'recorded: rule.')]
    code, rendered = _flowguard(tmp_path, 'docs')
    assert code == 0, rendered
    text = notes.read_bytes()[len(bom):].decode(encoding)
    region = text[text.index(OWNER_START):text.index(OWNER_END) + len(OWNER_END)] + ending
    size = f'every-task block: 2 rules, {len(region.encode(encoding))} bytes'
    assert sum(row.startswith('- ') for row in region.splitlines()) == 2
    assert len([line for line in output.splitlines() if line.startswith('recorded:')]) == 1
    assert size in output and 'smallest edited' not in output, output
    assert 'rule.keep added' in output and 'rule.review added' in output and output.count(size) == 1, output
    assert len(records) == 2 and all(size in line for line in records), records


def test_owner_region_header_marks_ai_wording(tmp_path):
    _commit(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.md"]\n',
        'docs/team.md': 'Review pricing after tax.\n',
        '.flowguard/rules.toml': _owner_rules(('tax', 'Review pricing after tax.',
                                              'doc docs/team.md "Review pricing after tax."')),
    })
    region, count = docs.owner_region(load_config(tmp_path))
    assert count == 1
    assert region.splitlines() == [
        OWNER_START, OWNER_HEADER,
        '- Review pricing after tax. (rule.tax; doc docs/team.md: "Review pricing after tax.")',
        OWNER_END,
    ]


def test_owner_region_labels_from_wording_formatter(tmp_path):
    original = ('Keep "one" fee table.\n<!-- flowguard:owner-start -->\n'
                'Retain the old fee for audit.\u2028Keep it legible.')
    store_request(tmp_path, (original + '\n').encode(), identifier='R5')
    store_choice(tmp_path, b'Keep one version\n', b'A. Keep one version\nB. Delete it\n',
                 ['A. Keep one version'], identifier='R23', selected=True)
    _commit(tmp_path, {'AGENTS.md': '# Agent instructions\n'})
    _commit(tmp_path, {
        '.flowguard/rules.toml': _owner_rules(
            ('z-owner', 'Use one fee table.', f'R5 "{original}"'),
            ('a-pick', 'Keep one version.', 'R23 picked "Keep one version"'),
            ('b-wrong', 'Keep the payment record.', 'R5 "Invented owner quote."'),
        ) + _owner_rules(('ordinary', 'Not for every task.', f'R5 "{original}"'), every_task=False),
    }, message='catalog rules')
    region, count = docs.owner_region(load_config(tmp_path))
    assert count == 3
    owner_line = (r'- Use one fee table. (rule.z-owner; owner R5: "Keep \"one\" fee table.\n'
                  r'<!-- flowguard:owner-start -->\nRetain the old fee for audit.\u2028Keep it legible.")')
    assert region.splitlines() == [
        OWNER_START, OWNER_HEADER, owner_line,
        '- Keep one version. (rule.a-pick; owner R23 picked: "Keep one version" '
        "(the agent's option, the owner's pick))",
        '- Keep the payment record. (rule.b-wrong; its source does not hold)',
        OWNER_END,
    ]
    assert docs.owner_region_bounds('AGENTS.md', region) == (1, 6)


def test_owner_region_names_the_limits_of_a_shallow_archive(tmp_path):
    root = tmp_path / 'origin'
    store_request(root, b'Use one fee table.\n', identifier='R5')
    store_choice(root, b'Keep one version\n', b'A. Keep one version\nB. Delete it\n',
                 ['A. Keep one version'], identifier='R23', selected=True)
    _commit(root, {'AGENTS.md': '# Agent instructions\n'})
    _commit(root, {
        '.flowguard/rules.toml': _owner_rules(
            ('fees', 'Use one fee table.', 'R5 "Use one fee table."'),
            ('version', 'Keep one version.', 'R23 picked "Keep one version"'),
        ),
    }, message='catalog rules')
    shallow = tmp_path / 'shallow'
    _git(tmp_path, 'clone', '--quiet', '--depth', '1', root.as_uri(), str(shallow))
    region, count = docs.owner_region(load_config(shallow))
    assert count == 2
    assert region.splitlines()[2:-1] == [
        '- Use one fee table. (rule.fees; stored quote R5; original unverifiable here: "Use one fee table.")',
        '- Keep one version. (rule.version; stored quote R23; original unverifiable here: "Keep one version")',
    ]


MARKER_EXAMPLES = ('# Agent instructions\n\n'
                   f'~~~markdown\n{OWNER_START}\n{OWNER_END}\n~~~\n'
                   f'\x60{OWNER_START}\x60\n\n'
                   f'    {OWNER_START}\n    {OWNER_END}\n'
                   f'\t{OWNER_START}\n   \t{OWNER_END}\n\n')


def test_no_markers_without_every_task_rules(tmp_path):
    _commit(tmp_path, {
        'AGENTS.md': MARKER_EXAMPLES,
        '.flowguard/rules.toml': _owner_rules(('occasional', 'Use one fee table.', 'R5 "Use one fee table."'),
                                             every_task=False),
        'app.py': 'def fee(days): return 2 * days\n',
        'docs/functions.md': '<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n',
    })
    assert docs.owner_region(load_config(tmp_path)) == ('', 0)
    assert docs.owner_region_bounds('AGENTS.md', MARKER_EXAMPLES) is None
    assert docs.owner_region_bounds('AGENTS.md', MARKER_EXAMPLES + f'   {OWNER_START}\n{OWNER_END}\n') == (14, 15)
    before = _snapshot(tmp_path)
    code, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert code == 0 and 'keep every_task' not in output, output
    assert _snapshot(tmp_path) == before
    code, output = _flowguard(tmp_path, 'init')
    assert code == 0 and 'keep every_task' not in output, output
    code, output = _flowguard(tmp_path, 'docs')
    assert code == 0 and 'docs/functions.md:1 generate functions app.py: rewritten' in output, output
    assert docs.owner_region_bounds('AGENTS.md', (tmp_path / 'AGENTS.md').read_text(encoding='utf-8')) is None


@pytest.mark.parametrize('marker,finding', [
    ('<!-- flowguard: about absent.py:missing -->', 'about absent.py:missing'),
    ('<!-- flowguard: generate functions absent.py -->', 'generate functions absent.py'),
])
def test_owner_region_quotes_do_not_create_generic_markers(tmp_path, marker, finding):
    quote = f'A reference example uses {marker} as literal text.'
    _commit(tmp_path, {
        'AGENTS.md': '# Project rules\n',
        'app.py': 'def fee(days): return 2 * days\n',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.txt"]\n',
        'docs/team.txt': quote + '\n',
        '.flowguard/rules.toml': _owner_rules(('documents', 'Explain reference examples.',
                                              f'doc docs/team.txt "{quote}"')),
    })
    for command in (('new-task',), ('docs',)):
        status, output = _flowguard(tmp_path, *command)
        assert status == 0, output
    agents = tmp_path / 'AGENTS.md'
    content = agents.read_text(encoding='utf-8')
    assert f'doc docs/team.txt: "{quote}"' in content and OWNER_START in content
    if os.name != 'nt':
        mirror = tmp_path / 'instructions-mirror.md'
        mirror.symlink_to(agents.name)
        assert mirror.read_bytes() == agents.read_bytes()
    status, output = _static(tmp_path)
    assert status == 0 and finding not in output, output
    if os.name != 'nt':
        mirror.unlink()

    line = len(content.splitlines()) + 2
    agents.write_text(f'{content}\n{marker}\nThis is real project documentation.\n', encoding='utf-8')
    status, output = _static(tmp_path)
    assert status == 1, output
    evidence = [printed for printed in output.splitlines() if printed.startswith(f'red: {finding}:')]
    assert len(evidence) == 1 and f'AGENTS.md:{line}' in evidence[0], output
    assert f'doc docs/team.txt: "{quote}"' in agents.read_text(encoding='utf-8')


def test_refreshing_the_owner_region_does_not_refresh_an_unchanged_documentary_section(tmp_path):
    _every_task_project(tmp_path)
    manual = '# Project rules\n\n<!-- flowguard: about app.py -->\nThe fee calculation lives here.\n\n'
    agents = tmp_path / 'AGENTS.md'
    agents.write_text(manual + cli.PROJECT_RULES, encoding='utf-8')
    status, output = _flowguard(tmp_path, 'docs')
    assert status == 0 and 'every-task rules: rewritten' in output, output
    _commit(tmp_path, message='Capture the generated owner region beside a handwritten agreement')
    status, output = _flowguard(tmp_path, 'new-task')
    assert status == 0, output

    (tmp_path / 'app.py').write_text('def fee(days): return 3 * days\n', encoding='utf-8')
    expected = 'AGENTS.md:3 describes app.py, which this change edits'
    status, output = _static(tmp_path)
    assert status == 0 and any(expected in line for line in output.splitlines() if line.startswith('impact:')), output

    (tmp_path / '.flowguard/rules.toml').write_text(_owner_rules(
        ('tax', 'Use the pre-existing pricing reference.', 'doc docs/team.md "Review pricing after tax."'),
        ('fees', 'Consult the pricing reference.', 'doc docs/team.md "Review pricing after tax."')),
        encoding='utf-8')
    status, output = _flowguard(tmp_path, 'docs')
    assert status == 0 and 'every-task rules: rewritten' in output, output
    assert agents.read_text(encoding='utf-8').startswith(manual)
    status, output = _static(tmp_path)
    assert status == 0 and any(expected in line for line in output.splitlines() if line.startswith('impact:')), output


@pytest.mark.parametrize('markers, line, reason', [
    ((OWNER_START, '   ' + OWNER_START, OWNER_END), 15, f'duplicate {OWNER_START} marker'),
    ((OWNER_START, OWNER_END, OWNER_END), 16, f'duplicate {OWNER_END} marker'),
    ((OWNER_START,), 14, f'no {OWNER_END} marker ends it'),
    ((OWNER_END,), 14, f'no {OWNER_START} marker opens it'),
])
def test_duplicate_owner_markers_stop_with_file_line(tmp_path, markers, line, reason):
    _commit(tmp_path, {
        'app.py': 'def fee(days): return 2 * days\n',
        'docs/functions.md': '<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n',
    })
    instructions = MARKER_EXAMPLES + '\n'.join(markers) + '\n'
    (tmp_path / 'AGENTS.md').write_bytes(b'\xef\xbb\xbf' + instructions.replace('\n', '\r\n').encode('utf-8'))
    before = _snapshot(tmp_path)
    for command in [('show', 'AGENTS.md'), ('init',), ('docs',)]:
        code, output = _flowguard(tmp_path, *command)
        assert code == 2 and f'AGENTS.md:{line}: {reason}' in output, (command, output)
        assert _snapshot(tmp_path) == before
        assert not (tmp_path / '.flowguard').exists()
    code, output = _static(tmp_path)
    assert code == 0 and f'impact: instructions:AGENTS.md: AGENTS.md:{line}: {reason}' in output, output
    assert 'correct the owner region in AGENTS.md before running python -m flowguard docs' in output, output


@pytest.mark.parametrize('excess', [0, 1], ids=['4-KiB', '4-KiB-plus-one-byte'])
def test_region_size_advisory_only_in_init_and_preview(tmp_path, excess):
    empty = '\r\n'.join([OWNER_START, OWNER_HEADER, '- Retain records. (rule.records; doc docs/body.md: "")',
                            OWNER_END, ''])
    # A non-ASCII character adds three bytes, in addition to the ASCII filler, on a CRLF project.
    words = 'w' * (4096 + excess - len(empty.encode('utf-8')) - 3) + '\u4f8b'
    _commit(tmp_path, {
        'app.py': 'def fee(days): return 2 * days\n',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.md"]\n',
        'docs/body.md': words + '\n',
        '.flowguard/rules.toml': _owner_rules(('records', 'Retain records.', f'doc docs/body.md "{words}"')),
        'CLAUDE.md': '<!-- flowguard:start -->\n## FlowGuard rules for the project agent\n<!-- flowguard:end -->\n',
    })
    (tmp_path / 'AGENTS.md').write_bytes(b'\xef\xbb\xbf# Agent instructions\r\n')
    phrase = "the owner's rules for every task take"
    before = _snapshot(tmp_path)
    for command in [('show', 'CLAUDE.md'), ('show', 'AGENTS.md'), ('init',)]:
        code, output = _flowguard(tmp_path, *command)
        assert code == 0, (command, output)
        expected = ([f'{phrase} 4097 bytes of AGENTS.md: keep every_task for rules every task needs']
                    if excess and command != ('show', 'CLAUDE.md') else [])
        assert [line for line in output.splitlines() if phrase in line] == expected, (command, output)
        if command[0] == 'show':
            assert _snapshot(tmp_path) == before
    for command in [('new-task',), ('check', '--static'), ('docs',)]:
        code, output = _flowguard(tmp_path, *command)
        assert code == 0 and phrase not in output, (command, output)


def _every_task_project(root):
    _commit(root, {
        'app.py': 'def fee(days): return 2 * days\n',
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.md"]\n',
        'docs/team.md': 'Review pricing after tax.\n',
        '.flowguard/rules.toml': _owner_rules(('tax', 'Review pricing after tax.',
                                              'doc docs/team.md "Review pricing after tax."')),
    })


CLAUDE_NOTICE = 'Claude Code may skip AGENTS.md by default'


@pytest.mark.parametrize('name,content,notices', [
    ('CLAUDE.md', None, 0),
    ('CLAUDE.md', '', 1),
    ('CLAUDE.md', 'Read the notes.\n', 1),
    ('CLAUDE.md', 'See @AGENTS.md for project rules.\n', 0),
    ('CLAUDE.md', '@./AGENTS.md\n@AGENTS.md\n', 0),
    ('CLAUDE.md', '@AGENTS.md.old\nowner@AGENTS.md\n', 1),
    ('CLAUDE.md', '```md\n@AGENTS.md\n```\nExample: `@AGENTS.md`\n    @AGENTS.md\n\t@AGENTS.md\n', 1),
    ('CLAUDE.md', '~~~md\n@AGENTS.md\n~~~\nUse `example` and @AGENTS.md for current rules.\n', 0),
    ('.claude/CLAUDE.md', '@../AGENTS.md\n', 0),
    ('.claude/CLAUDE.md', '@AGENTS.md\n', 1),
    ('CLAUDE.local.md', 'A local instruction.\n', 1),
])
def test_claude_coverage_preview_only_recognizes_live_imports(tmp_path, name, content, notices):
    _commit(tmp_path, {'app.py': 'def fee(): return 2\n'})
    if content is not None:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode())
    before = _tree_contents(tmp_path)
    status, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and output.count(CLAUDE_NOTICE) == notices, output
    assert _tree_contents(tmp_path) == before


@pytest.mark.parametrize('form,notices', [
    ('absolute', 0), ('relative-parent', 0), ('escaped-spaces', 0), ('quoted', 1), ('outside', 1),
])
def test_claude_coverage_compares_the_targets_of_direct_imports(tmp_path, form, notices):
    root = tmp_path / ('project with spaces' if form == 'escaped-spaces' else 'project')
    _every_task_project(root)
    (root / 'scratch').mkdir()
    outside = tmp_path / 'AGENTS.md'
    outside.write_bytes(b'Outside this project.\n')
    path = (root / 'AGENTS.md').as_posix()
    spellings = {
        'absolute': path,
        'relative-parent': 'scratch/../AGENTS.md',
        'escaped-spaces': path.replace(' ', '\\ '),
        'quoted': f'"{path}"',
        'outside': outside.as_posix(),
    }
    claude = root / 'CLAUDE.md'
    instructions = f'Project instructions @{spellings[form]}\n'.encode()
    claude.write_bytes(instructions)
    status, output = _flowguard(root, 'docs')
    assert status == 0, output
    outputs = []
    for command in (('show', 'AGENTS.md'), ('new-task',), ('init',)):
        status, output = _flowguard(root, *command)
        assert status == 0, (command, output)
        outputs.append(output)
    assert [output.count(CLAUDE_NOTICE) for output in outputs] == [notices] * len(outputs), outputs
    assert claude.read_bytes() == instructions and outside.read_bytes() == b'Outside this project.\n'


@pytest.mark.parametrize('every_task', [False, True])
def test_claude_coverage_is_one_advisory_in_init_and_the_existing_brief_slot(tmp_path, every_task):
    _every_task_project(tmp_path)
    if not every_task:
        path = tmp_path / '.flowguard/rules.toml'
        path.write_text(path.read_text(encoding='utf-8').replace('every_task = true\n', ''), encoding='utf-8')
    files = {'CLAUDE.md': 'Root Claude instructions.\n', '.claude/CLAUDE.md': 'Nested Claude instructions.\n',
             'CLAUDE.local.md': 'Local Claude instructions.\n'}
    _write(tmp_path, files)
    for command, notices in ((('init',), 1), (('new-task',), int(every_task)), (('check', '--static'), 0), (('docs',), 0)):
        status, output = _flowguard(tmp_path, *command)
        assert status == 0 and output.count(CLAUDE_NOTICE) == notices, (command, output)
        for name, content in files.items():
            assert (tmp_path / name).read_text(encoding='utf-8') == content
    assert not (tmp_path / '.claude/AGENTS.md').exists()


def test_shared_import_in_one_claude_file_does_not_need_another_advisory(tmp_path):
    _commit(tmp_path, {'CLAUDE.md': 'Root notes.\n', '.claude/CLAUDE.md': '@../AGENTS.md\n',
                       'CLAUDE.local.md': 'Local notes.\n'})
    status, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and CLAUDE_NOTICE not in output, output


def test_claude_advisory_shares_the_brief_instructions_slot_with_owner_region_drift(tmp_path):
    _every_task_project(tmp_path)
    _write(tmp_path, {'CLAUDE.md': 'Claude instructions.\n'})
    status, output = _flowguard(tmp_path, 'new-task')
    assert status == 0, output
    rows = [line for line in output.splitlines() if line.startswith('instructions:AGENTS.md:')]
    assert len(rows) == 1 and '(+1 more: python -m flowguard show AGENTS.md)' in rows[0], output
    assert CLAUDE_NOTICE not in output
    status, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and output.count(CLAUDE_NOTICE) == 1, output


def test_a_legacy_claude_block_does_not_count_as_importing_the_shared_rules(tmp_path):
    _every_task_project(tmp_path)
    previous = b'# Claude instructions\n\n<!-- flowguard:start -->\nOld.\n<!-- flowguard:end -->\n'
    claude = tmp_path / 'CLAUDE.md'
    claude.write_bytes(previous)
    status, output = _flowguard(tmp_path, 'show', 'CLAUDE.md')
    assert status == 0 and CLAUDE_NOTICE not in output and '  CLAUDE.md\n' in output, output
    assert claude.read_bytes() == previous
    status, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert status == 0 and output.count(CLAUDE_NOTICE) == 1 and '  CLAUDE.md\n' in output, output
    assert claude.read_bytes() == previous
    status, output = _flowguard(tmp_path, 'init')
    assert status == 0 and output.count(CLAUDE_NOTICE) == 1, output
    assert claude.read_bytes() == b'# Claude instructions\n\n' + cli.PROJECT_RULES.encode()


def test_a_vendor_link_outside_the_project_does_not_prove_an_import(tmp_path):
    root = tmp_path / 'checkout'
    _every_task_project(root)
    outside = tmp_path / 'outside'
    outside.mkdir()
    outside_source = outside / 'CLAUDE.md'
    outside_source.write_bytes(b'@AGENTS.md\n\xff\n<!-- flowguard:start -->\n')
    if os.name == 'nt':
        _link_directory(root / '.claude', outside)
        (root / 'CLAUDE.md').write_text('Missing import.\n', encoding='utf-8')
    else:
        (root / 'CLAUDE.md').symlink_to(outside_source)
        _write(root, {'.claude/CLAUDE.md': 'Missing import.\n'})
    before = outside_source.read_bytes()
    for command in (('show', 'AGENTS.md'), ('init',), ('new-task',)):
        status, output = _flowguard(root, *command)
        assert status == 0 and output.count(CLAUDE_NOTICE) == 1, (command, output)
        assert 'no UTF-8 or UTF-16' not in output and str(outside) not in output, output
        assert outside_source.read_bytes() == before


@pytest.mark.parametrize('stays_in_role', [False, True])
def test_an_in_project_alias_import_must_resolve_to_shared_rules(tmp_path, stays_in_role):
    _every_task_project(tmp_path)
    if os.name == 'nt':
        folder = tmp_path / ('notes' if stays_in_role else 'notes/private')
        folder.mkdir(parents=True)
        source = folder / 'CLAUDE.md'
        _link_directory(tmp_path / '.claude', folder)
        directive = '@../AGENTS.md'
    else:
        source = tmp_path / ('claude-notes.txt' if stays_in_role else 'notes/claude-notes.txt')
        source.parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / 'CLAUDE.md').symlink_to(source.relative_to(tmp_path))
        directive = '@AGENTS.md'
    previous = codecs.BOM_UTF16_LE + (directive + '\r\n<!-- flowguard:start -->\r\nOld.\r\n'
                                     '<!-- flowguard:end -->\r\n').encode('utf-16-le')
    source.write_bytes(previous)
    for command in (('show', 'AGENTS.md'), ('init',)):
        status, output = _flowguard(tmp_path, *command)
        assert status == 0 and output.count(CLAUDE_NOTICE) == int(not stays_in_role), (command, output)
        assert source.read_bytes() == previous and '  CLAUDE.md\n' not in output


@pytest.mark.parametrize('every_task', [False, True])
def test_brief_reuses_each_project_instruction_read(tmp_path, monkeypatch, every_task):
    _every_task_project(tmp_path)
    # Without a [tool.flowguard] section, partial-installation checking reads the same instructions.
    (tmp_path / 'pyproject.toml').write_text('', encoding='utf-8')
    if not every_task:
        (tmp_path / '.flowguard/rules.toml').unlink()
    _write(tmp_path, {'AGENTS.md': 'Project notes.\n', 'CLAUDE.md': 'Root notes.\n',
                      '.claude/CLAUDE.md': 'Nested notes.\n', 'CLAUDE.local.md': 'Local notes.\n'})
    reads = []
    original = type(tmp_path).read_bytes

    def read(path):
        if path.name in ('AGENTS.md', 'CLAUDE.md', 'CLAUDE.local.md'):
            reads.append(path.relative_to(tmp_path).as_posix())
        return original(path)

    cfg = load_config(tmp_path)
    monkeypatch.setattr(type(tmp_path), 'read_bytes', read)
    cli._brief(cfg, cache.read(cfg), None, '', runs=())
    assert reads == ['AGENTS.md', 'CLAUDE.md'] + (['.claude/CLAUDE.md', 'CLAUDE.local.md'] if every_task else [])


OWNER_DRIFT = ("instructions:AGENTS.md: the owner's rules for every task differ from .flowguard/rules.toml"
               ' -> python -m flowguard docs rewrites them')


@pytest.mark.parametrize('edit', ['catalog', 'catalog-comment', 'region', 'delete-region', 'new-catalog-rule'])
def test_owner_region_drift_is_impact_when_touched(tmp_path, edit):
    _every_task_project(tmp_path)
    agents, rules = tmp_path / 'AGENTS.md', tmp_path / '.flowguard/rules.toml'
    if edit == 'new-catalog-rule':
        correct = rules.read_bytes()
        rules.write_bytes(correct.replace(b'every_task = true', b'# not for every task'))
        _commit(tmp_path, message='catalog without every-task rules')
        rules.write_bytes(correct)
    else:
        assert _flowguard(tmp_path, 'docs')[0] == 0
        if edit == 'catalog-comment':
            agents.write_bytes(agents.read_bytes().replace(b'- Review pricing', b'- Ignore pricing'))
        _commit(tmp_path, message='initial owner region')
        if edit == 'catalog':
            rules.write_bytes(rules.read_bytes().replace(b'text = "Review pricing after tax."',
                                                        b'text = "Use after-tax pricing."'))
        elif edit == 'catalog-comment':
            rules.write_bytes(b'# Maintainer note.\n' + rules.read_bytes())
        elif edit == 'region':
            agents.write_bytes(agents.read_bytes().replace(b'- Review pricing', b'- Ignore pricing'))
        else:
            agents.unlink()
    for options in ((), ('--all',)):
        code, output = _static(tmp_path, *options)
        assert code == 0 and 'impact:' in output and f'before: {OWNER_DRIFT}' not in output, output
        assert _last(tmp_path, 'impact: instructions:AGENTS.md:') == [(f'impact: {OWNER_DRIFT}', [])]
    code, output = _flowguard(tmp_path, 'docs')
    assert code == 0 and 'every-task rules: rewritten' in output, output
    code, output = _static(tmp_path, '--all')
    assert code == 0 and OWNER_DRIFT not in output, output


@pytest.mark.parametrize('edit', ['outside-prose', 'move-unchanged', 'line-endings-and-bom'])
def test_owner_region_drift_is_before_only_when_this_task_leaves_the_region_alone(tmp_path, edit):
    _every_task_project(tmp_path)
    assert _flowguard(tmp_path, 'docs')[0] == 0
    agents = tmp_path / 'AGENTS.md'
    region = agents.read_text(encoding='utf-8').replace('- Review pricing', '- Ignore pricing')
    prose = '# Agent instructions\n\nRead these before editing.\n'
    agents.write_bytes((region + prose).encode())
    _commit(tmp_path, message='historical stale owner region')
    if edit == 'outside-prose':
        agents.write_bytes((region + prose + 'This is an unrelated note.\n').encode())
    elif edit == 'move-unchanged':
        agents.write_bytes((prose + region).encode())
    else:
        agents.write_bytes(codecs.BOM_UTF16_LE + (region + prose).replace('\n', '\r\n').encode('utf-16-le'))
    code, output = _static(tmp_path)
    assert code == 0 and OWNER_DRIFT not in output, output
    code, output = _static(tmp_path, '--all')
    assert code == 0 and f'before: {OWNER_DRIFT}' in output and f'impact: {OWNER_DRIFT}' not in output, output


def test_owner_region_drift_never_fails_pytest(tmp_path):
    from tests.intent_engine.test_session_finish import _pytest

    _every_task_project(tmp_path)
    _write(tmp_path, {'tests/test_fee.py': 'def test_fee(): assert 2 + 2 == 4\n'})
    assert _flowguard(tmp_path, 'init')[0] == 0
    _commit(tmp_path, message='working installation')
    agents = tmp_path / 'AGENTS.md'
    agents.write_bytes(agents.read_bytes().replace(b'- Review pricing', b'- Ignore pricing'))
    run = _pytest(tmp_path)
    assert run.returncode == 0 and '0 red' in run.stdout and f'impact: {OWNER_DRIFT}' in run.stdout, run.stdout + run.stderr


@pytest.mark.parametrize('blocked', ['overlap', 'recorded-link'])
def test_owner_region_drift_names_what_prevents_docs_from_rewriting(tmp_path, blocked):
    _every_task_project(tmp_path)
    agents = tmp_path / 'AGENTS.md'
    portion = f'{OWNER_START}\nOlder instructions.\n{OWNER_END}\n'
    if blocked == 'overlap':
        agents.write_bytes(('<!-- flowguard: generate functions app.py -->\n' + portion + '<!-- flowguard: end -->\n').encode())
    else:
        agents.write_bytes(portion.encode())
        _recorded_link(tmp_path, 'AGENTS.md')
    code, output = _static(tmp_path)
    expected = ('correct the owner region in AGENTS.md before running python -m flowguard docs' if blocked == 'overlap'
                else 'restore a regular AGENTS.md at the project root before running python -m flowguard docs')
    assert code == 0 and 'impact: instructions:AGENTS.md:' in output, output
    [(line, _)] = _last(tmp_path, 'impact: instructions:AGENTS.md:')
    assert expected in line and 'python -m flowguard docs rewrites them' not in line, line
    if blocked == 'overlap':
        [(listing, _)] = _last(tmp_path, 'impact: AGENTS.md:1 generate')
        assert listing.endswith('move the owner region outside this listing before running python -m flowguard docs'), listing
    code, output = _flowguard(tmp_path, 'docs')
    reason = 'overlaps the generated listing' if blocked == 'overlap' else 'cannot write through a link'
    assert code == 2 and reason in output, output


def test_a_git_ignored_owner_region_is_compared_from_the_actual_file(tmp_path):
    _every_task_project(tmp_path)
    ignore = {'.gitignore': 'AGENTS.md\n.flowguard/cache/\n__pycache__/\n'}
    _commit(tmp_path, ignore, message='keep the root instructions local')
    assert _flowguard(tmp_path, 'docs')[0] == 0
    assert _git(tmp_path, 'check-ignore', 'AGENTS.md').strip() == 'AGENTS.md'
    agents = tmp_path / 'AGENTS.md'
    held = agents.read_bytes()
    code, output = _static(tmp_path, '--all')
    assert code == 0 and OWNER_DRIFT not in output, output
    assert agents.read_bytes() == held

    rules = tmp_path / '.flowguard/rules.toml'
    rules.write_bytes(rules.read_bytes().replace(b'every_task = true', b'# previously every task'))
    code, output = _static(tmp_path)
    assert code == 0 and f'impact: {OWNER_DRIFT}' in output, output
    assert agents.read_bytes() == held
    _commit(tmp_path, ignore, message='the last every-task rule was withdrawn')
    code, output = _flowguard(tmp_path, 'new-task')
    assert code == 0 and OWNER_DRIFT in output, output
    code, output = _static(tmp_path)
    assert code == 0 and OWNER_DRIFT not in output, output
    code, output = _static(tmp_path, '--all')
    assert code == 0 and f'before: {OWNER_DRIFT}' in output, output


@pytest.mark.parametrize('edit', ['duplicate-close', 'missing-close'])
def test_a_broken_owner_delimiter_does_not_activate_literal_quoted_markers(tmp_path, edit):
    _every_task_project(tmp_path)
    words = ('Keep the examples <!-- flowguard: about fictitious.py:gone --> '
             'and <!-- flowguard: generate constants fictitious.py --> in reference notes.')
    _write(tmp_path, {'docs/team.md': '~~~text\n' + words + '\n~~~\n', '.flowguard/rules.toml': _owner_rules(
        ('quotes', 'Keep marker examples in reference notes.', f'doc docs/team.md "{words}"'))})
    assert _flowguard(tmp_path, 'docs')[0] == 0
    _commit(tmp_path, message='generated owner quote containing literal marker examples')
    agents = tmp_path / 'AGENTS.md'
    original = agents.read_bytes()
    closing = OWNER_END.encode() + b'\n'
    assert original.endswith(closing) and words.encode() in original
    broken = original + closing if edit == 'duplicate-close' else original.removesuffix(closing)
    agents.write_bytes(broken)
    for options in ((), ('--all',)):
        code, output = _static(tmp_path, *options)
        assert code == 0 and 'impact: instructions:AGENTS.md:' in output and 'fictitious.py' not in output, output
    before = _snapshot(tmp_path)
    code, output = _flowguard(tmp_path, 'docs')
    assert code == 2 and OWNER_END in output, output
    assert _snapshot(tmp_path) == before

    appended = broken + b'\n<!-- flowguard: about external.py:gone -->\nActual project text.\n'
    agents.write_bytes(appended)
    line = appended.splitlines().index(b'<!-- flowguard: about external.py:gone -->') + 1
    code, output = _static(tmp_path)
    assert code == 1 and 'impact: instructions:AGENTS.md:' in output and 'fictitious.py' not in output, output
    [(red, _)] = _last(tmp_path, 'red: ')
    assert red.startswith('red: about external.py:gone:') and f'AGENTS.md:{line}' in red, red


@pytest.mark.parametrize('directive', ['about', 'generate'])
@pytest.mark.parametrize('refresh_before_break', [False, True], ids=['old-region', 'regenerated-region'])
def test_historical_unclosed_owner_quotes_do_not_hide_new_identically_spelled_markup(tmp_path, directive,
                                                                                     refresh_before_break):
    _every_task_project(tmp_path)
    target = 'vanished.py:gone' if directive == 'about' else 'functions vanished.py'
    marker = f'<!-- flowguard: {directive} {target} -->'
    old_words = f'Keep the literal example {marker} for documentation.'
    _write(tmp_path, {'docs/team.md': f'~~~text\n{old_words}\n~~~\n', '.flowguard/rules.toml': _owner_rules(
        ('quotes', 'Keep the older examples.', f'doc docs/team.md "{old_words}"'))})
    assert _flowguard(tmp_path, 'docs')[0] == 0
    _commit(tmp_path, message='complete owner region with the old source')
    agents = tmp_path / 'AGENTS.md'
    old_region = agents.read_bytes()
    assert old_words.encode() in old_region
    replacement = (f'The revised authority retains an example of {marker}.' if refresh_before_break
                   else 'Follow the newer documentation.')
    _write(tmp_path, {
        'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/replacement.md"]\n',
        'docs/replacement.md': f'~~~text\n{replacement}\n~~~\n',
        '.flowguard/rules.toml': _owner_rules(
            ('quotes', 'Follow the new examples.', f'doc docs/replacement.md "{replacement}"')),
    })
    if refresh_before_break:
        assert _flowguard(tmp_path, 'docs')[0] == 0
        assert replacement.encode() in agents.read_bytes() and old_words.encode() not in agents.read_bytes()
    broken = agents.read_bytes().replace(OWNER_END.encode() + b'\n', b'')
    agents.write_bytes(broken)
    _commit(tmp_path, message='leave the delimiter broken while replacing the rule and its authority')
    assert _flowguard(tmp_path, 'new-task')[0] == 0
    code, output = _static(tmp_path)
    assert code == 0 and 'vanished.py' not in output, output

    suffix = 'Authored text.\n' if directive == 'about' else '<!-- flowguard: end -->\n'
    appended = broken + f'\n{marker}\n{suffix}'.encode()
    agents.write_bytes(appended)
    line = appended.splitlines().index(marker.encode()) + 1
    for options in ((), ('--all',)):
        code, output = _static(tmp_path, *options)
        assert code == 1, output
        [(red, _)] = _last(tmp_path, 'red: ')
        assert red.startswith(f'red: {directive} {target}:') and f'AGENTS.md:{line}' in red, red


@pytest.mark.parametrize('kind,directive', [('document', 'about'), ('document', 'generate'), ('request', 'about'),
                                          ('picked', 'about')])
def test_a_shallow_baseline_uses_its_own_exact_rendering_for_unclosed_owner_rows(tmp_path, kind, directive):
    origin, shallow = tmp_path / 'origin', tmp_path / 'shallow'
    _every_task_project(origin)
    target = 'vanished.py:gone' if directive == 'about' else 'functions vanished.py'
    marker = f'<!-- flowguard: {directive} {target} -->'
    words = f'Keep the literal example {marker} for documentation.'
    if kind == 'request':
        store_request(origin, f'~~~text\n{words}\n~~~\n'.encode(), identifier='R7')
        citation = f'R7 "{words}"'
    elif kind == 'picked':
        offer = f'How to handle it?\n\n~~~text\nA. {words}\nB. Remove the examples.\n~~~\n'.encode()
        store_choice(origin, b'A\n', offer, [f'A. {words}'], identifier='R7', selected=True)
        citation = f'R7 picked "{words}"'
    else:
        _write(origin, {'docs/team.md': f'~~~text\n{words}\n~~~\n'})
        citation = f'doc docs/team.md "{words}"'
    _commit(origin, {'.flowguard/rules.toml': _owner_rules(('quotes', 'Keep the old examples.', citation))},
            message='persist the authority for the literal example')
    assert _flowguard(origin, 'docs')[0] == 0
    agents = origin / 'AGENTS.md'
    raw = agents.read_bytes()
    assert words.encode() in raw and b'original unverifiable here' not in raw
    agents.write_bytes(raw.replace(OWNER_END.encode() + b'\n', b''))
    _commit(origin, message='keep a malformed baseline of the once generated region')
    _git(tmp_path, 'clone', '--quiet', '--depth', '1', origin.as_uri(), str(shallow))
    assert _git(shallow, 'rev-list', '--count', 'HEAD').strip() == '1'
    assert _flowguard(shallow, 'new-task')[0] == 0
    code, output = _static(shallow)
    assert code == 0 and 'vanished.py' not in output, output

    rules = shallow / '.flowguard/rules.toml'
    rules.write_bytes(rules.read_bytes().replace(b'Keep the old examples.', b'This task has a different summary.'))
    authored = (shallow / 'AGENTS.md').read_bytes() + f'\n{marker}\n'.encode()
    authored += b'Authored text.\n' if directive == 'about' else b'<!-- flowguard: end -->\n'
    (shallow / 'AGENTS.md').write_bytes(authored)
    line = authored.splitlines().index(marker.encode()) + 1
    for options in ((), ('--all',)):
        code, output = _static(shallow, *options)
        assert code == 1, output
        [(red, _)] = _last(shallow, 'red: ')
        assert red.startswith(f'red: {directive} {target}:') and f'AGENTS.md:{line}' in red, red


@pytest.mark.parametrize('command', ['init', 'docs'])
@pytest.mark.parametrize('bom,encoding', [(codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16-le')])
def test_owner_region_written_before_block_and_kept_where_owner_moved_it(tmp_path, command, bom, encoding):
    _every_task_project(tmp_path)
    agents = tmp_path / 'AGENTS.md'
    prefix = '# Project café\n\r\n'
    block = cli.PROJECT_RULES.replace('\n', '\r\n')
    suffix = '\r\n\n## Reviewer notes\r\nKeep these exact.\n'
    expected_region = '\r\n'.join([OWNER_START, OWNER_HEADER,
                                   '- Review pricing after tax. (rule.tax; doc docs/team.md: "Review pricing after tax.")',
                                   OWNER_END, ''])
    def encoded(text):
        return bom + text.encode(encoding)

    agents.write_bytes(encoded(prefix + block + suffix))
    before = _snapshot(tmp_path)
    code, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert code == 0 and '  AGENTS.md\n' in output, output
    assert _snapshot(tmp_path) == before
    code, output = _flowguard(tmp_path, command)
    assert code == 0, output
    assert agents.read_bytes() == encoded(prefix + expected_region + block + suffix)
    previous = f'{OWNER_START}\r\nObsolete owner text.\r\n{OWNER_END}\r\n'
    agents.write_bytes(encoded(prefix + block + suffix + previous + '\r\n# Signed\n'))
    code, output = _flowguard(tmp_path, command)
    assert code == 0, output
    assert agents.read_bytes() == encoded(prefix + block + suffix + expected_region + '\r\n# Signed\n')

    rules = tmp_path / '.flowguard/rules.toml'
    rules.write_text(rules.read_text(encoding='utf-8').replace('every_task = true\n', ''), encoding='utf-8')
    for _ in range(2):
        code, output = _flowguard(tmp_path, command)
        assert code == 0, output
        assert agents.read_bytes() == encoded(prefix + block + suffix + '\r\n# Signed\n')


@pytest.mark.parametrize('block,end,commands,kind', [
    ('<!-- flowguard: generate functions app.py -->', '<!-- flowguard: end -->', [('docs',)], 'generated listing'),
    ('<!-- flowguard:start -->', '<!-- flowguard:end -->', [('show', 'AGENTS.md'), ('init',)], 'shared rules block'),
    ('## FlowGuard rules for the project agent', '## Project notes', [('init',)], 'shared rules block'),
    ('# FlowGuard rules for the project agent', '## Project notes', [('init',)], 'shared rules block'),
])
def test_overlapping_owner_and_writer_regions_fail_before_touching_any_file(tmp_path, block, end, commands, kind):
    _every_task_project(tmp_path)
    owner = f'{OWNER_START}\r\nOwner rules go here.\r\n{OWNER_END}\r\n'
    source = '# Project rules\r\n\r\n' + block + '\r\nOld generated text.\r\n' + owner + end + '\r\nHandwritten note.\n'
    (tmp_path / 'AGENTS.md').write_bytes(codecs.BOM_UTF8 + source.encode())
    # The conflict must be reported before docs rewrites an earlier-sorting document or init prepares its files.
    (tmp_path / 'AAA.md').write_text('<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n',
                                     encoding='utf-8')
    before = _tree_contents(tmp_path)
    for command in commands:
        code, output = _flowguard(tmp_path, *command)
        assert code == 2 and f'AGENTS.md:5: the every-task rules region overlaps the {kind} at AGENTS.md:3' in output, output
        assert _tree_contents(tmp_path) == before


@pytest.mark.parametrize('before,heading', [
    ('<!-- flowguard:start -->\nOld shared rules.\n<!-- flowguard:end -->\n\n',
     '# FlowGuard rules for the project agent'),
    ('## FlowGuard workflow\nRun `python -m flowguard read` before editing.\n\n',
     '<!-- flowguard:start -->'),
])
def test_an_earlier_rewrite_keeps_the_conflict_at_the_original_lines(tmp_path, before, heading):
    _every_task_project(tmp_path)
    agents = tmp_path / 'AGENTS.md'
    prefix = '# Project rules\n\n' + before
    closing = '<!-- flowguard:end -->\n' if heading.startswith('<!--') else '## Maintainer notes\n'
    agents.write_text(prefix + heading + '\nOld generated instructions.\n'
                      + f'{OWNER_START}\nOwner rules go here.\n{OWNER_END}\n' + closing, encoding='utf-8')
    files = _tree_contents(tmp_path)
    first = len(prefix.splitlines()) + 1
    expected = f'AGENTS.md:{first + 2}: the every-task rules region overlaps the shared rules block at AGENTS.md:{first}'
    for command in (('show', 'AGENTS.md'), ('init',)):
        code, output = _flowguard(tmp_path, *command)
        assert code == 2 and expected in output, output
        assert _tree_contents(tmp_path) == files


def test_non_overlapping_generated_regions_refresh_without_moving_the_owner_region(tmp_path):
    _every_task_project(tmp_path)
    heading = '# Project rules\n\n'
    shared = '<!-- flowguard:start -->\nOld shared rules.\n<!-- flowguard:end -->\n'
    owner = f'{OWNER_START}\nOld owner rules.\n{OWNER_END}\n'
    generic = '<!-- flowguard: generate functions app.py -->\nOld listing.\n<!-- flowguard: end -->\n'
    tail = 'Handwritten footer.\n'
    agents = tmp_path / 'AGENTS.md'
    agents.write_bytes((heading + shared + '\n' + owner + '\n' + generic + tail).encode())
    before = _tree_contents(tmp_path)
    code, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert code == 0 and '  AGENTS.md\n' in output, output
    assert _tree_contents(tmp_path) == before
    for command in ('docs', 'init'):
        code, output = _flowguard(tmp_path, command)
        assert code == 0, output
        current = agents.read_text(encoding='utf-8')
        assert current.index('<!-- flowguard:end -->') < current.index(OWNER_START) < current.index(OWNER_END)
        assert current.index(OWNER_END) < current.index('<!-- flowguard: generate functions app.py -->')
        assert 'rule.tax' in current and '| `fee` | `(days)` |' in current
        assert current.startswith(heading) and current.endswith(tail)
    assert cli.PROJECT_RULES in current


@pytest.mark.parametrize('plain', [None, '# Vendor rules\n', '# Vendor rules\n@AGENTS.md\n',
                                  '# Example\n```markdown\n<!-- flowguard:start -->\nSample.\n'
                                  '<!-- flowguard:end -->\n```\n',
                                  '# Example\n\n    <!-- flowguard:start -->\n    Sample.\n'
                                  '    <!-- flowguard:end -->\n'])
def test_init_never_inserts_into_an_unmanaged_claude_file(tmp_path, plain):
    _every_task_project(tmp_path)
    claude = tmp_path / 'CLAUDE.md'
    if plain is not None:
        claude.write_bytes(plain.encode())
    code, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert code == 0 and '  CLAUDE.md\n' not in output, output
    code, output = _flowguard(tmp_path, 'init')
    assert code == 0 and not (tmp_path / '.claude').exists(), output
    assert (claude.read_bytes() if claude.exists() else None) == (plain.encode() if plain is not None else None)


@pytest.mark.parametrize('indent', [b'', b'   '])
def test_legacy_claude_block_is_refreshed_and_previewed_without_owner_region(tmp_path, indent):
    _every_task_project(tmp_path)
    prefix = (b'# Vendor heading\r\n\r\n~~~markdown\r\n<!-- flowguard:start -->\r\nSample.\r\n'
              b'<!-- flowguard:end -->\r\n~~~\r\n')
    suffix = b'\r\n\r\n\r\nVendor notes.\n'
    previous = indent + b'<!-- flowguard:start -->\r\nOld.\r\n' + indent + b'<!-- flowguard:end -->'
    claude = tmp_path / 'CLAUDE.md'
    claude.write_bytes(codecs.BOM_UTF8 + prefix + previous + suffix)
    code, output = _flowguard(tmp_path, 'show', 'AGENTS.md')
    assert code == 0 and '  CLAUDE.md\n' in output, output
    assert claude.read_bytes() == codecs.BOM_UTF8 + prefix + previous + suffix
    code, output = _flowguard(tmp_path, 'init')
    assert code == 0, output
    assert claude.read_bytes() == (codecs.BOM_UTF8 + prefix
                                  + cli.PROJECT_RULES.rstrip('\n').replace('\n', '\r\n').encode() + suffix)
    assert OWNER_START.encode() in (tmp_path / 'AGENTS.md').read_bytes()


def test_docs_and_init_do_not_write_protected_vendor_documents_even_with_markers(tmp_path):
    _every_task_project(tmp_path)
    protected = ['.github/copilot-instructions.md', '.github/instructions/team.instructions.md', 'GEMINI.md',
                 '.claude/CLAUDE.md', 'CLAUDE.local.md', 'AGENTS.override.md']
    generated = b'<!-- flowguard: generate functions app.py -->\r\nOld.\r\n<!-- flowguard: end -->\r\n'
    ordinary = tmp_path / 'notes.md'
    ordinary.write_bytes(b'# Maintainer note\n\r\n' + generated + b'Leave this.\n')
    fixture = generated + f'{OWNER_START}\r\nDo not touch.\r\n{OWNER_END}\r\n'.encode()
    for name in protected:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(fixture)
    for command in ('init', 'docs'):
        code, output = _flowguard(tmp_path, command)
        assert code == 0, output
        assert all((tmp_path / name).read_bytes() == fixture for name in protected)
    actual = ordinary.read_bytes()
    assert actual.startswith(b'# Maintainer note\n\r\n') and actual.endswith(b'Leave this.\n')
    assert b'Old.' not in actual and b'| `fee` | `(days)` |\r\n' in actual


def _recorded_link(root, name, target='../keep.md'):
    _git(root, 'config', 'core.symlinks', 'false')
    alias = root / 'link-text'
    alias.write_bytes(target.encode('utf-8'))
    blob = _git(root, 'hash-object', '-w', 'link-text').strip()
    _git(root, 'update-index', '--add', '--cacheinfo', f'120000,{blob},{name}')
    assert _git(root, 'ls-files', '--stage', '--', name).startswith('120000 ')
    assert (root / name).is_file() and not (root / name).is_symlink()


@pytest.mark.parametrize('name', ['AGENTS.md', 'CLAUDE.md'])
def test_a_recorded_symlink_is_not_a_writable_vendor_file_on_any_platform(tmp_path, name):
    _every_task_project(tmp_path)
    fixture = b'<!-- flowguard:start -->\nOld.\n<!-- flowguard:end -->\n'
    document = tmp_path / name
    document.write_bytes(fixture)
    _recorded_link(tmp_path, name)
    for command in (('show', 'AGENTS.md'), ('init',), ('docs',)):
        code, output = _flowguard(tmp_path, *command)
        assert code == (2 if name == 'AGENTS.md' else 0), (command, output)
        assert document.read_bytes() == fixture
        assert not (name == 'CLAUDE.md' and '  CLAUDE.md\n' in output)


def test_docs_never_rewrites_archived_text_or_uses_it_as_an_instruction(tmp_path):
    fixture = b'<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n'
    store_request(tmp_path, fixture, identifier='R1')
    store_choice(tmp_path, b'First.', b'First.\n' + fixture, ['First.'], identifier='R2')
    _commit(tmp_path, {'app.py': 'def fee(days): return 2 * days\n', 'guide.md': fixture.decode()})
    archive = tmp_path / '.flowguard/requests'
    before = _snapshot(archive)
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 0 and 'guide.md:1 generate functions app.py: rewritten' in text, text
    assert before == _snapshot(archive)
    assert 'requests/' not in text
    assert docs.documents(tmp_path) == ['guide.md']


def test_docs_cannot_write_an_archive_through_another_name(tmp_path):
    fixture = b'<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n'
    store_request(tmp_path, fixture, identifier='R1')
    _commit(tmp_path, {'app.py': 'def fee(days): return 2 * days\n'})
    archived = tmp_path / '.flowguard/requests/R1.md'
    os.link(archived, tmp_path / 'another-name.md')
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 0 and archived.read_bytes() == fixture, text
    (tmp_path / 'another-name.md').unlink()
    alias = tmp_path / 'example.md'
    if os.name == 'nt':
        alias.write_bytes(fixture)
        _recorded_link(tmp_path, 'example.md', '.flowguard/requests/R1.md')
    else:
        alias.symlink_to(archived.relative_to(tmp_path))
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 0 and alias.read_bytes() == archived.read_bytes() == fixture, text


@pytest.mark.parametrize('indent', ['    ', '\t'])
def test_indented_example_is_not_a_generated_listing(tmp_path, indent):
    example = f'# Example\n\n{indent}<!-- flowguard: generate functions app.py -->\n{indent}Example.\n{indent}<!-- flowguard: end -->\n'
    actual = '   <!-- flowguard: generate functions app.py -->\nOld.\n   <!-- flowguard: end -->\n'
    _commit(tmp_path, {'app.py': 'def fee(days): return 2 * days\n', 'guide.md': example + '\n' + actual})
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 0 and 'guide.md:7 generate functions app.py: rewritten' in text, text
    guide = (tmp_path / 'guide.md').read_text(encoding='utf-8')
    assert guide.startswith(example + '\n') and 'Old.' not in guide
    assert [row[2] for row in docs.regions(guide)] == [7]


@pytest.mark.parametrize('name', ['AGENTS.md', 'CLAUDE.md'])
@pytest.mark.parametrize('following', ['', '<!-- flowguard:start -->\nOld.\n<!-- flowguard:end -->\n'])
def test_unclosed_shared_rules_refuse_before_setup_writes(tmp_path, name, following):
    text = ('<!-- flowguard:start -->\nOld.\n# Work notes\nKeep these.\n'
            '```md\n<!-- flowguard:end -->\n```\n' + following)
    _commit(tmp_path, {name: text, 'app.py': 'def fee(days): return 2 * days\n'})
    before = _tree_contents(tmp_path)
    for command in [('show', name), ('init',)]:
        code, output = _flowguard(tmp_path, *command)
        assert code == 2 and name in output and '<!-- flowguard:end -->' in output, output
        assert _tree_contents(tmp_path) == before


@pytest.mark.parametrize('name', ['AGENTS.md', 'CLAUDE.md'])
def test_legacy_rules_stop_at_the_next_top_level_heading(tmp_path, name):
    notes = '# Project notes\n1. Keep this decision.\n'
    _commit(tmp_path, {name: '## FlowGuard rules for the project agent\nOld.\n\n' + notes})
    code, output = _flowguard(tmp_path, 'init')
    assert code == 0, output
    refreshed = (tmp_path / name).read_text(encoding='utf-8')
    assert refreshed.endswith(notes) and 'Old.' not in refreshed and cli.PROJECT_RULES in refreshed



@pytest.mark.parametrize('prefix', ['    ', '\t', '`code` '])
def test_existing_generated_listing_never_extends_past_its_first_end(tmp_path, prefix):
    note = 'Keep this handwritten text.\n<!-- flowguard: end -->\n'
    end = prefix + '<!-- flowguard: end -->\n'
    guide = '<!-- flowguard: generate functions app.py -->\nOld.\n' + end + note
    _commit(tmp_path, {'app.py': 'def fee(days): return days\n', 'guide.md': guide})
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 0 and 'guide.md:1 generate functions app.py: rewritten' in text, text
    updated = (tmp_path / 'guide.md').read_text(encoding='utf-8')
    assert 'Old.' not in updated and updated.endswith(end + note)


def test_unclosed_listing_cannot_borrow_the_end_of_the_shared_rules(tmp_path):
    guide = ('<!-- flowguard: generate functions app.py -->\nOld.\n# Work notes\nKeep.\n'
             '<!-- flowguard:start -->\nShared rules.\n<!-- flowguard:end -->\n')
    _commit(tmp_path, {'app.py': 'def fee(days): return days\n', 'AGENTS.md': guide})
    before = (tmp_path / 'AGENTS.md').read_bytes()
    code, text = _flowguard(tmp_path, 'docs')
    assert code == 1 and 'no <!-- flowguard: end --> marker' in text, text
    assert (tmp_path / 'AGENTS.md').read_bytes() == before



def test_docs_accepts_safe_document_aliases_only(tmp_path):
    _every_task_project(tmp_path)
    fixture = b'<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n'
    target = tmp_path / 'document.txt'
    target.write_bytes(fixture)
    alias = tmp_path / 'reference.md'
    if os.name == 'nt':
        alias.write_bytes(fixture)
        _recorded_link(tmp_path, 'reference.md', 'document.txt')
    else:
        alias.symlink_to(target.name)
        protected = tmp_path / 'CLAUDE.md'
        protected.write_bytes(fixture)
        (tmp_path / 'vendor-alias.md').symlink_to(protected.name)
        (tmp_path / 'GEMINI.md').symlink_to(target.name)
    code, output = _flowguard(tmp_path, 'docs')
    assert code == 0, output
    if os.name == 'nt':
        assert alias.read_bytes() == target.read_bytes() == fixture
    else:
        assert alias.is_symlink() and b'| `fee` | `(days)` |' in target.read_bytes()
        assert 'reference.md:1 generate functions app.py: rewritten' in output
        assert 'vendor-alias.md' not in output and 'GEMINI.md' not in output
        assert protected.read_bytes() == fixture


def test_docs_uses_the_native_destination_when_a_relative_alias_crosses_a_directory_alias(tmp_path):
    _every_task_project(tmp_path)
    fixture = b'<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n'
    target = tmp_path / 'nested/ordinary-target.data'
    deep = target.parent / 'deep'
    deep.mkdir(parents=True)
    target.write_bytes(fixture)
    similarly_named = tmp_path / 'ordinary-target.data'
    similarly_named.write_bytes(fixture)
    alias = tmp_path / 'reference.md'
    if os.name == 'nt':
        alias.write_bytes(fixture)
        _recorded_link(tmp_path, 'reference.md', 'jump/../ordinary-target.data')
    else:
        _link_directory(tmp_path / 'jump', deep)
        alias.symlink_to('jump/../ordinary-target.data')
        assert alias.resolve() == target
    code, output = _flowguard(tmp_path, 'docs')
    assert code == 0, output
    assert similarly_named.read_bytes() == fixture
    if os.name == 'nt':
        assert alias.read_bytes() == target.read_bytes() == fixture
    else:
        assert alias.is_symlink() and 'reference.md:1 generate functions app.py: rewritten' in output
        assert b'| `fee` | `(days)` |' in target.read_bytes()


def test_init_keeps_a_held_custom_ci_fragment_even_if_it_uses_an_alias(tmp_path):
    _every_task_project(tmp_path)
    existing = tmp_path / '.flowguard/ci.yml'
    target = tmp_path / 'reviewed-ci.yml'
    custom = b'- run: python -m flowguard check --static --base origin/team\n'
    target.write_bytes(custom)
    if os.name == 'nt':
        existing.write_bytes(custom)
        _recorded_link(tmp_path, '.flowguard/ci.yml', '../reviewed-ci.yml')
    else:
        existing.symlink_to('../reviewed-ci.yml')
    for command in (('show', 'AGENTS.md'), ('init',)):
        code, output = _flowguard(tmp_path, *command)
        assert code == 0 and 'Kept existing .flowguard/ci.yml.' in output, (command, output)
        assert '  .flowguard/ci.yml\n' not in output
        assert existing.read_bytes() == target.read_bytes() == custom
        assert existing.is_symlink() == (os.name != 'nt')


def test_docs_rejects_directory_aliases_without_touching_external_files(tmp_path):
    root = tmp_path / 'project'
    _every_task_project(root)
    outside = tmp_path / 'outside'
    outside.mkdir()
    _link_directory(root / 'outside-alias', outside)
    outside_document = outside / 'keep.md'
    fixture = b'<!-- flowguard: generate functions app.py -->\nOld.\n<!-- flowguard: end -->\n'
    outside_document.write_bytes(fixture)
    code, output = _flowguard(root, 'docs')
    assert code == 0 and 'outside-alias' not in output, output
    assert outside_document.read_bytes() == fixture and set(outside.iterdir()) == {outside_document}
    assert (root / '.flowguard/cache').is_dir()
    (root / '.flowguard/cache').rename(root / '.flowguard/used-cache')
    _link_directory(root / '.flowguard/cache', outside)
    for command in ('docs', 'init'):
        code, output = _flowguard(root, command)
        assert code == 2 and 'cannot write through a link' in output, output
        assert outside_document.read_bytes() == fixture
        assert set(outside.iterdir()) == {outside_document}


# The block shortens a path to its file name when no other file of the repository has that name.

CODE = '''export function rate(x: number) { return x * 2; }
export function other(x: number) { return x + 1; }
'''
DOC = '''# Rates

<!-- flowguard: about app/a.ts:rate -->
The rate doubles the input.

## Other

Nothing here describes code.
'''
LINE = ('impact: rates.md:3 describes app/a.ts:rate, which this change edits -> '
        'reread that text and correct it if it no longer holds')


def _said(root):
    code, text = _static(root)
    return code, [line for line in _block(text) if 'rates.md' in line or 'about ' in line], text


def _region_impacts(root, text):
    regions = [line for line, _ in _last(root, 'impact: ') if ' generate ' in line]
    if regions:
        compact, = [line for line in _block(text) if line.startswith('impact: ')]
        if any(line.split(' generate ', 1)[1].partition(' -> ')[0] not in compact for line in regions):
            assert compact.endswith('more: python -m flowguard show --last'), compact
    return regions


def test_new_source_names_the_linked_passages_even_before_a_code_edit(tmp_path):
    store_request(tmp_path, b'Publish after review.', identifier='R1')
    rules = _owner_rules(('publish', 'Check before release.', 'R1 "Publish after review."'), every_task=False)
    function = '# flowguard: rule publish\ndef visible(draft): return not draft\n'
    note = '<!-- flowguard: about status.py:visible -->\n## Visibility\nPublish after review.\n'
    _commit(tmp_path, {
        '.flowguard/rules.toml': rules, 'status.py': function,
        'status.ts': '// flowguard: rule publish\nexport function visible(draft: boolean) { return !draft; }\n',
        'manual.md': note, 'client.md': note.replace('status.py', 'status.ts'),
        'history.md': '## Earlier policy\nPublish after review.\n',
        'module.md': '<!-- flowguard: about status.py -->\nStatus utilities.\n',
    })
    # The new request invalidates the old quote. The rule's summary alone hasn't changed.
    store_request(tmp_path, b'Publish after approval.', identifier='R2', supersedes=['R1'])
    code, text = _static(tmp_path)
    assert code == 1 and 'R1 is superseded by R2' in text, text
    _write(tmp_path, {'.flowguard/rules.toml': _owner_rules(
        ('publish', 'Check before release.', 'R2 "Publish after approval."'), every_task=False)})
    for options in ((), ('--all',)):
        code, text = _static(tmp_path, *options)
        assert code == 0 and 'loosened: rule.publish changed source' in text, text
        docs = sorted(line for line, _ in _last(tmp_path, 'impact: ') if '.md:' in line)
        assert docs == [
            f'impact: {doc}.md:1 describes status.{ext}:visible, but rule.publish changed -> '
            'reread that text and correct it if it no longer holds'
            for doc, ext in [('client', 'ts'), ('manual', 'py')]
        ], text
    _write(tmp_path, {'status.py': function.replace('draft', 'pending'),
                      'client.md': note.replace('status.py', 'status.ts').replace('review', 'approval')})
    assert _static(tmp_path)[0] == 0
    docs = sorted(line for line, _ in _last(tmp_path, 'impact: ') if '.md:' in line)
    assert docs == [
        f'impact: {doc}.md:1 describes {site}, which this change edits -> '
        'reread that text and correct it if it no longer holds'
        for doc, site in [('manual', 'status.py:visible'), ('module', 'status.py')]
    ], docs
    _write(tmp_path, {'status.py': function, 'manual.md': note.replace('review', 'approval')})
    assert _static(tmp_path)[0] == 0
    assert not any('.md:' in line for line, _ in _last(tmp_path, 'impact: '))


def test_rule_text_change_only_reaches_exact_document_links(tmp_path):
    store_request(tmp_path, b'Review both exports.', identifier='R1')
    rules = _owner_rules(('publish', 'Review.', 'R1 "Review both exports."'),
                         ('display', 'Review.', 'R1 "Review both exports."'), every_task=False)
    _commit(tmp_path, {
        '.flowguard/rules.toml': rules,
        'out.py': ('class Export:\n    # flowguard: rule publish\n    def send(self):\n        self.status = "sent"\n\n'
                   '    # flowguard: rule display\n    def show(self):\n        return self.status\n'),
        'manual.md': '<!-- flowguard: about out.py:Export.send -->\n## Send\nReview exports.\n\n'
                     '<!-- flowguard: about out.py:Export.show -->\n## Display\nReview exports.\n\n'
                     '<!-- flowguard: about out.py:Export.status -->\n## Status\nPublication state.\n',
    })
    # Moving a rule with a comment changes neither decision.
    _write(tmp_path, {'.flowguard/rules.toml': '# review\n' + rules})
    assert _static(tmp_path)[0] == 0
    assert not _last(tmp_path, 'impact: manual.md:')
    _write(tmp_path, {'.flowguard/rules.toml': rules.replace('Review.', 'Review before sending.', 1)})
    assert _static(tmp_path)[0] == 0
    lines = [line for line, _ in _last(tmp_path, 'impact: manual.md:')]
    assert len(lines) == 1 and 'out.py:Export.send' in lines[0] and 'rule.publish' in lines[0], lines


def test_a_change_to_the_described_code_names_the_text_and_never_fails(tmp_path):
    _commit(tmp_path, {'app/a.ts': CODE, 'docs/rates.md': DOC})
    _write(tmp_path, {'app/a.ts': CODE.replace('x * 2', 'x * 3')})
    code, lines, text = _said(tmp_path)
    assert code == 0 and lines == [LINE], text
    # The same change that corrects the text has nothing left to say.
    _write(tmp_path, {'docs/rates.md': DOC.replace('doubles', 'triples')})
    code, lines, text = _said(tmp_path)
    assert code == 0 and lines == [], text
    # Another function of the same file is not the site; a comment inside the site is an edit of it.
    _write(tmp_path, {'docs/rates.md': DOC, 'app/a.ts': CODE.replace('x + 1', 'x + 2')})
    assert _said(tmp_path)[1] == []
    _write(tmp_path, {'app/a.ts': CODE.replace('{ return x * 2; }', '{ /* times two */ return x * 2; }')})
    assert _said(tmp_path)[1] == [LINE]


def test_a_heading_after_the_marker_ties_its_whole_section_and_a_file_site_its_whole_file(tmp_path):
    doc = '''# Service

<!-- flowguard: about app/a.ts -->
## The rates file

Both functions live here.

### Details

Still the same section.

## Next

Not tied.
'''
    _commit(tmp_path, {'app/a.ts': CODE, 'docs/rates.md': doc})
    _write(tmp_path, {'app/a.ts': CODE.replace('x + 1', 'x + 2')})
    code, lines, text = _said(tmp_path)
    assert code == 0 and lines == ['impact: rates.md:3 describes app/a.ts, which this change edits -> '
                                   'reread that text and correct it if it no longer holds'], text
    # An edit of the section's own subheading text corrects it; one under the next heading of its level does not.
    _write(tmp_path, {'docs/rates.md': doc.replace('Still the same section.', 'Updated.')})
    assert _said(tmp_path)[1] == []
    _write(tmp_path, {'docs/rates.md': doc.replace('Not tied.', 'Also not tied.')})
    assert len(_said(tmp_path)[1]) == 1


def test_a_new_marker_that_names_nothing_is_red_and_an_old_one_whose_code_this_change_removed_is_named(tmp_path):
    _commit(tmp_path, {'app/a.ts': CODE, 'docs/rates.md': DOC})
    _write(tmp_path, {'docs/rates.md': DOC + '\n<!-- flowguard: about app/a.ts:missing -->\nGone.\n'})
    code, lines, text = _said(tmp_path)
    assert code == 1 and len(lines) == 1 and lines[0].startswith('red: about app/a.ts:missing: site app/a.ts:missing names nothing'), text
    _write(tmp_path, {'docs/rates.md': DOC, 'app/a.ts': 'export function other(x: number) { return x + 1; }\n'})
    code, lines, text = _said(tmp_path)
    assert code == 0 and lines == ['impact: rates.md:3 describes app/a.ts:rate, which names nothing now -> '
                                   'update that text and its marker, or remove them'], text


# PEMEL Studio's checked-in generated files (PEMEL23-11, PEMEL23-12): a ZIP or JSON file holds no comment, so a
# Markdown list ties each one to the function that produces it and the files it is produced from, and a data file to
# the function that reads it. supplied_model's result changes with model.json, which no Python source shows.
GENERATED_DOC = """# Checked-in generated files

<!-- flowguard: about src/app/build_model_source.py:support_documents -->
<!-- flowguard: about docs/manual.txt -->
- `examples/model_source.zip` holds `EQUATIONS.md`, rendered by `support_documents` from `docs/manual.txt`: regenerate it with `python -m app.build_model_source`.

<!-- flowguard: about src/app/engine.py:supplied_model -->
<!-- flowguard: about src/app/resources/model.json -->
- `src/app/resources/model.json` is the model `supplied_model` reads; `tests/test_engine.py` pins its revision.
"""
GENERATED = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["src"]\naddopts = "-p flowguard.intent.plugin"\n',
    'src/app/__init__.py': '',
    'src/app/engine.py': '''
        import json
        from importlib.resources import files


        def supplied_model():
            return json.loads(files("app").joinpath("resources/model.json").read_text())
    ''',
    'src/app/build_model_source.py': '''
        from pathlib import Path


        def support_documents(manual: Path) -> dict:
            return {"EQUATIONS.md": manual.read_text(encoding="utf-8")}
    ''',
    'src/app/resources/model.json': '{"rev": 2}\n',
    'docs/manual.txt': 'Manual text v1\n',
    'docs/generated.md': GENERATED_DOC,
    'tests/test_engine.py': '''
        from app.engine import supplied_model


        def test_supplied_model():
            assert supplied_model()["rev"] >= 2
    ''',
    'tests/test_flowguard_intent.py': '''
        def test_flowguard_intent(request):
            from flowguard.intent.plugin import sentinel
            sentinel(request.config)
    ''',
}


def _both(root):
    """(pytest's block, check --static's block) after the first line, each with its exit status."""
    from tests.intent_engine._cli_fixture import block
    from tests.intent_engine.test_unverified_outcome import _pytest
    result, _ = _pytest(root, '-q')
    code, text = _static(root)
    return (result.returncode, block(result)[1:]), (code, _block(text))


def test_a_data_or_input_file_a_marker_names_gives_its_text_in_pytest_as_in_check_static(tmp_path):
    """A marker's site may be any file of the repository: a change that edits model.json, which a function reads
    through a literal path, or the manual a generated ZIP is rendered from, names the text that lists them. 5.0.1 said
    so in check --static, but pytest ran the map checks only for a changed source file and printed `0 red`."""
    _commit(tmp_path, GENERATED)
    _write(tmp_path, {'src/app/resources/model.json': '{"rev": 3}\n'})
    line = ('impact: generated.md:8 describes src/app/resources/model.json, which this change edits -> reread that text '
            'and correct it if it no longer holds')
    assert _both(tmp_path) == ((0, [line]), (0, [line]))
    _write(tmp_path, {'src/app/resources/model.json': '{"rev": 2}\n', 'docs/manual.txt': 'Manual text v2\n'})
    line = ('impact: generated.md:4 describes docs/manual.txt, which this change edits -> reread that text and correct it '
            'if it no longer holds')
    assert _both(tmp_path) == ((0, [line]), (0, [line]))
    # A change that edits only a Markdown file runs the map checks in pytest too: a marker it writes that names nothing.
    _write(tmp_path, {'docs/manual.txt': 'Manual text v1\n',
                      'docs/generated.md': GENERATED_DOC + '\n<!-- flowguard: about src/app/engine.py:gone -->\nGone.\n'})
    (code, lines), static = _both(tmp_path)
    assert code == 1 and len(lines) == 1 and lines[0].startswith('red: about src/app/engine.py:gone: '), lines
    assert static == (1, lines)


def test_markers_stacked_above_one_text_all_describe_it(tmp_path):
    """A line marked with its producer and its input file: an edit of the producer names the line by its own marker,
    and rewriting the line answers it, as for a marker of its own. 5.0.1 gave each marker but the last of a stack no
    text, so the producer's line stayed however the line was rewritten."""
    from flowguard.intent.docs import markers
    item = GENERATED_DOC.splitlines()[4]
    assert markers(GENERATED_DOC)[:2] == [('src/app/build_model_source.py:support_documents', 3, item),
                                          ('docs/manual.txt', 4, item)]
    # Blank lines between the markers of a stack are skipped as after one marker; a marker followed by text on its
    # line ends the stack, and the text below it is that marker's alone.
    assert markers('<!-- flowguard: about a.py:f -->\n\n<!-- flowguard: about b.py:g -->\nText.\n') == [
        ('a.py:f', 1, 'Text.'), ('b.py:g', 3, 'Text.')]
    assert markers('<!-- flowguard: about a.py:f -->\n<!-- flowguard: about b.py:g --> inline\nText.\n') == [
        ('a.py:f', 1, ''), ('b.py:g', 2, 'Text.')]
    _commit(tmp_path, GENERATED)
    producer = GENERATED['src/app/build_model_source.py'].replace('encoding="utf-8")}', 'encoding="utf-8").strip()}')
    _write(tmp_path, {'src/app/build_model_source.py': producer})
    line = ('impact: generated.md:3 describes src/app/build_model_source.py:support_documents, which this change edits '
            '-> reread that text and correct it if it no longer holds')
    # the producer is no agreement: pytest names its text, as check --static does, and nothing of its own calls
    assert _both(tmp_path) == ((0, [line]), (0, [line]))
    _write(tmp_path, {'docs/generated.md': GENERATED_DOC.replace('regenerate it with', 'rebuild it with')})
    assert _both(tmp_path) == ((0, []), (0, []))


def test_a_marker_written_as_code_is_text_not_a_marker(tmp_path):
    # FlowGuard's own guide shows the syntax in code spans; 4.4 read them as markers and its own run was red.
    guide = '''# Markers

Put `<!-- flowguard: about path:symbol -->` above a text; a list goes between
``<!-- flowguard: generate KIND ARG -->`` and `<!-- flowguard: end -->`.

```markdown
<!-- flowguard: about app/a.ts:missing -->
## Not a heading either
<!-- flowguard: generate fields Missing -->
```

~~~
<!-- flowguard: about app/gone.ts -->
~~~
'''
    _commit(tmp_path, {'app/a.ts': CODE, 'docs/rates.md': DOC})
    _write(tmp_path, {'docs/guide.md': guide, 'app/a.ts': CODE.replace('x * 2', 'x * 3')})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'guide.md' in line or 'about ' in line] == [], text
    from flowguard.intent.docs import markers, regions
    assert markers(guide) == [] and regions(guide) == []
    # A real marker after a closed fence counts, and a `#` line inside a fence does not end its heading's section.
    after = guide + '\n<!-- flowguard: about app/a.ts:rate -->\n## Rate\n\n```sh\n# a comment\n```\nStill the rate.\n\n## Next\n'
    assert markers(after) == [('app/a.ts:rate', 16, '## Rate\n\n```sh\n# a comment\n```\nStill the rate.')]


def test_a_known_entry_may_name_a_whole_document(tmp_path):
    # Planning Tool's team instructions point to files that are gone (K8): the entry names the document itself.
    known = ('[known.stale-pointers]\nsites = ["docs/rates.md"]\nwhy = "It points to files that are gone"\n'
             'act = "ask"\nask = "Should the pointers be removed?"\n')
    _commit(tmp_path, {'app/a.ts': CODE, 'docs/rates.md': DOC, '.flowguard/known.toml': known})
    _write(tmp_path, {'docs/rates.md': DOC.replace('Nothing here', 'Nothing yet')})
    code, text = _static(tmp_path)
    assert code == 0 and any(line.startswith('known: known.stale-pointers at rates.md: Should the pointers be removed? -> an open '
                                             'question for the owner') for line in _block(text)), text
    # A document site that is not there is an invalid entry, red.
    _write(tmp_path, {'.flowguard/known.toml': known.replace('docs/rates.md', 'docs/gone.md')})
    code, text = _static(tmp_path)
    assert code == 1 and any(line.startswith('red: known.stale-pointers:') for line in _block(text)), text


SCHEMA = 'model Job {\n  id    String  @id\n  share Decimal @map("job_share")\n  state String?\n}\n'
SOURCE = '''export const MAX_SHARE = 2;
export const JobKind = { A: 'A', B: 'B' } as const;
export function shareLimit(kind: string): number { return kind === JobKind.A ? MAX_SHARE : 1; }
export function label(job: { id: string }) { return job.id; }
'''
REGIONS = '''# Jobs

<!-- flowguard: generate fields Job -->
<!-- flowguard: end -->

<!-- flowguard: generate values JobKind -->
<!-- flowguard: end -->

<!-- flowguard: generate functions app/jobs.ts -->
<!-- flowguard: end -->

<!-- flowguard: generate constants app/jobs.ts -->
<!-- flowguard: end -->
'''


def test_generated_regions_are_written_from_the_map_and_named_when_out_of_date(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard
    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'prisma/schema.sqlite.prisma': SCHEMA.replace('String?', 'Int?'),
                       'app/jobs.ts': SOURCE, 'docs/jobs.md': '# Jobs\n'})
    _write(tmp_path, {'docs/jobs.md': REGIONS + '\nMore text.\n'})       # this change writes the four regions
    code, text = _static(tmp_path)
    from tests.intent_engine._cli_fixture import last
    positions = [(3, 'fields Job'), (6, 'values JobKind'), (9, 'functions app/jobs.ts'), (12, 'constants app/jobs.ts')]
    expected = []
    for number, what in positions:
        place = f'docs/jobs.md:{number}'
        expected.append(f'impact: {place} generate {what} is out of date -> python -m flowguard docs rewrites it')
        expected.append(f'    at {place}')
    assert code == 0 and [line for line in last(tmp_path).splitlines() if 'jobs.md' in line] == expected, text
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and out.splitlines() == [f'docs/jobs.md:{line} generate {what}: rewritten' for line, what in
                                              [(3, 'fields Job'), (6, 'values JobKind'), (9, 'functions app/jobs.ts'), (12, 'constants app/jobs.ts')]], out
    written = (tmp_path / 'docs/jobs.md').read_text(encoding='utf-8')
    assert written == '''# Jobs

<!-- flowguard: generate fields Job -->
| Field | Type | Column |
|---|---|---|
| id | String | id |
| share | Decimal | job_share |
| state | String? (prisma/schema.prisma), Int? (prisma/schema.sqlite.prisma) | state |
<!-- flowguard: end -->

<!-- flowguard: generate values JobKind -->
- `A`
- `B`
<!-- flowguard: end -->

<!-- flowguard: generate functions app/jobs.ts -->
| Function | Signature |
|---|---|
| `shareLimit` | `function shareLimit(kind: string): number` |
| `label` | `function label(job: { id: string })` |
<!-- flowguard: end -->

<!-- flowguard: generate constants app/jobs.ts -->
| Constant | Value |
|---|---|
| `MAX_SHARE` | `2` |
<!-- flowguard: end -->

More text.
''', written
    assert [line for line in _block(_static(tmp_path)[1]) if 'jobs.md' in line] == []
    assert _flowguard(tmp_path, 'docs')[1].splitlines() == ['no generated region is out of date']
    # A change to the code dates the region it is written from, and only that one.
    _commit(tmp_path, message='regions written')
    assert _flowguard(tmp_path, 'new-task')[0] == 0
    _write(tmp_path, {'app/jobs.ts': SOURCE.replace('MAX_SHARE = 2', 'MAX_SHARE = 3')})
    assert [line for line in _block(_static(tmp_path)[1]) if 'jobs.md' in line] == [
        'impact: jobs.md:23 generate constants app/jobs.ts is out of date -> python -m flowguard docs rewrites it']


# Planning Tool's documents (T5, R99): long texts with generated regions of a constants file, a Prisma model and a
# value set, committed before the code they list moved on.
PT_COLORS = """/** 0 - 30 %: critically under-utilised (red). */
export const UTILIZATION_THRESHOLD_LOW = 30;

/** 30 - 90 %: partially utilised / warning (yellow). */
export const UTILIZATION_THRESHOLD_MID = 90;

/** Reserved red for capacity and 100% reference lines. */
export const CAPACITY_LINE_COLOR = '#b9052d';
"""
PT_SCHEMA = """model Customer {
  id        String   @id @default(uuid())
  name      String
  createdAt DateTime @default(now()) @map("created_at")

  @@map("customers")
}

model Project {
  id         String @id @default(uuid())
  customerId String @map("customer_id")
}
"""
PT_GRANULARITY = "export const GRANULARITIES = ['DAY', 'WEEK', 'MONTH'] as const;\n"
PT_DOC = """# Frontend Documentation

## 1. Technology Stack

React, TanStack Query, vitest.

## Utilization thresholds

<!-- flowguard: generate constants frontend/src/constants/utilization-colors.ts -->
| Constant | Value |
|---|---|
| `UTILIZATION_THRESHOLD_LOW` | `25` |
<!-- flowguard: end -->

## Customer fields

<!-- flowguard: generate fields Customer -->
<!-- flowguard: end -->

## Granularities

<!-- flowguard: generate values GRANULARITIES -->
- `DAY`
<!-- flowguard: end -->
"""


def test_a_stale_region_is_named_only_when_this_change_edits_its_source_or_the_region_and_the_brief_counts_them(tmp_path):
    """R99: a run does not push old problems on every task. Regions an earlier change left out of date say nothing in
    the block until this change edits a file they are written from or the region itself; the session brief counts
    them on one line, and check --all lists each."""
    from tests.intent_engine.test_static_check import _flowguard
    colors, schema, granularity = ('frontend/src/constants/utilization-colors.ts', 'backend/prisma/schema.prisma',
                                   'frontend/src/constants/granularity.ts')
    _commit(tmp_path, {colors: PT_COLORS, schema: PT_SCHEMA, granularity: PT_GRANULARITY,
                       'frontend/src/utils/sap-reference.ts': 'export const MAX_SAP_REFERENCE = 2_147_483_647;\n',
                       'docs/FRONTEND_DOCUMENTATION.md': PT_DOC})
    lines = [index + 1 for index, line in enumerate(PT_DOC.splitlines()) if 'flowguard: generate' in line]
    constants, fields, values = (f'impact: FRONTEND_DOCUMENTATION.md:{line} generate {what} is out of date -> '
                                 'python -m flowguard docs rewrites it' for line, what in
                                 zip(lines, [f'constants {colors}', 'fields Customer', 'values GRANULARITIES']))
    count = 'records: 3 generated regions are out of date (last check or docs run): python -m flowguard docs rewrites them'
    def said(*options):
        code, text = _static(tmp_path, *options)
        assert code == 0, text
        return [line for line in _block(text, everything=bool(options)) if 'generate ' in line]
    def brief():
        code, text = _flowguard(tmp_path)
        assert code == 0, text
        return [line for line in text.splitlines() if 'generated region' in line]
    assert said() == [] and brief() == [count]            # no change: nothing in the block, one count in the brief
    _write(tmp_path, {'frontend/src/utils/sap-reference.ts': 'export const MAX_SAP_REFERENCE = 2_147_483_646;\n'})
    assert said() == [] and brief() == [count]            # an unrelated edit
    _write(tmp_path, {'frontend/src/utils/sap-reference.ts': 'export const MAX_SAP_REFERENCE = 2_147_483_647;\n',
                      colors: PT_COLORS.replace('= 30;', '= 31;')})
    assert said() == [constants]                          # the file a constants region lists
    _write(tmp_path, {colors: PT_COLORS, schema: PT_SCHEMA.replace('customerId String', 'customerId String?')})
    assert said() == []                                   # another model of the Prisma schema (H4-1)
    _write(tmp_path, {schema: PT_SCHEMA.replace('  name      String\n', '  name      String?\n')})
    assert said() == [fields]                             # a field of the model in a Prisma schema
    _write(tmp_path, {schema: PT_SCHEMA, granularity: PT_GRANULARITY.replace("'MONTH'", "'MONTH', 'YEAR'")})
    assert said() == [values]                             # the file that declares the value set
    _write(tmp_path, {granularity: PT_GRANULARITY,
                      'docs/FRONTEND_DOCUMENTATION.md': PT_DOC.replace('`25`', '`26`').replace('React,', 'React 18,')})
    assert said() == [constants]                          # an edit inside a region, not one outside them
    _write(tmp_path, {'docs/FRONTEND_DOCUMENTATION.md': PT_DOC})
    assert said('--all') == [constants, fields, values]   # --all lists every one
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and len(out.splitlines()) == 3, out
    assert said() == [] and brief() == []                 # rewritten: none is out of date


def test_rewritten_region_clears_the_brief_with_the_same_changed_paths(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard, _git

    doc = ('# Old introduction\n\n<!-- flowguard: generate constants app.ts -->\n'
           '| Constant | Value |\n|---|---|\n| `LIMIT` | `24` |\n<!-- flowguard: end -->\n')
    _commit(tmp_path, {'app.ts': 'export const LIMIT = 25;\n', 'docs/limits.md': doc})
    _write(tmp_path, {'docs/limits.md': doc.replace('Old introduction', 'New introduction')})

    assert _static(tmp_path)[0] == 0
    status, brief = _flowguard(tmp_path)
    assert status == 0 and '1 generated region is out of date' in brief, brief
    assert _git(tmp_path, 'diff', '--name-only').splitlines() == ['docs/limits.md']

    status, rewritten = _flowguard(tmp_path, 'docs')
    assert status == 0 and rewritten.strip() == 'docs/limits.md:3 generate constants app.ts: rewritten', rewritten
    assert '`25`' in (tmp_path / 'docs/limits.md').read_text(encoding='utf-8')
    assert _git(tmp_path, 'diff', '--name-only').splitlines() == ['docs/limits.md']
    assert _static(tmp_path)[0] == 0
    status, brief = _flowguard(tmp_path)
    assert status == 0 and 'generated region' not in brief, brief


def test_a_constants_region_lists_a_module_constant_that_is_an_array_of_literals(tmp_path):
    """T4 (U2.5): the JS/TS reader now keeps a module-level array of literals (`[0, 5, 50] as const`) as the constant's
    value, so `generate constants` lists it beside the scalar constants, which it lists as before; an array with a
    spread and a function's own array are no module-level literal constant."""
    from tests.intent_engine.test_static_check import _flowguard
    source = ("export const MAX_SHARE = 2;\nexport const PROBABILITY_STEPS = [0, 5, 50, 75, 90, 100] as const;\n"
              "const MONTHS = ['Jan', 'Feb'];\nconst MORE = [...MONTHS, 'Mar'];\n"
              "export function steps() { const LOCAL = [1, 2]; return LOCAL.length + MORE.length; }\n")
    region = '<!-- flowguard: generate constants app/steps.ts -->\n<!-- flowguard: end -->\n'
    _commit(tmp_path, {'app/steps.ts': source, 'docs/steps.md': '# Steps\n\n' + region})
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and out.splitlines() == ['docs/steps.md:3 generate constants app/steps.ts: rewritten'], out
    assert (tmp_path / 'docs/steps.md').read_text(encoding='utf-8') == """# Steps

<!-- flowguard: generate constants app/steps.ts -->
| Constant | Value |
|---|---|
| `MAX_SHARE` | `2` |
| `PROBABILITY_STEPS` | `[0, 5, 50, 75, 90, 100]` |
| `MONTHS` | `["Jan", "Feb"]` |
<!-- flowguard: end -->
"""


# Planning Tool's capacity.service.ts and central-employee.service.ts (5.0 gate): a module helper and the exported
# service object's method of the same name, a parameter list of more than 160 characters, a closure, an object literal
# a function returns and callbacks.
PT_SERVICE = '''import { Prisma } from '@prisma/client';

function sliceDateRangeByMonth(startDate: Date, endDate: Date): DateRangeSlice[] {
  return [{ startDate, endDate }].map((slice) => slice);
}

function buildLendingSummaryForWindow(
  lendingAssignments: Array<{ sourceUnitId: string; targetUnitId: string; fteShare: Prisma.Decimal; validFrom: Date; validTo: Date | null; }>,
  homeOrgUnitId: string,
): LendingContextSummary {
  return { lendingAssignments, homeOrgUnitId };
}

function applyEmailTemplate(template: string, firstName: string, surname: string): string | null {
  const sanitize = (s: string) => s.trim().toLowerCase();
  return template.replace('{first}', sanitize(firstName)).replace('{last}', sanitize(surname));
}

export const capacityService = {
  sliceDateRangeByMonth(startDate: Date, endDate: Date): DateRangeSlice[] {
    return sliceDateRangeByMonth(startDate, endDate);
  },

  async getHolidayOverlap(params: HolidayOverlapQuery) {
    const total = { value: 0, toNumber(): number { return this.value; } };
    return params.days.filter((day) => day.holiday).length + total.toNumber();
  },
};
'''
PT_RELATIONS = '''model Assignment {
  id          String    @id
  demandId    String?   @map("demand_id")
  fteShare    Decimal   @map("fte_share")
  createdById String    @map("created_by_id")
  demand      Demand?   @relation(fields: [demandId], references: [id])
  createdBy   Employee  @relation("AssignmentCreatedBy", fields: [createdById], references: [id])

  @@map("assignments")
}

model Demand {
  id          String       @id
  assignments Assignment[]
}

model Employee {
  id      String       @id
  created Assignment[] @relation("AssignmentCreatedBy")
}
'''


def test_a_functions_region_names_each_function_as_show_does_with_its_whole_signature_and_no_closure(tmp_path):
    """Planning Tool (5.0 gate): `generate functions` wrote the map's own names (`sliceDateRangeByMonth@490`, a line
    number that an edit above dates, for the service method of a helper's name), cut each signature at 160 characters
    in the middle of a token with no ellipsis (`validFrom` cut to `valid`), and listed closures and an object literal's
    method inside a function (`applyEmailTemplate.sanitize | (s: string) =>`, `getHolidayOverlap.toNumber`). The region
    now names each function as a flowguard comment or `show` does, `capacityService.sliceDateRangeByMonth`, with its
    whole signature, and leaves out what another function holds; `generate fields` gives a relation field no column."""
    from tests.intent_engine.test_static_check import _flowguard
    region = ('<!-- flowguard: generate functions backend/src/services/capacity.service.ts -->\n<!-- flowguard: end -->\n\n'
              '<!-- flowguard: generate fields Assignment -->\n<!-- flowguard: end -->\n')
    _commit(tmp_path, {'backend/src/services/capacity.service.ts': PT_SERVICE, 'backend/prisma/schema.prisma': PT_RELATIONS,
                       'docs/FUNCTION_INVENTORY.md': '# Inventory\n\n' + region})
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and len(out.splitlines()) == 2, out
    lending = ('function buildLendingSummaryForWindow( lendingAssignments: Array<{ sourceUnitId: string; targetUnitId: '
               'string; fteShare: Prisma.Decimal; validFrom: Date; validTo: Date \\| null; }>, homeOrgUnitId: string, ): '
               'LendingContextSummary')
    assert len(lending) > 160
    assert (tmp_path / 'docs/FUNCTION_INVENTORY.md').read_text(encoding='utf-8') == f"""# Inventory

<!-- flowguard: generate functions backend/src/services/capacity.service.ts -->
| Function | Signature |
|---|---|
| `sliceDateRangeByMonth` | `function sliceDateRangeByMonth(startDate: Date, endDate: Date): DateRangeSlice[]` |
| `buildLendingSummaryForWindow` | `{lending}` |
| `applyEmailTemplate` | `function applyEmailTemplate(template: string, firstName: string, surname: string): string \\| null` |
| `capacityService.sliceDateRangeByMonth` | `sliceDateRangeByMonth(startDate: Date, endDate: Date): DateRangeSlice[]` |
| `capacityService.getHolidayOverlap` | `async getHolidayOverlap(params: HolidayOverlapQuery)` |
<!-- flowguard: end -->

<!-- flowguard: generate fields Assignment -->
| Field | Type | Column |
|---|---|---|
| id | String | id |
| demandId | String? | demand_id |
| fteShare | Decimal | fte_share |
| createdById | String | created_by_id |
| demand | Demand? | relation Demand |
| createdBy | Employee | relation Employee |
<!-- flowguard: end -->
"""
    # Each name is one show resolves, and an edit above a function leaves the region as it is.
    code, text = _flowguard(tmp_path, 'show', 'backend/src/services/capacity.service.ts:capacityService.sliceDateRangeByMonth')
    assert code == 0 and 'backend/src/services/capacity.service.ts:20' in text, text
    path = tmp_path / 'backend/src/services/capacity.service.ts'
    path.write_text('// Capacity service.\n\n' + PT_SERVICE, encoding='utf-8')
    assert _flowguard(tmp_path, 'docs')[1].splitlines() == ['no generated region is out of date']


def test_each_name_a_functions_region_writes_resolves_in_show_also_beside_a_module_function_of_that_name(tmp_path):
    """Planning Tool (5.0 gate, gate-0): the capacity.service.ts region writes `capacityService.sliceDateRangeByMonth`,
    but `show capacityService.sliceDateRangeByMonth` said `not on the map` and listed the method only among the word
    matches, because the map names a member whose name a module function of that file has too by its line
    (`sliceDateRangeByMonth@490`). Each name a row writes is one show resolves: the method's node view, the module
    function's and the method's for the name they share, as for a method whose name no module function has."""
    from flowguard.intent.docs import regions
    from tests.intent_engine.test_static_check import _flowguard
    _commit(tmp_path, {'backend/src/services/capacity.service.ts': PT_SERVICE,
                       'docs/FUNCTION_INVENTORY.md': '# Inventory\n\n<!-- flowguard: generate functions '
                                                     'backend/src/services/capacity.service.ts -->\n<!-- flowguard: end -->\n'})
    assert _flowguard(tmp_path, 'docs')[0] == 0
    body = regions((tmp_path / 'docs/FUNCTION_INVENTORY.md').read_text(encoding='utf-8'))[0][5]
    names = [row.split('`')[1] for row in body.splitlines()[2:]]
    assert names == ['sliceDateRangeByMonth', 'buildLendingSummaryForWindow', 'applyEmailTemplate',
                     'capacityService.sliceDateRangeByMonth', 'capacityService.getHolidayOverlap'], body
    lines = {'sliceDateRangeByMonth': ['3', '20'], 'buildLendingSummaryForWindow': ['7'], 'applyEmailTemplate': ['14'],
             'capacityService.sliceDateRangeByMonth': ['20'], 'capacityService.getHolidayOverlap': ['24'],
             'getHolidayOverlap': ['24']}
    for name in [*names, 'getHolidayOverlap']:
        code, text = _flowguard(tmp_path, 'show', name)
        views = [line for line in text.splitlines() if line.startswith('typescript/backend/src/services/capacity.service.ts:')]
        assert code == 0 and 'not on the map' not in text and 'word matches' not in text, (name, text)
        assert [line.rpartition(':')[2] for line in views] == lines[name], (name, text)


def test_a_region_this_change_writes_that_cannot_be_generated_is_red(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard

    _commit(tmp_path, {'prisma/schema.prisma': SCHEMA, 'app/jobs.ts': SOURCE, 'docs/jobs.md': '# Jobs\n'})
    _write(tmp_path, {'docs/jobs.md': '# Jobs\n\n<!-- flowguard: generate fields Missing -->\n<!-- flowguard: end -->\n\n'
                                      '<!-- flowguard: generate routes app -->\n<!-- flowguard: end -->\n\n'
                                      '<!-- flowguard: generate values JobKind -->\nno end\n'})
    code, text = _static(tmp_path)
    expected = [
        'red: generate fields Missing: no Prisma model Missing -> correct the marker at docs/jobs.md:3',
        'red: generate routes app: the kinds are fields, values, functions, constants -> correct the marker at docs/jobs.md:6',
        'red: generate values JobKind: no <!-- flowguard: end --> marker ends it -> correct the marker at docs/jobs.md:9']
    assert code == 1 and ': 3 red' in text, text
    assert [line for line in _block(text) if line.startswith('red: ')] == [
        line.replace('docs/jobs.md', 'jobs.md') for line in expected], text
    status, shown = _flowguard(tmp_path, 'show', '--last')
    assert status == 0 and [line for line in shown.splitlines() if line.startswith('red: ')] == expected, shown


def test_a_values_region_reads_the_sets_show_lists_and_leaves_out_what_only_tests_or_unused_schemas_declare(tmp_path):
    """Planning Tool (5.0 review, entry:F4): `show OrgUnitTab` listed the one production set, while `generate values
    OrgUnitTab` also read the e2e helper's redeclaration (frontend/tests/e2e/local-azure/support/nav.ts) and could not be
    written (`2 different value sets have that name`), a red no marker fixes; `generate values ADMIN_ACTORS` wrote a
    test file's members as the project's. The region now reads the sets the values lines of `show NAME` give
    (`owners.value_sets_named`): what only test files declare is left out, and the enum of a Prisma schema not in use,
    which show lists as such, is not written; a Prisma enum of a schema in use is written under its own name."""
    from tests.intent_engine.test_static_check import _flowguard
    in_use = ('datasource db {\n  provider = "postgresql"\n  url      = env("DATABASE_URL")\n}\n\n'
              'enum JobState {\n  QUEUED\n  DONE\n}\n\nmodel Job {\n  id    String   @id\n  state JobState\n}\n')
    template = ('datasource db {\n  provider = "sqlite"\n  url      = "file:./dev.db"\n}\n\n'
                'enum AppRole {\n  SYSTEM_ADMIN\n  EMPLOYEE\n}\n\nenum AssignmentStatus {\n  DRAFT\n  ACTIVE\n}\n')
    regions = ''.join(f'<!-- flowguard: generate values {name} -->\n<!-- flowguard: end -->\n\n'
                      for name in ('OrgUnitTab', 'ADMIN_ACTORS', 'AppRole', 'JobState', 'AssignmentStatus'))
    _commit(tmp_path, {
        'frontend/src/utils/org-unit-tab.ts': "export type OrgUnitTab = 'overview' | 'absences' | 'planning';\n",
        'frontend/tests/e2e/local-azure/support/nav.ts': ("export type OrgUnitTab = 'Overview' | 'Absences';\n"
                                                          "export function orgUnitTab(tab: OrgUnitTab) { return tab; }\n"),
        'frontend/tests/unit/fg-org-unit-delete-authority.decision-table.test.ts':
            "const ADMIN_ACTORS = ['SYSTEM_ADMIN', 'PLANNING_ADMIN'] as const;\nexport const actors = ADMIN_ACTORS;\n",
        'backend/src/types/prisma-enums.ts': "export type AppRole = 'DEVELOPER' | 'SYSTEM_ADMIN' | 'EMPLOYEE';\n",
        'backend/prisma/schema.prisma': in_use,
        'backend/prisma/schema.sqlite.prisma': template,
        'docs/FUNCTION_INVENTORY.md': '# Functions\n',
    })
    _write(tmp_path, {'docs/FUNCTION_INVENTORY.md': '# Functions\n\n' + regions})
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 1 and out.splitlines() == [
        'docs/FUNCTION_INVENTORY.md:3 generate values OrgUnitTab: rewritten',
        'docs/FUNCTION_INVENTORY.md:6 generate values ADMIN_ACTORS: no value set of that name',
        'docs/FUNCTION_INVENTORY.md:9 generate values AppRole: rewritten',
        'docs/FUNCTION_INVENTORY.md:12 generate values JobState: rewritten',
        'docs/FUNCTION_INVENTORY.md:15 generate values AssignmentStatus: only the enum of a Prisma '
        'schema not in use has that name (enum AssignmentStatus backend/prisma/schema.sqlite.prisma:11, a schema not in use)'], out
    written = (tmp_path / 'docs/FUNCTION_INVENTORY.md').read_text(encoding='utf-8')
    assert '- `overview`\n- `absences`\n- `planning`\n' in written and '`Overview`' not in written, written
    assert '- `DEVELOPER`\n- `SYSTEM_ADMIN`\n- `EMPLOYEE`\n' in written and '- `QUEUED`\n- `DONE`\n' in written, written
    assert '`PLANNING_ADMIN`' not in written, written
    # show lists what the regions read, the template's enum marked as such
    def values(name):
        code, text = _flowguard(tmp_path, 'show', name)
        assert code == 0, text
        return [line for line in text.splitlines() if line.startswith('values ')]
    assert values('OrgUnitTab') == ['values OrgUnitTab: overview | absences | planning (frontend/src/utils/org-unit-tab.ts:1)']
    assert values('ADMIN_ACTORS') == []
    assert values('AppRole') == ['values AppRole: DEVELOPER | SYSTEM_ADMIN | EMPLOYEE (backend/src/types/prisma-enums.ts:1)',
                                 'values AppRole: SYSTEM_ADMIN | EMPLOYEE (enum AppRole backend/prisma/schema.sqlite.prisma:6, a schema not in use)']
    # a region newly written for the production set is no red; the two that name no set are
    _write(tmp_path, {'docs/FUNCTION_INVENTORY.md': written.replace(
        '<!-- flowguard: generate values ADMIN_ACTORS -->\n<!-- flowguard: end -->\n\n', '').replace(
        '<!-- flowguard: generate values AssignmentStatus -->\n<!-- flowguard: end -->\n\n', '')})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if line.startswith('red:')] == [], text


def test_a_values_region_writes_the_prisma_enum_in_use_and_reads_a_reordered_mirror_as_the_same_set(tmp_path):
    """Planning Tool shape (5.0 review, H3-1): once the values lines read the Prisma enums of the schemas in use
    (entry:F4), a name that both such an enum and its JS/TS mirror declare (`enum AppRole` in backend/prisma/schema.prisma
    and `type AppRole` in backend/src/types/prisma-enums.ts, its members in another order) could not be written any more:
    `generate values AppRole: 2 different value sets have that name`, and no marker selects one. A region now writes the
    enum of the schema in use when there is one, also when its mirror has a member more; sets with the same members in
    another order are one set, written in the first one's order; only sets that differ otherwise cannot be written."""
    from tests.intent_engine.test_static_check import _flowguard
    schema = ('datasource db {\n  provider = "postgresql"\n  url      = env("DATABASE_URL")\n}\n\n'
              'enum AppRole {\n  SYSTEM_ADMIN\n  PLANNING_ADMIN\n  EMPLOYEE\n}\n\n'
              'enum LendingStatus {\n  REQUESTED\n  APPROVED\n}\n\n'
              'model User {\n  id   String  @id\n  role AppRole\n}\n\n'
              'model Lending {\n  id     String        @id\n  status LendingStatus\n}\n')
    regions = ''.join(f'<!-- flowguard: generate values {name} -->\n<!-- flowguard: end -->\n\n'
                      for name in ('AppRole', 'LendingStatus', 'Granularity', 'OrgUnitTab'))
    _commit(tmp_path, {
        'backend/prisma/schema.prisma': schema,
        'backend/src/types/prisma-enums.ts': ("export type AppRole = 'EMPLOYEE' | 'SYSTEM_ADMIN' | 'PLANNING_ADMIN';\n"
                                              "export type LendingStatus = 'REQUESTED' | 'APPROVED' | 'RETURNED';\n"),
        'frontend/src/types/granularity.ts': "export type Granularity = 'DAY' | 'WEEK' | 'MONTH';\n",
        'frontend/src/components/shared/PlanningTimeControls.tsx': (
            "type Granularity = 'WEEK' | 'DAY' | 'MONTH';\nexport function PlanningTimeControls(value: Granularity) {\n"
            '  return value;\n}\n'),
        'frontend/src/utils/org-unit-tab.ts': "export type OrgUnitTab = 'overview' | 'absences';\n",
        'frontend/src/pages/OrgUnitPage.tsx': "type OrgUnitTab = 'overview' | 'planning';\nexport function OrgUnitPage(tab: OrgUnitTab) {\n  return tab;\n}\n",
        'docs/FUNCTION_INVENTORY.md': '# Functions\n\n' + regions,
    })
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 1 and out.splitlines() == [
        'docs/FUNCTION_INVENTORY.md:3 generate values AppRole: rewritten',
        'docs/FUNCTION_INVENTORY.md:6 generate values LendingStatus: rewritten',
        'docs/FUNCTION_INVENTORY.md:9 generate values Granularity: rewritten',
        'docs/FUNCTION_INVENTORY.md:12 generate values OrgUnitTab: 2 different value sets have that name'], out
    written = (tmp_path / 'docs/FUNCTION_INVENTORY.md').read_text(encoding='utf-8')
    def region(name):
        return written.partition(f'generate values {name} -->\n')[2].partition('<!--')[0]
    assert region('AppRole') == '- `SYSTEM_ADMIN`\n- `PLANNING_ADMIN`\n- `EMPLOYEE`\n', written
    assert region('LendingStatus') == '- `REQUESTED`\n- `APPROVED`\n', written
    code, text = _flowguard(tmp_path, 'show', 'Granularity')
    first = next(line for line in text.splitlines() if line.startswith('values Granularity: '))
    assert region('Granularity') == ''.join(f'- `{value}`\n' for value in first.partition(': ')[2].partition(' (')[0].split(' | ')), text
    # the written regions are up to date, the one no single set holds says so, and the mirror's extra member is the
    # declarations check's finding, not the region's
    code, text = _static_details(tmp_path)
    assert code == 0 and [line.partition(' was ')[0] for line in text.splitlines() if 'generate values' in line or 'Lending' in line] == [
        'before: declarations Lending.status at schema.prisma:12',
        'impact: FUNCTION_INVENTORY.md:20 generate values OrgUnitTab cannot be written -> correct its marker or remove the region'], text


# ---- module contracts and their connections (R98) ---------------------------------------------------------------
# The owner: hang what AI found on the code; a module's contract says what it connects to, and a change reminds the
# agent of the connected places. A text about a file or folder is that module's contract.

CALLER = '''import { rate } from './a';
export function charge(x: number) { return rate(x) + 1; }
'''
CONTRACT = '''# Billing

<!-- flowguard: about app/b.ts -->
Billing charges the rate plus one.
'''


def test_a_change_names_the_contracts_of_the_modules_its_edited_functions_connect_to(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard
    _commit(tmp_path, {'app/a.ts': CODE, 'app/b.ts': CALLER, 'docs/billing.md': CONTRACT})
    _write(tmp_path, {'app/a.ts': CODE.replace('x * 2', 'x * 3')})
    code, text = _static(tmp_path)
    lines = [line for line in _block(text) if 'billing.md' in line]
    assert code == 0 and lines == ['impact: charge of b.ts, which billing.md:3 describes, calls rate (edited) -> '
                                   'reread that text and correct it if it no longer holds'], text
    # A function nobody else calls connects to nothing; a change that also corrects the contract has nothing to say.
    _write(tmp_path, {'app/a.ts': CODE.replace('x + 1', 'x + 2')})
    assert [line for line in _block(_static(tmp_path)[1]) if 'billing.md' in line] == []
    _write(tmp_path, {'app/a.ts': CODE.replace('x * 2', 'x * 3'),
                      'docs/billing.md': CONTRACT.replace('the rate plus one', 'three times plus one')})
    assert [line for line in _block(_static(tmp_path)[1]) if 'billing.md' in line] == []
    # show PATH prints a module's contracts and connections, with theirs.
    _write(tmp_path, {'app/a.ts': CODE, 'docs/billing.md': CONTRACT})
    # Each view begins with its header and the Map line, then what concerns the module, then the module itself (gate-4).
    code, out = _flowguard(tmp_path, 'show', 'app/b.ts')
    notice = 'Map: typescript 2/2 parsed; static facts, foreign native-home execution not verified.'
    assert code == 0 and out.splitlines() == ['show app/b.ts', notice, 'described by docs/billing.md:3 (about app/b.ts)',
                                              'module app/b.ts: 1 file, 1 function', 'calls app/a.ts (1 call)'], out
    code, out = _flowguard(tmp_path, 'show', 'app/a.ts')
    assert code == 0 and out.splitlines() == [
        'show app/a.ts', notice, 'module app/a.ts: 1 file, 2 functions',
        'no registered contract (no about marker names app/a.ts)',
        'put <!-- flowguard: about app/a.ts --> above the Markdown text that is its contract',
        'called by app/b.ts (1 call; described by docs/billing.md:3)'], out


# Planning Tool's docs after the 5.0 upgrade (gate-5): FUNCTION_INVENTORY.md holds a folder's and a file's text and a
# generated region; schema-documentation.md describes one of the three resolveFullPspNumber copies.
PT_CONVERSION = '''export function convertPercentToHours(percent: number, baselineHours: number, precision = 4): number {
  return Number((percent * baselineHours).toFixed(precision));
}

export function convertCapacityValue(value: number, unit: string, baselineHours: number): number {
  return unit === 'PERCENT' ? convertPercentToHours(value, baselineHours) : value;
}
'''
PT_PSP = '''export function resolveFullPspNumber(elementId: number, elementMap: Map<number, { elementNumber: string }>): string {
  return elementMap.get(elementId)?.elementNumber ?? '';
}
'''
PT_TIMELINE = '''import { convertCapacityValue } from '../utils/capacity-conversion';

export function getStaffingOverview(value: number): number {
  return convertCapacityValue(value, 'PERCENT', 8);
}
'''
PT_INVENTORY = '''# Function Inventory

<!-- flowguard: about backend/src/services/ -->
## Services

The services resolve PSP numbers and build the staffing overview.

<!-- flowguard: about backend/src/utils/capacity-conversion.ts -->
### capacity-conversion.ts

Percent (0-1) to hours.

<!-- flowguard: generate functions backend/src/utils/capacity-conversion.ts -->
<!-- flowguard: end -->

<!-- flowguard: about backend/src/utils/gone.ts -->
### gone.ts

Removed.
'''
PT_SCHEMA_DOC = '''# Schema

<!-- flowguard: about backend/src/services/demand.service.ts:resolveFullPspNumber -->
### Full PSP Number (Hierarchical Path)

The full number joins the element numbers from the root.

<!-- flowguard: generate values Missing -->
'''


def test_show_names_the_texts_that_describe_a_function_its_file_or_folder_and_a_document_lists_its_markers(tmp_path):
    """Planning Tool (5.0 gate): `show resolveFullPspNumber` and `show convertPercentToHours` did not say that a text
    describes them, `show docs/FUNCTION_INVENTORY.md` printed only `document docs/FUNCTION_INVENTORY.md`, and `show
    backend/src/utils/` printed `described by docs/FUNCTION_INVENTORY.md:781` without the module that text describes.
    Each now says it right after the known entries, with the site the marker names; a document lists its markers and
    regions."""
    from tests.intent_engine.test_static_check import _flowguard
    known = ('[known.percent-scale]\nsites = ["backend/src/utils/capacity-conversion.ts:convertPercentToHours"]\n'
             'why = "PERCENT rows are read on two scales"\nact = "ask"\nask = "Which scale does the database store?"\n'
             'asked = "2026-11-15"\n')
    _commit(tmp_path, {'backend/src/utils/capacity-conversion.ts': PT_CONVERSION,
                       'backend/src/services/demand.service.ts': PT_PSP,
                       'backend/src/services/utilization-grid.service.ts': PT_PSP,
                       'backend/src/services/project-timeline.service.ts': PT_TIMELINE,
                       'docs/FUNCTION_INVENTORY.md': PT_INVENTORY, 'docs/schema-documentation.md': PT_SCHEMA_DOC,
                       '.flowguard/known.toml': known})
    def show(query):
        code, out = _flowguard(tmp_path, 'show', query)
        assert code == 0, out
        return [line for line in out.splitlines() if not line.startswith('Map: ')]
    services = 'described by docs/FUNCTION_INVENTORY.md:3 (about backend/src/services/)'
    conversion = 'described by docs/FUNCTION_INVENTORY.md:8 (about backend/src/utils/capacity-conversion.ts)'
    psp = 'described by docs/schema-documentation.md:3 (about backend/src/services/demand.service.ts:resolveFullPspNumber)'
    region = 'described by docs/FUNCTION_INVENTORY.md:13 (generate functions backend/src/utils/capacity-conversion.ts)'
    lines = show('convertPercentToHours')
    assert lines[:4] == ['show convertPercentToHours', 'known.percent-scale: asked the owner on 2026-11-15, no answer yet: '
                         'Which scale does the database store? (python -m flowguard show known.percent-scale)',
                         conversion, region], lines
    # Each copy's file is under the services folder; one copy's own text names it as a site.
    lines = show('resolveFullPspNumber')
    assert lines[:3] == ['show resolveFullPspNumber', services, psp], lines
    lines = show('backend/src/services/utilization-grid.service.ts:resolveFullPspNumber')
    assert lines.index(services) > 0 and psp not in lines, lines
    # The module view says which site each text names, its own and a connected module's.
    assert show('backend/src/utils/') == ['show backend/src/utils/',
                                          'known.percent-scale: asked the owner on 2026-11-15, no answer yet: Which scale '
                                          'does the database store? (python -m flowguard show known.percent-scale)',
                                          conversion, region, 'module backend/src/utils/: 1 file, 2 functions',
                                          'called by backend/src/services/project-timeline.service.ts (1 call; described '
                                          'by docs/FUNCTION_INVENTORY.md:3 about backend/src/services/)']
    # A document lists its markers with the site each names, and its regions with whether each is up to date.
    inventory = ['show docs/FUNCTION_INVENTORY.md', 'document docs/FUNCTION_INVENTORY.md',
                 'docs/FUNCTION_INVENTORY.md:3 describes backend/src/services/',
                 'docs/FUNCTION_INVENTORY.md:8 describes backend/src/utils/capacity-conversion.ts',
                 'docs/FUNCTION_INVENTORY.md:16 describes backend/src/utils/gone.ts, which names nothing: site '
                 'backend/src/utils/gone.ts: no such file in this repository',
                 'docs/FUNCTION_INVENTORY.md:13 generate functions backend/src/utils/capacity-conversion.ts is out of date '
                 '-> python -m flowguard docs rewrites it']
    assert show('docs/FUNCTION_INVENTORY.md') == inventory
    assert _flowguard(tmp_path, 'docs')[0] == 1         # the schema document's region has no end
    assert show('docs/FUNCTION_INVENTORY.md') == [*inventory[:4], inventory[4].replace(':16 ', ':20 '),   # 4 rows written
                                                  'docs/FUNCTION_INVENTORY.md:13 generate functions '
                                                  'backend/src/utils/capacity-conversion.ts is up to date']
    assert show('docs/schema-documentation.md') == [
        'show docs/schema-documentation.md', 'document docs/schema-documentation.md',
        'docs/schema-documentation.md:3 describes backend/src/services/demand.service.ts:resolveFullPspNumber',
        'docs/schema-documentation.md:8 generate values Missing cannot be written: no <!-- flowguard: end --> marker ends it']


PT_CENTRAL_SERVICE = """export const centralEmployeeService = {
  async findAll(params: { search?: string; includeInactive?: boolean }) {
    return [params];
  },

  async remove(id: string, alsoLocal = false) {
    return { id, alsoLocal };
  },
};
"""
PT_LIMITS = "export const MAX_FTE_SHARE = 2;\nexport const PROBABILITY_STEPS = [0, 50, 100];\n"
PT_GATE_INVENTORY = """# Function Inventory

### capacity.service.ts — `capacityService`

<!-- flowguard: about backend/src/services/capacity.service.ts:getHolidayOverlap -->
getHolidayOverlap counts the holidays of a period.

<!-- flowguard: about backend/src/services/capacity.service.ts:capacityService.sliceDateRangeByMonth -->
The service slices a date range by month.

### central-employee.service.ts — `centralEmployeeService`

<!-- flowguard: generate functions backend/src/services/central-employee.service.ts -->
<!-- flowguard: end -->

### limits.ts

<!-- flowguard: generate constants backend/src/utils/limits.ts -->
<!-- flowguard: end -->
"""
PT_GATE_SCHEMA_DOC = "# Schema\n\n<!-- flowguard: generate fields Assignment -->\n<!-- flowguard: end -->\n"


def test_show_says_a_text_describes_a_name_only_through_a_marker_check_accepts_or_a_region_that_lists_it(tmp_path):
    """Planning Tool (5.0 gate, GA-0 and gate-5). `show getUtilization` said `described by docs/ga-check.md:21 (about
    backend/src/services/capacity.service.ts:getUtilization)`, a marker that `check --static` rejects because the
    method's name is `capacityService.getUtilization`: show matched the marker's symbol against the map's qual, while
    the one reading of a site (`sources.site_resolver`) requires the declared name. And `show
    backend/src/services/central-employee.service.ts` said `described by no text: put <!-- flowguard: about ... -->`
    although docs/FUNCTION_INVENTORY.md:307 generates its functions list. Now show names a marker only when it resolves
    to the name, and a generated region that lists a file's functions or constants or a model's fields describes that
    file, its listed names and that model, in show's described-by lines and the module view."""
    from tests.intent_engine.test_static_check import _flowguard
    capacity, central = 'backend/src/services/capacity.service.ts', 'backend/src/services/central-employee.service.ts'
    _commit(tmp_path, {capacity: PT_SERVICE, central: PT_CENTRAL_SERVICE, 'backend/src/utils/limits.ts': PT_LIMITS,
                       'backend/prisma/schema.prisma': PT_RELATIONS, 'docs/FUNCTION_INVENTORY.md': '# Function Inventory\n'})
    _write(tmp_path, {'docs/FUNCTION_INVENTORY.md': PT_GATE_INVENTORY, 'docs/schema.md': PT_GATE_SCHEMA_DOC})
    code, text = _static(tmp_path)
    assert code == 1, text
    [(red, _)] = _daily_red_receipt(tmp_path, text, 1)
    site = f'{capacity}:getHolidayOverlap'
    member = f'{capacity}:capacityService.getHolidayOverlap'
    assert red == (f'red: about {site}: site {site} names nothing in {capacity}; '
                   f'{member} is the one member of that name -> '
                   'the marker at docs/FUNCTION_INVENTORY.md:5 needs an exact member name'), red
    assert [line for line in _block(text) if line.startswith('red: ')] == [
        red.replace('docs/FUNCTION_INVENTORY.md', 'FUNCTION_INVENTORY.md')], text

    def described(query):
        code, out = _flowguard(tmp_path, 'show', query)
        assert code == 0, out
        return [line for line in out.splitlines() if line.startswith('described by')]
    for query in ('getHolidayOverlap', 'capacityService.getHolidayOverlap', f'{capacity}:capacityService.getHolidayOverlap',
                  f'{capacity}:sliceDateRangeByMonth'):
        assert described(query) == [], query
    slicing = f'described by docs/FUNCTION_INVENTORY.md:8 (about {capacity}:capacityService.sliceDateRangeByMonth)'
    assert described('capacityService.sliceDateRangeByMonth') == [slicing]
    assert described('sliceDateRangeByMonth') == [slicing]          # the helper's and the method's view, as gate-0
    assert described(f'{capacity}:capacityService.sliceDateRangeByMonth') == [slicing]
    code, out = _flowguard(tmp_path, 'show', 'docs/FUNCTION_INVENTORY.md')
    assert f'docs/FUNCTION_INVENTORY.md:5 describes {capacity}:getHolidayOverlap, which names nothing: site {capacity}:' \
           'getHolidayOverlap names nothing' in out, out
    # A region describes the file it lists, each name it lists and the model whose fields it lists.
    functions = f'described by docs/FUNCTION_INVENTORY.md:13 (generate functions {central})'
    constants = 'described by docs/FUNCTION_INVENTORY.md:18 (generate constants backend/src/utils/limits.ts)'
    fields = 'described by docs/schema.md:3 (generate fields Assignment)'
    assert described(central) == [functions]
    code, out = _flowguard(tmp_path, 'show', central)
    assert code == 0 and 'no registered contract' not in out, out
    assert described('centralEmployeeService.findAll') == [functions]
    assert described(f'{central}:centralEmployeeService.remove') == [functions]
    assert described('MAX_FTE_SHARE') == [constants] and described('backend/src/utils/limits.ts') == [constants]
    assert described('Assignment.fteShare') == [fields] and described('assignments.fte_share') == [fields]
    assert described('backend/prisma/schema.prisma:Assignment.demandId') == [fields]
    assert described('Demand.assignments') == [] and described('applyEmailTemplate') == []
    # A module view names a connected module's region too.
    _write(tmp_path, {'backend/src/services/staffing.service.ts': (
        "import { centralEmployeeService } from './central-employee.service';\n"
        'export async function staff() {\n  return centralEmployeeService.findAll({});\n}\n')})
    code, out = _flowguard(tmp_path, 'show', 'backend/src/services/staffing.service.ts')
    assert f'calls {central} (1 call; described by docs/FUNCTION_INVENTORY.md:13 generate functions)' in out.splitlines(), out


def test_every_view_begins_with_its_header_the_map_line_and_what_concerns_the_query(tmp_path):
    """Planning Tool (5.0 gate, gate-4): `show backend/src/utils/capacity-conversion.ts:convertPercentToHours` began
    with its node line, signature and caller; the Map line, the known entry and the text that describes it came after,
    and there was no `show NAME` header. A module view (`module ...`) and a document view (`document ...`) had neither.
    Each view, a site, a map id, a file, a folder and a document, now begins with the header, the Map line, then the
    known entries, texts, rules, agreements and last-run lines that concern it; its node or module view follows."""
    from tests.intent_engine.test_static_check import _flowguard
    known = ('[known.percent-scale]\nsites = ["backend/src/utils/capacity-conversion.ts:convertPercentToHours"]\n'
             'why = "PERCENT rows are read on two scales"\nact = "ask"\nask = "Which scale does the database store?"\n'
             'asked = "2026-11-15"\n')
    _commit(tmp_path, {'backend/src/utils/capacity-conversion.ts': PT_CONVERSION, 'docs/FUNCTION_INVENTORY.md': PT_INVENTORY,
                       'backend/src/services/project-timeline.service.ts': PT_TIMELINE, '.flowguard/known.toml': known})
    notice = 'Map: typescript 2/2 parsed; static facts, foreign native-home execution not verified.'
    entry = ('known.percent-scale: asked the owner on 2026-11-15, no answer yet: Which scale does the database store? '
             '(python -m flowguard show known.percent-scale)')
    conversion = 'described by docs/FUNCTION_INVENTORY.md:8 (about backend/src/utils/capacity-conversion.ts)'
    region = 'described by docs/FUNCTION_INVENTORY.md:13 (generate functions backend/src/utils/capacity-conversion.ts)'

    def show(query):
        code, out = _flowguard(tmp_path, 'show', query)
        assert code == 0, out
        return out.splitlines()
    site = 'backend/src/utils/capacity-conversion.ts:convertPercentToHours'
    lines = show(site)
    assert lines[:6] == [f'show {site}', notice, entry, conversion, region,
                         f'{site} backend/src/utils/capacity-conversion.ts:1'], lines
    ident = 'typescript/backend/src/utils/capacity-conversion.ts:convertPercentToHours'
    assert show(ident)[:6] == [f'show {ident}', notice, entry, conversion, region,
                               f'{ident} backend/src/utils/capacity-conversion.ts:1']
    assert show('backend/src/utils/capacity-conversion.ts')[:6] == [
        'show backend/src/utils/capacity-conversion.ts', notice, entry, conversion, region,
        'module backend/src/utils/capacity-conversion.ts: 1 file, 2 functions']
    assert show('backend/src/services')[:3] == ['show backend/src/services', notice,
                                                'described by docs/FUNCTION_INVENTORY.md:3 (about backend/src/services/)']
    assert show('docs/FUNCTION_INVENTORY.md')[:3] == ['show docs/FUNCTION_INVENTORY.md', notice,
                                                      'document docs/FUNCTION_INVENTORY.md']


def test_outside_git_show_and_docs_read_the_documents_the_maps_walk_finds(tmp_path):
    """`show NAME` reads the texts that describe a function (gate-5), and outside Git the documents are the Markdown
    files the map's own folder walk finds, as its code files are: `git ls-files` there stopped `show` with Git's
    message."""
    from tests.intent_engine.test_static_check import _flowguard
    _write(tmp_path, {'backend/src/utils/capacity-conversion.ts': PT_CONVERSION, 'docs/FUNCTION_INVENTORY.md': PT_INVENTORY})
    assert not (tmp_path / '.git').exists()
    code, out = _flowguard(tmp_path, 'show', 'convertPercentToHours')
    assert code == 0 and 'described by docs/FUNCTION_INVENTORY.md:8 (about backend/src/utils/capacity-conversion.ts)' in out, out
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and out.splitlines() == [
        'docs/FUNCTION_INVENTORY.md:13 generate functions backend/src/utils/capacity-conversion.ts: rewritten'], out


def test_a_folder_is_a_module_and_a_folder_with_no_mapped_file_is_red(tmp_path):
    from tests.intent_engine.test_static_check import _flowguard
    folder = '# App\n\n<!-- flowguard: about app/ -->\nThe app folder holds the rates and billing.\n'
    _commit(tmp_path, {'app/a.ts': CODE, 'app/b.ts': CALLER, 'docs/app.md': folder})
    _write(tmp_path, {'app/b.ts': CALLER.replace('+ 1', '+ 2')})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'app.md' in line] == [
        'impact: app.md:3 describes app/, which this change edits -> reread that text and correct it if it no longer holds'], text
    code, out = _flowguard(tmp_path, 'show', 'app')
    assert code == 0 and [line for line in out.splitlines() if not line.startswith('Map: ')] == [
        'show app', 'described by docs/app.md:3 (about app/)', 'module app/: 2 files, 3 functions'], out
    _write(tmp_path, {'app/b.ts': CALLER, 'docs/app.md': folder + '\n<!-- flowguard: about lib/ -->\nGone.\n'})
    code, text = _static(tmp_path)
    assert code == 1 and any(line.startswith('red: about lib/: site lib/: no mapped file in this folder') for line in _block(text)), text


PT_ALLOCATION = '''export const allocationService = {
  async get(id: string) {
    return { id };
  },
};
'''
PT_COVERAGE = '''export function allocatedFteInPeriod(rows: { day: Date; fte: number }[]): number {
  const days = new Map<number, number>();
  for (const row of rows) {
    days.set(row.day.getTime(), (days.get(row.day.getTime()) ?? 0) + row.fte);
  }
  const first = rows.find((row) => row.fte > 0);
  return first ? first.fte : 0;
}
'''
PT_CAPACITY = '''import { allocatedFteInPeriod } from '../utils/allocation-coverage';
export function capacityOf(rows: { day: Date; fte: number }[]) { return 1 - allocatedFteInPeriod(rows); }
'''
PT_DIALOG = '''export function buildSyncEntries(entries: { id: string; open: boolean }[]) {
  return entries.find((entry) => entry.open);
}
'''
PT_NETLOG = '''class NetLog {
  lines: string[] = [];
  find(text: string) {
    return this.lines.filter((line) => line.includes(text));
  }
}
export const log = new NetLog();
'''


def test_a_module_connects_only_through_the_calls_the_map_resolved(tmp_path):
    """Planning Tool (5.0 review, pt:F7): `show backend/src/utils/` said `calls backend/src/services/allocation.service.ts
    (6 calls)`, which were `days.get(...)` and `groups.get(...)` on Maps matched by the name `get` alone to
    allocationService.get, and 43 frontend components `called` the e2e helper NetLog.find through ordinary Array.find
    calls. The module view and the contracts a change names (`_linked`) count only the calls the map resolved."""
    from tests.intent_engine.test_static_check import _flowguard
    contract = '# Utilities\n\n<!-- flowguard: about backend/src/utils/ -->\nThe utilities compute allocation coverage.\n'
    _commit(tmp_path, {'backend/package.json': '{"name": "backend"}\n', 'frontend/package.json': '{"name": "frontend"}\n',
                       'backend/src/services/allocation.service.ts': PT_ALLOCATION,
                       'backend/src/utils/allocation-coverage.ts': PT_COVERAGE,
                       'backend/src/services/capacity.service.ts': PT_CAPACITY,
                       'frontend/src/components/AbsenceSyncDialog.tsx': PT_DIALOG,
                       'frontend/tests/e2e/local-azure/m117-add-project-from-details.live.spec.ts': PT_NETLOG,
                       'docs/utils.md': contract})
    def show(path):
        code, out = _flowguard(tmp_path, 'show', path)
        assert code == 0, out
        return [line for line in out.splitlines() if not line.startswith('Map: ')]
    assert show('backend/src/utils/') == [
        'show backend/src/utils/', 'described by docs/utils.md:3 (about backend/src/utils/)',
        'module backend/src/utils/: 1 file, 1 function', 'called by backend/src/services/capacity.service.ts (1 call)']
    assert show('frontend/src/components/AbsenceSyncDialog.tsx') == [
        'show frontend/src/components/AbsenceSyncDialog.tsx', 'module frontend/src/components/AbsenceSyncDialog.tsx: 1 file, 1 function',
        'no registered contract (no about marker names frontend/src/components/AbsenceSyncDialog.tsx)',
        'put <!-- flowguard: about frontend/src/components/AbsenceSyncDialog.tsx --> above the Markdown text that is its contract']
    # Neither a guessed call nor an edit of a caller changes what the described utility does.
    def named():
        code, text = _static(tmp_path)
        assert code == 0, text
        return [line for line in _block(text) if 'utils.md' in line]
    _write(tmp_path, {'backend/src/services/allocation.service.ts': PT_ALLOCATION.replace('{ id }', '{ id, found: true }')})
    assert named() == []
    _write(tmp_path, {'backend/src/services/allocation.service.ts': PT_ALLOCATION,
                      'backend/src/services/capacity.service.ts': PT_CAPACITY.replace('1 - ', '2 - ')})
    assert named() == []



PT_AUDIT = """export const auditService = {
  async createSupervisorLeaveAuditEvent(input: { employeeId: string; action: string }) {
    return { ...input, at: 'now' };
  },
};
"""
PT_LOGGER = """export const logger = {
  info(message: string) {
    return message.length;
  },
};
"""
PT_NOTIFICATION = """async function create(recipientId: string) {
  return { recipientId };
}
function markEntryRead(id: string) {
  return id;
}
export const notificationService = {
  create,
  markAsRead: markEntryRead,
  countUnread: (recipientId: string) => recipientId.length,
};
"""
PT_SYNC = """class SyncService {
  async analyzeSync(source: string) {
    return source.length;
  }
}
export const syncService = new SyncService();
"""
PT_CLIENT = """import axios from 'axios';
export const apiClient = axios.create({ baseURL: '/api' });
export function get(path: string) {
  return path;
}
"""
PT_ABSENCE = """import { auditService } from './audit.service.js';
import { logger } from '../utils/logger.js';

export async function approveLeave(employeeId: string) {
  logger.info('approve');
  await auditService.createSupervisorLeaveAuditEvent({ employeeId, action: 'APPROVE' });
  return employeeId;
}

export function quietLeave(logger: Console) {
  logger.info('a parameter of that name is not the import');
  return 0;
}
"""
PT_ROUTES = """import { Router } from 'express';
import { notificationService } from '../../services/notification.service.js';
import { syncService } from '../../services/sync.service.js';
import { apiClient } from '../../services/client.js';

export const router = Router();
router.post('/notifications', async (req, res) => {
  res.json(await notificationService.create(req.body.recipientId));
  notificationService.markAsRead(req.body.id);
  notificationService.countUnread(req.body.recipientId);
  await syncService.analyzeSync('sap');
  await apiClient.get('/health');
});
"""


def test_a_member_call_on_an_imported_object_connects_the_module_that_defines_that_member(tmp_path):
    """Planning Tool (5.0 review, H4-0): its modules call each other through imported service objects,
    `import { auditService } from './audit.service.js'; auditService.createSupervisorLeaveAuditEvent(...)` and
    `logger.info(...)`, from route handlers that are callbacks, through `{ create, markAsRead: markEntryRead }` objects,
    the frontend's `projectApi = { getAll: (params) => ... }` and `export const syncService = new SyncService()`. Counting only the calls the linker resolved, `show PATH` gave
    audit.service.ts no caller of its 14, logger.ts none of its 23, and 42 of PT's 51 services no production caller,
    and an edit of absence.service.ts named no audit contract. A member call on an imported object counts when the
    import resolves the object to the module that defines that member; a parameter of the same name, a member the
    module does not define (`apiClient.get` on an axios instance, beside a module function `get`) and a method name
    alone (`rows.find`, the test above) do not."""
    from tests.intent_engine.test_static_check import _flowguard
    contract = ('# Audit\n\n<!-- flowguard: about backend/src/services/audit.service.ts -->\n'
                'The absence service writes a supervisor leave audit event for each approval.\n')
    absence = 'backend/src/services/absence.service.ts'
    _commit(tmp_path, {'backend/package.json': '{"name": "backend", "type": "module"}\n',
                       'backend/src/services/audit.service.ts': PT_AUDIT, 'backend/src/utils/logger.ts': PT_LOGGER,
                       'backend/src/services/notification.service.ts': PT_NOTIFICATION,
                       'backend/src/services/sync.service.ts': PT_SYNC, 'backend/src/services/client.ts': PT_CLIENT,
                       absence: PT_ABSENCE, 'backend/src/api/routes/notification.routes.ts': PT_ROUTES,
                       'docs/audit.md': contract})
    def show(path):
        code, out = _flowguard(tmp_path, 'show', path)
        assert code == 0, out
        return [line for line in out.splitlines() if line.startswith(('module ', 'calls ', 'called by '))]
    assert show('backend/src/services/audit.service.ts') == [
        'module backend/src/services/audit.service.ts: 1 file, 1 function',
        'called by backend/src/services/absence.service.ts (1 call)']
    assert show('backend/src/utils/logger.ts') == [
        'module backend/src/utils/logger.ts: 1 file, 1 function', 'called by backend/src/services/absence.service.ts (1 call)']
    assert show(absence) == ['module backend/src/services/absence.service.ts: 1 file, 2 functions',
                             'calls backend/src/services/audit.service.ts (1 call; described by docs/audit.md:3)',
                             'calls backend/src/utils/logger.ts (1 call)']
    # The route handler is a callback; its calls count, and so do the members a listed function or a class gives.
    assert show('backend/src/api/routes/notification.routes.ts') == [
        'module backend/src/api/routes/notification.routes.ts: 1 file, 0 functions',
        'calls backend/src/services/notification.service.ts (3 calls)', 'calls backend/src/services/sync.service.ts (1 call)']
    assert show('backend/src/services/client.ts') == ['module backend/src/services/client.ts: 1 file, 1 function']
    # The node view counts the same callers.
    code, out = _flowguard(tmp_path, 'show', 'backend/src/services/notification.service.ts:markEntryRead')
    assert code == 0 and 'called by 1 function through a resolved call: <anonymous@7,31> ' \
        '(backend/src/api/routes/notification.routes.ts:7)' in out.splitlines(), out
    # An edit of the caller leaves the described audit code unchanged.
    _write(tmp_path, {absence: PT_ABSENCE.replace("action: 'APPROVE'", "action: 'APPROVED'")})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'audit.md' in line] == [], text
    # A parameter named logger is not the import: an edit of that function connects to nothing.
    _write(tmp_path, {absence: PT_ABSENCE.replace("'a parameter of", "'one parameter of")})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'audit.md' in line] == [], text


def test_a_destructured_parameter_or_a_loop_variable_that_hides_the_import_counts_no_call(tmp_path):
    """K5-0 (2026-11): a plain parameter named logger hid the import, but `run({ logger })` and `for (const logger of
    loggers)` still counted `logger.info(...)` as a call into logger.ts, and `run({ info })` or `for (const info of
    all)` counted `info(...)` as a call of the imported function. Each binds a name of its own there, as a parameter
    does, so it counts nothing; a call of the real import still counts."""
    from tests.intent_engine.test_static_check import _flowguard
    _commit(tmp_path, {
        'backend/package.json': '{"name": "backend", "type": "module"}\n',
        'backend/src/utils/logger.ts': PT_LOGGER,
        'backend/src/utils/log.ts': 'export function info(message: string) {\n  return message.length;\n}\n',
        'backend/src/services/destructured.ts': """import { logger } from '../utils/logger.js';
import { info } from '../utils/log.js';

export function run({ logger, info }: { logger: Console; info: (m: string) => number }) {
  logger.info('x');
  return info('x');
}
""",
        'backend/src/services/forof.ts': """import { logger } from '../utils/logger.js';
import { info } from '../utils/log.js';

export function run(loggers: Console[], all: ((m: string) => number)[]) {
  for (const logger of loggers) {
    logger.info('x');
  }
  for (const [, { info }] of all.entries().map((item) => [0, { info: item[1] }])) {
    info('x');
  }
  try {
    return 0;
  } catch (logger) {
    return logger.info('x');
  }
}
""",
        'backend/src/services/real.ts': """import { logger } from '../utils/logger.js';
import { info } from '../utils/log.js';

export function run() {
  logger.info('x');
  return info('x');
}
""",
    })
    for path in ('backend/src/utils/logger.ts', 'backend/src/utils/log.ts'):
        code, out = _flowguard(tmp_path, 'show', path)
        assert code == 0 and [line for line in out.splitlines() if line.startswith('called by ')] == [
            'called by backend/src/services/real.ts (1 call)'], out

def test_a_loop_variable_or_a_catch_parameter_hides_the_import_only_inside_its_statement(tmp_path):
    """Z-3 (2026-11): after K5-0 a `for (const logger of loggers)` variable or a `catch (logger)` parameter hid the
    imported logger in the whole function, so the real call after the loop, or in the `finally`, was lost: show of
    logger.ts no longer named afterloop.ts or aftercatch.ts, nor log.ts bareafter.ts. The name is the loop's only
    inside its loop statement, the catch clause's only inside that clause; a `for (var ...)` variable is the
    function's, as a `var` is."""
    from tests.intent_engine.test_static_check import _flowguard
    _commit(tmp_path, {
        'backend/package.json': '{"name": "backend", "type": "module"}\n',
        'backend/src/utils/logger.ts': PT_LOGGER,
        'backend/src/utils/log.ts': 'export function info(message: string) {\n  return message.length;\n}\n',
        'backend/src/services/afterloop.ts': """import { logger } from '../utils/logger.js';

export function run(loggers: Console[]) {
  for (const logger of loggers) {
    logger.info('inner');
  }
  return logger.info('after the loop: the import');
}
""",
        'backend/src/services/aftercatch.ts': """import { logger } from '../utils/logger.js';

export function run() {
  try {
    return 1;
  } catch (logger) {
    return 0;
  } finally {
    logger.info('finally: the import');
  }
}
""",
        'backend/src/services/bareafter.ts': """import { info } from '../utils/log.js';

export function run(all: ((m: string) => number)[]) {
  for (const info of all) {
    info('x');
  }
  return info('after: the import');
}
""",
        'backend/src/services/inloop.ts': """import { logger } from '../utils/logger.js';

export function run(loggers: Console[]) {
  for (const logger of loggers) {
    loggers.forEach(() => logger.info('a closure in the loop: the loop variable'));
  }
  try {
    return 1;
  } catch (logger) {
    return logger.info('the catch parameter');
  }
}
""",
        'backend/src/services/varloop.ts': """import { info } from '../utils/log.js';

export function run(all: ((m: string) => number)[]) {
  for (var info of all) {
    info('x');
  }
  return info('after a var loop: still the loop variable');
}
""",
    })
    called = {}
    for path in ('backend/src/utils/logger.ts', 'backend/src/utils/log.ts'):
        code, out = _flowguard(tmp_path, 'show', path)
        assert code == 0, out
        called[path] = [line for line in out.splitlines() if line.startswith('called by ')]
    assert called == {
        'backend/src/utils/logger.ts': ['called by backend/src/services/aftercatch.ts (1 call)',
                                        'called by backend/src/services/afterloop.ts (1 call)'],
        'backend/src/utils/log.ts': ['called by backend/src/services/bareafter.ts (1 call)']}, called


PT_SQL_SCHEMA = '''datasource db {
  provider = "sqlserver"
  url      = env("DATABASE_URL")
}

model Assignment {
  id     String @id
  status String @default("DRAFT")

  @@map("assignments")
}
'''
PT_CHECK = '''CREATE TABLE assignments (
  id NVARCHAR(36) PRIMARY KEY,
  status NVARCHAR(20) NOT NULL DEFAULT 'DRAFT',
  CONSTRAINT ck_assignments_status CHECK (status IN ('DRAFT', 'ACTIVE', 'CLOSED', 'CANCELED', 'REMOVED'))
);
'''
PT_HEALTH = '''export function healthBody(database: boolean): string {
  const overallStatus = database ? 'healthy' : 'degraded';
  return JSON.stringify({ status: overallStatus });
}
'''
PT_ALERT = '''/**
 * Alert component for status messages.
 */
export function Alert(props: { text: string }) {
  return <div role="status">{props.text}</div>;
}
'''
PT_WEEK = '''import { GRANULARITIES } from '../constants/granularity';
export function weekly(): boolean { return GRANULARITIES.includes('WEEK'); }
'''
PT_MONTH = '''const GRANULARITIES = ['DAY', 'WEEK', 'MONTH', 'YEAR'] as const;
export function monthly(): number { return GRANULARITIES.length; }
'''
PT_DATA = '''# Data

<!-- flowguard: generate values Assignment.status -->
- `DRAFT`
- `ACTIVE`
<!-- flowguard: end -->

<!-- flowguard: generate values GRANULARITIES -->
- `DAY`
<!-- flowguard: end -->
'''


def test_an_old_values_region_is_named_by_a_file_that_declares_its_set_then_or_now_never_by_its_name_alone(tmp_path):
    """Planning Tool (5.0 review, code:F2, entry:F2, TD9): a stale `generate values Assignment.status` region was named
    by an edit of any file whose baseline text held the word `status`, 153 of PT's 466 frontend and backend sources
    (backend/src/api/routes/health.routes.ts with `{ status: overallStatus }`, frontend/src/components/ui/Alert.tsx with
    `status` in a comment and `role="status"`); a `GRANULARITIES` region by a file that only imports the set. A region is
    named when this change edits a file whose map facts declare the set at the baseline or now: the SQL CHECK, the file
    that held the declaration this change removes. One that cannot be written (two different sets) is an old matter
    too (R99), and the brief counts both kinds; `python -m flowguard docs` leaves the count right (entry:F3)."""
    from tests.intent_engine.test_static_check import _flowguard
    schema, check, health, alert, granularity, week, month = (
        'backend/prisma/schema.prisma', 'backend/prisma/azure-sql-setup.sql', 'backend/src/api/routes/health.routes.ts',
        'frontend/src/components/ui/Alert.tsx', 'frontend/src/constants/granularity.ts', 'frontend/src/views/week.ts',
        'frontend/src/views/month.ts')
    files = {'backend/package.json': '{"name": "backend"}\n', 'frontend/package.json': '{"name": "frontend"}\n',
             schema: PT_SQL_SCHEMA, check: PT_CHECK, health: PT_HEALTH, alert: PT_ALERT, granularity: PT_GRANULARITY,
             week: PT_WEEK, month: PT_MONTH, 'docs/data.md': PT_DATA}
    _commit(tmp_path, files)
    status, granularities = (f'impact: docs/data.md:{line} generate values {name} {what}' for line, name, what in (
        (3, 'Assignment.status', 'is out of date -> python -m flowguard docs rewrites it'),
        (8, 'GRANULARITIES', 'cannot be written -> correct its marker or remove the region')))
    def said():
        code, text = _static(tmp_path)
        assert code == 0, text
        return _region_impacts(tmp_path, text)
    def brief(*arguments):
        code, text = _flowguard(tmp_path, *arguments)
        assert code == 0, text
        return [line for line in text.splitlines() if 'generated region' in line]
    assert said() == []
    assert brief() == ['records: 2 generated regions are out of date, 1 of them cannot be written (last check or docs run): '
                       'python -m flowguard docs rewrites the others and says why']
    # Files that hold the set's or the field's name and declare no set say nothing.
    for path, old, new in ((health, "'degraded'", "'impaired'"), (alert, '{props.text}', '{props.text.trim()}'),
                           (week, "'WEEK'", "'MONTH'")):
        _write(tmp_path, {path: files[path].replace(old, new)})
        assert said() == [], path
        _write(tmp_path, {path: files[path]})
    # The CHECK declares Assignment.status, month.ts one of the two GRANULARITIES.
    _write(tmp_path, {check: PT_CHECK.replace(", 'REMOVED'", '')})
    assert said() == [status]
    _write(tmp_path, {check: PT_CHECK, month: PT_MONTH.replace("'YEAR'", "'QUARTER'")})
    assert said() == [granularities]
    # granularity.ts declared the set at the baseline: the change that removes it leaves month.ts's set alone.
    _write(tmp_path, {month: PT_MONTH, granularity: 'export const UNIT = 1;\n'})
    assert said() == [granularities.replace('cannot be written -> correct its marker or remove the region',
                                            'is out of date -> python -m flowguard docs rewrites it')]
    # The Prisma field is what makes the CHECK's column Assignment.status: removing it names the region.
    _write(tmp_path, {granularity: PT_GRANULARITY, schema: PT_SQL_SCHEMA.replace('  status String @default("DRAFT")\n', '')})
    assert said() == [status.replace('is out of date -> python -m flowguard docs rewrites it',
                                     'cannot be written -> correct its marker or remove the region')]
    _write(tmp_path, {schema: PT_SQL_SCHEMA})
    code, text = _static(tmp_path, '--all')
    assert code == 0, text
    assert [line for line in _block(text, everything=True) if 'generate ' in line] == [
        line.replace('docs/data.md:', 'data.md:') for line in (status, granularities)], text
    # docs rewrites what it can; the brief and new-task count what is left, without a check in between.
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 1 and out.splitlines() == [
        'docs/data.md:3 generate values Assignment.status: rewritten',
        'docs/data.md:8 generate values GRANULARITIES: 2 different value sets have that name'], out
    assert brief() == ['records: 1 generated region cannot be written (last check or docs run): python -m flowguard docs says why']
    assert brief('new-task') == ['records: 1 generated region cannot be written (last check or docs run): python -m flowguard docs says why']
    # One region out of date is counted alone (the first region now lists five values); after docs none is.
    _write(tmp_path, {month: 'export function monthly(): number { return 4; }\n'})
    assert said() == ['impact: docs/data.md:11 generate values GRANULARITIES is out of date '
                      '-> python -m flowguard docs rewrites it']
    assert brief() == ['records: 1 generated region is out of date (last check or docs run): python -m flowguard docs rewrites it']
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and out.splitlines() == ['docs/data.md:11 generate values GRANULARITIES: rewritten'], out
    assert brief() == [] and brief('new-task') == []



def test_an_old_region_is_named_only_when_the_declaration_it_is_written_from_changes(tmp_path):
    """Planning Tool (5.0 review, H4-1): an edit of backend/prisma/schema.prisma, even a comment line, named the old
    `generate values Assignment.status` region, since that schema declares the Prisma field; the schema is in 19 of
    PT's 312 commits. A region left out of date by an earlier change is named when what declares its set or model
    differs between the baseline and now: the field's type or column, the CHECK's set, the model's fields, not a
    comment, another model or another table of the same file."""
    schema, check = 'backend/prisma/schema.prisma', 'backend/prisma/azure-sql-setup.sql'
    doc = ('# Data\n\n<!-- flowguard: generate values Assignment.status -->\n- `DRAFT`\n<!-- flowguard: end -->\n\n'
           '<!-- flowguard: generate fields Assignment -->\n<!-- flowguard: end -->\n')
    _commit(tmp_path, {'backend/package.json': '{"name": "backend"}\n', schema: PT_SQL_SCHEMA, check: PT_CHECK,
                       'docs/data.md': doc})
    values, fields = (f'impact: docs/data.md:{line} generate {what} is out of date -> python -m flowguard docs rewrites it'
                      for line, what in ((3, 'values Assignment.status'), (7, 'fields Assignment')))
    def said(files):
        _write(tmp_path, {schema: PT_SQL_SCHEMA, check: PT_CHECK, **files})
        code, text = _static(tmp_path)
        assert code == 0, text
        return _region_impacts(tmp_path, text)
    note = 'model Note {\n  id String @id\n\n  @@map("notes")\n}\n'
    assert said({}) == []
    assert said({schema: '// Main schema of the application database.\n' + PT_SQL_SCHEMA + '\n' + note}) == []
    assert said({check: '-- Azure SQL setup\n' + PT_CHECK + "\nCREATE TABLE notes (\n  id NVARCHAR(36) PRIMARY KEY,\n"
                 "  kind NVARCHAR(10) CHECK (kind IN ('A', 'B'))\n);\n"}) == []
    # Another field of the model changes its fields, not the status set; the CHECK's set and the field's type do.
    assert said({schema: PT_SQL_SCHEMA.replace('  status String', '  note   String?\n  status String')}) == [fields]
    assert said({check: PT_CHECK.replace(", 'REMOVED'", '')}) == [values]
    assert said({schema: PT_SQL_SCHEMA.replace('status String @default("DRAFT")', 'status Int    @default(0)')}) == [
        values, fields]

PT_ROLES = "export const APPLICATION_ROLES = ['SYSTEM_ADMIN', 'PLANNING_ADMIN', 'EMPLOYEE'] as const;\n"
PT_PERMISSIONS = ("import { APPLICATION_ROLES } from '../constants/roles';\n\n"
                  "export type ApplicationRole = (typeof APPLICATION_ROLES)[number];\n")
PT_CENTRAL = """datasource db {
  provider = "sqlserver"
  url      = env("CENTRAL_DATABASE_URL")
}

model CentralEmployee {
  id          String @id
  displayName String @map("display_name")

  @@map("central_employees")
}
"""


def test_a_region_is_named_by_the_set_a_ts_alias_reads_and_by_a_prisma_schema_that_declares_its_model(tmp_path):
    """U3's precision limits, by the files' map facts: a `values` region of a TS alias (`ApplicationRole`, written as
    `(typeof APPLICATION_ROLES)[number]`) is written from the set the alias names, so an edit of that set's own file
    names it; a `fields Customer` region reads only the Prisma schemas that declare Customer, so an edit of Planning
    Tool's central schema, which has other models, leaves it alone."""
    roles, permissions, schema, central = ('frontend/src/constants/roles.ts', 'frontend/src/types/permissions.ts',
                                           'backend/prisma/schema.prisma', 'backend/prisma/central/schema.prisma')
    doc = ('# Roles\n\n<!-- flowguard: generate values ApplicationRole -->\n- `SYSTEM_ADMIN`\n<!-- flowguard: end -->\n\n'
           '<!-- flowguard: generate fields Customer -->\n<!-- flowguard: end -->\n')
    _commit(tmp_path, {roles: PT_ROLES, permissions: PT_PERMISSIONS, schema: PT_SCHEMA, central: PT_CENTRAL,
                       'docs/roles.md': doc})
    values, fields = (f'impact: roles.md:{line} generate {what} is out of date -> python -m flowguard docs rewrites it'
                      for line, what in ((3, 'values ApplicationRole'), (7, 'fields Customer')))
    def said():
        code, text = _static(tmp_path)
        assert code == 0, text
        return [line for line in _block(text) if 'generate ' in line]
    assert said() == []
    _write(tmp_path, {central: PT_CENTRAL.replace('  id ', '  email       String?\n  id ')})
    assert said() == []                                   # a schema without the model
    _write(tmp_path, {central: PT_CENTRAL, schema: PT_SCHEMA.replace('  name      String\n', '  name      String?\n')})
    assert said() == [fields]
    _write(tmp_path, {schema: PT_SCHEMA, roles: PT_ROLES.replace("'EMPLOYEE'", "'FINANCE_ADMIN', 'EMPLOYEE'")})
    assert said() == [values]                             # the set the alias names, in another file


def test_a_utf16_document_is_read_and_rewritten_in_its_own_encoding_and_one_that_is_neither_is_named(tmp_path):
    """Z-6 follow-up (2026-11): the brief, init and rule sources read AGENTS.md and CLAUDE.md through one decoder
    (a BOM selects UTF-8 or UTF-16), but the document markers did not: a UTF-16 Markdown file, as Windows
    PowerShell 5.1's `>` writes it, was never found (its bytes hold no `flowguard:`), and `docs` could not decode it.
    Read through the same decoder, its stale region is named and `docs` writes it back in UTF-16 with its BOM and CRLF;
    a document that is neither UTF-8 nor UTF-16 is named with the decoder's error when this change edits it."""
    from tests.intent_engine.test_static_check import _flowguard
    calc = 'def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n'
    notes = '# Notes\r\n\r\n<!-- flowguard: generate functions app/calc.py -->\r\nold\r\n<!-- flowguard: end -->\r\n'
    (tmp_path / 'NOTES.md').write_bytes(b'\xff\xfe' + notes.encode('utf-16-le'))
    _commit(tmp_path, {'app/__init__.py': '', 'app/calc.py': calc})
    _write(tmp_path, {'app/calc.py': calc.replace('a - b', 'b - a')})
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'NOTES.md' in line] == [
        'impact: NOTES.md:3 generate functions app/calc.py is out of date -> python -m flowguard docs rewrites it'], text
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 0 and out.splitlines() == ['NOTES.md:3 generate functions app/calc.py: rewritten'], out
    data = (tmp_path / 'NOTES.md').read_bytes()
    assert data.startswith(b'\xff\xfe') and data[2:].decode('utf-16-le') == (
        '# Notes\r\n\r\n<!-- flowguard: generate functions app/calc.py -->\r\n| Function | Signature |\r\n|---|---|\r\n'
        '| `add` | `(a, b)` |\r\n| `sub` | `(a, b)` |\r\n<!-- flowguard: end -->\r\n'), data
    # Latin-1 bytes are no UTF-8 or UTF-16 text: named, with the decoder's error, when this change edits the file.
    (tmp_path / 'latin.md').write_bytes('Caf\xe9\n\n<!-- flowguard: about app/calc.py:add -->\nAdds.\n'.encode('latin-1'))
    code, text = _static(tmp_path)
    assert code == 0 and [line for line in _block(text) if 'latin.md' in line] == [
        "impact: latin.md is no UTF-8 or UTF-16 text: 'utf-8' codec can't decode byte 0xe9 in position 3: invalid "
        "continuation byte -> save it as UTF-8 for its markers to be read"], text
    code, out = _flowguard(tmp_path, 'docs')
    assert code == 1 and out.splitlines() == ["latin.md is no UTF-8 or UTF-16 text: 'utf-8' codec can't decode byte 0xe9 "
                                              "in position 3: invalid continuation byte"], out
