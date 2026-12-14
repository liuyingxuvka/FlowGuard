"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = 'a7e04f3091e07701a1d935a7f5ba855e6aa48d20'
TREE = 'b33759efa7634386495341081a0846439c586155'
EDITS = {'flowguard/intent/flow.py': (False, [(270, 270, 'def _raised(event):\n    """Only a captured exception can be compared with a declared refusal."""\n    error = event.error\n    if type(error) is _Opaque:\n        raise Unverified(error.reason)\n    if error is None and event.phase != \'raise\':\n        return None\n    if not isinstance(error, BaseException):\n        raise Unverified(\'exception reading unavailable\')\n    return Raised(error)\n\n\n'), (281, 282, "        elif head == 'error': value = _raised(event)\n"), (461, 462, "    actual = _raised(event) if event.phase == 'raise' else event.result\n")]), 'tests/intent_engine/test_flow_request_bytes.py': (False, [(199, 199, "def test_historical_refusal_without_the_error_value_is_not_a_different_exception(tmp_path):\n    from dataclasses import replace\n    from flowguard.intent import config, debug\n    from flowguard.intent.flow import relation_observations\n    from flowguard.intent.plugin import observation_payload\n\n    native, case, index, model, rule, _, _ = scenario(tmp_path)\n    directory = tmp_path / 'exists'\n    directory.mkdir()\n    with Capture(tmp_path, index, 'one') as captured:\n        case.request_case(str(directory), True, 'changed words')\n    events = captured.events\n    raised, = [e for e in events if e.anchor == 'RECORD_WRITE' and e.phase == 'raise']\n    assert isinstance(raised.error, native.MapError)\n    live = runtime_check(model, events, index)\n    assert live['checked_relations'] == 1 and live['red'] == [], live\n    saved = observation_payload([vars(event) for event in events])\n    cfg = config.load_config(tmp_path)\n    shown = debug.show_observation(cfg, model.id, index, saved, model=model)\n    assert shown['status'] == 'grey' and not shown['check']['red'], shown\n    assert any('historical value was not recorded' in line and 'MapError' in line for line in shown['lines'])\n    projection = relation_observations(model, debug._events(saved), index, rule.id)\n    assert projection['status'] == 'grey' and not projection['observations'], projection\n    for missing in (None, 'MapError'):\n        incomplete = [replace(e, error=missing) if e is raised else e for e in events]\n        reading = runtime_check(model, incomplete, index)\n        assert reading['verdict'] == 'grey' and any('exception reading unavailable' in r for r in reading['grey'])\n\n    class UnexpectedError(Exception):\n        def __bool__(self):\n            raise AssertionError('observing an exception must not run its truth test')\n\n    unexpected = [replace(e, error=UnexpectedError()) if e is raised else e for e in events]\n    mismatch = debug.show_observation(cfg, model.id, index, unexpected, model=model)\n    assert mismatch['status'] == 'red' and any('actual raised UnexpectedError' in line for line in mismatch['lines'])\n\n\n")])}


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
