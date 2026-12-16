"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = 'e674ac67b11da875ef1141393b3ace13e110fa80'
TREE = 'd1e53fc9c147820370089fec9c430385be5581ff'
EDITS = {'.flowguard/rules.toml': (False, [(20, 20, 'every_task = true\n'), (104, 104, 'every_task = true\n'), (114, 114, '\n[rule.no-timing]\ntext = "Do not time FlowGuard runs."\nsource = \'R20261209-99a2 "完全别计时了"\'\nevery_task = true\n\n[rule.keep-main]\ntext = "The goal is to keep only the main branch: merge what belongs there and remove branches no longer needed."\nsource = \'R110 "我们最终的目标是只留一下主分支一直"\'\nevery_task = true\n')]), 'AGENTS.md': (False, [(5, 5, '<!-- flowguard:owner-start -->\nFlowGuard writes this list from .flowguard/rules.toml: change a rule there, not here. Each line is an AI summary of the quoted words; a quote marked owner is the owner\'s own words, one marked doc comes from that document.\n- Communicate with the owner in Chinese. (rule.chinese-conversation; owner R58: "你用中文跟我交流，怎么刚才又给我写了一大堆英文？")\n- Explain things to the owner in plain everyday Chinese they understand: short sentences, what was done, what comes next and what it means for them, without internal ids, file names, code terms or English jargon unless the owner asks for them. (rule.plain-words; owner R20261208-bc24: "能不能用我听得懂的话说？")\n- Do not time FlowGuard runs. (rule.no-timing; owner R20261209-99a2: "完全别计时了")\n- The goal is to keep only the main branch: merge what belongs there and remove branches no longer needed. (rule.keep-main; owner R110: "我们最终的目标是只留一下主分支一直")\n<!-- flowguard:owner-end -->\n'), (35, 37, '')]), 'flowguard/intent/plugin.py': (False, [(3238, 3238, '# flowguard: rule session-finish-error\n')]), 'flowguard/intent/signals.py': (False, [(571, 571, '# flowguard: rule standing-backlog\n'), (634, 634, '# flowguard: rule standing-backlog\n')]), 'tests/intent_engine/test_catalog.py': (False, [(2037, 2038, "                                                        'release-7-1-without-asking', 'narrow-but-irreplaceable',\n                                                        'no-timing', 'keep-main']\n"), (2042, 2043, "        'R20261208-bc24', 'R20261208-7736', 'R20261208-50cc', 'R20261209-99a2', 'R110',\n"), (2044, 2044, "    universal = [rule for rule in found.rules.values() if rule.every_task]\n    assert [rule.id for rule in universal] == ['chinese-conversation', 'plain-words', 'no-timing', 'keep-main']\n    for rule in universal:\n        source = sources.parse(rule.source, strict=True)\n        request, = source.rids\n        assert source.quote and source.quote.encode('utf-8') in (root / '.flowguard/requests' / f'{request}.md').read_bytes()\n"), (2057, 2058, "    assert lines[0] == 'FlowGuard rules: 30 in .flowguard/rules.toml, 0 known in .flowguard/known.toml, 0 input problems'\n"), (2059, 2061, "    assert sum(line.startswith('rule.') for line in lines) == 30\n    assert sum('(quote found in R' in line for line in lines) == 26\n"), (2065, 2065, "\n    # These are navigation links. The test names alone do not show which assertions ran.\n    sections = {}\n    for line in lines[1:]:\n        if line.startswith('rule.'):\n            section = sections[line[5:-1]] = []\n        elif sections:\n            section.append(line.strip())\n    assert [key for key, rows in sections.items() if 'scope: every task' in rows] == [r.id for r in universal]\n    assert 'site flowguard/intent/plugin.py:finish_verified' in sections['session-finish-error']\n    assert ('test link tests/intent_engine/test_session_finish.py::'\n            'test_flowguard_s_own_error_at_session_finish_is_one_red_line_after_pytests_summary (name only)'\n            in sections['session-finish-error'])\n    backlog = sections['standing-backlog']\n    for name in ('standing_backlog', '_standing_line'):\n        assert f'site flowguard/intent/signals.py:{name}' in backlog\n    for name in ('fresh_and_warm_checks_count_the_same_standing_backlog',\n                 'a_new_red_and_standing_backlog_share_the_same_run',\n                 'backlog_stays_absent_in_a_clean_project_and_when_no_ledger_is_installed',\n                 'vitest_keeps_one_standing_backlog_when_its_static_test_runs_or_is_filtered'):\n        assert f'test link tests/intent_engine/test_standing_backlog.py::test_{name} (name only)' in backlog\n")]), 'tests/intent_engine/test_session_finish.py': (False, [(289, 289, '# flowguard: rule session-finish-error\n')]), 'tests/intent_engine/test_standing_backlog.py': (False, [(105, 105, '# flowguard: rule standing-backlog\n'), (119, 119, '# flowguard: rule standing-backlog\n'), (164, 164, '# flowguard: rule standing-backlog\n'), (447, 447, '# flowguard: rule standing-backlog\n')])}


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
