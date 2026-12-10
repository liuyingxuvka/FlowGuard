"""One grammar for whose words a rules.toml rule's text is (8.0, U3a; R20261208-b679, R20261208-3fa1).

The text of a rule is written by the agent; only its source quotes the owner's words, a document's words or an option
the agent offered and the owner picked. `sources.wording` and `sources.quote_label` name them for every line that
prints a rule: the brief and `show NAME` (`rule.late-fee: "words"` only for the owner's own words, else
`rule.late-fee (AI summary): words`), `show rules` (`summary (AI wording; ...)`) and the `recorded:` item of a rule
this task added (`(AI summary of R5; quote verified)`). Fixture rules only, never fg31's."""
import subprocess
import textwrap

from flowguard.intent import cli, sources
from flowguard.intent.config import load_config
from flowguard.map.requests import store_choice, store_request

OWNER = 'A late day costs 2.'                       # the owner's own words, stored as R5
OPTION = 'Keep one version'                         # an option the agent offered in R23, which the owner picked
OFFER = b'How should the old field be handled?\nA. Keep one version\nB. Delete it\n'
DOC = 'Each late day after the third costs 2.'      # a sentence of docs/x.md, a document of authority_docs


def _git(root, *arguments):
    return subprocess.run(['git', '-C', str(root), *arguments], check=True, capture_output=True, text=True,
                          timeout=60).stdout


def _write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding='utf-8', newline='\n')


def _rules(*rules):
    """rules.toml with these (id, text, source) rules."""
    return ''.join(f"[rule.{identifier}]\ntext = \"{text}\"\nsource = '{source}'\n\n" for identifier, text, source in rules)


def _project(tmp_path, *rules, commit_rules=True, requests=()):
    """A project whose archive holds R5 (the owner's words), R23 (their pick of the agent's options) and `requests`
    (id, words), whose authority_docs list docs/x.md, and whose rules.toml holds `rules`, committed as the baseline
    unless `commit_rules` is False (then the baseline has no rules.toml and the rules are this task's)."""
    _write(tmp_path, {'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["docs/*.md"]\n', 'docs/x.md': DOC + '\n',
                      '.gitignore': '.flowguard/cache/\n__pycache__/\n'})
    for identifier, words in (('R5', OWNER), *requests):
        store_request(tmp_path, (words + '\n').encode(), identifier=identifier)
    store_choice(tmp_path, (OPTION + '\n').encode(), OFFER, ['A. Keep one version'], identifier='R23', selected=True)
    if commit_rules:
        _write(tmp_path, {'.flowguard/rules.toml': _rules(*rules)})
    _git(tmp_path, 'init', '-q', '-b', 'main')
    _git(tmp_path, 'add', '-A')
    _git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
    if not commit_rules:
        _write(tmp_path, {'.flowguard/rules.toml': _rules(*rules)})
    return load_config(tmp_path), _git(tmp_path, 'rev-parse', 'HEAD').strip()


def _brief(cfg, capsys):
    assert cli.screen(cfg) == 0
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith('rule.')]


def _shown(tmp_path, capsys, rule_id):
    assert cli.main(['--root', str(tmp_path), 'show', f'rule.{rule_id}']) == 0
    return capsys.readouterr().out.splitlines()[1]


def _added(cfg, baseline):
    return {line.name: line.text for line in sources.catalog_changes(cfg, baseline) if line.kind == 'recorded'}


