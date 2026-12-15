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
source='def refund(original, current):\n    return original\n'
testcode='from shop import refund\n\ndef test_refund():\n    assert refund(100,90) == 100\n'
(r/'shop.py').write_text(source)
(r/'test_shop.py').write_text(testcode)
git('add','add','.')
git('commit','-c','user.name=Codex','-c','user.email=TEST-ONLY-ADDRESS','commit','-qm','Synthetic terms')
cases=[
 ('empty','',None),
 ('cn1','请改旧订单退款，按购买时的原价退回。','return'),
 ('cn2','调整新订单运费，按发货城市核算。','shipping'),
 ('cn3','新客户申请信用额度时验证手机号。','credit'),
 ('en1','Refund old orders at the original price paid.','return'),
 ('en2','Set postage for new orders by dispatch city.','shipping'),
 ('en3','Verify phone numbers before a new customer requests credit.','credit'),
 ('mix1','调整 refund，旧订单保持原价。','return'),
 ('mix2','修改 shipping，新单用 dispatch city。','shipping'),
 ('mix3','检查 credit，对新客户验证手机号。','credit'),
 ('word1','以前下的单，退货时按当初花的钱返还。','return'),
 ('word2','刚下单时根据寄件地确定邮费。','shipping'),
 ('word3','首次赊账前确认移动电话归属。','credit'),
 ('negative1','只换颜色，不要动旧订单退款和购买时的原价。',None),
 ('negative2','不要改新订单运费和发货城市，只调整图标。',None),
 ('negative3','只调整按钮颜色，切勿修改新客户申请信用额度时的手机号验证。',None),
 ('location','Refactor shop.py:refund only.','return')]
(log/'inputs.json').write_text(json.dumps([rules,cases],ensure_ascii=False,indent=2)+'\n')
for case,task,target in cases:
    out=fg(case,'new-task',*(['-'] if task else []),inp=task or None)
    lines=out.splitlines()
    visible=[x.split()[0][5:].rstrip(':') for x in lines if x.startswith('rule.')]
    matches=[x.split()[0][5:] for x in lines if ' (may apply)' in x and x.startswith('rule.')]
    print(case,target,','.join(visible),','.join(matches),flush=True)
for case,query in [('catalog','rules'),('bare','return'),('full','rule.return'),('site','shop.py:refund'),('function','refund')]:
    out=fg(case,'show',query,allow=(0,1,2))
    if case=="full": assert "does not hold" not in out and "POLICY.md" in out, out
    print(case,len(out.splitlines()),'rule.return' in out,flush=True)
(r/'shop.py').write_text(source.replace('return original','return current'))
for label in ('changed','paired'):
    if label=='paired':(r/'test_shop.py').write_text(testcode.replace('== 100','== 90'))
    out=fg(label+'-static','check','--static',allow=(0,1))
    print(label,'static',[x.partition(': ')[0] for x in out.splitlines() if x.startswith(('red: ','impact: ','loosened: ','recorded: '))],flush=True)
    out=run([sys.executable,'-m','pytest','-q'],label+'-test',allow=(0,1))
    print(label,'pytest',re.findall(r'\d+ (?:passed|failed|red)',out)[-4:],'rule.return' in out,flush=True)

