"""Document hints, stored text sources, and the comments that name code."""
from contextlib import closing

from flowguard.intent import anchors, ledger, sources
from flowguard.intent.config import load_config
from flowguard.structure import build
from tests.intent_engine.test_static_check import (
    _block, _commit, _daily_red_receipt, _flowguard, _git, _last, _static, _write,
)


def test_document_show_lists_exact_unbound_names_and_marked_headings_only(tmp_path):
    _commit(tmp_path, {
        'app/worker.py': 'def dispatch(data):\n    return source_from_data(data)\n\ndef source_from_data(data):\n    return data\n',
        'app/formats.py': 'def layout(data):\n    return data\n',
        'docs/architecture.md': '# Architecture\n\n`app/worker.py`, `dispatch`, `source_from_data`, `app/formats.py`, and `source`.\n'
                                'A code sample follows.\n\n```markdown\n`layout`\n```\n',
        'docs/formats.md': '# Formats\n\n## H5 trial files\n\n<!-- flowguard: about app/formats.py:layout -->\n'
                           'The `layout` header is fixed.\n\n## Runtime prose\n\nMagic heading.\n',
    })
    code, text = _flowguard(tmp_path, 'show', 'docs/architecture.md')
    names = [line for line in text.splitlines() if line.startswith('names ')]
    assert code == 0 and names == [f'names {name} (no marker ties it)'
                                   for name in ('app/worker.py', 'dispatch', 'source_from_data')], text
    assert '1 more name' in text
    assert 'names app/formats.py (no marker ties it)' in _flowguard(tmp_path, 'show', 'docs/architecture.md', '--full')[1]
    code, text = _flowguard(tmp_path, 'show', 'H5')
    assert code == 0 and "docs/formats.md:3 'H5 trial files' describes app/formats.py:layout" in text, text
    assert 'not on the map' not in text
    assert 'describes app/formats.py:layout' not in _flowguard(tmp_path, 'show', 'Runtime prose')[1]
    assert 'describes app/formats.py:layout' not in _flowguard(tmp_path, 'show', 'Magic heading')[1]
    assert 'names layout' not in _flowguard(tmp_path, 'show', 'docs/formats.md')[1]
    assert 'names ' not in _static(tmp_path, '--all')[1]


def test_empty_table_marker_reports_the_missing_text(tmp_path):
    name = 'docs/table.md'
    _commit(tmp_path, {'app.py': 'def calculate():\n    return 1\n', name: '# Table\n'})
    table = ('| Item | Purpose |\n| --- | --- |\n'
             '| value <!-- flowguard: about app.py:calculate --> | stored |\n')
    _write(tmp_path, {name: table})
    code, text = _static(tmp_path, '--all')
    assert code == 1 and 'marker at table.md:3 describes no text' in text, text
    assert 'reread that text' not in text
    code, text = _flowguard(tmp_path, 'show', name)
    assert code == 0 and f'marker at {name}:3 describes no text' in text, text


def test_document_neighbours_follow_direct_edits_and_retain_the_resolved_callee(tmp_path):
    caller = 'app/deep/service/long_documented_adapter.py'
    callee = 'app/deep/logic/result_helper.py'
    function = 'read_and_verify_a_stored_record'
    original = f'def {function}():\n    return 1\n'
    _commit(tmp_path, {
        caller: f'from app.deep.logic.result_helper import {function}\n\ndef run_adapter():\n    return {function}()\n',
        callee: original,
        'docs/a_adapter.md': f'# Adapter\n\n<!-- flowguard: about {caller} -->\nCalls the result helper.\n',
        'docs/z_lookup.md': f'# Lookup\n\n<!-- flowguard: about {callee} -->\nReads a result.\n',
    })
    _write(tmp_path, {callee: original.replace('return 1', 'return 2')})
    code, text = _static(tmp_path)
    assert code == 0 and ': 0 red, 2 impact;' in text, text
    compact, = [line for line in _block(text) if line.startswith('impact: ')]
    assert compact.startswith('impact: z_lookup.md:3 describes') and compact.endswith(
        '+1 more: python -m flowguard show --last'), compact
    (direct, _), (neighbour, detail) = _last(tmp_path, 'impact: ')
    assert direct == (f'impact: docs/z_lookup.md:3 describes {callee}, which this change edits -> '
                      'reread that text and correct it if it no longer holds'), direct
    assert neighbour == (f'impact: run_adapter of {caller}, which docs/a_adapter.md:3 describes, '
                         f'calls {function} (edited) -> reread that text and correct it if it no longer holds'), neighbour
    assert f'{caller}:run_adapter calls {callee}:{function} (edited)' in detail, detail
    _write(tmp_path, {callee: original, caller: (tmp_path / caller).read_text().replace('return ', 'return 1 + ')})
    code, text = _static(tmp_path)
    assert code == 0, text
    assert not any('z_lookup.md:3' in line for line, _ in _last(tmp_path, 'impact: '))


def test_one_tool_pragma_does_not_change_the_source_agreement(tmp_path):
    code = '# flowguard: same ACCESS\ndef allow():\n    return True\n'
    _commit(tmp_path, {'policy.py': code, 'policy_replica.py': code})
    pragmas = ('# noqa: E501', '# type: ignore[valid-type]', '# pragma: no cover', '# pylint: disable=line-too-long')
    for pragma in pragmas:
        _write(tmp_path, {'policy.py': code.replace('ACCESS', f'ACCESS  {pragma}')})
        status, text = _static(tmp_path, '--all')
        assert status == 0 and not any(line.startswith(('red:', 'loosened:')) for line in text.splitlines()), text
    _write(tmp_path, {'policy.py': code.replace('ACCESS', 'ACCESS  # agent-unknown')})
    status, text = _static(tmp_path)
    assert status == 1 and '# agent-unknown' in text, text
    _write(tmp_path, {'policy.py': code.replace('ACCESS', 'ACCESS  # noqa: E501  # type: ignore')})
    status, text = _static(tmp_path)
    assert status == 1 and '# noqa: E501' in text, text


