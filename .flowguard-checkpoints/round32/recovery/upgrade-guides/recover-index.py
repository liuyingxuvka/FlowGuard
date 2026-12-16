"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = '34d37e37fdbc68a98c6e68b10531beb728a97d67'
TREE = '346e50ef7816e32d0aef82cc6e446d4b422583c7'
EDITS = {'flowguard/intent/runtime.py': (False, [(1482, 1484, "            tracking = [active for active in (reach, *self.reaches) if active.entries]\n            if tracking and mon.register_callback(self.tool, mon.events.PY_START, self.start_callback) is not self.start_callback:\n                for active in tracking:\n                    active.edit_error = 'entry observation callback was removed or replaced'\n"), (1507, 1512, "            # The callback is shared. Check it at each boundary and restore it for the next\n            # observer. A surviving observer cannot prove absence during the lost interval.\n            keep = self.instruction_callback if self.reaches else None\n            callback = mon.register_callback(self.tool, mon.events.INSTRUCTION, keep)\n            if callback is not self.instruction_callback:\n                problem = 'handler observation callback was removed or replaced'\n                reach.issues.append(problem)\n                for active in self.reaches:\n                    if active.monitors:\n                        active.issues.append(problem)\n            self.instruction_callback = keep\n")]), 'tests/intent_engine/test_edit_receipt.py': (False, [(162, 168, '')]), 'tests/intent_engine/test_shared_observer.py': (False, [(471, 471, '    # Replacing an interpreter-wide callback must not damage pytest\'s own evidence.\n    script = """import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\nfrom tests.intent_engine.test_shared_observer import _replace_callback, _nested_replacement, _missing_entry_callback\nroot = Path(sys.argv[2])\n_replace_callback(root)\n_nested_replacement(root)\n_missing_entry_callback(root)\n"""\n    sdk = Path(__file__).resolve().parents[2]\n    result = subprocess.run([sys.executable, \'-I\', \'-c\', script, str(sdk), str(tmp_path)],\n                            capture_output=True, text=True, timeout=20)\n    assert result.returncode == 0, result.stdout + result.stderr\n\n\ndef _replace_callback(tmp_path):\n'), (483, 483, "\n\ndef _nested_replacement(tmp_path):\n    select, _, sites = _handler_program()\n    runtime = Runtime(tmp_path, previous={})\n    with HandlerReach(runtime) as outer:\n        outer.bind(select.__code__, sites['select'])\n        with outer.test('before'):\n            assert select('first') == 11\n        if hasattr(sys, 'monitoring'):\n            assert outer.hits[('DéjàVu', 9)] == {'before'}\n        _replace_callback(tmp_path)\n        # Another observer must get real evidence before the damaged outer scope exits.\n        with HandlerReach(runtime) as fresh:\n            fresh.bind(select.__code__, sites['select'])\n            with fresh.test('fresh'):\n                assert select('other') == 13\n        assert not fresh.issues\n        if hasattr(sys, 'monitoring'):\n            assert fresh.hits[('KeyError', 10)] == {'fresh'}\n    assert not outer.hits\n    assert bool(outer.issues) == hasattr(sys, 'monitoring')\n    assert not _HUB.reaches and _HUB.tool is None\n\n\ndef _missing_entry_callback(tmp_path):\n    def target(value):\n        return value\n\n    def bind(reach):\n        code = target.__code__\n        site = code.co_qualname.replace('.<locals>.', '.'), code.co_firstlineno\n        reach.bind_entries(code, code.co_filename, 'example.py', {site: 'site'})\n\n    runtime = Runtime(tmp_path, previous={})\n    mon = getattr(sys, 'monitoring', None)\n\n    def interrupt(observe=True):\n        with HandlerReach(runtime) as reach, reach.test('missing callback'):\n            if observe:\n                bind(reach)\n            if mon is None:\n                assert not reach.active and not reach.entries and not reach.seen\n                return\n            mon.register_callback(_HUB.tool, mon.events.PY_START, None)\n            assert target(42) == 42\n        assert not reach.seen\n        assert ('entry observation callback' in reach.edit_error) == observe\n\n    interrupt()\n    # Restore an enclosing observer even when the exiting scope has no entry bindings.\n    for observe in (True, False):\n        with HandlerReach(runtime) as outer, outer.test('outer'):\n            bind(outer)\n            interrupt(observe)\n            assert not outer.seen\n            with HandlerReach(runtime) as fresh, fresh.test('recovered'):\n                bind(fresh)\n                assert target(43) == 43\n            assert not fresh.edit_error and fresh.seen == ({'site'} if mon else set())\n        assert ('entry observation callback' in outer.edit_error) == bool(mon)\n    assert not _HUB.reaches and _HUB.tool is None\n")])}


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
