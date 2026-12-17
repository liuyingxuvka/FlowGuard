from pathlib import Path
import hashlib,sys,runpy,json,os,re
root=Path(sys.argv[1])
cfg=runpy.run_path(os.environ['CTRL'])
guide=(Path(os.environ['NEWSRC'])/'docs/upgrade-8.0.md').read_text()
repl=cfg['REPLACEMENTS']
rows=json.loads((root/'receipts.json').read_bytes())
pairs=['base','pointer','marker','owner','old','fp','newfamily']
seven=guide.split('| Saved input | 7.0.0 | 8.0 |\n| --- | --- | --- |\n',1)[1].split('\n\n',1)[0].splitlines()
assert len(seven)==7 and len(repl)==19
observed={}
expected_names=set(pairs)|set(repl)|{'all','both'}
families={'old':['writer'],'fp':['writer'],'newfamily':['decl'],'both':['writer','decl']}
keys={'writer':'writers:Job.status','decl':'declarations:BacklogControl'}
assert set(rows)=={k+'-'+v for k in expected_names for v in ('v7','next')}|set(families)
args={'static':['flowguard','check','--static'],'regular':['flowguard','check'],
      'init':['flowguard','init'],'new':['flowguard','new-task']}
for k in ('regular','static'):args[k+'-full']=['flowguard','show','--last','--full']
for name,choices in families.items():
    rows0=rows[name]
    assert [x['mode'] for x in rows0]==['new']+['add-'+k for k in choices]
    for step in rows0:
        assert step['exit']==0 and step['version']==('v7' if name=='old' else 'next')
        if step['mode']=='new':assert step['args']==args['new']
        else:
            family=step['mode'][4:]
            actual=step['args']
            assert len(actual)==10 and actual[:7]==['flowguard','known','add',keys[family],'--act','reviewed','--why']
            assert actual[7] and actual[8]=='--evidence' and actual[9]
            args['show-'+family]=['flowguard','show',keys[family]]

def rc(name,version):
    seq=rows[name+'-'+version]
    assert [e['mode'] for e in seq[:4]]==['static','static-full','regular','regular-full']
    er=2 if name in ('all','check_lines') and version=='next' else 0
    assert seq[1]['exit']==seq[3]['exit']==er
    logs={}
    for e in seq:
        assert e['version']==version
        if e['mode']=='extra':
            assert e['args']==list(cfg['EXTRA_COMMANDS'][name])
            assert e['exit']==({'ledger_5':1}.get(name,0) if version=='v7' else {'deep':2,'pytest_deep':4,'workflow':2,'ledger_5':1}[name])
        else:assert e['args']==args[e['mode']]
        if e['mode']=='init':assert e['exit']==0 and name=='marker'
        b=(root/(name+'-'+version+'-'+e['mode']+'.log')).read_bytes()
        assert b and b'Traceback (most recent call last):' not in b,(name,version,e['mode'])
        logs[e['mode']]=b.decode()
    expected=['static','static-full','regular','regular-full']
    if name in cfg['EXTRA_COMMANDS']:expected.append('extra')
    if name=='marker':expected.append('init')
    expected.extend('show-'+choice for choice in families.get(name,[]))
    assert [x['mode'] for x in seq]==expected
    observed[name,version]=logs
    return [seq[0]['exit'],seq[2]['exit']]
def source(name):
    r=(root/(name+'-v7.tree')).read_bytes()
    assert re.fullmatch(rb'[a-f0-9]{40}\n',r) and r==(root/(name+'-next.tree')).read_bytes()
for name,row in zip(pairs,seven,strict=True):
    source(name)
    go=[row.strip().split('|')[i].strip() for i in (2,3)]
    assert go==[' / '.join(map(str,rc(name,v))) for v in ('v7','next')], (name,go)
    if name in ('owner','fp','newfamily'):
        mode='regular' if name=='owner' else 'regular-full'
        if mode=='regular':
            assert observed[name,'v7']['regular'].replace('in rules.toml','in .flowguard/rules.toml').split('red: ')[-1].splitlines()[0] == observed[name,'v7']['regular-full'].split('red: ')[-1].splitlines()[0]
        red,=[t for t in observed[name,'v7'][mode].splitlines() if t.startswith('red:')]
        assert red in guide.splitlines(),red
    print(name,*go)
for name,fragment in repl.items():
    assert fragment in guide.splitlines(),name
    source(name)
    before=rc(name,'v7');after=rc(name,'next')
    assert before==({'ledger_5':[1,1],'anchor_site':[0,1]}.get(name,[0,0])),(name,before)
    raw=observed[name,'next']
    if name in cfg['EXTRA_COMMANDS']:
        assert rows[name+'-next'][-1]['mode']=='extra'
        assert rows[name+'-next'][-1]['exit']=={'deep':2,'pytest_deep':4,'workflow':2,'ledger_5':1}[name]
        assert fragment in raw['extra'],(name,raw['extra'][:180])
        assert after==([1,1] if name=='ledger_5' else [0,0])
    else:
        assert after==([0,1] if name in cfg['SDK'] and name!='anchor_site' else [1,1]),(name,after)
        assert any(fragment in raw[mode] for mode in ('regular','regular-full')),(name,raw['regular'][:200])
    assert all(fragment not in x for x in observed[name,'v7'].values())
for k in ('all','both'):
    source(k)
    assert rc(k,'v7')==[1,1] and rc(k,'next')==([1,1] if k=='all' else [0,0])
assert repl['check_lines'] in observed['all','next']['static']
print('matched migrations',len(repl),'including explicit option checks',len(cfg['EXTRA_COMMANDS']))
print('receipts',sum(len(x) for x in rows.values()),len(list(root.glob('*.log'))))
for key,seq in rows.items():
    assert all((root/(key+'-'+e['mode']+'.log')).is_file() for e in seq)
overlay=json.loads((root/'overlays.json').read_bytes())
commands=cfg['EXTRA_COMMANDS']|{'all-deep':('flowguard','check','--all','--deep')}
assert len(overlay)==12
for version in ('v7','next'):
    for sample in ('all','deep'):
        for key,cmd in commands.items():
            if sample=='deep' and key!='all-deep':continue
            stem='overlay-'+sample+'-'+key+'-'+version
            entry=overlay[stem]
            status=(0 if sample=='deep' or key=='workflow' else 1) if version=='v7' else {'pytest_deep':4,'ledger_5':1}.get(key,2)
            assert entry==dict(sample=sample,version=version,args=list(cmd),exit=status,
                               tree=(root/(sample+'-'+version+'.tree')).read_text().strip())
            out=(root/(stem+'.log')).read_text()
            assert out and 'Traceback (most recent call last):' not in out
            if version=='next':
                assert repl['deep' if key in ('deep','all-deep') else 'check_lines'] in out
print('extra command comparisons',len(overlay))
records={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.glob('*')) if p.is_file() and p.name not in ('evidence.json','checked.json')}
raw=json.dumps(records,sort_keys=True).encode()
out=root/'checked.json'
if not out.exists():
    with out.open('xb') as f:f.write(raw)
assert out.read_bytes()==raw
print('sealed',len(records),hashlib.sha256(raw).hexdigest())
