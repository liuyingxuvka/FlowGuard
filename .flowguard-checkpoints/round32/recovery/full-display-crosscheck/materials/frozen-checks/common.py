"""Controlled snapshots only. Commands and child output stay inside the private practice area."""
from pathlib import Path
import os
import subprocess
import json
import sys
import hashlib
import shutil
import re
import tempfile
import stat
from source_proof import fixture
ROOT=Path(__file__).resolve().parent
WORK=ROOT.parents[1]
def verified(dir):
    assert dir.is_absolute() and dir.resolve()==dir and dir.is_relative_to(WORK/'private') and dir.is_dir()
    return dir
def isolated():
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    for key in ('GIT_AUTHOR_NAME','GIT_AUTHOR_EMAIL','GIT_COMMITTER_NAME','GIT_COMMITTER_EMAIL'):
        env[key]=os.environ[key]
    env.update(GIT_AUTHOR_DATE='2000-01-01T00:00:00Z',GIT_COMMITTER_DATE='2000-01-01T00:00:00Z',
               GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',
               GIT_CONFIG_COUNT='1',GIT_CONFIG_KEY_0='core.hooksPath',GIT_CONFIG_VALUE_0='/dev/null')
    return env
def git(where,*args):
    return subprocess.check_output(['git','-C',where,*args],stderr=subprocess.DEVNULL,env=isolated())
def assert_local(root):
    verified(root)
    paths=git(root,'rev-parse','--path-format=absolute','--show-toplevel','--absolute-git-dir',
              '--git-common-dir','--git-path','index','--git-path','objects').decode().splitlines()
    repo=root/'.git'
    assert list(map(Path,paths))==[root,repo,repo,repo/'index',repo/'objects']
    assert all(Path(p).resolve()==Path(p) for p in paths)
def clean(where):
    assert not git(where,'status','-uno','--porcelain')
def allowed(p):
    excluded=os.environ['EXCLUDED_FOLDER'].lower()
    assert excluded and '/' not in excluded
    return excluded not in p.lower().split('/') and not p.lower().endswith('backend/.env')
def archive(source,root,expected):
    verified(source)
    clean(source)
    assert git(source,'rev-parse','HEAD^{tree}').decode().strip()==expected
    assert all(allowed(name) for name in git(source,'ls-files','-z').decode().split('\0'))
    assert not any(line.startswith((b'120000',b'160000')) for line in git(source,'ls-files','-s','-z').split(b'\0'))
    root.mkdir(mode=0o700)
    verified(root)
    with tempfile.TemporaryFile(dir=root.parent) as tar:
        subprocess.run(['git','-C',source,'archive','HEAD'],stdout=tar,check=True,env=isolated())
        tar.seek(0)
        subprocess.run(['tar','-xf','-','-C',root],stdin=tar,check=True)
    assert not os.path.lexists(root/'backend/.env')
    assert not os.path.lexists(root/'.flowguard/cache')
    git(root,'init','-q')
    assert_local(root)
    git(root,'add','-f','--all')
    assert git(root,'write-tree').decode().strip()==expected
    git(root,'-c','commit.gpgSign=false','commit','-qm','Isolated baseline')

