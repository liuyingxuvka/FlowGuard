"""Read only public FlowGuard Git objects. Print locations and counts, never project inputs."""
import ast
from collections import defaultdict
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

ROOT = Path(os.environ['WORK']) / 'FlowGuard'
BASE = '1978ef770b86001ab427941ea8888c304fefbe3d'
OLD = '9024b7bdf27eb04ee84496d70427e5a187e0b57a'
CHECKPOINT = '116b6092b3c08bc4de9765f11f038bbd7d667c6b'
PROD = 'flowguard/'
INTENT = PROD + 'intent/'
RUNTIME = INTENT + 'runtime.py'
REQUESTS = PROD + 'map/requests.py'
API = PROD + 'structure/api.py'
ZERO = {
    INTENT+'cells.py': ['_ckey'],
    INTENT+'deps.py': ['comparison_inputs'],
    INTENT+'plugin.py': ['_metadata_value'],
    RUNTIME: ['_binding', '_resolve', '_chain', '_definition', '_literal_equal',
              'Patch.callable', 'Runtime.observer_issues', 'Runtime.axes'],
    API: ['MapHandle._prisma_client'],
}
WRAPPERS = {
    INTENT+'cache.py': ['read_last'],
    INTENT+'sources.py': ['catalog_loosened'],
    REQUESTS: ['retired_requests', 'request_state'],
}
EXTRA = {
    INTENT+'anchor_syntax.py': ['Anchor.contexts'],
    INTENT+'flow.py': ['Capture.on_trace', 'Capture.close'],
    INTENT+'owners.py': ['Change.callees'],
    API: ['MapHandle.blocks', 'MapHandle.literal_sets', 'MapHandle.moved'],
}
WATCH = {q: (kind, path) for kind, group in [('zero', ZERO), ('wrapper', WRAPPERS), ('hold', EXTRA)]
         for path, items in group.items() for q in items}
LEAVES = {q.split('.')[-1]: q for q in WATCH}
assert len(WATCH) == len(LEAVES)
LOOK = re.compile(r'\b(' + '|'.join(LEAVES) + r')\b')
FUNC = ast.FunctionDef, ast.AsyncFunctionDef

def git(*args):
    return subprocess.check_output(['git','--no-optional-locks','-C',str(ROOT),*args])
def oid(spec):
    return git('rev-parse','--verify','--end-of-options',spec+'^{commit}').decode().strip()
def public_files(rev):
    # Exclude all archives and saved owner records. No checkout, no cache, no plugin discovery.
    names = ['flowguard','tests','scripts','docs','.agents','.github','examples',
             'pyproject.toml','AGENTS.md','README.md','README.zh-CN.md','CHANGELOG.md',
             '.flowguard/ledger.toml','.flowguard/ci.yml','.flowguard/rules.toml','.flowguard/known.toml']
    names = git('ls-tree','-r','--name-only','-z',rev,'--',*names).decode().split('\0')
    # Use exact blobs. Do not run a working-tree filter or copy saved material.
    names = [n for n in names if n and '/.flowguard/requests/' not in '/'+n and
             (n.endswith(('.md','.py','.mjs','.js','.ts','.toml','.yml','.txt','.yaml')) or n.startswith('flowguard/'))]
    inp = ''.join(rev+':'+n+'\n' for n in names).encode()
    blobs = io.BytesIO(subprocess.check_output(['git','--no-optional-locks','-C',str(ROOT),
                                               'cat-file','--batch'],input=inp))
    for name in names:
        sha,typ,size = blobs.readline().split()
        assert typ == b'blob'
        content = blobs.read(int(size))
        assert blobs.read(1) == b'\n'
        yield name, content.decode('utf-8-sig',errors='replace')
    assert not blobs.read()

def counts(hits):
    result = defaultdict(list)
    for p, line in hits:
        result[p].append(line)
    return {p: sorted(v) for p,v in sorted(result.items())}

