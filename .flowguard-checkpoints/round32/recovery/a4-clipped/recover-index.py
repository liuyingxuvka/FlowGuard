"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = 'b811d9f311a857b337a9f2aff29516f14c1143c2'
TREE = 'e738c103f2bd10cb441103c63fbf1465f538a3a2'
EDITS = {'.agents/skills/flowguard/SKILL.md': (False, [(46, 47, 'For cut output, `+N more` or details, use `python -m flowguard show --last`. Explain changes and who decides.\n')]), '.agents/skills/flowguard/agents/openai.yaml': (False, [(8, 9, '    ordinary tests and read the FlowGuard block. If output was cut, check\n    `python -m flowguard show --last`. A red line means your change broke a\n')]), '.agents/skills/flowguard/reference.md': (False, [(344, 344, 'If output was cut, use `python -m flowguard show --last`. Confirm it describes this run. An older\nresult cannot tell you how an interrupted or unrecorded run ended.\n\n')]), 'AGENTS.md': (False, [(8, 9, "2. Run the project's tests. FlowGuard prints last; when the output was cut, read it with `python -m flowguard show --last`. `python -m flowguard show NAME` explains any name.\n"), (11, 12, "5. `changed` means a function with an agreement (a `flowguard: same NAME` mark or a rule's home) returned a different result for the input shown. Fix it or explain the intended change. `impact`, `not compared` and `not checked in this run` do not fail tests. Before handing over, test or inspect each agreement or ledger file the last two kinds name: nothing verified it.\n")]), 'flowguard/intent/cli.py': (False, [(57, 58, "2. Run the project's tests. FlowGuard prints last; when the output was cut, read it with `python -m flowguard show --last`. `python -m flowguard show NAME` explains any name.\n"), (60, 61, "5. `changed` means a function with an agreement (a `flowguard: same NAME` mark or a rule's home) returned a different result for the input shown. Fix it or explain the intended change. `impact`, `not compared` and `not checked in this run` do not fail tests. Before handing over, test or inspect each agreement or ledger file the last two kinds name: nothing verified it.\n")]), 'tests/intent_engine/test_init_rules_block.py': (False, [(89, 89, '    assert len(result.encode()) <= 2042\n'), (104, 106, '                        "test or inspect each agreement or ledger file the last two kinds name: nothing verified it."), rules[4]\n'), (107, 109, '    # A clipped console can hide the entire block after a completed run.\n    assert rules[1] == ("2. Run the project\'s tests. FlowGuard prints last; when the output was cut, "\n                        "read it with `python -m flowguard show --last`. "\n')]), 'tests/intent_engine/test_last_run.py': (False, [(938, 938, "\n\ndef test_recover_a_hidden_verdict_using_only_the_installed_project_instruction(tmp_path, capsys):\n    from tests.intent_engine.test_default_runtime_signals import _project, _run\n\n    policy = _project(tmp_path, '''\n        # flowguard: same WINDOW ref\n        def quote(days: int) -> bool:\n            return days <= 3\n        # flowguard: same WINDOW\n        def export(days: int) -> bool:\n            return days <= 3\n    ''', '''\n        from policy import quote, export\n        def test_boundary():\n            assert not quote(4) and export(1)\n    ''')\n    assert cli.init(load_config(tmp_path)) == 0\n    instruction = next(line for line in (tmp_path / 'AGENTS.md').read_text(encoding='utf-8').splitlines()\n                       if line.startswith('2. '))\n    start, boundary = policy.read_text(encoding='utf-8').rsplit('<= 3', 1)\n    policy.write_text(start + '<= 4' + boundary, encoding='utf-8')\n    run = _run(tmp_path)\n    assert run.returncode == 1 and 'red: same WINDOW' in run.stdout, run.stdout + run.stderr\n    title = _cli_fixture.block(run)[0]\n    visible = run.stdout.splitlines()[0]\n    assert title not in visible and 'red: same WINDOW' not in visible\n    command = re.search(r'when the output was cut, read it with `python -m flowguard ([^`]+)`', instruction)\n    assert command, instruction\n    capsys.readouterr()\n    assert _cli_fixture.main(command[1].split(), cwd=tmp_path) == 0\n    shown = capsys.readouterr().out\n    assert title in shown.splitlines(), shown\n    assert 'red: same WINDOW' in shown and 'days=4' in shown, shown\n")]), 'tests/intent_engine/test_session_brief.py': (False, [(868, 869, "        'python -m flowguard init rewrites it; rule 1 differs, rule 2 differs, rule 3 differs, rule 4 differs, rule 5 differs, rule 6 differs, rule 7 differs; '\n"), (1318, 1319, "                           'python -m flowguard init rewrites it; rule 1 differs, rule 2 differs, rule 3 differs, rule 4 differs, rule 5 differs, '\n"), (1324, 1325, "                           f'{VERSION} writes: python -m flowguard init rewrites them; rule 1 differs, rule 2 differs, rule 3 differs, rule 4 differs, '\n"), (1355, 1356, "        'python -m flowguard init rewrites it; rule 1 differs, rule 2 differs, rule 3 differs, rule 4 differs, rule 5 differs, '\n")]), 'tests/test_public_docs.py': (False, [(117, 117, "    assert 'cut output' in text and 'python -m flowguard show --last' in text\n    assert 'cut' in prompt and 'python -m flowguard show --last' in prompt\n")])}


def git(*args, data=None):
    return subprocess.check_output(['git', *args], input=data, env=env)


with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
    git('read-tree', BASE)
    for path, (create, parts) in EDITS.items():
        lines = [] if create else git('show', BASE + ':' + path).decode('utf-8').splitlines(keepends=True)
        for start, end, replacement in reversed(parts):
            lines[start:end] = [replacement]
        blob = git('hash-object', '-w', '--stdin', data=''.join(lines).encode('utf-8')).decode().strip()
        git('update-index', '--add', '--cacheinfo', '100644', blob, path)
    got = git('write-tree').decode().strip()
    if got != TREE:
        raise SystemExit('Tree mismatch')
    print(got)
