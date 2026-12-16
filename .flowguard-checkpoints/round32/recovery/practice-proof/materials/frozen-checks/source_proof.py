"""Fail closed on changed interpreter, shared dependency bytes or non-tool-only exclusions."""
import ast
import hashlib
import json
from pathlib import Path
import os
import subprocess

if not __debug__:
    raise RuntimeError("Assertions are required for this local comparison.")


def fixture(body):
    expected='''"""Fail when declared FlowGuard intent was not collected."""


def test_flowguard_intent(request):
    from flowguard.intent.plugin import sentinel

    sentinel(request.config)
'''
    assert ast.dump(ast.parse(body)) == ast.dump(ast.parse(expected))


def tree(venv):
    base=venv/'lib/python3.13/site-packages'
    assert base.is_dir() and base.resolve()==base
    checksum=hashlib.sha256()
    exe=(venv/'bin/python').resolve()
    assert exe==(venv/'bin/python3').resolve() and exe==Path(__import__('sys').executable).resolve()
    with exe.open('rb') as fp:
        checksum.update(str(exe).encode()+b'\0'+hashlib.file_digest(fp,'sha256').digest())
    for f in sorted(base.rglob('*')):
        assert not f.is_symlink()
        if f.is_dir():
            continue
        assert f.is_file()
        assert f.suffix!='.pyc'
        rel=f.relative_to(base).as_posix()
        assert '\n' not in rel
        with f.open('rb') as fil:
            h=hashlib.file_digest(fil,'sha256').digest()
        checksum.update(rel.encode()+b'\0'+h)
    return checksum.hexdigest()


PROBE=r"""
from pathlib import Path
import importlib.metadata as m
import importlib.util as u
import hashlib
import sys
import json
import os
assert __debug__ and sys.prefix!=sys.base_prefix and sys.flags.isolated
prefix=Path(sys.prefix)
assert prefix==Path(sys.argv[1]) and prefix==prefix.resolve()
assert Path(sys.executable).parent==prefix/'bin'
assert all(Path(d.locate_file('')).resolve().is_relative_to(prefix) for d in m.distributions())
assert prefix not in [Path(p) for p in sys.path if p]
enabled=sys.argv[2]
match=[d for d in m.distributions() if d.name.lower()=='flowguard']
assert len(match)==int(bool(enabled))
if enabled:
    import flowguard
    source=Path(enabled)
    assert Path(flowguard.__file__).resolve()==source/'flowguard/__init__.py'
    ref=json.loads(match[0].read_text("direct_url.json"))
    assert ref["dir_info"]["editable"] is True and ref["url"].rstrip("/")==source.as_uri()
else:
    assert u.find_spec("flowguard") is None
other=sorted((d.name,d.version) for d in m.distributions() if d.name.lower()!='flowguard')
print(len(other),hashlib.sha256(json.dumps(other).encode()).hexdigest())
"""


def footprint(venv,expected):
    assert venv.is_absolute() and venv.resolve()==venv and venv.is_dir()
    env={k:os.environ[k] for k in ('PATH','HOME','TMPDIR','XDG_CONFIG_HOME','XDG_CACHE_HOME') if k in os.environ}
    prefix=[str(venv/'bin'/n) for n in ('python','python3')]
    results=[subprocess.check_output([py,'-I','-B','-c',PROBE,str(venv),str(expected or '')],env=env,text=True)
             .strip() for py in prefix]
    assert results[0]==results[1] and results[0].split()[0].isdigit()
    assert (venv.parent/(venv.name+'.sha')).read_text().strip()==results[0]
    return results[0],tree(venv)

