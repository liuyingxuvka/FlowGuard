"""Launch the ordinary CLI outside the SDK's active pytest session.

Only this test launcher starts a child. The product still has one top-level
pytest path; its actual arguments are observed without replacing its result.
"""
from pathlib import Path
import json
import re
import subprocess
import sys
import uuid


SOURCE = str(Path(__file__).resolve().parents[2])
_OBSERVED = None


def display_text(result):
    """Decode the supported escaped display only at a human-text assertion."""
    text = result if isinstance(result, str) else result.stdout + result.stderr
    return re.sub(r'\\u([0-9a-fA-F]{4})', lambda match: chr(int(match.group(1), 16)), text)


_BOOT = r'''
import json, sys
source, marker, before, *arguments = sys.argv[1:]
sys.path.insert(0, source)
sys.argv = ['flowguard', *arguments]
from flowguard.intent import cli
_original = cli._run_check_pytest
def _observed(command, *args, **kwargs):
    sys.__stderr__.write(marker + json.dumps(list(command), ensure_ascii=False) + '\n')
    sys.__stderr__.flush()
    return _original(command, *args, **kwargs)
cli._run_check_pytest = _observed
if before:
    exec(before, globals())
raise SystemExit(cli.main())
'''


def calls(monkeypatch):
    """Return only pytest invocations actually reached after this call."""
    observed = []
    monkeypatch.setattr(sys.modules[__name__], '_OBSERVED', observed)
    return observed


def main(argv, *, cwd=None, before_main='', timeout=120):
    marker = 'FLOWGUARD_TEST_PYTEST_' + uuid.uuid4().hex + ':'
    result = subprocess.run([sys.executable, '-c', _BOOT, SOURCE, marker, before_main, *map(str, argv)],
                            cwd=cwd, capture_output=True, text=True, timeout=timeout)
    segments = result.stderr.split(marker)
    stderr = segments[0]
    decoder = json.JSONDecoder()
    for segment in segments[1:]:
        command, offset = decoder.raw_decode(segment)
        assert isinstance(command, list) and all(isinstance(part, str) for part in command), 'invalid actual pytest arguments'
        assert segment[offset:offset + 1] == '\n', 'incomplete pytest observation'
        if _OBSERVED is not None:
            _OBSERVED.append(command)
        stderr += segment[offset + 1:]
    sys.stdout.write(result.stdout)
    sys.stderr.write(stderr)
    return result.returncode


def check(cfg, *, everything=False, base=None, before_main='', timeout=120):
    arguments = ['--root', str(cfg.root), 'check']
    if everything:
        arguments.append('--all')
    if base is not None:
        arguments += ['--base', str(base)]
    return main(arguments, cwd=cfg.root, before_main=before_main, timeout=timeout)


def last(root, *, timeout=60):
    """What `python -m flowguard show --last` prints of the last run in `root`: its first line, every line with its
    detail indented, the ignored count and the unchanged points compared; as one text (escapes decoded)."""
    result = subprocess.run([sys.executable, '-c', _BOOT, SOURCE, 'FLOWGUARD_TEST_UNUSED:', '', '--root', str(root),
                             'show', '--last'], cwd=root, capture_output=True, text=True, timeout=timeout)
    assert result.returncode == 0, result.stdout + result.stderr
    return display_text(result.stdout)


SHAPE = re.compile(r'^(FlowGuard \d+\.\d+ \(|(tests|red|before|known|known fixed\?|resolved|changed|impact|loosened|recorded|not compared|not checked in this run): |\+\d+ more: )')
KINDS = ('tests', 'red', 'changed', 'loosened', 'recorded', 'known', 'known fixed?', 'resolved', 'impact', 'not compared', 'not checked in this run', 'before')


def block(output):
    """The FlowGuard block a pytest run printed last on stdout (`output` the run, its stdout, or its stdout followed by
    its stderr). Rows follow the finding-kind order, with up to five reds plus their overflow and all loosenings."""
    text = output.stdout if hasattr(output, 'stdout') else output
    lines = display_text(text).splitlines()
    start = next(index for index, line in enumerate(lines) if re.match(r'FlowGuard \d+\.\d+ \(', line))
    lines = lines[start:]
    assert all(SHAPE.match(line) for line in lines), lines
    history = [line for line in lines[1:] if line.startswith('before: standing backlog: ')]
    assert not history or history == lines[-1:], lines
    kinds = [line.partition(': ')[0] for line in lines[1:]]
    assert kinds == sorted(kinds, key=KINDS.index), lines
    assert all(kinds.count(kind) <= 1 for kind in KINDS if kind not in ('red', 'loosened')), lines
    assert kinds.count('red') <= 5 + any(line.startswith('red: +') for line in lines), lines
    return lines


def unchecked(root):
    """{what: [its reasons]} of the last run's not compared lines in `root`, as `show --last` prints them."""
    found, current = {}, None
    for line in last(root).splitlines():
        if line.startswith('not compared: '):
            current = found.setdefault(line.removeprefix('not compared: ').rsplit(' -> ', 1)[0], [])
        elif line.startswith(('    finding ', '    at ')) or re.fullmatch(r'    ran in \d+ tests?', line):
            continue
        elif line.startswith('    ') and current is not None:
            current.append(line.strip())
        else:
            current = None
    return found


def single_test_outcome(call='passed'):
    """Ordinary test evidence for a synthetic finished pytest report."""
    entry = dict(selected=True, phases=dict(setup='passed', call=call, teardown='passed'))
    return dict(selection_known=True, items={'tests/test_example.py::test_case': entry}, collection_errors=[])


def report_slot(cfg, scope=None):
    """Read the one matching slot, never a newer report from another scope."""
    from flowguard.intent import cache
    wanted = cache.REPO if scope is None else scope
    matches = [run for run in cache.read_runs(cfg) if run['scope'] == wanted]
    assert len(matches) <= 1
    return matches[0] if matches else None
