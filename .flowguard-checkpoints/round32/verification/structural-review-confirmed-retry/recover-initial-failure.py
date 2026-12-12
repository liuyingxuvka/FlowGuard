"""Retain a diagnosed native failure and free its drained synthetic test tree."""
import json
import os
from pathlib import Path
import re
import shutil
import sys

work = Path(sys.argv[1]).resolve(strict=True)
records = work / 'u16c-validation'
expected = 'tests/intent_engine/test_catalog_sites.py::test_known_site_findings_unchanged_from_7_0'
assert (records / 'accept-when-green.exit').read_text().strip() == '1'
assert (records / 'integration.exit').read_text().strip() == '1'
assert (records / 'ordinary.exit').read_text().strip() == '1'
receipt = (records / 'ordinary.receipt').read_text().splitlines()
assert {'child_exit=1', 'fully_drained=True'}.issubset(receipt)
raw = (records / 'ordinary.check-output').read_text(errors='replace')
failed = re.findall(r'^FAILED (\S+)', raw, re.M)
assert failed == [expected], f'Native failure list needs review: {failed!r}'
assert not re.search(r'^ERROR (?:tests/|collecting)', raw, re.M)
assert 'assert new[part] == old[part], part' in raw and 'AssertionError: issues' in raw
assert '1 failed' in raw

previous = records / 'failed-initial-check'
assert not previous.exists()
run_pidfile = records / 'ordinary.pid'
base = records / 'tmp/pytest-of-agent'
fixtures = [path for path in base.glob('pytest-*') if re.fullmatch(r'pytest-\d+', path.name)
            and (path / 'test_known_site_findings_uncha0').is_dir()]
assert len(fixtures) == 1 and not fixtures[0].is_symlink()
fixture = fixtures[0]
assert fixture.resolve() == fixture and fixture.stat().st_ctime_ns >= run_pidfile.stat().st_mtime_ns
needle = os.fsencode(fixture)
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit() or int(proc.name) in (os.getpid(), os.getppid()):
        continue
    facts = []
    for name in ('cwd', 'exe', 'root'):
        try:
            facts.append(os.fsencode((proc / name).readlink()))
        except OSError:
            continue
    for name in ('cmdline', 'maps'):
        try:
            facts.append((proc / name).read_bytes())
        except OSError:
            continue
    try:
        open_files = list((proc / 'fd').iterdir())
    except OSError:
        open_files = ()
    for fd in open_files:
        try:
            facts.append(os.fsencode(fd.readlink()))
        except OSError:
            continue
    assert not any(needle in fact for fact in facts), f'Generated test tree still in use by {proc.name}'

previous.mkdir()
shutil.copytree(fixture / 'test_known_site_findings_uncha0', previous / 'compatibility-fixture', symlinks=True)
counts = sorted(fixture.rglob('counts.json'))
for item in counts:
    saved = previous / 'generated-counts' / item.relative_to(fixture)
    saved.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(item, saved)
    assert saved.read_bytes() == item.read_bytes()
for name in ('ordinary.pid', 'ordinary.exit', 'ordinary.receipt', 'ordinary.log', 'ordinary.check-output',
             'ledger.log', 'ledger.receipt', 'focused.log', 'focused.receipt', 'reconstructed.index',
             'source-checkpoint.log', 'integration-launch.pid', 'integration.log', 'integration.exit',
             'final-scoped.json', 'author-focused.receipt', 'independent-review.json', 'candidate-approved.identity'):
    path = records / name
    path.replace(previous / name)
summary = {'failures': failed, 'native_exit': 1, 'fully_drained': True,
           'preserved_count_artifacts': len(counts), 'previous_tree': 'c1adbf26f27e52b017c84f43a4a32ed7d55e3d0d'}
(previous / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
shutil.rmtree(fixture)
print('Canonical failure archived. Preserved count receipts:', len(counts))
print('Available bytes:', shutil.disk_usage(work).free)
