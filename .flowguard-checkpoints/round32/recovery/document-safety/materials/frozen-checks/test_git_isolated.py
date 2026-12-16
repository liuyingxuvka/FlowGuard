"""Reject accidental borrowing of Git metadata from the launching shell."""
import os,sys
from tempfile import TemporaryDirectory
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import git,archive,assert_local,isolated,verified

with TemporaryDirectory(dir=verified(Path(os.environ['S'])/'equip')) as name:
    base=Path(name)
    for part in ('seed','outside'):
        root=base/part
        root.mkdir()
        git(root,'init','-q')
        (root/'example.py').write_text(part)
        git(root,'add','.')
        git(root,'commit','-qm','Synthetic input')
    outside=base/'outside'
    seed=base/'seed'
    expected=git(seed,'rev-parse','HEAD^{tree}').decode().strip()
    stored=lambda:{p:p.read_bytes() for p in outside.rglob('*') if p.is_file()}
    snapshot=stored()
    os.environ.update(GIT_DIR=str(outside/'.git'),GIT_WORK_TREE=str(outside),
                      GIT_COMMON_DIR=str(outside/'.git'),GIT_INDEX_FILE=str(outside/'.git/index'),
                      GIT_OBJECT_DIRECTORY=str(outside/'.git/objects'),GIT_CONFIG_COUNT='2',
                      GIT_CONFIG_KEY_1='core.worktree',GIT_CONFIG_VALUE_1=str(outside))
    root=base/'project'
    assert 'GIT_INDEX_FILE' not in isolated()
    archive(seed,root,expected)
    assert_local(root)
    assert (root/'example.py').read_text()=='seed'
    assert stored()==snapshot
    print('7 Git overrides discarded, outside copy unchanged')
