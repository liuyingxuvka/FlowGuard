"""Check the helper's output boundary and read-only guard on ephemeral synthetic inputs."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from census import Refused, census, main, protect, write_boundary

def verify():
    sys.addaudithook(write_boundary)
    probe = 'syntheticPrivateCanary'
    with tempfile.TemporaryDirectory(prefix='boundary-', dir=HERE) as temp:
        parent = Path(temp)
        root = parent / probe
        root.mkdir()
        target = root / (probe + '.ts')
        data = f'// flowguard: same {probe}\nexport function {probe}() {{return undefined}}'.encode()
        target.write_bytes(data)
        known = census(root, synthetic=True)
        if any(v in json.dumps(known) for v in (probe, str(HERE))) or known['status'] != 'static_hit':
            return False
        with protect(root):
            try:
                target.write_bytes(b'forbidden')
            except Refused as error:
                if str(error) != 'write_boundary':
                    return False
            else:
                return False
        if target.read_bytes() != data:
            return False
        # A link to a synthetic sibling is outside the input even when its target itself is harmless.
        neighbor = parent / 'sibling'
        neighbor.write_bytes(b'synthetic')
        (root / 'link').symlink_to(neighbor)
        try:
            census(root, synthetic=True)
        except Refused as error:
            if str(error) != 'external_link':
                return False
        else:
            return False
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(['--root', str(root)])
        return (code == 2 and probe not in output.getvalue() and str(HERE) not in output.getvalue()
                and json.loads(output.getvalue()) == {'status': 'refused', 'reason': 'input_overlaps_tools'})

if __name__ == '__main__':
    try:
        outcome = verify()
    except Exception:
        outcome = False
    print(json.dumps({'synthetic_boundary_passed': outcome}))
    sys.exit(0 if outcome else 1)