def test_owner_text_is_quoted_not_labelled(tmp_path, capsys):
    cfg, baseline = _project(tmp_path, ('late-fee', OWNER, f'R5 "{OWNER}"'),
                             ('window', 'Late fees start after day three.', f'R5 "{OWNER}"'), commit_rules=False)
    # The brief quotes the owner's own words and labels the agent's wording; neither costs a line.
    assert _brief(cfg, capsys) == [f'rule.late-fee: "{OWNER}"', 'rule.window (AI summary): Late fees start after day three.']
    assert _shown(tmp_path, capsys, 'late-fee') == f'    text (the owner\'s words, R5): "{OWNER}"'
    assert _shown(tmp_path, capsys, 'window') == ("    summary (AI wording; only the source quote below is the owner's): "
                                                  'Late fees start after day three.')
    assert _added(cfg, baseline) == {
        'recorded:rule.late-fee': "rule.late-fee added (the owner's words from R5; quote verified)",
        'recorded:rule.window': 'rule.window added (AI summary of R5; quote verified)'}
    # The `(quote found in R5)` verdict of the source line stays as 7.0 printed it.
    assert cli.main(['--root', str(tmp_path), 'show', 'rule.window']) == 0
    assert f'    source: owner R5: "{OWNER}" (quote found in R5)' in capsys.readouterr().out.splitlines()


def test_picked_source_label(tmp_path, capsys):
    cfg, _ = _project(tmp_path, ('psp', OPTION, f'R23 picked "{OPTION}"'), ('psp-text', 'Keep the old field for now.',
                                                                         f'R23 picked "{OPTION}"'))
    assert cli.show_catalog(cfg, 'rules', full=True) == 0
    source_lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith('    source:')]
    label = f'owner R23 picked: "{OPTION}" (the agent\'s option, the owner\'s pick)'
    verdict = '(quote found in the option R23 picked)'
    assert source_lines == [f'    source: {label} {verdict}'] * 2


def test_picked_text_never_shown_as_owner_words(tmp_path, capsys):
    cfg, baseline = _project(tmp_path, ('psp', OPTION, f'R23 picked "{OPTION}"'), commit_rules=False)
    assert sources.catalog_authority(sources.parse(f'R23 picked "{OPTION}"', strict=True), cfg, None)[0]
    assert _brief(cfg, capsys) == [f'rule.psp (AI summary): {OPTION}']
    shown = _shown(tmp_path, capsys, 'psp')
    assert shown == f"    summary (AI wording; the source quote below is the agent's option, the owner's pick): {OPTION}"
    added = _added(cfg, baseline)
    assert added == {'recorded:rule.psp': 'rule.psp added (AI summary of the option R23 picked; quote verified)'}
    assert "owner's words" not in shown + added['recorded:rule.psp']


def test_doc_source_label(tmp_path, capsys):
    cfg, baseline = _project(tmp_path, ('late-days', DOC, f'doc docs/x.md "{DOC}"'), commit_rules=False)
    assert _brief(cfg, capsys) == [f'rule.late-days (AI summary): {DOC}']
    assert cli.show_catalog(cfg, 'rule.late-days', full=True) == 0
    assert capsys.readouterr().out.splitlines()[1:3] == [
        f'    summary (AI wording; the source quote below is from docs/x.md): {DOC}',
        f'    source: doc docs/x.md: "{DOC}" (sentence found in docs/x.md)']
    assert _added(cfg, baseline) == {'recorded:rule.late-days': 'rule.late-days added (AI summary of docs/x.md; quote verified)'}


def test_failing_source_label(tmp_path, capsys):
    forged = 'A late day costs nothing.'            # words the archive does not hold
    cfg, baseline = _project(tmp_path, ('forged', forged, f'R5 "{forged}"'), commit_rules=False)
    # Words its source quotes that do not hold are never shown as the owner's, though the text equals them.
    assert _brief(cfg, capsys) == [f'rule.forged (AI summary): {forged}']
    assert cli.main(['--root', str(tmp_path), 'show', 'rule.forged']) == 0     # a source finding is no input problem (7.0)
    assert capsys.readouterr().out.splitlines()[1:3] == [
        f'    summary (AI wording; its source does not hold): {forged}',
        f'    source: R5 "{forged}" (does not hold: "{forged}" is not in R5 -> quote the stored words exactly)']
    assert _added(cfg, baseline) == {'recorded:rule.forged': 'rule.forged added (AI summary of R5; quote does not hold)'}


