"""Read the existing records in place. Emit counts only, without copying or rewriting any record."""
from pathlib import Path
from contextlib import redirect_stdout
from collections import Counter
import io,json
from flowguard.intent.cli import _request_format_warning

root=Path('.flowguard/requests')
counts=Counter()
for path in sorted(root.glob('*.md')):
    item=json.loads(path.with_suffix('.json').read_bytes())
    label='retired' if (root/'retired'/path.with_suffix('.json').name).exists() else 'current'
    result=io.StringIO()
    with redirect_stdout(result):
        _request_format_warning(item,path.read_bytes())
    lines=result.getvalue().splitlines()
    assert len(lines) <= 1
    counts[label]+=1
    counts[label+'_warned']+=bool(lines)
print(json.dumps(counts,sort_keys=True))
