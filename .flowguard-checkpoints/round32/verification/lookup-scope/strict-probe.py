"""Count-only audit for public fictional texts on the pre-ranking trees."""
import ast, contextlib, io, json, re, subprocess, sys, tempfile
from hashlib import sha256
from pathlib import Path

d = Path(__file__).resolve().parent
for ln in (d/'registration.sha256').read_text().splitlines():
    digest, name = ln.split()
    assert digest == sha256((d/name).read_bytes()).hexdigest()
fixture = json.loads((d/'synthetic-hardset.json').read_bytes())
scope = json.loads((d/'scopes.json').read_bytes())

def read_labels(output, allowed):
    labels = []
    for line in output.splitlines():
        ids = re.findall(r'\brule\.([A-Za-z0-9_-]+)', line)
        if ids or 'may apply' in line:
            assert ids and 'may apply' in line, line
            assert all(ident in allowed for ident in ids), line
            labels.extend(ids)
    assert len(labels) == len(set(labels))
    return labels

def result(text, ids, goal):
    labels = read_labels(text, ids)
    return dict(matches=labels, rank=labels.index(goal)+1 if goal in labels else None,
                map_miss='not on the map:' in text)

def hits(rows):
    return {str(cap): sum(bool(r['rank']) and r['rank']<=cap for r in rows)
            for cap in (1,2,3,4,100)}

def test():
    names = ['alt', 'b', 'c', 'target']
    lines = ['rule.'+s+' may apply' for s in names]
    good = [result('\n'.join(ls),names,'target') for ls in (lines,lines[0::3],lines[3:],['no matching names or rules'])]
    assert hits(good) == {'1':1,'2':2,'3':2,'4':3,'100':3}
    assert good[1]['matches'][0]=='alt' and good[1]['rank']==2
    assert good[-1]['rank'] is None and not good[-1]['map_miss']
    assert result('not on the map: missing',names,'target')['map_miss']
    for bad in ('may apply', 'rule.alt', 'rule.unknown may apply', '\n'.join(lines+lines)):
        try:
            read_labels(bad,names)
        except AssertionError:
            continue
        raise AssertionError(bad)

def exercise(cfg, case, ids, out):
    target=case['target']
    def show(name):
        with contextlib.redirect_stdout(io.StringIO()) as buf, contextlib.redirect_stderr(io.StringIO()) as errors:
            rc=cli.show(cfg,name,full=True)
        assert rc==0 and buf.getvalue().strip() and not errors.getvalue()
        return buf.getvalue()
    assert 'rule.'+target+':' in show('rule.'+target)
    assert 'not on the map:' in show('unlistedpinwheel')
    assert 'cards.py:1' in show('make_card')
    assert 'module cards.py:' in show('cards.py')
    extra=scope[target]
    controls=[x for x in fixture['controls'] if x['scenario']==case['name']]
    for group, rows in [('given',case['given_task']),('rewrites',case['agent_rewrites']),('control',controls),
                        ('near',extra['near']), ('ordinary',extra['ordinary']), ('task',extra['task'])]:
        for index,row in enumerate(rows,1):
            negative=group in ('near','ordinary')
            phrase=row[1] if negative else row if group=='task' else row['text']
            response=show(phrase)
            if diff==sha256(b'').hexdigest():
                assert 'not on the map: ' in response and phrase in response, repr(response)
            else:
                lines=response.splitlines()
                assert lines[0]=='show '+phrase and len(lines)>1
                assert lines[1:]==['no matching names or rules'] or (lines[1].startswith('word matches: the ') and len(lines)>2 and all('cards.py:' in line for line in lines[2:])), repr(response)
            observation=result(response,ids,target)
            observation['response_lines']=response.splitlines()
            observation['response_hash']=sha256(response.encode()).hexdigest()
            matches, rank=observation['matches'], observation['rank']
            if negative:
                alt=row[0]
                assert alt!=target and alt in ids
                observation.update(alternative_first=matches[:1]==[alt],alternative_seen=alt in matches)
            if group=='given':
                expect=row['expected']
                other=expect.get('before')
                observation['ok']=bool(rank and rank<=expect['max_rank'] and
                                       (other not in matches or rank < matches.index(other)+1))
            if group=='control':
                first=row['expected'].get('first')
                observation['ok']=matches[:1]==([first] if first else [])
            out.append(dict(scenario=target, group=group, index=index, query_hash=sha256(phrase.encode()).hexdigest(), **observation))

