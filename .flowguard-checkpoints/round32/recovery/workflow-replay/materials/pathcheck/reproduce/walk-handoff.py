from pathlib import Path
import os,sys,subprocess,re,json,hashlib
W=Path(os.environ['WORK'])
d=Path(__file__).resolve().parent
name=sys.argv[1]
log=d/name
log.mkdir()
r=W/'tmp'/('synthetic-flow-'+name)
r.mkdir()
def run(cmd,fn,inp=None,allow=(0,)):
    p=subprocess.run(cmd, input=inp,cwd=r,text=True,capture_output=True)
    (log/(fn+'.out')).write_text(p.stdout+p.stderr)
    with open(log/'commands.jsonl','a') as f:
        print(json.dumps([cmd[1:],fn,p.returncode],ensure_ascii=False),file=f)
    assert p.returncode in allow,(fn,p.returncode,p.stderr[-240:])
    return p.stdout+p.stderr
def fg(fn,*args,inp=None,allow=(0,)):
    return run([sys.executable,'-m','flowguard',*args],fn,inp,allow)
def git(fn,*args):return run(['git',*args],fn)
git('start','init','-q','-b','main')
(r/'.gitignore').write_text('.flowguard/cache/\n.pytest_cache/\n__pycache__/\n')
(r/'.flowguard').mkdir()
(r/'pyproject.toml').write_text('[tool.flowguard]\nauthority_docs=["POLICY.md"]\n[tool.pytest.ini_options]\naddopts="-p flowguard.intent.plugin"\n')
rules=[
 ('stock','缺货商品暂停销售，不要超卖。'),
 ('parcel','发货前允许买家更换地址。'),
 ('invoice','电子发票必须使用实际支付金额。'),
 ('reward','常客积分不得抵扣配送费。'),
 ('return','旧订单退款必须按购买时的原价退回。'),
 ('shipping','新订单运费以发货城市为准。'),
 ('credit','新客户需要先验证手机号再申请信用额度。')]
(r/'POLICY.md').write_text('\n'.join(t for k,t in rules)+'\n')
(r/'.flowguard/rules.toml').write_text('\n'.join(f"""[rule.{k}]\ntext = "{t}"\nsource = 'doc POLICY.md "{t}"'\n""" for k,t in rules))
source='def refund(original: int, current: int) -> int:\n    return original\n'
testcode='from shop import refund\n\ndef test_refund():\n    assert refund(100,90) == 100\n'
(r/'shop.py').write_text(source)
(r/'test_shop.py').write_text(testcode)
(r/'tests/intent').mkdir(parents=True)
(r/'tests/test_flowguard_intent.py').write_text('def test_flowguard_intent(request):\n    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n')
source = '# flowguard: same REFUND ref\n'+source
spec="""from flowguard.intent import rule, row

@rule("ORIGINAL_PRICE", decides="refund old orders", fields={"original": int, "current": int}, source="rule.return", anchor="REFUND")
def ORIGINAL_PRICE(original, current):
    return original

ORIGINAL_PRICE.rows(row(original=100, current=90, expect=100, why="purchase price survives a price change"))
"""
(r/'shop.py').write_text(source)
path=r/'tests/intent/refunds.py'
path.write_text(spec)
git('add','add','.')
git('commit','-c','user.name=Codex','-c','user.email=TEST-ONLY-ADDRESS','commit','-qm','Bound refund decision')
fg('start-task','new-task','-',inp='Refactor shop.py:refund only.')
for case,query in [('catalog','rules'),('full','rule.return'),('site','shop.py:refund'),('function','refund')]:
    out=fg(case,'show',query,allow=(0,1,2))
    print(case,len(out.splitlines()),'rule.return' in out,'ORIGINAL_PRICE' in out,flush=True)
base=git('base','rev-parse','HEAD').strip()
def report(case):
    for suffix,path in [('rule','rule.return'),('file','shop.py:refund'),('latest','--last')]:
        txt=fg(case+'-'+suffix,'show',path,allow=(0,1,2))
        print(case,suffix,{'returns_rule':'rule.return' in txt,'test_name':'test_refund' in txt,'no_result':'no result recorded' in txt,'stale':'stale' in txt,'checked':'checked' in txt,'passed':'passed' in txt,'not_compared':'not compared:' in txt,'changed':'changed:' in txt},flush=True)
def verify(case,expected):
    txt=run([sys.executable,'-m','pytest','-q'],case+'-pytest',allow=(expected,))
    print(case,'status',expected,'row 100 vs 90', 'rule 100, code 90' in fg(case+'-show','show','--last','--full'))
verify('clean',0)
report('initial')
(r/'shop.py').write_text(source.replace('return original','return current'))
(r/'test_shop.py').write_text(testcode.replace('== 100','== 90'))
report('pending')
verify('paired',1)
path.write_text(spec.replace('return original','return current').replace('expect=100','expect=90'))
verify('rewrite',0)
git('stage','add','.')
git('send','-c','user.name=Codex','-c','user.email=TEST-ONLY-ADDRESS','commit','-qm','Change implementation and expected result')
target=W/'tmp'/('practice-receive-'+name)
git('handoff','clone','-q','--no-local','.',str(target))
r=target
report('received')
fg('receive-brief','new-task','-',inp='Continue the last refund change.')
out=fg('handoff-head','check','--static')
print('base HEAD', 'loosened:' in out)
out=fg('handoff-explicit','check','--static','--base',base)
print('base agreed', 'loosened:' in out)
for label in ('handoff-head','handoff-explicit'):
    print([l for l in (log/(label+'.out')).read_text().splitlines() if l.startswith(('recorded:','loosened:'))])