def environment(folder,root,venv,expected):
    verified(folder)
    verified(root)
    verified(venv)
    assert expected is None or (expected.is_relative_to(WORK) and expected.resolve()==expected and
                               (expected/'flowguard/intent/plugin.py').is_file())
    env=isolated()
    for key in ('DATABASE_URL','CENTRAL_DATABASE_URL','FLOWGUARD_PYTHON','FLOWGUARD_LINES','PYTEST_ADDOPTS',
                'PYTEST_PLUGINS','PYTHONHOME','PYTHONPATH','PYTHONOPTIMIZE','CASE_LIST','OBSERVED_PYTHON','NODE_OPTIONS','GIT_DIR','GIT_INDEX_FILE','GIT_WORK_TREE'):
        env.pop(key,None)
    env.update(npm_config_cache=str(WORK/'npm-cache'),npm_config_offline='true', npm_config_logs_max='0',PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', QT_QPA_PLATFORM='offscreen',
                PY_COLORS='0', FORCE_COLOR='0', GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',
                npm_config_update_notifier='false',npm_config_audit='false',npm_config_fund='false',
                npm_config_userconfig='/dev/null', CHECKPOINT_DISABLE='1',PRISMA_HIDE_UPDATE_MESSAGE='1',
                PRISMA_GENERATE_SKIP_AUTOINSTALL='1',VIRTUAL_ENV=str(venv),PATH=str(venv/'bin')+':'+env['PATH'])
    for name in ('TMPDIR','HOME','NUMBA_CACHE_DIR','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME',
                 'XDG_STATE_HOME','PYTHONPYCACHEPREFIX','MPLCONFIGDIR','HYPOTHESIS_STORAGE_DIRECTORY','PIP_CACHE_DIR'):
        path=folder/'isolation'/name
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
        env[name]=str(verified(path))
    if expected:
        env.update(FLOWGUARD_PYTHON=str(venv/'bin/python'),PYTHONPATH=str(expected))
    return env

# Installation is separate from both test scripts. Only the reviewed, pinned source trees are accepted.
INSTALL=['npm','ci','--offline','--no-audit','--no-fund','--fetch-retries=0']

def run(folder,root,cwd,env,label,args):
    assert not os.path.lexists(root/'backend/.env')
    assert not {'DATABASE_URL','CENTRAL_DATABASE_URL'} & env.keys()
    assert verified(cwd).is_relative_to(root) and re.fullmatch('[a-z0-9-]+',label)
    if cwd!=root:
        assert cwd in (root/'backend',root/'frontend')
        script=['npm','run','test:unit'] if cwd.name=='backend' else ['npm','test']
        assert args==script or args==INSTALL
        if args==INSTALL:
            assert git(root,'rev-parse','HEAD^{tree}').decode().strip()=='5a5bb99e110aba7b0af5e794108384369fcb06d2'
            clean(root)
            assert env['npm_config_offline']=='true'
    elif (root/'backend/package.json').is_file():
        assert args[0] in ('python','python3') and args[1]=='-B'
        assert env['PYTHONSAFEPATH']=='1'
        if args[2]!='-c':
            assert args[2:5]==['-m','flowguard','check'] or args[2:]==['-m','flowguard','show','--last','--full']
            assert args[5:] in ([],['--static'],['--last','--full']) and env['SCAN_RECEIPT']
            assert env['PYTHONPATH']==str(ROOT/'scan_only')
    with (folder/(label+'.out')).open('xb') as out:
        receipt=folder/(label+'.receipt')
        proc=subprocess.run([WORK/'env313/bin/python','-B','-I',WORK/'tools/reap-processes.py','--receipt',receipt,'--',*args],
                            cwd=cwd,env=env,stdout=out,stderr=subprocess.STDOUT)
    rc=proc.returncode
    assert 0<=rc<=255 and 'fully_drained=True' in receipt.read_text().splitlines()
    assert 'child_exit='+str(rc) in receipt.read_text().splitlines()
    assert not os.path.lexists(root/'backend/.env')
    (folder/(label+'.status')).write_text(str(rc)+'\n')
    clean(root)
    return rc

def check_python(folder,root,env,expected):
    prompt="""import importlib.util,sys
from pathlib import Path
expect=sys.argv[1]
if not expect: assert importlib.util.find_spec('flowguard') is None
else:
 import flowguard
 assert Path(flowguard.__file__).resolve()==Path(expect)/'flowguard/__init__.py'
"""
    for exe in ('python','python3'):
        assert run(folder,root,root,env,'verify-'+exe,[exe,'-B','-c',prompt,str(expected or '')])==0

def saw_static(log,environment,expected):
    rows=[json.loads(line) for line in log.read_text().splitlines()]
    assert rows
    for row in rows:
        assert Path(row['prefix'])==environment and Path(row['executable']).parent==environment/'bin'
        if row['module'] is not None:
            assert expected is not None and Path(row['module'])==expected/'flowguard/__init__.py'
    if expected is None:
        assert not any(r['role']=='static' for r in rows)
        assert any(r['role']=='probe' for r in rows)
    else:
        assert any(r['role']=='static' and r['module'] for r in rows)


