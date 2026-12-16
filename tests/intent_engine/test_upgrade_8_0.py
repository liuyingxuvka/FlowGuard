"""One synthetic project for the 7.0/8.0 upgrade note and subsequent 8.x readers."""

REQUEST = b'Keep receipts.\r\nLoans last at most three days.\r\n'
# Frozen bytes from the joint project. Exercise the reader independently of future writers.
REQUEST_JSON = (
    b'{"bytes": 48, "id": "R1", "kind": "request", "received": "2026-12-16T01:31:08.525220+00:00", '
    b'"sha256": "db7f71e4c0a9b55452a88549e225b85b233dc998003246bbd32eb55d17edc4ab"}\n'
)
OWNER_REGION = """<!-- flowguard:owner-start -->
FlowGuard writes this list from .flowguard/rules.toml: change a rule there, not here. Each line is an AI summary of the quoted words; a quote marked owner is the owner's own words, one marked doc comes from that document.
- Retain receipts. (rule.records; owner R1: "Keep receipts.")
<!-- flowguard:owner-end -->
"""


def upgrade_inputs(*, every_task=True, pointer=True, region=True):
    """Save REQUEST as R1 once in an empty test project before committing these files."""
    return {
        '.gitignore': '.flowguard/cache/\n__pycache__/\n.pytest_cache/\n',
        'pyproject.toml': '[tool.flowguard]\nscreen_lines = 30\n[tool.pytest.ini_options]\npythonpath = ["."]\n',
        '.flowguard/rules.toml': """[rule.period]
text = "Allow up to three days."
source = 'R1 "Loans last at most three days."'

[rule.records]
text = "Retain receipts."
source = 'R1 "Keep receipts."'
""" + ('every_task = true\n' if every_task else ''),
        '.flowguard/known.toml': """[known.holidays]
sites = ["loans.py:allowed"]
why = "Holidays count as ordinary days."
act = "ask"
ask = "Should holidays count?"
""",
        '.flowguard/ledger.toml': """["loans.py:receipt:KeyError"]
count = 1
reason = "Return None for a missing receipt so the caller can display a blank."
rule = { file = "policy.md", text = "Missing receipts display as blank." }
""",
        'policy.md': ('Missing receipts display as blank.\n\n<!-- flowguard: about loans.py:allowed -->\n'
                      'Loans last at most three days.\n'),
        'AGENTS.md': '# Team\n\n' + (OWNER_REGION if region else ''),
        'CLAUDE.md': '@AGENTS.md\n<!-- flowguard:start -->\nOld instructions.\n<!-- flowguard:end -->\nLocal note.\n',
        'loans.py': ('# flowguard: rule period\n' if pointer else '') + """# flowguard: same WINDOW(days: int) -> ok: bool
def allowed(days: int) -> bool:
    return days < 4


def receipt(items, key):
    try:
        return items[key]
    except KeyError:
        return None
""",
        'tests/intent/period.py': """from flowguard.intent import rule, row

@rule('WINDOW', decides='eligibility', fields={'days': int}, source='rule.period', anchor='WINDOW')
def WINDOW(days):
    return days <= 3

WINDOW.rows(row(days=3, expect=True, why='last day'), row(days=4, expect=False, why='too late'))
""",
        'tests/test_loans.py': """from loans import allowed, receipt

def test_loan():
    assert allowed(3) and not allowed(4)
    assert receipt({}, 'missing') is None
""",
        'tests/test_flowguard_intent.py': '''"""Fail when declared FlowGuard intent was not collected."""
def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel
    sentinel(request.config)
''',
    }


