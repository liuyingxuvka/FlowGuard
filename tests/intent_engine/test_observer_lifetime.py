"""Automatic observations leave the lifetime and outcomes of application calls alone."""
import xml.etree.ElementTree as ET

from tests._pure_helpers import git, write
from tests.intent_engine.test_plugin import run


# Each edited function but `refuse` is its own agreement, so each is observed: a receiver, an opaque argument, an
# opaque result and a plain value. `refuse` stays unmarked: an agreement that raises keeps its exception, and through
# its traceback the calling test's objects, in the anchor event the run keeps for show and Flows (6.3.0 alike), which
# is a separate defect of the event capture, not of these observations.
SOURCE = """\
class Worker:
    # flowguard: same APPLY
    def apply(self, number):
        return number + 1

class Ticket:
    pass

# flowguard: same FORWARD
def forward(value):
    return value

# flowguard: same NEW_TICKET
def new_ticket():
    return Ticket()

def refuse(value):
    raise ValueError('original application error')

# flowguard: same CALCULATE
def calculate(number):
    return number + 1
"""

TESTS = """\
import gc
from pathlib import Path
import weakref

import pytest

from workspace import Worker, Ticket, forward, new_ticket, refuse, calculate


witnesses = []
log = Path("effects.txt")

def record(event):
    with log.open("a", encoding="utf-8") as file:
        file.write(event + "\\n")

def watch(value, label):
    witnesses.append(weakref.ref(value))
    weakref.finalize(value, record, "released " + label)

def test_record_calls():
    worker = Worker()
    watch(worker, "receiver")
    observed = worker.apply(3)
    assert observed == 5
    record("receiver returned " + str(observed))

    argument = Ticket()
    watch(argument, "argument")
    assert forward(argument) is argument
    record("opaque argument returned")

    returned = new_ticket()
    watch(returned, "result")
    record("opaque result returned")

    rejected = Ticket()
    watch(rejected, "exception argument")
    with pytest.raises(ValueError, match="original application error"):
        refuse(rejected)
    record("same exception")
    assert calculate(3) == 5

def test_objects_are_released():
    gc.collect()
    assert len(witnesses) == 4
    assert all(value() is None for value in witnesses)

def test_genuine_application_failure():
    raise ValueError("distinct application failure text")
"""


def test_automatic_observations_do_not_extend_application_object_lifetimes(tmp_path):
    write(tmp_path, 'workspace.py', SOURCE)
    write(tmp_path, 'tests/test_lifetime.py', TESTS)
    write(tmp_path, 'pyproject.toml', '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    write(tmp_path, '.gitignore', 'effects.txt\nreport.xml\n__pycache__/\n.pytest_cache/\n')
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'application baseline')
    write(tmp_path, 'workspace.py', SOURCE.replace('number + 1', 'number + 2')
          .replace('return value', 'return value if value is not None else None')
          .replace('return Ticket()', 'return Ticket() if True else None')
          .replace('raise ValueError', "message = 'original application error'\n    raise ValueError")
          .replace("ValueError('original application error')", "ValueError(message)"))

    paired = []
    effects = tmp_path / 'effects.txt'
    for enabled in (False, True):
        effects.unlink(missing_ok=True)
        result = run(tmp_path, '-p', 'no:cacheprovider', '--junitxml=report.xml', plugin=enabled)
        text = result.stdout + result.stderr
        assert result.returncode == 1 and '1 failed, 2 passed' in text, text
        assert 'ValueError: distinct application failure text' in text
        cases = ET.parse(tmp_path / 'report.xml').findall('.//testcase')
        paired.append(([(case.get('classname'), case.get('name'), [child.tag for child in case])
                        for case in cases if case.get('classname') != 'flowguard'],
                       effects.read_text(encoding='utf-8').splitlines()))
        if enabled:
            assert 'changed: calculate' in text and 'was 4, now 5' in text, text
    assert paired[0] == paired[1]
    assert paired[0][0] == [
        ('tests.test_lifetime', 'test_record_calls', []),
        ('tests.test_lifetime', 'test_objects_are_released', []),
        ('tests.test_lifetime', 'test_genuine_application_failure', ['failure']),
    ]
    assert paired[0][1][:4] == [
        'receiver returned 5', 'opaque argument returned', 'opaque result returned', 'same exception',
    ]
    assert sorted(paired[0][1][4:]) == [
        'released argument', 'released exception argument', 'released receiver', 'released result',
    ]
