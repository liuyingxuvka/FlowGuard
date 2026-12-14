"""Exercise opt-in discovery on unmarked long files and verify current SQL declarations."""
from pathlib import Path
from contextlib import contextmanager, closing
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json

from flowguard.intent import docs
from flowguard.structure import build
from tests.intent_engine.test_reference_docs import SQL, COMMENT, _write, _notes

opener = Path.open
reads=[]
@contextmanager
def measured(path, *args, **kwargs):
    class Reader:
        def read(self, *a, **kw):
            raw = f.read(*a, **kw)
            reads.append(len(raw))
            return raw
    with opener(path,*args,**kwargs) as f:
        yield Reader() if path.name.startswith('long-') else f

with TemporaryDirectory() as d:
    root = Path(d)
    files = {f'long-{i}.md': '# Ideas\n' + 'x' * 131072 + '\n' for i in range(8)}
    for key, value in files.items(): (root/key).write_bytes(value.encode())
    total = sum((root / name).stat().st_size for name in files)
    with patch.object(Path, 'open', measured):
        assert not docs.documents(root, references=True, first=True)
    print(json.dumps(dict(unmarked=len(files),file_bytes=total,bytes_returned=sum(reads),reads=reads)))
    assert len(reads)==8 and max(reads)<=64
    _write(root, {'guide.md': COMMENT+'\n'.join(['`bins.state` values A, B','`bins.fill_rate` range 0–1'])+'\n'})
    for suffix, expected in [
        ('', 2), ('ALTER TABLE bins ADD COLUMN msg TEXT;\n',2),
        ('ALTER TABLE bins DROP COLUMN state;\n',1), ('DROP TABLE bins;\n',0),
        ('ALTER TABLE bins DROP CONSTRAINT limits;\n',0)
    ]:
        (root/'schema.sql').write_text(SQL+suffix,encoding='utf-8')
        with closing(build(root)) as graph:
            found = len(_notes('\n'.join(docs.document_lines(graph,'guide.md',full=True))))
        print(json.dumps(dict(suffix=suffix.strip(),expected=expected,actual=found)))
        assert expected==found
