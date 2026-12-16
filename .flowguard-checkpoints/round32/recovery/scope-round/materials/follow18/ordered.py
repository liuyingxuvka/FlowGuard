"""Read the actual owner record in the declared order. Faults are separate controls."""
import hashlib, os, sys
from pathlib import Path
import pytest
import flowguard
from flowguard.map import requests
from flowguard.map.common import MapError
from tests.intent_support import archive_folder
assert __debug__
assert Path(flowguard.__file__).resolve().is_relative_to(Path.cwd())
assert Path(sys.prefix).resolve()==Path(os.environ['WORK'])/'env313'
def details(side,raw):
    meta=requests._metadata(side,'Rfixture')
    assert type(meta) is dict
    assert meta['bytes']==len(raw)
    assert meta['sha256']==hashlib.sha256(raw).hexdigest()
for existing,text in [(False,'原话不加换行'),(False,'line one\r\nline two\n'),(True,'changed words'),
                      (False,'0'),(False,'\ufeff原话'),(False,'e\u0301'),(False,'')]:
    with archive_folder(existing,request_api=True) as (root,path):
        raw=text.encode()
        side=path.with_suffix('.json')
        assert not side.exists()
        if existing or not raw:
            with pytest.raises(MapError,match='request_exists: Rfixture ' if existing else 'request_empty:'):
                requests.store_request(root,raw,identifier='Rfixture')
            if existing:
                assert path.read_bytes()==b'first record'
            else:
                assert not path.exists()
            assert not side.exists()
            continue
        requests.store_request(root,raw,identifier='Rfixture')
        details(side,raw)
        actual=requests.read_request_bytes(root,'Rfixture')
        assert type(actual) is bytes and actual==raw and path.read_bytes()==raw
        orig=side.read_bytes()
        with pytest.raises(MapError,match='request_exists: Rfixture '):
            requests.store_request(root,b'replacement',identifier='Rfixture')
        assert side.read_bytes()==orig and path.read_bytes()==raw
print('ordered: 5 complete, 2 refused, 5 rewrites refused without modification')
for mode in ['body','metadata','invalid']:
    with archive_folder(False,request_api=True) as (root,path):
        raw=b'normal\r\n'
        requests.store_request(root,raw,identifier='Rfixture')
        side=path.with_suffix('.json')
        if mode=='body':
            path.unlink()
            details(side,raw)
            with pytest.raises(FileNotFoundError):
                requests.read_request_bytes(root,'Rfixture')
        else:
            if mode=='metadata': side.unlink()
            else: side.write_bytes(b'{}')
            with pytest.raises(FileNotFoundError if mode=='metadata' else ValueError):
                requests._metadata(side,'Rfixture')
            assert path.read_bytes()==raw
print('fault controls: 3 separate from ordinary agreement verification')