def test_a_selected_reply_is_not_spoken_by_the_owner(tmp_path, capsys):
    cfg, baseline = _project(tmp_path, ('psp', OPTION, f'R23 "{OPTION}"'), commit_rules=False)
    assert _brief(cfg, capsys) == [f'rule.psp (AI summary): {OPTION}']
    assert cli.show_catalog(cfg, 'rule.psp') == 0
    assert capsys.readouterr().out.splitlines()[1:3] == [
        f'    summary (AI wording; its source does not hold): {OPTION}',
        f'    source: R23 "{OPTION}" (does not hold: R23\'s answer was selected, not written by the owner -> '
        'quote the option: R23 picked "words")']
    assert _added(cfg, baseline) == {'recorded:rule.psp': 'rule.psp added (AI summary of R23; quote does not hold)'}


def test_recording_a_bad_pick_does_not_claim_the_owner_picked_it(tmp_path):
    cfg, baseline = _project(tmp_path, ('psp', 'Delete it.', 'R23 picked "Delete it"'), commit_rules=False)
    assert _added(cfg, baseline) == {'recorded:rule.psp': 'rule.psp added (AI summary of cited R23; quote does not hold)'}


def test_a_shallow_clone_reports_what_it_cannot_verify(tmp_path, capsys):
    root = tmp_path / 'fixture'
    _project(root, ('fee', OWNER, f'R5 "{OWNER}"'))
    _git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty', '-qm', 'next task')
    clone = tmp_path / 'shallow'
    _git(tmp_path, 'clone', '--quiet', '--depth', '1', root.as_uri(), str(clone))
    cfg = load_config(clone)
    baseline = _git(clone, 'rev-parse', 'HEAD').strip()
    assert _brief(cfg, capsys) == [f'rule.fee (stored quote; original unverifiable here): "{OWNER}"']
    assert _shown(clone, capsys, 'fee') == f'    text (stored words, R5; original unverifiable here): "{OWNER}"'
    _write(clone, {'.flowguard/rules.toml': _rules(('fee', OWNER, f'R5 "{OWNER}"'),
                                                  ('other', OWNER, f'R5 "{OWNER}"'))})
    assert _added(cfg, baseline) == {
        'recorded:rule.other': 'rule.other added (stored words from R5; quote found; original unverifiable here)'}


def test_long_owner_text_prints_where_to_read_it_never_a_cut_quote(tmp_path, capsys):
    words = 'Late days cost two each. ' * 9 + 'No fee is waived.'
    summary_rules = [(identifier, 'Keep the usual fee.', f'R5 "{OWNER}"') for identifier in ('a', 'b', 'c', 'd')]
    cfg, _ = _project(tmp_path, *summary_rules[:3], ('long', words, f'R6 "{words}"'), summary_rules[3],
                      requests=[('R6', words)])
    assert len(f'rule.long: "{words}"') > cli.BRIEF_WIDTH
    assert _brief(cfg, capsys) == [
        *(f'rule.{identifier} (AI summary): Keep the usual fee.' for identifier in ('a', 'b', 'c')),
        'rule.long: owner R6; +1 more: python -m flowguard show rules (quote: python -m flowguard show rule.long)']
    assert _shown(tmp_path, capsys, 'long') == f'    text (the owner\'s words, R6): "{words}"'

    _write(tmp_path, {
        'fees.py': """
            # flowguard: same LATE_FEE
            def late_fee(days):
                return 2 * days
        """,
        'tests/intent/policies.py': """
            from flowguard.intent import rule

            @rule('VERIFY_LATE_FEE', decides='late fee', fields={'days': int}, source='rule.long', anchor='LATE_FEE')
            def VERIFY_LATE_FEE(days):
                return 2 * days
        """,
    })
    assert cli.show(cfg, 'LATE_FEE') == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith('rule.long:')] == [
        'rule.long: owner R6 (quote: python -m flowguard show rule.long)']
    assert words not in '\n'.join(lines)


