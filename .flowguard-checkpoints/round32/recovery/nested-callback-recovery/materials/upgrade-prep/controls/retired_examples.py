"""Draft release controls. No imports or execution. These mappings are additional project contents."""

LANGUAGES = ('C, C++ and C# support was removed in 8.0 -> keep the agreement in a supported language, '
             'or stay on FlowGuard 7.x for that project')
ROUTES = 'exercise the intended routes in tests and check the observed Flow'
RULE_OPTIONS = {
    'overrides': 'write the agreed exception in the predicates so overlapping rules agree',
    'supersedes': 'keep the rule ID and its homes, update its source, and use row(retired=...) for a retired case',
    'total': 'exercise the required cases in an ordinary test',
    'uses': 'declare the lower reading with a Flow Node and Relation, or cover it with an ordinary test',
    'confirmed': 'cite the recorded owner words, choice or authorized document directly',
}
# Diagnostic fragments from the candidate's source, not claimed to be the emitted CLI lines.
REPLACEMENTS = {
    'states': 'states() was removed in 8.0 -> write an ordinary test, or a rule with rows',
    **{key: f'rule(..., {key}=...) was removed in 8.0 -> {value}' for key, value in RULE_OPTIONS.items()},
    'check_lines': ('unknown key check_lines was removed in 8.0 -> remove the key, rerun the check, '
                    'then use python -m flowguard show --last --full to see all findings'),
    'flow_paths': f'flowguard.intent.flow_paths was removed in 8.0 -> {ROUTES}',
    'static_check': f'flowguard.intent.flow.static_check was removed in 8.0 -> {ROUTES}',
    'static_arg': f'check_flow(static=...) was removed in 8.0 -> {ROUTES}',
    'workflow': ('AGENTS.md still uses the FlowGuard 0.70 workflow. Run python -m flowguard init '
                 'with FlowGuard 7.x and review the changes before upgrading to 8.0.'),
    'ledger_5': 'run python -m flowguard ledger check with FlowGuard 7.x and review the split before upgrading',
    'deep': 'check --deep was removed in 8.0 -> check --all runs every check that remains',
    'pytest_deep': '--flowguard-deep was removed in 8.0 -> python -m flowguard check --all',
    'c': LANGUAGES, 'cpp': LANGUAGES, 'cs': LANGUAGES, 'known_site': LANGUAGES, 'anchor_site': LANGUAGES,
}
EXTRA_COMMANDS = {
    'workflow': ('flowguard', 'init'),
    'ledger_5': ('flowguard', 'ledger', 'check'),
    'deep': ('flowguard', 'check', '--deep'),
    'pytest_deep': ('pytest', '-q', '-p', 'flowguard.intent.plugin', '--flowguard-deep'),
}

SDK = {
    'states': """from flowguard.intent import states
states('loans:Loan.status', ['open'], source='assumed: loans begin open')
""",
    'overrides': """from flowguard.intent import rule
@rule('SHORT', decides='term', fields={'days': int}, source='assumed: short loans')
def SHORT(days): return days < 3
@rule('NORMAL', decides='term', fields={'days': int}, source='rule.period', overrides=('SHORT',))
def NORMAL(days): return days <= 3
""",
    'supersedes': """from flowguard.intent import rule
@rule('OLD', decides='duration', fields={'days': int}, source='assumed: former term')
def OLD(days): return days < 3
@rule('NEW', decides='duration', fields={'days': int}, source='rule.period', supersedes=('OLD',))
def NEW(days): return days <= 3
""",
    'uses': """from flowguard.intent import rule
@rule('RENEW', decides='renewal', source='assumed: renew eligible loans', fields={'eligibility': bool}, uses=('WINDOW',))
def RENEW(eligibility): return eligibility
""",
    'total': """from flowguard.intent import rule
@rule('LIMIT', decides='limit', fields={'days': int}, source='rule.period', total=True)
def LIMIT(days): return days <= 3
""",
    'confirmed': """from flowguard.intent import rule
@rule('MAXIMUM', decides='maximum', fields={'days': int}, source='rule.period', confirmed='R1')
def MAXIMUM(days): return days <= 3
""",
    'flow_paths': 'from flowguard.intent.flow_paths import analyze_paths\n',
    'static_check': 'from flowguard.intent.flow import static_check\n',
    'static_arg': """from pathlib import Path
from flowguard.intent.anchors import collect_sources
from flowguard.intent.flow import Flow, Node, check_flow
index = collect_sources(Path(__file__).resolve().parents[2], [('loans.py', 'loans')])
plan = Flow('REQUEST', 'rule.period', (Node('WINDOW'),), ())
check_flow(plan, index, static=None)
""",
    'anchor_site': """from flowguard.intent import rule
@rule('NATIVE', decides='native', source='rule.period', fields={'days': int}, anchor='old.c:permitted')
def NATIVE(days): return days <= 3
""",
}
C_SOURCE = 'int permitted(int days) { return days <= 3; }\n'


def retired_inputs(base, *names):
    """One or more overlays on the same valid project, each obsolete declaration in its own file."""
    files = dict(base)
    for name in names:
        if name not in REPLACEMENTS:
            raise ValueError(name)
        if name in SDK:
            files[f'tests/intent/old_{name}.py'] = SDK[name]
        if name == 'states':
            files['loans.py'] += "\n\nclass Loan:\n    def __init__(self):\n        self.status = 'open'\n"
        if name == 'check_lines':
            files['pyproject.toml'] = files['pyproject.toml'].replace('[tool.flowguard]\n',
                                                                      '[tool.flowguard]\ncheck_lines = 20\n')
        if name == 'workflow':
            files['AGENTS.md'] += '\nUse FlowGuard **0.70.14**\n'
        if name == 'ledger_5':
            files['service.js'] = ('export const service = { load: () => { try { work(); } '
                                   'catch (error) { return 0; } } };\n')
            files['.flowguard/ledger.toml'] += """
["service.js:<module>:any"]
count = 1
reason = "The caller displays a blank when the service cannot fetch the receipt."
rule = { file = "policy.md", text = "Missing receipts display as blank." }
"""
        if name == 'c':
            files['policy.c'] = '// flowguard: same LIMIT_C\n' + C_SOURCE
        if name == 'cpp':
            files['duration.cpp'] = '// flowguard: same LIMIT_CPP\nint allow(int days) { return days <= 3; }\n'
        if name == 'cs':
            files['Period.cs'] = ('class Period {\n    // flowguard: same LIMIT_CS\n'
                                  '    public bool Allow(int days) { return days <= 3; }\n}\n')
        if name in ('known_site', 'anchor_site'):
            files['old.c'] = C_SOURCE
        if name == 'known_site':
            files['.flowguard/known.toml'] += """
[known.native]
sites = ["old.c:permitted"]
why = "The desktop client also decides whether to allow a loan."
act = "ask"
ask = "Should the desktop client count holidays?"
"""
    return files