def scan(rev):
    rev = oid(rev)
    defs, loads, attrs, imports, strings, raw, non_py, all_defs = {}, defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), {}
    prod_py = 0
    for path, source in public_files(rev):
        prod = path.startswith(PROD) and not path.endswith('.test.mjs')
        if path.endswith('.py') and prod:
            prod_py += 1
        elif not LOOK.search(source):
            continue
        for line,text in enumerate(source.splitlines(), 1):
            for match in LOOK.finditer(text):
                name = match[0]
                if name in {'close','axes','blocks','moved','contexts','callees','callable'} and not re.search(
                        r'(\.|def\s+|["\x27])'+name+r'\b',text):
                    continue
                (raw if path.endswith('.py') else non_py)[name].append((path,line))
        if not path.endswith('.py') or not (prod or path.startswith(('tests/','scripts/'))):
            continue
        tree = ast.parse(source)
        if prod:
            for obj in [tree]+[n for n in tree.body if isinstance(n,ast.ClassDef)]:
                for node in obj.body:
                    if not isinstance(node,FUNC):
                        continue
                    qual = node.name if obj is tree else obj.name+'.'+node.name
                    if obj is tree:
                        all_defs[path,node.name] = (node.lineno,node.end_lineno)
                    if qual in WATCH and path == WATCH[qual][1]:
                        start = min([node.lineno] + [a.lineno for a in node.decorator_list])
                        body = '\n'.join(source.splitlines()[start-1:node.end_lineno])
                        defs[qual] = dict(path=path, start=start, definition=node.lineno, end=node.end_lineno,
                                          sha256_no_final_lf=sha256(body.encode()).hexdigest())
        for n in ast.walk(tree):
            if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load):
                loads[n.id].append((path,n.lineno))
            elif isinstance(n,ast.Attribute):
                attrs[n.attr].append((path,n.lineno, getattr(n.value,'id','')))
            elif isinstance(n,ast.ImportFrom):
                for alias in n.names:
                    imports[alias.name].append((path,n.lineno,(n.module or '').split('.')[-1],alias.asname or alias.name))
            elif isinstance(n,ast.Constant) and isinstance(n.value,str):
                # Keep only literal identifiers or qualified suffixes, plus broader raw lines separately.
                name = n.value.rsplit('.',1)[-1]
                if name in LEAVES:
                    strings[name].append((path,n.lineno))
    def edges(path,name,left,right,method):
        # Any attribute or matching from-import is a conservative reference, including a passed callback.
        # Account for aliased imports and local shadowing by keeping ambiguous uses for review.
        hits = [(p,l) for p,l,obj in attrs[name]]
        relevant = [(p,l,k) for p,l,mod,k in imports[name] if mod==Path(path).stem]
        if not method:
            imported = {(p,k) for p,l,k in relevant}
            hits += [(p,l) for p,l in loads[name] if p == path]
            for p,k in sorted(imported):
                if p!=path:
                    hits += [(f,l) for f,l in loads[k] if f==p]
        return ([(p,l) for p,l in hits if p!=path or not left<=l<=right],
                [(p,l) for p,l in hits if p==path and left<=l<=right],
                [(p,l) for p,l,k in relevant])
    shortlist = []
    for (path,name),(a,b) in sorted(all_defs.items()):
        if name.startswith(('__','pytest_')) or path.endswith(('probe.py','flow_paths.py')):
            continue
        refs,_,imp = edges(path,name,a,b,False)
        if not any(p.startswith(PROD) for p,l in refs+imp) and any(p.startswith('tests/') for p,l in refs):
            shortlist.append([path,name])
    result = dict(commit=rev, tree=git('rev-parse',rev+'^{tree}').decode().strip(), product_python_files=prod_py,
                  module_level_test_only_excluding_protocols_probe_and_paths=shortlist, symbols={})
    for qual,(kind,path) in WATCH.items():
        name = qual.split('.')[-1]
        if qual not in defs:
            result['symbols'][qual] = {'missing':True}
            continue
        row = defs[qual]
        refs,internal,imp = edges(path,name,row['start'],row['end'],'.' in qual)
        if qual == 'Capture.close':
            # Bound this observation to the receiver names. Never infer general absence from this.
            row['all_close_product_locations'] = counts([(p,l) for p,l in refs if p.startswith(PROD)])
            refs = [(p,l) for p,l,receiver in attrs['close'] if receiver in {'capture','recorder'}]
        row.update(category=kind, production=counts([(p,l) for p,l in refs if p.startswith(PROD)]),
                   tests=counts([(p,l) for p,l in refs if p.startswith('tests/')]),
                   scripts=counts([(p,l) for p,l in refs if p.startswith('scripts/')]),
                   test_uses=sum(p.startswith('tests/') for p,l in refs),
                   imports=counts(imp), inside=counts(internal),
                   product_literal_tokens=counts([(p,l) for p,l in strings[name] if p.startswith(PROD)]))
        if kind!='hold':
            row['other_product_text'] = counts([(p,l) for p,l in raw[name] if p.startswith(PROD) and
                   not (p==path and row['start']<=l<=row['end']) and (p,l) not in refs+imp])
            row['non_python'] = counts(non_py[name])
            row['noncode_test_mentions'] = counts([(p,l) for p,l in raw[name] if p.startswith('tests/') and (p,l) not in refs+imp])
        result['symbols'][qual] = row
    keep = [row for row in defs.values() if row['category']=='zero']
    result.update(zero_symbols_defined=len(keep),
        zero_body_lines=sum(r['end']-r['definition']+1 for r in keep),
        zero_lines_including_decorators=sum(r['end']-r['start']+1 for r in keep),
        runtime_safe_loads=counts([(p,l) for p,l in loads['_SAFE'] if p==RUNTIME]),
        runtime_textwrap_loads=counts([(p,l) for p,l in loads['textwrap'] if p==RUNTIME]),
        runtime_safe_imports=counts([(p,l) for p,l,m,k in imports['_SAFE'] if m=='runtime']),
        safe_attributes=counts([(p,l) for p,l,k in attrs['_SAFE']]))
    return result

