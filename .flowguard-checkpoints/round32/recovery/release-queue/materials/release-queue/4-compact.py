"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = 'f31d6a14f8223a1a2e224ac6e3365d3300ee521c'
TREE = 'c83b03b470477911cca16e1a035714dfc138dd35'
EDITS = {'flowguard/intent/cli.py': (False, [(239, 246, '        changed = sorted({number for numbers in stale.values() for number in numbers})\n        plural = len(stale) > 1\n        subject = \' and \'.join(stale) + (\' hold FlowGuard rules blocks\' if plural else \' holds a FlowGuard rules block\')\n        verb = \'differ\' if plural else \'differs\'\n        rewrite = \'python -m flowguard init rewrites \' + (\'them\' if plural else \'it\')\n        if len(changed) > 1:\n            detail = f\'({version}, rules {",".join(map(str, changed))}): {rewrite}\'\n        else:\n            detail = f\'from the one FlowGuard {version} writes: {rewrite}\'\n            if changed:\n                detail += f\'; rule {changed[0]} differs\'\n        instructions.append((f\'{subject} that {verb} {detail}\',\n                             \'; \'.join(f\'python -m flowguard show {file}\' for file in stale)))\n')]), 'tests/intent_engine/test_session_brief.py': (False, [(850, 850, "def test_brief_lists_only_the_numbers_that_differ_and_keeps_the_full_preview(tmp_path, capsys):\n    root, cfg = project(tmp_path, rules=0)\n    agents = root / 'AGENTS.md'\n    original = cli.PROJECT_RULES\n    altered = original.replace('2. ', '2. Extra. ', 1).replace('6. ', '6. Extra. ', 1)\n    agents.write_text(altered, encoding='utf-8')\n    assert cli.screen(cfg) == 0\n    lines = capsys.readouterr().out.splitlines()\n    assert lines[-1] == (\n        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 2,6): '\n        'python -m flowguard init rewrites it')\n    assert cli.main(['--root', str(root), 'show', 'AGENTS.md']) == 0\n    preview = capsys.readouterr().out.splitlines()\n    assert [line for line in preview if line.startswith('rule ')] == ['rule 2 differs', 'rule 6 differs']\n    assert agents.read_text(encoding='utf-8') == altered\n    agents.write_text(original.replace('6. ', '6. Extra. ', 1), encoding='utf-8')\n    assert cli.screen(cfg) == 0\n    assert capsys.readouterr().out.splitlines()[-1] == (\n        f'AGENTS.md holds a FlowGuard rules block that differs from the one FlowGuard {VERSION} writes: '\n        'python -m flowguard init rewrites it; rule 6 differs')\n\n\n"), (868, 870, "        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '\n        'python -m flowguard init rewrites it; '\n"), (1318, 1321, "    assert brief()[1:] == [f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '\n                           'python -m flowguard init rewrites it']\n"), (1324, 1327, "    assert brief()[1:] == [f'AGENTS.md and CLAUDE.md hold FlowGuard rules blocks that differ ({VERSION}, rules 1,2,3,4,5,6,7): '\n                           'python -m flowguard init rewrites them']\n"), (1355, 1358, "        f'CLAUDE.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '\n        'python -m flowguard init rewrites it']\n"), (1420, 1423, "        f'AGENTS.md holds a FlowGuard rules block that differs ({VERSION}, rules 1,2,3,4,5,6,7): '\n        'python -m flowguard init rewrites it',\n")]), 'tests/intent_engine/test_yardstick.py': (False, [(66, 67, "    assert lines[-1] == (\n        f'AGENTS.md holds a FlowGuard rules block that differs ({brief.VERSION}, rules 1,2,3,4,5,6,7): '\n        'python -m flowguard init rewrites it'), lines\n")])}


def git(*args, data=None):
    return subprocess.check_output(['git', *args], input=data, env=env)


with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
    git('read-tree', BASE)
    for path, (create, parts) in EDITS.items():
        if parts is None:
            git('update-index', '--force-remove', '--', path)
            continue
        lines = [] if create else git('show', BASE + ':' + path).decode('utf-8').splitlines(keepends=True)
        for start, end, replacement in reversed(parts):
            lines[start:end] = [replacement]
        blob = git('hash-object', '-w', '--stdin', data=''.join(lines).encode('utf-8')).decode().strip()
        git('update-index', '--add', '--cacheinfo', '100644', blob, path)
    got = git('write-tree').decode().strip()
    if got != TREE:
        raise SystemExit('Tree mismatch')
    print(got)
