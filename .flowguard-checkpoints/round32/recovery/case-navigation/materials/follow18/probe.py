"""Probe native outcomes independently of the guard's replay verdicts. Disposable cases only."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
import pytest
from tests.intent_support import project_paths,quoted_document,expression_node,row_program,archive_folder
from tests.test_sentinel_anchor_case import _sentinel_project
from flowguard.structure.paths import project_code
from flowguard.intent.sources import authority
from flowguard.intent.loader import is_literal,literal_problems
from flowguard.map import requests,records
from flowguard.map.common import MapError
import flowguard
assert __debug__
root=Path.cwd()
assert Path(flowguard.__file__).resolve().is_relative_to(root)
assert Path(sys.prefix).resolve()==Path(os.environ['WORK'])/'env313'
counts={}
def outcome(k):
    counts[k]=counts.get(k,0)+1
with project_paths() as inputs:
    assert len(inputs)==8
    for name,row in inputs.items():
        assert project_code(*row) is (name in ('source','ordinary_dot_directory')),name
        outcome('files')
for s in ('alpha beta','alpha   beta','alpha ... gamma','beta alpha','alpha delta','','...'):
    expect=s in ('alpha beta','alpha   beta','alpha ... gamma')
    assert requests.quote_matches('alpha beta gamma',s) is expect,s
    outcome('original_quote')
    with quoted_document(s) as pair:
        assert authority(*pair,None)[0] is expect,s
    outcome('document_quote')
for x,want in [('1',True),('[1, None, True]',True),("D('1.25')",True),('date(2026, 11, 5)',True),
               ('GLOBAL',False),('1 + 3',False),('make_value()',False)]:
    assert is_literal(expression_node(x)) is want
    outcome('expression')
    for form in ('direct','alias','module','helper'):
        errors=literal_problems(row_program(x,form),'fixture.py')
        assert (len(errors)==0) is want,(x,form,errors)
        outcome('source')
for kind in ('file','owner'):
    archive=kind=='owner'
    for existing,text in [(False,'原话不加换行'),(False,'line one\r\nline two\n'),(True,'changed words'),
                          (False,'0'),(False,'\ufeff原话'),(False,'e\u0301'),(False,'')]:
        payload=text.encode()
        with archive_folder(existing,request_api=archive) as (d,path):
            if archive:
                write=lambda: requests.store_request(d,payload,identifier='Rfixture')
                read=lambda: requests.read_request_bytes(d,'Rfixture')
            else:
                write=lambda: records.write_once(d,'original.md',payload)
                read=lambda: records.read_original_bytes(d,'original.md')
            if existing or (archive and not text):
                with pytest.raises(MapError,match=('request_exists:' if existing else 'request_empty:') if archive else 'immutable file already exists'):
                    write()
                if existing: assert path.read_bytes()==b'first record'
                else: assert not path.exists()
            else:
                write()
                assert read()==payload==path.read_bytes()
                with pytest.raises(MapError):write()
                assert read()==payload
                if archive:
                    meta=requests._metadata(path.with_suffix('.json'),'Rfixture')
                    assert meta['sha256']==hashlib.sha256(payload).hexdigest() and meta['bytes']==len(payload)
            outcome(kind)
    for mode in (['body','metadata','invalid_metadata'] if archive else ['body']):
        with archive_folder(False,request_api=archive) as (d,path):
            payload=b'public fixture\n'
            write()
            if mode=='body':
                path.unlink()
                with pytest.raises(FileNotFoundError):read()
                if archive:assert requests._metadata(path.with_suffix('.json'),'Rfixture')['bytes']==len(payload)
            else:
                side=path.with_suffix('.json')
                if mode=='metadata':
                    side.unlink()
                    with pytest.raises(FileNotFoundError):requests._metadata(side,'Rfixture')
                else:
                    side.write_bytes(b'{}')
                    with pytest.raises(ValueError):requests._metadata(side,'Rfixture')
                assert read()==payload
            outcome(kind+'_'+mode+'_fault')
print('native',json.dumps(counts,sort_keys=True),flush=True)
for loaded in (True,False):
    for complete in (True,False):
        with TemporaryDirectory() as tmp:
            d=Path(tmp)
            test=_sentinel_project(d,'test_probe.py')
            selection=test.parent if complete else test
            plugin='flowguard.intent.plugin' if loaded else 'no:flowguard.intent.plugin'
            r=subprocess.run([sys.executable,'-B','-m','pytest','-q','--color=no','-p','no:cacheprovider','-p',plugin,
                              '-c',d/'pyproject.toml',selection],cwd=d,capture_output=True,
                             env=dict(os.environ,PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'))
            key='sentinel-'+str(int(loaded))+str(int(complete))
            (Path(os.environ['RESULTS'])/(key+'.txt')).write_bytes(r.stdout+r.stderr)
            assert r.returncode==int(not(loaded and complete)),(key,r.returncode)
            if not loaded:assert b'plugin not loaded' in r.stdout
            elif not complete:assert b'missing' in r.stdout or b'not collected' in r.stdout
            outcome('sentinel')
print('all',json.dumps(counts,sort_keys=True))