def deltas():
    evidence = {}
    for rev, pattern, direction in [
        ('c7498d24',r'\b(_metadata_value|comparison_inputs|_binding|_resolve|_chain|_definition|_literal_equal|callable|axes)\(|\b_SAFE\b','-'),
        ('2a91aa45',r'\.(observer_issues|on_trace|close)\b','-'),
        ('d744d70e',r'\._prisma_client\(','-'),
        ('25f541e1',r'\b_ckey\(','+'),
        ('2785edda',r'\.read_last\(','-'),
        ('65d56dcb',r'\bcatalog_loosened\(','-'),
        ('e3cbc4c6',r'\bretired_requests\(','-'),
        ('daec8a18',r'\brequest_state\(','-'),
        ('a7e04f30',r'\brequest_state\(','+'),
        ('c246da60',r'\.contexts\b','-'),
        ('341f92fc',r'\.callees\(','-'),
    ]:
        sha=oid(rev)
        rows=defaultdict(list)
        for line in git('diff','--no-ext-diff','--no-textconv','--unified=0',sha+'^',sha,'--','flowguard').decode().splitlines():
            if line.startswith('diff --git '):
                path=line.split()[2][2:]
            elif line.startswith('@@ '):
                before,after=map(int,re.match(r'@@ -(\d+)(?:,\d+)? \+(\d+)',line).groups())
            elif line[:1] in ('+','-') and not line.startswith(('+++','---')):
                if line.startswith(direction) and not line[1:].lstrip().startswith(('def ', 'class ', '#')) or (
                    rev=='25f541e1' and line.startswith('+def _ckey')):
                    match = re.search(pattern,line)
                    if match and (rev!='25f541e1' or path.endswith('cells.py')):
                        rows[match[0].strip('.(')].append((path,before if direction=='-' else after))
                if line.startswith('-'): before+=1
                else: after+=1
        evidence[sha] = {'side': 'parent removed lines' if direction=='-' else 'added lines',
                         'text_matches': {k: counts(v) for k,v in sorted(rows.items())}}
    return evidence

if __name__ == '__main__':
    assert oid('v7.0.0') == BASE
    data = {'snapshots':[scan(rev) for rev in (sys.argv[1:] or [BASE,OLD,CHECKPOINT])], 'diffs':deltas()}
    print(json.dumps(data,ensure_ascii=False,indent=2,sort_keys=True))
