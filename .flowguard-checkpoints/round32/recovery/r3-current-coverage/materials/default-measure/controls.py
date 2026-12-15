"""Hand-authored, non-executed source strings. All work is local to this directory."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import json
from io import StringIO
from contextlib import redirect_stdout
sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import HERE, Inventory, aggregate, ordered, measure_pair, YES, NO, UNKNOWN, main, structure
from flowguard.intent.model_views import zod_bounds

PY = '''from dataclasses import dataclass, field
from pydantic import BaseModel, Field
@dataclass(frozen=True)
class Bill:
    due: int
    fee: int = 42
    free: int | None
    items: list[int] = field(default_factory=list)
class Form(BaseModel):
    amount: int
    score: int = Field(...)
    tax: float = 1.5
    due: int
def total(b: Bill, f: Form, loose):
    a = getattr(b, "due", 4) or 9
    b2 = getattr(b, "fee", 4)
    b3 = getattr(b, "free", 4)
    b4 = getattr(b, "items", [])
    a2 = f.amount or 1
    a3 = getattr(f, "score", 9)
    a4 = f.tax or 1.1
    c = loose.get("due", 42)
    d = getattr(b, "due", 0), getattr(f, "due", 1)
    e = "中", getattr(b, "due", 0), getattr(b, "due", 1)
    h = b.due
    return 0
raise RuntimeError("No project code should be run")
'''
PRISMA = '''model Box {
  id Int @id
  count Int
  spare Int?
  labels String[]
  owner Actor @relation(fields: [id], references: [id])
}
model Actor {
  id Int @id
  boxes Box[]
}
'''
TS = '''import type { Box as Bag } from '@prisma/client'
import { z } from 'zod'
const S = z.object({ total:z.number().min(0), opt:z.number().optional(), title:z.string(), value:z.any() })
function go(x: Bag, input: z.infer<typeof S>, unknown: object) {
  const a = x.count ?? 4
  const b = x.spare ?? 99
  const c = x.labels || []
  const d = x.owner ?? {}
  const e = input.total || 1
  const f = input.opt ?? 9
  const g = unknown.count ?? 3
  const h = x['count'] ?? 3
  const q = input.value ?? 1
  const same = "春天", one = x.count ?? 2, two = x.count ?? 3
  return (x.count)
}
function unrelated(x: {count:number}) { return x.count ?? 3 }
function assigned(box: Bag) { box.count ??= 1; box.count ||= 2 }
'''
JS = '''import { z } from 'zod'
const Profile = z.object({ want:z.string(), extra:z.string().default('') })
const value = Profile.parse(input)
const a = value.want ?? 'missing'
const b = value.extra ?? 'missing'
function a2(value) {return value.want || 'unknown'}
'''

def fixture(folder, files):
    folder.mkdir()
    for path, data in files.items():
        file = folder / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(data.encode())
    return folder


def check():
    with TemporaryDirectory(dir=HERE) as temp:
        base = Path(temp)
        first = fixture(base/'a', {'example.py': PY, 'tests/test_synthetic.py': PY, 'docs/archive.py': PY})
        second = fixture(base/'b', {'schema.prisma': PRISMA, 'code.ts': TS.replace('\n', '\r\n'), 'player.js': JS,
                                    'additional.tsx':"const f = (x: unknown) => <p>{x?.label ?? '!'}</p>"})
        results = measure_pair(first, second)
        a, b = results
        def verify(inv, file, groups):
            expected = sorted((number, family, status) for (family, status), numbers in groups.items() for number in numbers)
            actual = sorted((site[2], *row) for site, row in inv.reads.items() if site[1] == file)
            assert actual == expected, (actual, expected)
        verify(a, 'example.py', {
            ('dataclass', YES): [15,24,24], ('dataclass', NO): [16,17,18],
            ('pydantic', YES): [19,20], ('pydantic', NO): [21], ('mixed', UNKNOWN): [22,23,23]})
        verify(b, 'code.ts', {
            ('prisma',YES): [5,12,14,14,18,18], ('prisma',NO): [6,7,8], ('prisma',UNKNOWN): [11,17],
            ('zod',YES): [9], ('zod',NO): [10], ('zod',UNKNOWN): [13]})
        verify(b, 'player.js', {('zod',YES): [4], ('zod',NO): [5], ('zod',UNKNOWN): [6]})
        verify(b, 'additional.tsx', {('unlinked', UNKNOWN): [1]})
        assert a.files['test_or_archive'] == 2 and len(a.reads) == 12
        assert ordered(results) == ordered(measure_pair(first, second))
        summary = aggregate(results)
        assert summary['candidates'] == 13 and summary['insufficient_sample']
        for marker in ('example.py','code.ts','Profile','Bill','Actor','Box', 'Bag', 'Form', '春天', 'test_synthetic', str(HERE)):
            assert marker not in json.dumps(summary, ensure_ascii=False)
        (first/'bad.py').write_text('def incomplete(\n')
        assert aggregate(measure_pair(first, second))['incomplete_parse']
        (first/'link').symlink_to(first/'example.py')
        try:
            measure_pair(first, second)
        except ValueError:
            pass
        else:
            raise AssertionError('symbolic link not rejected')

    with TemporaryDirectory(dir=HERE) as temp:
        base = Path(temp)
        first = fixture(base/'a', {
            'classes.py': """import dataclasses as dc
