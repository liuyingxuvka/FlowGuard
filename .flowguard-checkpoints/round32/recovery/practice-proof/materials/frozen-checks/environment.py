"""Assemble isolated Python environments for the three practice runs. Offline copies only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv


def prepare(parent, target, checkout=None):
    assert sys.version_info[:2] == (3, 13) and __debug__
    assert parent.is_absolute() and parent.resolve() == parent and target.resolve() == target
    assert not target.exists() and not target.is_symlink() and parent.is_dir()
    assert target.is_relative_to(Path(os.environ['WORK']).resolve())
    assert not target.is_relative_to(parent)
    rel = 'lib/python3.13/site-packages'
    source = parent/rel
    assert (source/'pytest').is_dir()
    venv.EnvBuilder(with_pip=False, symlinks=True).create(target)
    # These are read-only dependency files belonging only to the isolated trial environments.
    # No project editable finder and no global search paths are inherited.
    skipped=set()
    for d in source.glob('*.dist-info'):
        url=d/'direct_url.json'
        if url.is_file() and json.loads(url.read_bytes()).get('dir_info',{}).get('editable'):
            skipped.add(d.name)
    assert len(skipped) == 2
    allowed_pth = {'distutils-precedence.pth'}
    def ignore(root, files):
        exclude = {f for f in files if f=='__pycache__' or f.endswith('.pyc')}
        if Path(root)==source:
            exclude.update(f for f in files if f.startswith('__editable__') or f in skipped)
            assert all(f in exclude or f in allowed_pth for f in files if f.endswith('.pth'))
        return exclude
    assert not any(x.is_symlink() for x in source.rglob('*'))
    shutil.copytree(source, target/rel, dirs_exist_ok=True, copy_function=os.link, ignore=ignore)
    py=str(target/'bin/python')
    check=r"""
import sys,os,hashlib,json
from pathlib import Path
import importlib.metadata as m, importlib.util as u
root=Path(sys.prefix).resolve()
assert root==Path(sys.argv[1])
assert sys.prefix!=sys.base_prefix
expected=sys.argv[2]
if expected:
    import flowguard
    assert Path(flowguard.__file__).resolve()==Path(expected)/'flowguard/__init__.py'
    assert json.loads(m.distribution('flowguard').read_text('direct_url.json'))['dir_info']['editable']
else:
    assert u.find_spec('flowguard') is None
pairs=sorted((d.name,d.version) for d in m.distributions() if d.name.lower()!='flowguard')
assert all(Path(d.locate_file('')).resolve().is_relative_to(root) for d in m.distributions())
print(len(pairs),hashlib.sha256(json.dumps(pairs).encode()).hexdigest())
"""
    args=[py,'-I','-B','-c',check,str(target)]
    start=subprocess.check_output([*args,''])
    if checkout:
        assert checkout.resolve()==checkout
        clean=lambda:subprocess.run(['git','-C',checkout,'diff','--quiet','HEAD'],check=True)
        clean()
        subprocess.run(['uv','pip','install','--no-config','--offline','--no-build-isolation','--no-deps',
                        '--python',py,'--editable',str(checkout)],check=True)
        clean()
        assert subprocess.check_output([*args,str(checkout)])==start
    return start


if __name__=='__main__':
    deps=prepare(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None)
    print(deps.decode().strip())

