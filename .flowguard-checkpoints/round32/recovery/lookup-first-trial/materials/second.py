from pathlib import Path
from collections import Counter
import re,json,math
base=Path(__file__).resolve().parent
scope=base.parents[1]/'proof/lookup-scope'
samples=json.loads((scope/'synthetic-hardset.json').read_bytes())
extra=json.loads((scope/'scopes.json').read_bytes())
STOP = frozenset("""
    another any both each either every few many much neither other several such those whatever whoever whose
    about add all also and any are but can could did does for from had has have how into its let like make more
    not now one only our out please should some than that the their them then there these they this those use
    was were what when where which while why will with would you your tell may must 是的 可以 需要 请问 修改 如何 帮我
""".split())
def terms(text):
    chunks=re.findall(r'[一-鿿]+|[^\W_一-鿿]+',text.casefold())
    for chunk in chunks:
        if '一'<=chunk[0]<='鿿':
            for i in range(len(chunk)-1):
                if chunk[i:i+2] not in STOP:
                    yield chunk[i:i+2]
        elif len(chunk)>2 and chunk not in STOP:
            yield chunk[:-1] if len(chunk)>3 and chunk.endswith('s') and not chunk.endswith('ss') else chunk

def rank(items,text,algorithm,limit):
    query=list(terms(text))
    words=set(query)
    pairs=set(zip(query,query[1:]))
    docs={entry['id']:list(terms(entry['text'])) for entry in items}
    freq=Counter(w for tokens in docs.values() for w in set(tokens))
    scores={}
    for name,tokens in docs.items():
        common=words.intersection(tokens)
        if len(common)<2:continue
        base=sum(1/math.sqrt(freq[t]) for t in sorted(common)) if algorithm==2 else len(common)
        score=base + (2*len(pairs.intersection(zip(tokens,tokens[1:]))) if algorithm else 0)
        scores[name]=score
    return [n for n in sorted(scores,key=scores.get,reverse=True) if scores[n]>=limit*max(scores.values())]

def compare(algorithm,limit):
    count=Counter();details=[]
    for case in samples['scenarios']:
        public=case['catalog']
        target=case['target']
        for group in ('given_task','controls','ordinary','near','task','agent_rewrites'):
            rows=([r for r in samples['controls'] if r['scenario']==case['name']] if group=='controls'
                    else case[group] if group in case else extra[target][group])
            for i,row in enumerate(rows):
                query=row['text'] if isinstance(row,dict) else row[1] if isinstance(row,list) else row
                matched=rank(public,query,algorithm,limit)
                pos=matched.index(target)+1 if target in matched else None
                if group=='given_task':
                    expected=row['expected']
                    before=expected.get('before')
                    count['pass']+=int(bool(pos and pos<=expected['max_rank'] and (before not in matched or pos<matched.index(before)+1)))
                    count['first']+=int(pos==1)
                if group=='controls':
                    head=row['expected'].get('first')
                    count['pass']+=int(matched[:1]==([head] if head else []))
                if group in ('ordinary','near'):
                    count['wrong']+=int(pos is not None)
                    count['alternative']+=int(matched[:1]==row[:1])
                details.append([target,group,i+1,matched])
    return [count['pass'],-count['wrong'],count['alternative'],count['first']],details
if __name__=='__main__':
    results=[]
    for algorithm in range(3):
        for limit in [0,.5,2/3,1]:
            score,details=compare(algorithm,limit)
            results.append(dict(algorithm=algorithm,threshold=limit,score=score,rows=details))
            print(algorithm,round(limit,2),score)
    with (base/'candidates2.json').open('x') as f: json.dump(results,f,indent=1)
    win=max(results,key=lambda r:r['score'])
    print('selected',win['algorithm'],win['threshold'])
    print([(s,g,i,m) for s,g,i,m in win['rows'] if g=='given_task' and m[:1]!=[s]])