def node(folder,root,env,expected):
    for part in ('backend','frontend'):
        package=root/part
        scripts=json.loads((package/'package.json').read_text())['scripts']
        name='test:unit' if part=='backend' else 'test'
        if part=='backend':
            assert scripts['postinstall'] in ('npm run prisma:generate','npm run generate','npx prisma generate')
        else:
            assert 'postinstall' not in scripts
        assert 'pre'+name not in scripts and 'post'+name not in scripts
        cmd=scripts[name].split()
        assert cmd[:2]==['vitest','run'] and not any('integration' in arg for arg in cmd)
        if part=='backend':
            assert len(cmd)==4 and {x.removeprefix('./').rstrip('/') for x in cmd[2:]}=={'tests/unit','flowguard.static.test.mjs'}
        else:assert len(cmd)==2
        tracked=[p.decode().lower() for p in git(package,'ls-files','-z','.').split(b'\0') if p]
        if part=='backend':
            assert not any('tests/integration/' in p and ('tests/unit' in p or 'flowguard.static.test.mjs' in p)
                           for p in tracked)
        else:
            assert not any('tests/integration/' in p for p in tracked)
        modules=package/'node_modules'
        assert not os.path.lexists(modules)
        assert shutil.disk_usage(folder).free>1400000*1024
        install=dict(env, PYTHONPATH='')
        assert run(folder,root,package,install,'install-'+part,INSTALL)==0
        assert verified(modules)==modules and not git(root,'ls-files','--',part+'/node_modules')
        args=['npm','run','test:unit'] if part=='backend' else ['npm','test']
        record=folder/(part+'.cases')
        observed=folder/(part+'.python')
        assert not record.exists() and not observed.exists()
        inject=dict(env, CASE_LIST=str(record), OBSERVED_PYTHON=str(observed),
                    NODE_OPTIONS='--import='+(ROOT/'witness.mjs').as_uri(),
                    PYTHONPATH=str(ROOT/'child_evidence'))
        result=run(folder,root,package,inject,part,args)
        assert record.is_file() and record.stat().st_size
        saw_static(observed,Path(env['VIRTUAL_ENV']),expected)
        assert result in (0,1)
        assert not git(root,'ls-files','--',part+'/node_modules')
        assert verified(modules).parent==package
        shutil.rmtree(modules)
        assert not os.path.lexists(modules)

def application(folder,root,env,expected):
    assert root/'src' == verified(root/'src')
    paths=[str(root/'src'),str(ROOT)]
    if expected:paths.insert(0,str(expected))
    proof=dict(env,STAMP=str(folder/'private.json'),EXPECTED_FG=str(expected or ''),PYTHONPATH=os.pathsep.join(paths))
    args=['python','-B','-m','pytest','-p','observe_native','-q','--tb=short','--color=no','--basetemp='+str(folder/'pytest')]
    if not expected:
        # Previous-generation project explicitly loads the plugin and imports it in one sentinel.
        # Preserve the untouched failure separately, and exclude only that tool-owned test here.
        cfg=__import__('tomllib').loads((root/'pyproject.toml').read_text())
        assert cfg['tool']['pytest']['ini_options']['addopts'].split()==['-ra','-p','flowguard.intent.plugin']
        fixture((root/'tests/test_flowguard_intent.py').read_bytes())
        raw=run(folder,root,root,env,'original',['python','-B','-m','pytest','--collect-only','-q'])
        original=(folder/'original.out').read_bytes()
        assert raw!=0 and b'flowguard.intent.plugin' in original and b'No module named' in original
        args+=['-o','addopts=-ra','--ignore=tests/test_flowguard_intent.py']
    result=run(folder,root,root,proof,'native',args)
    assert result in (0,1)
    record=json.loads((folder/'private.json').read_text())
    assert record['exit']==result and record['bad_source'] is False and not record['errors']
    assert record['finished'] and record['start']['plugins']==int(bool(expected))