import pydantic as p
@dc.dataclass
class Price:
    units: int
class Order(p.BaseModel):
    fee: int
""",
            'use.py': """from classes import Price, Order
def use(p: Price, o: Order):
    return getattr(p,'units',0), o.fee or 1
def loose(p: Price, q):
    return getattr(p,'units',0), getattr(q,'units')
"""})
        second = fixture(base/'b', {
            'schema.prisma': PRISMA,
            'a.tsx': """import type {Box} from '@prisma/client'
function read(o:any) { return <b>{o.count ?? 0}</b> }
function typed(x: Box) { return <b>{x.count ?? 0}</b> }
function optional(x: Box|null) {return x?.count ?? 0}
function local(x: Box) { return [1].map(x=>x.count ?? 0) }
""",
            'b.ts': """import {z} from 'zod'
function shadow(z:any) {
    const S = z.object({ miss:z.number() })
    const value = S.parse(data)
    return value.miss ?? 4
}
const Other = z.object({count:z.number()})
"""})
        results = measure_pair(first, second)
        verify(results[0], 'use.py', {('dataclass',YES): [3], ('pydantic',YES): [3], ('dataclass',UNKNOWN): [5]})
        verify(results[1], 'a.tsx', {('mixed',UNKNOWN): [2,4,5], ('prisma',YES): [3]})
        verify(results[1], 'b.ts', {('unlinked',UNKNOWN): [5]})
        sink = StringIO()
        with redirect_stdout(sink):
            status = main(['--frozen-pair', str(first), str(second)])
        assert status == 0 and json.loads(sink.getvalue()) == aggregate(results)
        sink = StringIO()
        with redirect_stdout(sink):
            status = main(['--frozen-pair', str(first), str(first)])
        assert status == 2 and json.loads(sink.getvalue()) == {'error':'snapshot_or_map_unavailable'}

    # Two different contracts with indistinguishable pieces of map evidence.
    with TemporaryDirectory(dir=HERE) as temp:
        base = Path(temp)
        source = fixture(base/'src', {
            'model.ts': """import {z} from 'zod'
const S = z.object({ a:z.number().min(1), b:z.number().min(1).optional() })
function go(x: z.infer<typeof S>) { return x.a ?? 1 }
""", 'model.py': """from dataclasses import dataclass
@dataclass
class Bill:
    due: int
def read(b: Bill):
    return getattr(b, 'due'), getattr(b, 'due', 0)
"""})
        graph = structure.build(source, base/'map.sqlite', workers=1)
        try:
            rows = graph.field_reads()
            assert len(rows) == 2 and rows[0] == rows[1] and 'column' not in rows[0]
            bounds = zod_bounds(graph, schema='S')
            assert {(key, label) for _, _, key, label in bounds} == {('a','1 <= a'), ('b','1 <= b')}
            picked = [row for row in graph._syntax('symbol_reads') if row.get('text') == 'x.a']
            assert len(picked) == 1 and picked[0]['resolved'] is None
        finally:
            graph.close()

    # Check exact cutoffs, duplicate-site handling, ordering across projects and insertion order.
    for n in (0, 29, 30, 100, 101):
        def generated(sequence):
            x, y = Inventory('A'), Inventory('B')
            for inv in (x, y):
                inv.declare('dataclass', 'X', 'r', YES)
            for i in sequence:
                inv = (x,y)[i%2]
                for _ in range(2):
                    inv.add('control.py', (i+1,1,i+1,7), 'r', 'X')
            return aggregate([x,y])
        row = generated(range(n))
        assert row == generated(reversed(range(n)))
        assert row['candidates'] == n and row['over_limit'] == (n>100)
        assert row['insufficient_sample'] == (n < 30) and len(set(row['sample'])) == min(30,n)
        assert not row['manual_complete'] and not row['all_name_links_verified']
    print('synthetic controls passed')

if __name__ == '__main__':
    check()
