"""Exercise V1 slot and reaping with a fixed Python fixture, never a model client."""

import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


SCRIPT = Path(__file__).resolve()
HERE = SCRIPT.parent
MODE = 'synthetic-lifecycle'
PYTHON = (sys.executable, '-B')
CHILD_ENV = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8', 'PYTHONNOUSERSITE': '1'}
RELEASE = b'emit\n'


def load(filename):
    spec = importlib.util.spec_from_file_location(filename, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


offline = load('offline-controller.py')


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def actor_path(path):
    path = path.resolve(strict=True)
    check(path.parent.parent == HERE and path.parent.name.startswith('native-lifecycle.')
          and path.name in {'complete', 'missing-terminal'}, 'actor path is outside this synthetic smoke')
    return path


def actor_command(role, path, anchor):
    return (*PYTHON, str(SCRIPT), role, str(path), anchor)


def registration(path, anchor):
    plan, _, _ = offline.Controller(path).verify(anchor)
    check(plan.get('mode') == MODE, 'the registration is not for this synthetic smoke')
    capture = offline.read_regular(path, 'fixture.ndjson')
    check(offline.sha(capture) == plan['capture_sha256'], 'the registered fixture changed')
    marker = offline.encoded({'mode': MODE, 'prereg_sha256': anchor, 'capture_sha256': plan['capture_sha256']})
    check(offline.read_regular(path, 'active.json') == marker, 'durable active marker is missing or differs')
    return capture


def run_actor(role, path, anchor):
    path = actor_path(path)
    capture = registration(path, anchor)
    if role == 'descendant':
        offline.write_once(path / 'descendant.json', offline.encoded(
            {'pid': os.getpid(), 'group': os.getpgrp(), 'saw_active': True}))
        return

    first, newline, remaining = capture.partition(b'\n')
    check(bool(first and newline), 'the registered capture has no first frame')
    sys.stdout.buffer.write(first + newline)
    sys.stdout.buffer.flush()
    check(sys.stdin.buffer.read(len(RELEASE)) == RELEASE, 'the supervisor did not release the fixture')
    with subprocess.Popen(actor_command('descendant', path, anchor), env=CHILD_ENV, stdout=subprocess.DEVNULL) as child:
        check(child.wait() == 0, 'the fixed synthetic descendant failed')
        offline.write_once(path / 'actor.json', offline.encoded(
            {'pid': os.getpid(), 'group': os.getpgrp(), 'reaped_descendant': child.pid, 'saw_active': True}))
    sys.stdout.buffer.write(remaining)


def probe_slot(path, reason):
    result = subprocess.run((*PYTHON, str(HERE / 'offline-controller.py'), 'slot-check', str(path)),
                            env=CHILD_ENV, capture_output=True, check=False)
    check(result.returncode == 73 and reason in result.stdout, 'the independent slot probe did not refuse as expected')


def no_process_group(group):
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return
    raise RuntimeError('the dedicated worker process group has not been fully reaped')


def run_case(root, schemas, fixtures, *, complete):
    path = root / ('complete' if complete else 'missing-terminal')
    controller = offline.Controller(path)
    rows = fixtures.capture()
    raw = b''.join(map(offline.encoded, rows if complete else rows[:-1]))
    plan = {'mode': MODE, 'capture_sha256': offline.sha(raw), 'policy': fixtures.POLICY,
            'native_schemas_sha256': schemas.digest}
    anchor = controller.freeze(plan)
    offline.write_once(path / 'fixture.ndjson', raw)
    marker = offline.encoded({'mode': MODE, 'prereg_sha256': anchor, 'capture_sha256': plan['capture_sha256']})

    with controller.lock():
        check(controller.verify(anchor)[0] == plan, 'the registration changed before dispatch')
        offline.write_once(path / 'active.json', marker)
        with subprocess.Popen(actor_command('worker', path, anchor), env=CHILD_ENV, start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as worker:
            try:
                # The child cannot write even its first frame before verifying the flushed marker.
                first = worker.stdout.readline()
                check(first == offline.encoded(rows[0]) and worker.poll() is None, 'the worker did not reach its barrier')
                probe_slot(path, b'shared trial/grader slot is occupied')
                rest, stderr = worker.communicate(input=RELEASE)
                check(worker.returncode == 0 and not stderr, 'the fixed synthetic worker failed')
            finally:
                if worker.poll() is None:
                    os.killpg(worker.pid, signal.SIGKILL)
                    worker.communicate()
        no_process_group(worker.pid)
        actor = json.loads(offline.read_regular(path, 'actor.json'))
        descendant = json.loads(offline.read_regular(path, 'descendant.json'))
        check(actor['pid'] == actor['group'] == descendant['group'] == worker.pid
              and actor['reaped_descendant'] == descendant['pid'] and actor['saw_active'] and descendant['saw_active'],
              'the child/descendant lifecycle evidence does not match the dedicated group')
        observed = first + rest
        check(offline.sha(observed) == plan['capture_sha256'], 'the worker did not emit the registered fixture')
        offline.write_once(path / 'transcripts' / 'fixture.ndjson', observed)
        try:
            evidence = fixtures.adapter.validate_capture(observed.splitlines(), schemas, plan['policy'], synthetic=True)
        except fixtures.adapter.ProtocolError as error:
            if complete or 'terminal state is missing' not in str(error):
                raise
            check(offline.read_regular(path, 'active.json') == marker, 'a missing terminal cleared the active marker')
            status = 'terminal-missing-marker-retained'
        else:
            check(complete and evidence['terminal_status'] == 'completed' and not evidence['scoring_eligible'],
                  'unexpected synthetic terminal evidence')
            offline.write_once(path / 'receipts' / 'synthetic.json', offline.encoded(evidence))
            (path / 'active.json').unlink()
            offline.fsync_dir(path)
            status = 'terminal-confirmed-marker-cleared'

    if complete:
        with controller.lock():
            check(not (path / 'active.json').exists(), 'the completed slot did not reopen')
    else:
        # The process group and flock are both gone. Only the durable marker prevents another worker.
        probe_slot(path, b'previous session lacked a trusted terminal acknowledgement')
    return {'outcome': status, 'child_saw_active_before_output': True,
            'separate_process_refused_slot': True, 'workers_reaped': 2}


def main():
    if len(sys.argv) == 4 and sys.argv[1] in {'worker', 'descendant'}:
        run_actor(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
        return
    if len(sys.argv) != 1:
        raise SystemExit('usage: python -B native-lifecycle-smoke.py')
    fixtures = load('native-ndjson-smoke.py')
    schemas = fixtures.adapter.Schemas(Path((HERE / 'schema.path').read_text().strip()))
    root = Path(tempfile.mkdtemp(prefix='native-lifecycle.', dir=HERE))
    result = {'mode': MODE, 'scoring_eligible': False, 'client_or_model_processes': 0,
              'cases': [run_case(root, schemas, fixtures, complete=complete) for complete in (True, False)]}
    offline.write_once(root / 'summary.json', offline.encoded(result))
    print(root / 'summary.json')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
