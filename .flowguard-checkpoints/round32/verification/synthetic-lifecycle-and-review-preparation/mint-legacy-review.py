"""Capture an authentic v1 writer review before changing the default proof."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

from tests.intent_engine.test_static_check import _commit, _flowguard, _write
from tests.intent_engine.test_writer_reviews import _project, _review, _writer


validation = Path(sys.argv[1]).resolve()
expected = (validation / 'parent.commit').read_text().strip()
head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
status = subprocess.check_output(['git', 'status', '--porcelain'], text=True)
if expected != head or status:
    raise SystemExit('Prepare the fixture only from the verified clean preceding source.')

# This is the synthetic writer fixture used by the existing daily expiry regression.
with tempfile.TemporaryDirectory(prefix='release-v1-writer-', dir=validation) as temporary:
    synthetic = _project(Path(temporary))
    sibling = '\nexport function helpText(): string {\n  return "Job";\n}\n'
    _write(synthetic, {
        'src/close.ts': _writer('close', 'close') + sibling,
        'legacy.py': '''\
            def read_amount(text):
                try:
                    return int(text)
                except ValueError:
                    return 0
        ''',
    })
    code, output = _flowguard(synthetic, 'ledger', 'init')
    assert code == 0, output
    _commit(synthetic, message='Record the existing writer and fallback inputs')
    code, output = _flowguard(synthetic, 'new-task')
    assert code == 0, output
    code, output = _review(synthetic)
    assert code == 0 and 'review recorded for these exact members' in output, output
    raw = (synthetic / '.flowguard/known.toml').read_bytes()
    review, = tomllib.loads(raw.decode('utf-8'))['known'].values()
    assert review['fingerprint'].startswith('structure-v1:'), review
    assert review['sites'] == [
        'prisma/schema.prisma:Job.status', 'src/close.ts:close', 'src/hold.ts:hold', 'src/reopen.ts:reopen',
    ], review
    assert len(review['fingerprint']) == len('structure-v1:') + 64, review

with (validation / 'legacy-writer-v1.toml').open('xb') as record:
    record.write(raw)
print('Preceding source:', head)
print('Synthetic writer sites:', len(review['sites']))
print('Original catalog SHA-256:', hashlib.sha256(raw).hexdigest())
