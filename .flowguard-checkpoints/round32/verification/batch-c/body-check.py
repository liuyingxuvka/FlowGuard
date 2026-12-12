"""Independent reader controls using only invented material in an empty temporary directory."""
import hashlib,json,tempfile
from pathlib import Path
from flowguard.map import records,requests
assert Path(requests.__file__).is_relative_to(Path(__file__).parent)
raw=b'fictional test only\r\nnext line'
expected={'original':FileNotFoundError, 'body':FileNotFoundError, 'invalid-sidecar':ValueError, 'missing-sidecar':FileNotFoundError}
for case,exc in expected.items():
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        if case=='original':
            records.write_once(root,'original.md',raw)
            read=lambda: records.read_original_bytes(root,'original.md')
            assert read()==raw
            (root/'original.md').unlink()
        else:
            requests.store_request(root,raw,identifier='Rfixture')
            path=root/'.flowguard/requests/Rfixture.md'
            side=path.with_suffix('.json')
            saved=side.read_bytes()
            assert requests.read_request_bytes(root,'Rfixture')==raw
            assert requests._metadata(side,'Rfixture')['sha256']==hashlib.sha256(raw).hexdigest()
            if case=='body':
                path.unlink()
                read=lambda: requests.read_request_bytes(root,'Rfixture')
            else:
                if case=='invalid-sidecar':
                    side.write_bytes(b'{}')
                else:
                    side.unlink()
                read=lambda: requests._metadata(side,'Rfixture')
        try:
            read()
        except exc as error:
            assert str(error)
            print(case,'exact original confirmed before fault, reported', type(error).__name__)
        else:
            raise AssertionError(case)
        if case=='body':
            assert saved==side.read_bytes()
        elif 'sidecar' in case:
            assert path.read_bytes()==raw
