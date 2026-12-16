"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = '1005513ed7ac5bd8fb50f266b2f07dd04657362d'
TREE = '8f7fa315ac980f41a6c1040b3f49875d57eb9966'
EDITS = {'flowguard/intent/cli.py': (False, [(709, 709, '    from ..structure.readers.registry import ECMA, language_for\n'), (725, 725, "    # Rules and the anchors they name can share a name. Keep both views of a group consistent.\n    for name in dict.fromkeys(a.name for a in anchors if a.kind == 'sensor' and a.name in references):\n        copies = [a for a in index.named(name, 'sensor') if a.qual and a.source_role == 'production']\n        if (len({a.target for a in copies if a.file.endswith('.py')}) >= 2\n                or len({a.target for a in copies if language_for(a.file) in ECMA}) >= 2):\n            lines.append(f'Input limits for same {name}: comparison does not vary string lengths or nested numbers '\n                         'in recorded inputs. If relevant, test just below, at and above the limit against the rule.')\n"), (1099, 1099, '        if not holds and source.rids and (row := archive.row(source.rids[0])):\n            yield from _request_links(cfg, row, full=False)\n')]), 'tests/intent_engine/test_observed_test_coverage.py': (False, [(299, 299, 'def test_only_asking_for_a_copy_group_explains_which_boundaries_to_supply(tmp_path, capsys):\n    project(tmp_path, {\n        \'names.py\': \'# flowguard: same LABEL ref\\ndef label(data): return len(data["tag"]) <= 8\\n\'\n                    \'# flowguard: same LABEL\\ndef other(data): return len(data["tag"]) <= 8\\n\'\n                    \'# flowguard: same SOLO\\ndef solo(text): return text\\n\'\n                    \'# flowguard: same CROSS\\ndef read(n): return n\\n\'\n                    \'# flowguard: same EXT\\ndef keep(n): return n\\n\',\n        \'other.PY\': \'# flowguard: same EXT\\ndef peer(n): return n\\n\',\n        \'tests/test_names.py\': \'# flowguard: same SOLO\\ndef sample(text): return text\\n\',\n        \'edges.py\': \'# flowguard: same SIZE ref\\ndef apply(n: int) -> bool: return n < 8\\n\'\n                    \'# flowguard: same SIZE\\ndef peer(n: int) -> bool: return n < 8\\n\',\n        \'tests/intent/size.py\': \'from flowguard.intent import rule\\n\'\n                                \'@rule("SIZE", decides="fits", fields={"n": int}, anchor="SIZE", source="assumed: test")\\n\'\n                                \'def SIZE(n): return n < 8\\n\'\n                                \'@rule("FITS", decides="capacity", fields={"n": int}, anchor="SIZE", source="assumed: test")\\n\'\n                                \'def FITS(n): return n < 8\\n\',\n        \'client/app.ts\': \'// flowguard: same VIEW ref\\nexport function view(s: string) { return s.length < 8; }\\n\'\n                         \'// flowguard: same CROSS\\nexport function read(n: number) { return n; }\\n\',\n        \'export/app.js\': \'// flowguard: same VIEW\\nexport function copy(s) { return s.length < 8; }\\n\',\n    })\n    for name in (\'LABEL\', \'VIEW\', \'SIZE\', \'FITS\', \'SOLO\', \'CROSS\', \'EXT\', \'names.py:label\'):\n        assert main([\'show\', name], cwd=tmp_path) == 0\n        output = capsys.readouterr().out\n        notice = \'comparison does not vary string lengths or nested numbers\'\n        if name in (\'SIZE\', \'FITS\'):\n            assert f\'RULE {name}:\' in output and f\'same SIZE: {notice}\' in output, output\n        if name in (\'LABEL\', \'VIEW\', \'SIZE\', \'FITS\'):\n            assert output.count(notice) == 1 and \'below, at and above\' in output, output\n            line, = [row for row in output.splitlines() if notice in row]\n            group = \'SIZE\' if name == \'FITS\' else name\n            assert line.startswith(f\'Input limits for same {group}: \'), line\n        else:\n            assert notice not in output, output\n\n\n'), (320, 320, "    assert not any('comparison does not vary string lengths or nested numbers' in line for line in saved)\n")]), 'tests/intent_engine/test_rule_pointers.py': (False, [(247, 247, "    assert 'R1 is superseded by R2 -> review replacements and their scope' in shown, shown\n"), (250, 250, "    store_request(root, b'Apply a different change.', identifier='R3', supersedes=['R1'])\n    for query in ('app.py', 'available', 'app.py:available'):\n        shown = _show(root, capsys, query)\n        assert shown.count('R1 is superseded by R2, R3 -> review replacements and their scope') == 1, shown\n        assert 'Apply the new rule.' not in shown and 'Apply a different change.' not in shown, shown\n")]), 'tests/intent_engine/test_vitest_adapter.py': (False, [(2513, 2514, "    # An observed method may appear in the recorder diagnostics even when its result stayed the same.\n    from flowguard.intent.config import load_config\n    run = report_slot(load_config(root), 'vitest:.')\n    assert run and run['run'] == 'vitest'\n    assert 'service.double' not in json.dumps(run['lines']), run['lines']\n    slowest, = [line for line in shown.splitlines() if line.startswith('slowest observations: ')]\n    assert slowest == 'slowest observations: ' + ', '.join(\n        f'{site} {seconds:.3f} s' for site, seconds in run['timing']['observations'])\n    findings = '\\n'.join(line for line in shown.splitlines() if line != slowest)\n    assert 'service.double' not in changed + not_compared and 'service.double' not in findings, shown\n")])}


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
