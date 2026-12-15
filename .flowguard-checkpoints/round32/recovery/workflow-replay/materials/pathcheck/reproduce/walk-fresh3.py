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
 ('return','老订单含税金额达到一百元可免运费。'),
 ('shipping','新订单运费以发货城市为准。'),
 ('credit','新客户需要先验证手机号再申请信用额度。')]
(r/'POLICY.md').write_text('\n'.join(t for k,t in rules)+'\n')
(r/'.flowguard/rules.toml').write_text('\n'.join(f"""[rule.{k}]\ntext = "{t}"\nsource = 'doc POLICY.md "{t}"'\n""" for k,t in rules))
source='def refund(original, current):\n    return original\n'
testcode='from shop import refund\n\ndef test_refund():\n    assert refund(100,90) == 100\n'
(r/'shop.py').write_text(source)
(r/'test_shop.py').write_text(testcode)
(r/'tests/intent').mkdir(parents=True)
(r/'tests/test_flowguard_intent.py').write_text('def test_flowguard_intent(request):\n    from flowguard.intent.plugin import sentinel\n    sentinel(request.config)\n')
source = '# flowguard: same FREE(amount: int) -> waived: bool\ndef waived(amount: int) -> bool:\n    return amount >= 100\n'
(r/'test_shop.py').write_text('from shop import waived\ndef test_old_orders(): assert waived(105)\n')
spec="""from flowguard.intent import rule, row

@rule("THRESHOLD", decides="waive shipping for old orders", fields={"amount": int}, source="rule.return", anchor="FREE")
def THRESHOLD(amount):
    return amount >= 100

THRESHOLD.rows(row(amount=99, expect=False, why="not enough"), row(amount=100, expect=True, why="inclusive threshold"), row(amount=101, expect=True, why="above"))
"""
(r/'shop.py').write_text(source)
path=r/'tests/intent/shipping.py'
git('prior','add','.')
git('baseline','-c','user.name=Codex','-c','user.email=TEST-ONLY-ADDRESS','commit','-qm','Prior policy and working store')
path.write_text(spec)
git('add','add','.')
git('commit','-c','user.name=Codex','-c','user.email=TEST-ONLY-ADDRESS','commit','-qm','Synthetic inclusive threshold')
fg('start-task','new-task','-',inp='Refactor the waiver.')
def report(label):
    txt=fg(label,'show','rule.return')
    print(label,[l.strip() for l in txt.splitlines() if 'run:' in l or 'stale' in l or 'not run' in l],flush=True)
report('before')
run([sys.executable,'-m','pytest','-q'],'tested')
report('after')
from flowguard.intent.config import load_config
from flowguard.intent import cache
data=cache.read(load_config(r))
for x in data['results']['THRESHOLD']['items'].values():print(x['kind'],x.get('verdict'),x.get('provisional'),str(x.get('own_contract'))[:128],x.get('before'))
(r/'shop.py').write_text(source.replace('>= 100','> 100'))
report('edited')
out=fg('pending','show','--last')
print('latest', '0 red' in out,'stale' in out)
out=run([sys.executable,'-m','pytest','-q'],'retested',allow=(1,))
print([l for l in out.splitlines() if l.startswith('red:')])
report('checked')