def test_quote_pointer_survives_when_the_rule_id_is_long(tmp_path, capsys):
    identifier = 'late-fee-' + 'after-grace-' * 8 + 'period'
    words = 'Late days cost two each. ' * 9 + 'No fee is waived.'
    cfg, _ = _project(tmp_path, (identifier, words, f'R6 "{words}"'), requests=[('R6', words)])
    [line] = _brief(cfg, capsys)
    assert line.endswith(f' (quote: python -m flowguard show rule.{identifier})')
    assert len(line) <= cli.BRIEF_WIDTH
    assert words not in line


def test_impossibly_long_name_uses_the_catalog_and_keeps_attribution(tmp_path, capsys):
    cfg, _ = _project(tmp_path, ('fee-' + 'x' * 220, OWNER, f'R5 "{OWNER}"'),
                      ('window-' + 'y' * 220, 'Keep the usual fee.', f'R5 "{OWNER}"'))
    owner, summary = _brief(cfg, capsys)
    assert len(owner) <= cli.BRIEF_WIDTH and owner.endswith(': owner R5 (quote: python -m flowguard show rules)')
    assert len(summary) <= cli.BRIEF_WIDTH and ' (AI summary): ' in summary
    assert summary.endswith(' (python -m flowguard show rules)')


def test_quote_with_a_unicode_line_separator_links_to_the_whole_words(tmp_path, capsys):
    words = 'Late days cost 2.\u2028No fee is waived.'
    cfg, _ = _project(tmp_path, ('fee', words, f'R6 "{words}"'), requests=[('R6', words)])
    assert _brief(cfg, capsys) == ['rule.fee: owner R6 (quote: python -m flowguard show rule.fee)']


def test_long_request_name_keeps_the_caveat_and_exact_rule_pointer():
    identifier = 'R' + 'x' * 205
    words = 'Late days cost 2. ' * 14 + 'No fee is waived.'
    source = sources.parse(f'{identifier} "{words}"', strict=True)
    rule = sources.CatalogRule('fee', words, source.text, 1)
    said = sources.Wording(rule, source, request_quote=True, holds=True, unverified=True)
    assert cli._rule_line(said) == ('rule.fee: stored quote; original unverifiable here '
                                   '(quote: python -m flowguard show rule.fee)')


def test_added_sources_share_one_archive_listing(tmp_path, monkeypatch):
    words = 'No fee is waived.'
    cfg, baseline = _project(tmp_path, ('fee', OWNER, f'R5 "{OWNER}"'),
                             ('waiver', words, f'R6 "{words}"'), commit_rules=False, requests=[('R6', words)])
    requests = sources.request_states
    read = []

    def counted(root, identifiers):
        read.append(tuple(identifiers))
        return requests(root, identifiers)

    monkeypatch.setattr(sources, 'request_states', counted)
    assert len(_added(cfg, baseline)) == 2
    assert read == [('R5', 'R6')]


def test_the_brief_judges_only_a_text_equal_to_its_request_words(tmp_path, capsys, monkeypatch):
    """The brief reads no stored request for a text that differs from its source's words (every rule of the four
    projects measured for 8.0): whose words such a text is does not depend on the archive. A text equal to its
    request's words is judged once."""
    cfg, _ = _project(tmp_path, ('late-fee', OWNER, f'R5 "{OWNER}"'), ('window', 'Late fees start later.', f'R5 "{OWNER}"'),
                      ('psp', OPTION, f'R23 picked "{OPTION}"'), ('late-days', DOC, f'doc docs/x.md "{DOC}"'))
    judged = []
    authority = sources.catalog_authority

    def counted(source, *arguments, **options):
        judged.append(source.text)
        return authority(source, *arguments, **options)
    monkeypatch.setattr(sources, 'catalog_authority', counted)
    assert _brief(cfg, capsys) == [f'rule.late-fee: "{OWNER}"', 'rule.window (AI summary): Late fees start later.',
                                   f'rule.psp (AI summary): {OPTION}', f'rule.late-days (AI summary): {DOC}']
    assert judged == [f'R5 "{OWNER}"']