def test_8_0_saved_inputs_parse_identically(tmp_path, capsys):
    from flowguard.intent import cache, cli, docs, ledger, loader, sources
    from flowguard.intent.config import load_config
    from flowguard.map.requests import read_request_bytes
    from tests.intent_engine._cli_fixture import main
    from tests.intent_engine.test_catalog import _commit

    files = upgrade_inputs()
    archive = tmp_path / '.flowguard' / 'requests'
    archive.mkdir(parents=True)
    (archive / '.gitattributes').write_bytes(b'*.md -text\n*.json -text\n')
    (archive / 'R1.md').write_bytes(REQUEST)
    (archive / 'R1.json').write_bytes(REQUEST_JSON)
    _commit(tmp_path, files)
    cfg = load_config(tmp_path)
    assert cfg.screen_lines == 30
    held = sources.catalog(cfg)
    assert held.issues == []
    assert [(r.id, r.text, r.source, r.every_task) for r in held.rules.values()] == [
        ('period', 'Allow up to three days.', 'R1 "Loans last at most three days."', False),
        ('records', 'Retain receipts.', 'R1 "Keep receipts."', True),
    ]
    question, = held.known.values()
    assert (question.id, question.sites, question.act, question.ask) == (
        'holidays', ('loans.py:allowed',), 'ask', 'Should holidays count?')
    assert question.why == 'Holidays count as ordinary days.'
    entries, red, malformed, sections = ledger.parse((tmp_path / '.flowguard/ledger.toml').read_text(encoding='utf-8'))
    assert (red, malformed, sections) == ([], set(), [])
    entry, = entries.values()
    assert (entry.key, entry.count, entry.rule) == (
        'loans.py:receipt:KeyError', 1, ('policy.md', 'Missing receipts display as blank.'))
    assert entry.reason == 'Return None for a missing receipt so the caller can display a blank.'
    assert docs.markers((tmp_path / 'policy.md').read_text(encoding='utf-8')) == [
        ('loans.py:allowed', 3, 'Loans last at most three days.')]
    assert docs.owner_region(cfg) == (OWNER_REGION, 1)
    given = docs.read_owner_region((tmp_path / 'AGENTS.md').read_text(encoding='utf-8'))
    assert docs.owner_instruction(cfg, held.rules.values(), given) == (None, {'records'})
    model = loader.load(cfg)
    assert not model.errors
    decision, = model.rules.values()
    assert (decision.id, decision.source, [home.target for home in decision.homes]) == (
        'WINDOW', 'rule.period', ['loans:allowed'])
    assert decision.decides == 'eligibility' and decision.fields == {'days': int}
    assert all(type(row.expect) is bool for row in decision.live_rows)
    assert [(row.inputs, row.expect, row.why) for row in decision.live_rows] == [
        ({'days': 3}, True, 'last day'), ({'days': 4}, False, 'too late')]

    for args in (['check', '--static'], ['check']):
        assert main(args, cwd=tmp_path) == 0
        assert '0 red' in capsys.readouterr().out
    saved = cache.read(cfg)
    assert saved['tests']['tests/test_loans.py::test_loan']['outcome'] == 'passed'
    assert saved['collection']['declared'] == 3
    checked = saved['results']['WINDOW']['items']
    assert sorted(item['kind'] for item in checked.values()) == ['cells', 'rows', 'rules']
    assert cli.main(['--root', str(tmp_path), 'show', 'loans.py:allowed']) == 0
    lookup = capsys.readouterr().out
    assert 'rule.period governs this: owner R1: "Loans last at most three days."' in lookup
    assert 'known.holidays: open question for the owner: Should holidays count?' in lookup
    for name in ('period', 'rule.period'):
        assert cli.main(['--root', str(tmp_path), 'show', name]) == 0
        assert 'site loans.py:allowed' in capsys.readouterr().out
    assert cli.main(['--root', str(tmp_path), 'init']) == 0
    assert (tmp_path / 'AGENTS.md').read_text(encoding='utf-8').startswith('# Team\n')
    sentinel = 'tests/test_flowguard_intent.py'
    assert (tmp_path / sentinel).read_text(encoding='utf-8') == files[sentinel]
    assert (tmp_path / 'AGENTS.md').read_text(encoding='utf-8').count(OWNER_REGION) == 1
    assert (tmp_path / 'CLAUDE.md').read_text(encoding='utf-8') == '@AGENTS.md\n' + cli.PROJECT_RULES + 'Local note.\n'
    assert read_request_bytes(tmp_path, 'R1') == REQUEST
    assert (archive / 'R1.json').read_bytes() == REQUEST_JSON