def test_pragma_parser_retains_quoted_values_and_reads_foreign_agreements(tmp_path):
    py = '# flowguard: same ACCESS fields tag="# noqa: literal"  # noqa: E501\ndef allow():\n    return True\n'
    ts = '// flowguard: same ACCESS  // eslint-disable-line comment-format\nexport function allow() { return true; }\n'
    _write(tmp_path, {'policy.py': py, 'policy.ts': ts})
    with closing(build(tmp_path, workers=1)) as graph:
        index = anchors.collect(graph)
    assert not [item for item in index.issues if item.level == 'red'], index.issues
    python, foreign = sorted(index.named('ACCESS'), key=lambda item: item.file)
    assert python.fields == (('tag', '"# noqa: literal"'),)
    assert foreign.target.endswith(':allow')
    outside_map, = anchors.comment_agreements(ts, 'typescript/policy.ts', 'policy.ts')
    assert outside_map['name'] == 'ACCESS'


def test_same_worktree_outer_document_backs_rules_and_ledger_at_their_boundaries(tmp_path):
    rule = 'The caller receives the recorded outcome.'
    root = tmp_path / 'repo'
    project = root / 'app'
    fallback = '\n'.join(ledger._entry_lines('policy.py:load:OSError', 1,
                                            'The caller receives the known result and no data are written.',
                                            dict(file='../AGENTS.md', text=rule)))
    _commit(root, {
        'AGENTS.md': rule + '\n',
        'app/pyproject.toml': '[tool.flowguard]\nauthority_docs = ["../AGENTS.md", "../../separate.md", "../other/spec.md"]\n',
        'app/policy.py': 'def load(reader):\n    try:\n        return reader()\n    except OSError:\n        return None\n',
        'app/.flowguard/ledger.toml': fallback,
    })
    cfg = load_config(project)
    source = sources.parse(f'doc ../AGENTS.md "{rule}"', strict=True)
    baseline = _git(root, 'rev-parse', 'HEAD').strip()
    assert sources.catalog_authority(source, cfg, None)[0]
    assert sources.catalog_authority(source, cfg, None, revision=baseline)[0]
    status, text = _flowguard(project, 'ledger', 'check')
    assert status == 0 and '0 red' in text, text
    status, text = _flowguard(project, 'show', '../AGENTS.md', '--full')
    assert status == 0 and 'outside the project root' in text and '    policy.py:load:OSError' in text, text
    _write(root, {'AGENTS.md': 'Different source words.\n'})
    assert not sources.catalog_authority(source, cfg, None)[0]
    assert sources.catalog_authority(source, cfg, None, revision=baseline)[0]
    status, text = _flowguard(project, 'ledger', 'check')
    assert status == 1 and 'is missing from ../AGENTS.md' in text, text
    _write(tmp_path, {'separate.md': rule})
    status, text = _flowguard(project, 'show', '../../separate.md', '--full')
    assert status == 0 and 'outside the project root' in text and 'ledger citations:' not in text, text
    separate = sources.parse(f'doc ../../separate.md "{rule}"', strict=True)
    valid, reason = sources.catalog_authority(separate, cfg, None)
    assert not valid and f'../../separate.md lies outside this Git working tree ({root})' in reason
    _commit(root / 'other', {'spec.md': rule})
    other = sources.parse(f'doc ../other/spec.md "{rule}"', strict=True)
    assert 'lies outside this Git working tree' in sources.catalog_authority(other, cfg, None)[1]
    _write(project, {'docs/escape.md': '<!-- flowguard: about ../AGENTS.md -->\nA nearby note.\n'})
    status, text = _static(project, '--base', baseline)
    assert status == 1, text
    (lost_authority, _), (outside, detail) = _daily_red_receipt(project, text, 2)
    assert lost_authority.startswith('red: ledger: Fallback ledger entry ') and 'is missing from ../AGENTS.md' in lost_authority
    assert outside == ('red: about ../AGENTS.md: site ../AGENTS.md: no such file in this repository -> '
                       'name one function, constant or Model.field, a file or a folder (path/), in the marker at '
                       'docs/escape.md:1'), outside
    assert 'site ../AGENTS.md: no such file in this repository' in detail, detail
    assert [line for line in _block(text) if line.startswith('red: ')] == [
        lost_authority, outside.replace('docs/escape.md', 'escape.md')], text


def test_ledger_navigation_keeps_valid_citations_on_a_path_error(tmp_path, monkeypatch):
    def inaccessible(top, path):
        if path.name == 'blocked.md':
            raise OSError('unreadable parent of cited path')
        return original(top, path)

    def entry(name):
        return '\n'.join(ledger._entry_lines(
            f'policy.py:{name}:OSError', 1, 'Report the read error without using a guessed value.',
            dict(file=f'{name}.md', text='Tell the caller.')))

    cfg = load_config(_commit(tmp_path, {
        'valid.md': 'Tell the caller.',
        ledger.LEDGER: entry('blocked') + '\n' + entry('valid'),
    }))
    original = sources._inside_worktree
    monkeypatch.setattr(sources, '_inside_worktree', inaccessible)
    rows = ledger.citations(cfg, 'valid.md', full=True, again='valid.md')
    assert 'ledger citations: incomplete -> flowguard ledger check' in rows
    assert any('blocked.md' in row and 'unreadable parent of cited path' in row for row in rows)
    assert '    policy.py:valid:OSError' in rows and '    policy.py:blocked:OSError' not in rows
