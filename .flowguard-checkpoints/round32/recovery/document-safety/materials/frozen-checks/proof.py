"""Bind private comparison files to the reviewed plan, role, and child receipts."""
from pathlib import Path
import json
import hashlib
import os
if not __debug__:raise RuntimeError("Refusing unchecked evidence")

def token(path):
    if not path.is_file() or path.is_symlink():raise ValueError("not a regular record")
    with path.open('rb') as fp:
        return hashlib.file_digest(fp,'sha256').hexdigest()

def material(folder):
    assert folder.resolve()==folder and folder.is_dir()
    job,arm=folder.parent.name,folder.name
    assert job in {'A','B','A-cli','B-cli'} and arm in {'bare','reference','candidate'}
    plan=folder.parent.parent/'plan.json'
    assert token(plan)==os.environ['APPROVED_RUN']
    required=set()
    labels={'verify-python','verify-python3'}
    if job=='A':
        for slot in ('backend','frontend'):
            labels.update({slot,'install-'+slot})
            required.update({slot+'.cases',slot+'.python'})
    elif job=='B':
        labels.add('native')
        if arm=='bare':labels.add('original')
        required.add('private.json')
    else:
        assert arm!='bare'
        required.update({'static.observed','check.observed'})
        for op in ('check','static','check-full','static-full'):
            labels.add(op)
            if job=='A-cli':
                required.add(op+'.audit')
                assert (folder/(op+'.audit')).read_bytes()==b'active\n'
    for label in labels:
        required.update({label+ext for ext in ('.receipt','.out','.status')})
        rc=(folder/(label+'.status')).read_text().strip()
        detail=(folder/(label+'.receipt')).read_text().splitlines()
        assert len(detail)==3 and detail[0]=='child_exit='+rc and detail[-1]=='fully_drained=True'
        if label=='original':
            assert int(rc)>0
        elif label in ('backend','frontend','native','static','check'):
            assert rc in ('0','1')
        else:
            assert rc=='0'
    files={name:token(folder/name) for name in sorted(required)}
    return dict(plan=token(plan),arm=arm,job=job,files=files)

def seal(folder):
    proof=material(folder)
    with (folder/'verified').open('x') as out:json.dump(proof,out,sort_keys=True)

def confirm(group,arms=('bare','reference','candidate')):
    for arm in arms:
        path=group/arm
        assert json.loads((path/'verified').read_bytes())==material(path)