def audit(kind):
    rows=[]
    for case in fixture['scenarios']:
        with tempfile.TemporaryDirectory(dir=d/'tmp') as temp:
            root=Path(temp)
            target=case['target']
            n=scope[target]['sites']
            sites=['cards.py:part_'+str(i) for i in range(n)]
            code='def make_card(): return 1\n'+''.join(f'# flowguard: rule {target}\ndef part_{i}(): return {i+2}\n' for i in range(n))
            rules=[]; doc=[]
            for i,entry in enumerate(case['catalog'],1):
                ident=entry['id']
                text=entry['text']
                if kind=='quote':
                    src=f'R{i}'
                    store_request(root,text.encode(),identifier=src)
                else:
                    doc.append(text)
                    src='doc SPEC.txt'
                quoted=json.dumps(text)
                source=json.dumps(src+' '+quoted)
                rules.append(f'[rule.{ident}]\ntext = {quoted}\nsource = {source}\n')
            _commit(root, {'pyproject.toml':'[tool.flowguard]\nauthority_docs = ["SPEC.txt"]\n',
                           '.flowguard/rules.toml':'\n'.join(rules), 'SPEC.txt':'\n'.join(doc)+'\n', 'cards.py':code})
            cfg=load_config(root)
            cat=sources.catalog(cfg)
            assert not cat.issues, cat.issues
            assert list(cat.rules)==[entry['id'] for entry in case['catalog']]
            declared=[f'cards.py:{node.name}' for node in ast.parse(code).body
                      if node.lineno>1 and code.splitlines()[node.lineno-2]==f'# flowguard: rule {target}']
            assert sites==declared and code.count('# flowguard: rule ')==n
            with contextlib.closing(build(root,workers=1)) as graph:
                mapped={f'{f}:{q}' for f,q in graph.con.execute('SELECT file, qual FROM node')}
                assert set(sites)<=mapped
            exercise(cfg,case,set(cat.rules),rows)
    assert len({r['query_hash'] for r in rows})==len(rows)==42
    counts={}
    for group,size in [('given',12),('near',6),('ordinary',6),('negative',12),('task',3),('rewrites',12),('control',3)]:
        subset=[r for r in rows if r['group']==group or group=='negative' and r['group'] in ('near','ordinary')]
        assert len(subset)==size
        counts[group]=dict(rows=size, at=hits(subset), map_miss=sum(r['map_miss'] for r in subset))
        for field in ('ok','alternative_first','alternative_seen'):
            if field in subset[0]:
                counts[group][field]=sum(r[field] for r in subset)
    return dict(rows=rows,counts=counts)

if __name__=='__main__':
    test()
    if len(sys.argv)==1:
        print('Independent extraction controls passed')
        sys.exit()
    root=Path(sys.argv[1]).resolve()
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args])
    commit=git('rev-parse','HEAD').decode().strip()
    diff=sha256(git('diff','HEAD','--binary')).hexdigest()
    assert commit=='b1435b68b3d73c5d628768043b357596a838736f'
    assert diff in {sha256(b'').hexdigest(),'de8c7ee18d32e256e2ea542d3eea37b2e023ffe0f3c63d8b98d114e7e7cf803a'}
    assert not git('ls-files','--others','--exclude-standard')
    sys.path.insert(0,str(root))
    from flowguard.intent import cli, sources
    from flowguard.intent.config import load_config
    from flowguard.map.requests import store_request
    from flowguard.structure import build
    from tests.intent_engine.test_catalog import _commit
    assert Path(cli.__file__).resolve().is_relative_to(root)
    record=dict(commit=commit,diff=diff)
    for kind in ('doc','quote'):
        record[kind]=audit(kind)
        rows=record[kind]['rows']
        print(kind,len(rows),'map misses',sum(r['map_miss'] for r in rows),'labels',sum(len(r['matches']) for r in rows))
    with (d/sys.argv[2]).open('x') as stream:
        json.dump(record,stream,indent=2)
        stream.write('\n')
