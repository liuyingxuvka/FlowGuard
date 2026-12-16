"""Register matching paired comparisons before collecting either set of observations."""
import hashlib,json,sys,subprocess,shutil
from pathlib import Path
from collections import Counter
def digest(data):
    return hashlib.sha256(data).hexdigest()
def read(path):
    return json.loads(path.read_bytes())
def data_file(key,data):
    p=out/key
    p.parent.mkdir(exist_ok=True,parents=True)
    with p.open('xb') as f:f.write(data)
    return {'path':key,'sha256':digest(data)}
def artifact(key,obj):
    return data_file(key,(json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode())
def git(src,*args):
    return subprocess.check_output(['git','-C',str(src),*args]).strip()
def identity_check(source,entry,rev):
    assert git(source,'rev-parse','HEAD').decode()==rev
    assert not git(source,'status','--porcelain')
    assert entry['source']==rev
def all_refs(obj):
    if isinstance(obj,dict):
        if set(('path','sha256'))<=obj.keys() and isinstance(obj['path'],str):yield obj
        for v in obj.values():yield from all_refs(v)
    elif isinstance(obj,list):
        for v in obj:yield from all_refs(v)
assert __debug__
root=Path.cwd().resolve()
out=Path(sys.argv[1]).absolute()
label=sys.argv[2]
assert label in ('dry','freeze')
assert __debug__
assert out.resolve()==out and out.parent==root/'private'/'fieldwalk'
a=root/'audit'
pr=out.parent/('size-inputs-'+label)
out.mkdir(mode=0o700)
sources={'reference':a/'authcheck'/'old-src','candidate':a/'discovery'/'pre-src'}
static=['AGENTS.md','.agents/skills/flowguard/SKILL.md','.agents/skills/flowguard/reference.md','pyproject.toml']
d=read(pr/'provisional.json')
assert d['candidate']==git(sources['candidate'],'rev-parse','HEAD').decode()
assert d['reference']=='1978ef770b86001ab427941ea8888c304fefbe3d'
import tomllib
assert d['candidate_version']==tomllib.loads((sources['candidate']/'pyproject.toml').read_text())['project']['version']
for item in d['runs'].values():
    approval=item['project_basis']['authorization']
    raw=(pr/'approval.txt').read_bytes()
    assert approval['sha256']==digest(raw) and approval['path']=='approval.txt'
assert data_file('approval.txt',raw)==approval
d.update(static_sha256={path:digest((sources['candidate']/path).read_bytes()) for path in static},
    reference_agents=data_file('old-agents.md',(sources['reference']/'AGENTS.md').read_bytes()),
    cli_option_count='public-distinct',form_count='forms-only',
    form_convention='Top-level curatable forms. Optional arguments and member options appear under controls.',
    output={'newlines':'lf','terminal_lf':'exclude-one'},
    brief_facts={'known_ageing':r' \(code changed\)','a2_expired_counts':r'[0-9]+ reviews? expired'},
    status=label+' predeclaration')
e={'arms':{},'report_only':{'purpose':label,'production_newlines':{}}}
sources_list=['AGENTS.md','.agents/skills/flowguard/SKILL.md','README.md','README.zh-CN.md','.agents/skills/flowguard/reference.md']
d['review']={k:data_file('convention/'+k+'.txt',v.encode()) for k,v in {
    'workflow':'Count FlowGuard commands required on every enabled task. Ordinary project tests are still required. Optional lookup, first setup, incident recovery and release have separate triggers.',
    'cli':'Distinct public option spellings including manually parsed root. Include repeated spellings once. Commands count top-level names. Operations count per command. Report hidden, refusal-only and positional cases separately.',
    'forms':'Both inventories also count the Request trailer shared by the two source versions. Use the same independent review for both versions. Direct SDK and catalog document references have distinct forms. Optional controls do not count a second time.',
    'brief_spans':'No allowance requested. Same interpreter type, binary, minor version and distributions. Keep raw LF minus one terminal newline.'
}.items()}
reviewed=read(Path(sys.argv[3]))
inv=a/('size-'+label)
for role,source in sources.items():
    ref=role=='reference'
    v='70' if ref else '80'
    r=pr/role
    for filename in sources_list:
        assert (source/filename).is_file()
    interp=read(a/'discovery'/'pair313'/(role+'.interpreter.json'))
    assert interp==d['interpreter']
    arm={'committed_source':d[role],'source_clean':True,'version':'7.0.0' if ref else d['candidate_version'],'interpreter':interp,'reviewed_complete':True,'runs':{}}
    arm['workflow']=artifact(role+'/workflow.json',dict(source=d[role],sources=sources_list,required_per_task=['new-task']))
    for key,path in [('cli',(root/'proof'/'weight'/'cli_70.draft.json' if ref else inv/'cli_80.draft.json')),
                     ('forms',inv/('forms_'+v+'.independent.draft.json'))]:
        row=read(path)
        identity_check(source,row,d[role])
        if key=='forms':
            assert "request_commits" in (source/'flowguard/map/requests.py').read_text()
            assert "cited_by" in (source/'tests/test_request_reads.py').read_text()
            assert "Request: R<id>" in (source/'AGENTS.md').read_text()
            sample,=[f for f in row['forms'] if f['id']=='sdk.row']
            assert '**values' in sample['syntax']
            sample['syntax']='LIMIT.rows(row(days=91, expect=False, why="no exception after the limit"))'
            assert len(row['forms'])==(52 if ref else 53)
            row['forms'].append(dict(id='git.request',category='citation',syntax='Request: R1, R2',owner='flowguard/map/requests.py:request_commits',evidence='tests/test_request_reads.py',purpose='Connect a commit to cited requests.',value_type='commit trailer'))
            row['counts_before_trailer_review']=row['counts']
            base='baseline' if ref else 'candidate'
            row['counts']={base+'_forms':len(row['forms']),base+'_forms_by_category':dict(Counter(f['category'] for f in row['forms'])), 'recorded_within_form_controls':len(row['within_form_controls']),base+'_forms_plus_recorded_controls':len(row['forms'])+len(row['within_form_controls'])}
        note=reviewed[role][key]
        assert note['sha256']==digest(path.read_bytes()) and note['result']=='accepted' and note['scope']==label and note['source']==d[role]
        row.update(reviewed_complete=True,reviewed_for=note['scope'],review=note['basis'],original_status=row['status'],status=note['basis'])
        arm[key]=artifact(role+'/'+key+'.json',row)
    e['arms'][role]=arm
    lines=Counter()
    for path in git(source,'ls-files','-z','flowguard').split(b'\0'):
        if path and path.endswith((b'.mjs',b'.py')):
            f=source/path.decode()
            lines[f.suffix]+=f.read_bytes().count(b'\n')
    e['report_only']['production_newlines'][role]=dict(lines,total=sum(lines.values()))
for key,script,params in [('fresh','fresh-bridge/fresh_bridge.py',[]),('demo','discovery/demo_bridge.py',[sources['reference'],sources['candidate'],d['candidate']])]:
    command=[sys.executable,'-I','-B',str(a/script),'declare',*params]
    added=json.loads(subprocess.check_output(command))
    assert not set(d['runs'])&set(added['runs'])
    d['runs'].update(added['runs'])
assert len(d['runs'])==7
d['methods']={name:digest((root/name).read_bytes()) for name in (
 'audit/combined-gate/predeclare.py','audit/combined-gate/finish.py',
 'audit/combined-gate/compare_gates.py','audit/fresh-bridge/fresh_bridge.py','audit/discovery/demo_bridge.py','audit/discovery/paired.py',
 'proof/gate-preflight/dynamic-preflight.py','proof/first-use-reference/measure-first-use.py',
 'proof/release-gates/static_preflight.py')}
d['preconditions']=artifact('inventory.json',e)
d['input_form_audit']=data_file('manual-review.json',Path(sys.argv[3]).read_bytes())
d['raw_declaration']=digest((pr/'provisional.json').read_bytes())
d['public_receipts']=list(all_refs(e))
print(artifact('plan.json',d)['sha256'])
