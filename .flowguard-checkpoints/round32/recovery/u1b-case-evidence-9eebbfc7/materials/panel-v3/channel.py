"""Private, local offline rehearsal channel. No provider or remote session handling."""

from contextlib import contextmanager
import fcntl
import os
import runpy

from runtime import WORK


PROTOCOL = runpy.run_path(str(WORK / 'proof/v1/offline-controller.py'))
read = PROTOCOL['read_regular']
write = PROTOCOL['write_once']
encode = PROTOCOL['encoded']
sha = PROTOCOL['sha']
index = PROTOCOL['seed_index']
make = PROTOCOL['make_fixture']
ProtocolError = PROTOCOL['ProtocolError']
sync = PROTOCOL['fsync_dir']
BLOCK = 8192
PACKET = 64 * 1024
ACTIVATION = frozenset(('AGENTS.md', 'conftest.py', 'pyproject.toml', 'tests/test_flowguard_intent.py',
                        '.flowguard/pytest-enabled', '.flowguard/ci.yml'))
STARTUP_NAMES = frozenset(('agents.md', 'claude.md', 'conftest.py', 'pyproject.toml',
                           'pytest.ini', '.pytest.ini', 'setup.cfg', 'tox.ini', 'test_flowguard_intent.py'))


def startup(name):
    return name in ACTIVATION or name.rsplit('/', 1)[-1].casefold() in STARTUP_NAMES


def startup_index(files):
    return index({name: data for name, data in files.items() if startup(name)})


def shared_inputs(a, b, c):
    """Project installation differs only by the intervention. Public inputs stay identical."""
    note = 'decisions.md'
    install = ACTIVATION | {'.flowguard/rules.toml', '.flowguard/known.toml'}
    require(set(b).isdisjoint(install) and set(a).isdisjoint(install | {note}), 'Unexpected installation')
    require(note in b and b[note] and all(b.get(k) == v for k, v in a.items()), 'Different baseline files')
    require(ACTIVATION <= set(c) and {k: v for k, v in c.items() if k not in install} == b,
            'Unequal ordinary files or decision bytes')
    tests = {k: v for k, v in b.items() if k.startswith('tests/')}
    require(bool(tests), 'Missing ordinary tests')
    return {'notes': sha(b[note]), 'tests': index(tests)}


def require(value, message):
    if not value:
        raise ProtocolError(message)


@contextmanager
def locked(area):
    """One filesystem slot for every preparation area beside this script."""
    slot = area.parent / '.panel-slot'
    slot.mkdir(mode=0o700, exist_ok=True)
    require(slot.resolve() == slot and slot.is_dir(), 'Invalid shared slot')
    sync(area.parent)
    fd = os.open(slot / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield slot
    finally:
        os.close(fd)


def claim(slot, area, plan, identity):
    require(not os.path.lexists(slot / 'active.json'), 'An earlier rehearsal has not closed')
    if not plan['scripted_order']:
        done = {entry.stem for entry in (area / 'desk' / 'receipts').glob('*.json')}
        order = plan['order']
        require(done == set(order[:len(done)]) and order[len(done):len(done) + 1] == [identity],
                'Open the next job in the prepared order')
    write(slot / 'active.json', encode({'area': area.name, 'job': identity, 'plan': sha(encode(plan))}))


def check_claim(slot, area, plan, identity):
    expected = {'area': area.name, 'job': identity, 'plan': sha(encode(plan))}
    require(read(slot, 'active.json') == encode(expected), 'Different area, job or prepared input is active')


def release(slot, area, plan, identity):
    check_claim(slot, area, plan, identity)
    (slot / 'active.json').unlink()
    sync(slot)


def entry(ordinal, raw, reply, pages, parent):
    return {'ordinal': ordinal, 'previous': parent, 'request': sha(raw), 'response': sha(reply),
            'oversize': len(raw) > BLOCK, 'pages': None if pages is None else sha(pages)}


def record_reply(events, ordinal, raw, response, pages, parent):
    """Preserve the exact returned bytes, including the denied-action result."""
    name = f'{ordinal:06d}'
    reply = encode(response)
    require(len(reply) <= BLOCK, 'Reply exceeded the channel limit')
    if pages is not None:
        write(events / f'{name}.pages', pages)
    write(events / f'{name}.response', reply)
    write(events / f'{name}.record', encode(entry(ordinal, raw, reply, pages, parent)))


def event_chain(events):
    """Validate all previous attempts. Never continue after a partial write."""
    names = {path.name for path in events.iterdir()}
    count = sum(name.endswith('.request') for name in names)
    expected = set()
    parent = sha(b'')
    for ordinal in range(1, count + 1):
        name = f'{ordinal:06d}'
        expected.update(f'{name}.{suffix}' for suffix in ('request', 'response', 'record'))
        raw = read(events, f'{name}.request', limit=BLOCK + 1)
        reply = read(events, f'{name}.response', limit=BLOCK)
        pages = None
        if f'{name}.pages' in names:
            expected.add(f'{name}.pages')
            pages = read(events, f'{name}.pages', limit=PACKET)
        row = encode(entry(ordinal, raw, reply, pages, parent))
        require(row == read(events, f'{name}.record'), 'Action or reply differs from the log')
        parent = sha(row)
    require(names == expected, 'Unexpected files in the private log')
    return count, parent


def delta(start, end):
    return {name: sha(end[name]) if name in end else None for name in sorted(start.keys() | end.keys())
            if start.get(name) != end.get(name)}


def validate_files(initial, final, allowed):
    require(set(final) <= set(allowed), 'Unexpected output path')
    require(startup_index(initial) == startup_index(final), 'Startup files changed')
    if 'decisions.md' in initial:
        require('decisions.md' in final and final['decisions.md'].startswith(initial['decisions.md']),
                'Original note bytes changed')


def transfer_packet(plan, job, nxt, initial, final, receipt, allowed):
    source, destination = plan['jobs'][job], plan['jobs'][nxt]
    require(source['stage'] == 2 and destination['stage'] == 3 and 'chain' in source
            and destination['takes_artifacts_from'] == job
            and all(source[key] == destination[key] for key in ('arm', 'case', 'variant', 'chain')),
            'Transfer must join adjacent stages of the same chain')
    validate_files(initial, final, allowed)
    changes = delta(initial, final)
    require(receipt['status'] == 'rehearsal channel closed' and receipt['job'] == job
            and receipt['prepared'] == sha(encode(plan)) and receipt['start'] == index(initial)
            and receipt['startup'] == startup_index(initial)
            and receipt['prompt'] == plan['cases'][source['case']]['prompt2']
            and receipt['used'] == min(receipt['actions'], plan['actions'])
            and receipt['final'] == index(final) and changes == receipt['changes']
            and receipt['ai_sessions'] == receipt['scored'] == 0,
            'Stage files differ from the sealed rehearsal receipt')
    return {'job': job, 'next': nxt, 'files': index(final), 'allowed': sorted(allowed), 'delta': changes,
            'receipt_sha256': sha(encode(receipt))}
