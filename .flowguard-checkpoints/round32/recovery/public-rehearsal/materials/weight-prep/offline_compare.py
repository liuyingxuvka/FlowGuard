"""Offline two-tree static audit. Reads committed blobs, never executes inspected code."""
import argparse
import ast
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
PIN = '1978ef770b86001ab427941ea8888c304fefbe3d'
CATALOG = HERE / 'forms_70.review.json'
CATALOG_SHA = 'eaeeaf415d3ed69517541b120cf2b0920ea972f939b4f766d5f8548988493af1'
GROUPS = ('forms', 'within_form_controls', 'read_only_or_out_of_scope')
OPTIONS = ('visible_options', 'manually_parsed_public_options', 'compatibility_only_options', 'refusal_only_options')
CLI = 'flowguard/intent/cli.py'
SKILL = '.agents/skills/flowguard/SKILL.md'
AGENTS = 'AGENTS.md'
CAPS = {'GW1': (4058, 67), 'GW2': (2042, 10), 'GW2b': (1045, 7)}

def need(value, reason):
    if not value:
        raise ValueError(reason)

def digest(data):
    return sha256(data).hexdigest()

def dumps(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + '\n'

def unique(pairs):
    need(len(dict(pairs)) == len(pairs), 'duplicate JSON keys')
    return dict(pairs)

def load(path):
    return json.loads(path.read_bytes().decode(), object_pairs_hook=unique)

class Tree:
    """Snapshot by immutable tree id. Source code, tracked text and provenance only."""
    def __init__(self, repo, rev):
        self.repo = repo
        self.tree = self.git('rev-parse','--verify','--end-of-options',rev+'^{tree}').strip().decode()
        tag = self.git('rev-parse','--verify','--end-of-options',rev+'^{}').strip().decode()
        self.source = tag if self.git('cat-file','-t',tag).strip()==b'commit' else self.tree
        self.blobs = {}
        for line in self.git('ls-tree','-r','-z',self.tree,'--','flowguard','AGENTS.md','.agents/skills/flowguard',
                             'README.md','README.zh-CN.md','pyproject.toml','tests','docs').split(b'\0'):
            if not line: continue
            attrs, name = line.split(b'\t',1)
            mode,kind,oid = attrs.split()
            if mode in (b'100644',b'100755') and kind==b'blob':
                self.blobs[name.decode('utf-8')] = oid.decode()
        self.cache = {}

    def git(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_OPTIONAL_LOCKS='0',
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0')
        result=subprocess.run(['git','--no-replace-objects','-C',str(self.repo),*args], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env)
        need(result.returncode==0, 'cannot read local Git object via '+args[0])
        return result.stdout

    def raw(self,path):
        need(path in self.blobs,'missing regular blob: '+path)
        if path not in self.cache:
            self.cache[path]=self.git('cat-file','blob',self.blobs[path])
        return self.cache[path]

    def module(self,path):
        return ast.parse(self.raw(path),filename=path)

def assign(tree,name,optional=False):
    found=[st.value for st in tree.body if isinstance(st,(ast.Assign,ast.AnnAssign))
           and any(isinstance(k,ast.Name) and k.id==name for k in (st.targets if isinstance(st,ast.Assign) else [st.target]))]
    if optional and not found: return None
    need(len(found)==1, 'missing or duplicate constant '+name)
    return found[0]

def literal(tree,name):
    return ast.literal_eval(assign(tree,name))

def function(tree,name):
    found=[st for st in tree.body if isinstance(st,ast.FunctionDef) and st.name==name]
    need(len(found)==1,'unexpected function declaration: '+name)
    return found[0]

def region(raw, label):
    start,end = [('<!-- flowguard:'+label+part+' -->\n').encode() for part in ('start','end')]
    lines=raw.splitlines(keepends=True)
    need(raw.count(start.rstrip())==raw.count(end.rstrip())==lines.count(start)==lines.count(end)==1,
         'absent, ambiguous or unterminated '+(label or 'rules')+' delimiters')
    a,b=lines.index(start),lines.index(end)
    need(a+1 < b and b''.join(lines[a+1:b]).strip(),'empty or misordered '+(label or 'rules')+' block')
    return b''.join(lines[a:b+1])

def static(snapshot):
    results={}
    def checked(path):
        raw=snapshot.raw(path)
        need(raw.strip() and b'\r' not in raw and b'\x00' not in raw,'missing text or non-LF bytes: '+path)
        raw.decode('utf-8')
        return raw
    for gate,(cap,size) in CAPS.items():
        try:
            if gate=='GW1':
                data=checked(SKILL)
            else:
                data=region(checked(AGENTS),'' if gate=='GW2' else 'owner-')
                need(b'<!-- flowguard:' not in b''.join(data.splitlines()[1:-1]),'nested instructions')
                if gate=='GW2':
                    need(literal(snapshot.module(CLI),'PROJECT_RULES').encode()==data,'stored block differs from PROJECT_RULES')
            n=len(data.splitlines())
            results[gate]=dict(bytes=len(data),lines=n,sha256=digest(data),bytes_cap=cap,lines_cap=size,
                               status='pass' if len(data)<=cap and n<=size else 'fail')
        except (ValueError,TypeError,AttributeError,SyntaxError) as e:
            results[gate]=dict(status='missing',reason=str(e))
    return results

def comparator(before,after):
    return dict(added=sorted(set(after)-set(before)),removed=sorted(set(before)-set(after)),
                changed=sorted(k for k in set(before)&set(after) if before[k]!=after[k]))

def cli(snapshot):
    module=snapshot.module(CLI)
    main=function(module,'main')
    result={key:[] for key in (*OPTIONS,'command_names','operations','positionals')}
    result.update(source=snapshot.source,tree=snapshot.tree)
    scopes={'parser':''}
    handled=set()
    manual=[]
    for st in main.body:
        if isinstance(st,ast.If) and isinstance(st.test,ast.Compare) and isinstance(st.test.left,ast.Constant):
            if any(isinstance(c,ast.Name) and c.id=='argv' for c in st.test.comparators):
                spelling=st.test.left.value
                need(isinstance(spelling,str) and spelling.startswith('-'),'non-literal manual option')
                manual.append(spelling)
                result[OPTIONS[1]].append(dict(scope='',spelling=spelling,line=st.lineno))
        if isinstance(st,ast.Expr): target,call=None,st.value
        elif isinstance(st,ast.Assign) and isinstance(st.targets[0],ast.Name): target,call=st.targets[0].id,st.value
        else: continue
        if not isinstance(call,ast.Call): continue
        name=ast.unparse(call.func)
        kind=name.rsplit('.',1)[-1]
        if kind not in ('add_parser','add_subparsers','add_argument'): continue
        need(all(k.arg and k.arg!='aliases' for k in call.keywords),'dynamic parser or alias requires review')
        handled.add(call)
        parent=scopes[name.split('.')[0]] if '.' in name else ''
        if kind=='add_subparsers':
            scopes[target]=parent
            continue
        args=[ast.literal_eval(arg) for arg in call.args]
        need(args and all(isinstance(arg,str) and arg for arg in args),'nonliteral parser entry')
        if kind=='add_parser':
            need(len(args)==1,'unclassified alias')
            if parent:
                need(parent in result['command_names'],'deeper operation layout requires review')
                result['operations'].append(dict(scope=parent,name=args[0],line=st.lineno))
            else: result['command_names'].append(args[0])
            if target: scopes[target]=(parent+' '+args[0]).strip()
            continue
        action=next((ast.unparse(k.value) for k in call.keywords if k.arg=='action'),'')
        need(action in ('',"'store_true'","'store_false'","'store'","'append'","'version'","'count'",
                        '_KindOption','_RemovedOption'),'unreviewed parser action '+action)
        for spelling in args:
            tab=({'_KindOption':OPTIONS[2], '_RemovedOption':OPTIONS[3]}.get(action,OPTIONS[0])
                 if spelling.startswith('-') else 'positionals')
            result[tab].append(dict(scope=parent,spelling=spelling,line=st.lineno))
    wrapper=function(main,'add_parser')
    delegated=[n for n in ast.walk(wrapper) if isinstance(n,ast.Call) and ast.unparse(n.func)=='commands.add_parser']
    need(len(delegated)==1 and 'aliases' not in ast.unparse(wrapper),'unsupported command wrapper')
    calls={n for n in ast.walk(main) if isinstance(n,ast.Call)
           and ast.unparse(n.func).rsplit('.',1)[-1] in ('add_argument','add_subparsers','add_parser')}
    need(calls==handled|set(delegated),'uninspected parser declarations')
    need(len(handled)>0 and len(result['command_names'])>0,'empty CLI')
    need(set(n.value for n in ast.walk(main) if isinstance(n,ast.Constant) and isinstance(n.value,str)
             and re.fullmatch(r'--[\w-]+|-\w',n.value)) <=
         {r['spelling'] for opt in OPTIONS for r in result[opt]},'unclassified option spelling')
    early=[]
    for statement in main.body:
        if isinstance(statement,ast.Assign) and isinstance(statement.value,ast.Call) and ast.unparse(statement.value.func)=='argparse.ArgumentParser':
            break
        early.extend(n.value for n in ast.walk(statement) if isinstance(n,ast.Constant) and isinstance(n.value,str)
                     and re.fullmatch(r'--[\w-]+|-\w',n.value))
    need(set(early)==set(manual),'unclassified manual options')
    need(sorted(result['command_names'])==sorted(literal(module,'COMMANDS')),'command list and parser disagree')
    result['refusal_only_commands']=sorted(set(literal(module,'REMOVED_COMMANDS'))|set(literal(module,'EARLIER_COMMANDS')))
    rows=cli_rows(result)
    expected=sum(len(r) for k,r in result.items() if k not in ('source','tree'))
    need(len(rows)==expected,'duplicated CLI rows')
    counts=dict(commands=len(result['command_names']),operations=len(result['operations']))
    flags=[]
    for k,group in zip(('visible','public','accepted'),OPTIONS):
        flags.extend(row['spelling'] for row in result[group])
        counts[k+'-distinct']=len(set(flags))
        counts[k+'-scoped']=len(flags)
    result['counts']=counts
    return result

def cli_rows(inv):
    rows={k:'command' for k in inv['command_names']}
    rows.update({k:'refusal_only_commands' for k in inv['refusal_only_commands']})
    rows.update({r['scope']+' '+r['name']:'operation' for r in inv['operations']})
    for key in (*OPTIONS,'positionals'):
        rows.update({(r['scope']+' '+r['spelling']).strip():key for r in inv[key]})
    return rows

def surface_hints(s):
    """Names that need manual dispatch review. A field or enum is not by itself a separate grammar."""
    hints={}
    for path,names in {
        'intent/sources':('ACTS','RULE_KEYS','KNOWN_KEYS','REVIEW_KEYS'),
        'intent/docs':('KINDS','MARKER','GENERATE','END'),
        'intent/anchor_syntax':('_HEAD','_FOREIGN_HEAD','_DATA_OWNER'),
        'intent/ledger':('FIELDS','REVIEWED','_LEGACY_RULE_MARKERS'),
        'intent/loader':('LITERAL_CALLS',),
        'intent/__init__':('__all__',),
        'map/requests':('KINDS','REPLIES','CHOICE_FIELDS','RETIRE_FIELDS'),
        'structure/store':('FLOWGUARD_KEYS',),
    }.items():
        tree=s.module('flowguard/'+path+'.py')
        for name in names:
            value=assign(tree,name,optional=True)
            if value is not None:
                dots=sorted({node.value for node in ast.walk(value) if isinstance(node,ast.Constant)
                             and isinstance(node.value,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*',node.value)})
                hints[path+':'+name]={'names':dots,'digest':digest(ast.dump(value).encode())}
    for st in s.module('flowguard/intent/api.py').body:
        if isinstance(st,ast.FunctionDef) and not st.name.startswith('_'):
            hints['intent/api.py:'+st.name]={'names':[arg.arg for arg in st.args.posonlyargs+st.args.args+st.args.kwonlyargs],
                                              'digest':digest(ast.dump(st.args).encode())}
    for st in s.module(CLI).body:
        if isinstance(st,ast.ClassDef) and st.name.endswith('Option'):
            hints['intent/cli.py:'+st.name]={'digest':digest(ast.dump(st).encode())}
    return hints

def inventory_rows(inv):
    rows={}
    for key in GROUPS:
        for row in inv[key]:
            name=row['id']
            need(isinstance(name,str) and name.strip() and name not in rows,'duplicate or empty form id')
            rows[name]=(key,row)
    return rows

def signatures(s):
    # Enumeration is deliberately partial. The remaining semantics need review against the exact tree.
    src=s.module('flowguard/intent/sources.py')
    api=s.module('flowguard/intent/api.py')
    config=literal(s.module('flowguard/structure/store.py'),'FLOWGUARD_KEYS')
    rows={}
    def surface(key, owner, entries, group='forms'):
        for entry in entries:
            name=key+entry
            need(name not in rows,'duplicate form registration')
            rows[name]=dict(owner=owner,group=group)
    surface('config.','flowguard/structure/store.py:FLOWGUARD_KEYS',set(config)-{'ledger'})
    if 'ledger' in config:
        fields=[]
        for n in ast.walk(function(s.module('flowguard/intent/config.py'),'load_config')):
            if isinstance(n,ast.BinOp) and isinstance(n.op,ast.Sub) and ast.unparse(n.left)=='set(ledger)':
                fields.extend(ast.literal_eval(n.right))
        need(fields,'cannot resolve ledger table fields')
        surface('config.ledger.','flowguard/intent/config.py:load_config',fields)
    surface('catalog.known.','flowguard/intent/sources.py:ACTS',literal(src,'ACTS'))
    surface('markdown.generate.','flowguard/intent/docs.py:KINDS',literal(s.module('flowguard/intent/docs.py'),'KINDS'))
    surface('catalog.rule.','flowguard/intent/sources.py:RULE_KEYS',set(literal(src,'RULE_KEYS'))-{'text','source'})
    public=literal(s.module('flowguard/intent/__init__.py'),'__all__')
    exports={'states':'states','flow':'flow','Node':'flow.node','Read':'flow.read','Relation':'flow.relation',
             'rule':'rule','row':'row','Refused':'refused'}
    surface('sdk.','flowguard/intent/__init__.py:__all__',
            [exports.get(k,k) for k in public if k not in ('IntentError','D')])
    args=function(api,'rule').args
    names=[arg.arg for arg in args.posonlyargs+args.args+args.kwonlyargs]
    surface('sdk.rule.','flowguard/intent/api.py:rule',
            [name for name in names if name not in ('id','decides','source','fields')],'within_form_controls')
    raw=s.raw('flowguard/intent/anchor_syntax.py')
    if re.search(rb'flowguard:[^\n]{0,75}\brule\b',raw):
        surface('comment.','flowguard/intent/anchor_syntax.py',['rule'])
    return rows

def catalog_counts(f):
    return {'forms-only':len(f['forms']),'forms-and-controls':len(f['forms'])+len(f['within_form_controls']),
            'excluded':len(f['read_only_or_out_of_scope']),
            'by_category':dict(sorted(Counter(r['category'] for r in f['forms']).items()))}

def reviewed_form_rows(snapshot, baseline, found, removed, supplied):
    need(supplied['tree']==snapshot.tree and supplied['source']==snapshot.source,'review is for another tree or commit')
    need(supplied['basis_sha256']==CATALOG_SHA,'review uses a different form convention')
    need(supplied['reviewed_complete'] is True and supplied['reviewer'].strip(),'inventory has not been reviewed')
    current=inventory_rows(supplied)
    for key,(kind,row) in current.items():
        need(all(isinstance(row[k],str) and row[k].strip() for k in ('category','owner','purpose','syntax')),
             'missing form explanation: '+key)
        need(row['owner'].split(':')[0] in snapshot.blobs,'missing owner file: '+key)
        if kind!=GROUPS[2]:
            need(row['evidence'] in snapshot.blobs,'missing test or documentation: '+key)
            need(row['writer'].strip() and row['reader'].strip(),'missing writer or reader: '+key)
        if key in baseline: need(kind==baseline[key][0],'baseline form recategorized: '+key)
    for key,test in found.items():
        need(key in current and current[key][0]==test['group'],'enumerated surface absent or reclassified: '+key)
    missing=set(baseline)-set(current)
    need(missing==set(supplied['retired']) and removed<=missing,'missing, disputed or extra retirements')
    for key,entry in supplied['retired'].items():
        need(entry['replacement'].strip() and entry['refusal'].strip() and entry['evidence'] in snapshot.blobs,
             'retirement lacks test, refusal or recovery: '+key)
    need(supplied['cli_review'].strip() and supplied['scope_review'].strip(),'CLI and residual grammar reviews required')

def inventory(s, baseline_tree, supplied=None):
    need(digest(CATALOG.read_bytes())==CATALOG_SHA,'baseline catalog bytes changed')
    old=load(CATALOG)
    baseline=inventory_rows(old)
    before=signatures(baseline_tree)
    need(all(k in baseline and baseline[k][0]==r['group'] for k,r in before.items()),'pin enumerator mismatch')
    current=signatures(s)
    removed=set(before)-set(current)
    if s.tree==baseline_tree.tree:
        need(supplied is None,'pinned catalog cannot be replaced')
        f=deepcopy(old)
        f.update(tree=s.tree,source=s.source,basis_sha256=CATALOG_SHA)
        f.pop('counts')
        verified=True
    elif supplied is not None:
        reviewed_form_rows(s,baseline,current,removed,supplied)
        f=deepcopy(supplied)
        verified=True
    else:
        f={key:[] for key in GROUPS}
        f.update(source=s.source,tree=s.tree,basis_sha256=CATALOG_SHA,reviewer='',reviewed_complete=False,
                 cli_review='',scope_review='',retired={key:dict(replacement='',refusal='',evidence='') for key in sorted(removed)})
        for key,(group,row) in baseline.items():
            if key not in removed:
                f[group].append(dict(row,reader=row['owner'],writer=''))
        for key in sorted(current.keys()-baseline.keys()):
            data=current[key]
            f[data['group']].append(dict(id=key,category='',owner=data['owner'],reader=data['owner'],writer='',
                                         purpose='',syntax='',evidence=''))
        verified=False
    f['counts']=catalog_counts(f)
    f['status']='independent inventory' if verified else 'provisional only, full review missing'
    return f,verified

def pair(left,right,pin,reviews=(None,None)):
    arms=[]; artifacts={}; errors=[]; hints=[]
    for label,t,review in zip(('left','right'),(left,right),reviews,strict=True):
        # Only confirmed static observations can be compared. No source imports or subprocess from the snapshot.
        counts=static(t)
        hints.append(surface_hints(t))
        cmd=cli(t)
        f,verified=inventory(t,pin,review)
        artifacts['cli_'+label+'.json']=cmd
        artifacts['forms_'+label+'.json']=f
        if not verified: errors.append(label+' requires a reviewed inventory before use')
        arm=dict(tree=t.tree,source=t.source,revision_kind='tree' if t.source==t.tree else 'commit',
                 measured=counts,forms=f['counts'],cli=cmd['counts'],reviewed=verified)
        arms.append(arm)
    def cm(label): return cli_rows(artifacts['cli_'+label+'.json'])
    def fm(label):
        return {key:(kind,row['category'],row['syntax'],row['owner']) for key,(kind,row) in
                inventory_rows(artifacts['forms_'+label+'.json']).items()}
    changes=comparator(left.blobs,right.blobs)
    def marked(product):
        return product.startswith('flowguard/') and product.endswith(('.py','.mjs','.js','.toml'))
    drift={key:[path for path in values if marked(path)] for key,values in changes.items()}
    # No owner region existed at the exact reference. Nothing is waived for a candidate.
    if any(v['status']=='missing' and not (i==0 and arm['tree']==pin.tree and k=='GW2b')
           for i,arm in enumerate(arms) for k,v in arm['measured'].items()):
        errors.append('missing or inconsistent required static material')
    after=arms[1]
    c=after['cli']
    passed={gate:row['status'] for gate,row in after['measured'].items()}
    passed['GW8']='pass' if c['commands']<=8 and c['operations']<=6 and c['public-distinct']<=19 else 'fail'
    passed['GW10']='pass' if after['forms']['forms-only']<=58 else 'fail'
    if not after['reviewed']:
        for gate in ('GW8','GW10'): passed[gate]='missing'
    summary=dict(scope='offline static records only; no release verdict',basis=dict(cli='public-distinct',forms='forms-only',
                 catalog_sha256=CATALOG_SHA),left=arms[0],right=arms[1],limits_on_right=passed,
                 difference=dict(cli=comparator(cm('left'),cm('right')),forms=comparator(fm('left'),fm('right')),
                                 source_paths=drift,signature_hints=comparator(*hints),static=comparator(arms[0]['measured'],arms[1]['measured'])),
                 missing=errors,exit=2 if errors else int('fail' in passed.values()))
    artifacts['signature_hints.json']=dict(left=hints[0],right=hints[1])
    summary['inventory_sha256']={name:digest(dumps(value).encode()) for name,value in artifacts.items()}
    artifacts['comparison.json']=summary
    return summary,artifacts

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('left');p.add_argument('right')
    p.add_argument('--repository',type=Path,default=HERE.parents[1]/'FlowGuard')
    p.add_argument('--review-left',type=Path);p.add_argument('--review-right',type=Path)
    p.add_argument('--out',type=Path,help='fresh output directory')
    args=p.parse_args()
    try:
        pin=Tree(args.repository,PIN)
        summary,artifacts=pair(Tree(args.repository,args.left),Tree(args.repository,args.right),pin,
                               tuple(load(path) if path else None for path in (args.review_left,args.review_right)))
        if args.out:
            need(not args.out.resolve().is_relative_to(args.repository.resolve()),'output must be outside repository')
            args.out.mkdir()
            for name,value in artifacts.items():
                with (args.out/name).open('x',encoding='utf-8',newline='\n') as stream:
                    stream.write(dumps(value))
        print(dumps(summary),end='')
        return summary['exit']
    except (OSError,KeyError,ValueError,TypeError,AttributeError,SyntaxError,IndexError) as e:
        print('missing or unclassified evidence: '+str(e),file=sys.stderr)
        return 2

if __name__=='__main__':
    sys.exit(main())
