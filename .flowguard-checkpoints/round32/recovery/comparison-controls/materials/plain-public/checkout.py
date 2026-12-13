from pathlib import Path
import tempfile,sys,json,runpy,subprocess,os
work=Path(__file__).resolve().parents[2]
repo=work/'FlowGuard'
tree=(work/'audit/18a/final.tree').read_text().strip()
assert subprocess.check_output(['git','-C',str(repo),'write-tree'],text=True).strip()==tree
assert not subprocess.check_output(['git','-C',str(repo),'diff','--name-only'])
demo=runpy.run_path(str(repo/'examples/fee-drift-demo/run_demo.py'))
cases=[('unchanged',2,2),('export-only',2,3),('both',3,3)]
all_results=[]
with tempfile.TemporaryDirectory() as tmp:
    for case,live,offline in cases:
        root=Path(tmp)/case
        root.mkdir()
        def run(*args,ok=True):
            r=subprocess.run(args,cwd=root,text=True,capture_output=True)
            if ok: assert r.returncode==0,r.stdout+r.stderr
            return r
        def write(name,source):
            (root/name).write_text(source)
        def place(a,b):
            write('checkout/fees.py',demo['CHECKOUT'].replace('* 2','* '+str(a)))
            write('batch/fees.py',demo['BATCH_EXPORT'].replace('* 2','* '+str(b)))
        for folder in ['checkout','batch']:
            (root/folder).mkdir()
            write(folder+'/__init__.py','')
        place(2,2)
        # Two possible test benches: seeing the output on day five vs checking its exact number.
        write('test_shape.py', '''from checkout.fees import invoice_total
from batch.fees import invoice_row

def test_checkout_has_positive_surcharge():
    assert invoice_total(100, days=5) > 100

def test_export_has_three_free_days():
    assert invoice_row("INV-42", days=3) == "INV-42,0"
''')
        write('test_amount.py',demo['TEST_FEES'])
        write('.gitignore','.flowguard/cache/\n__pycache__/\n.pytest_cache/\n')
        run('git','init','-qb','main')
        def commit(message):
            run('git','add','.')
            run('git','-c','user.name=Fixture','-c','user.email=fixture@example.org','-c','maintenance.auto=false','commit','-qm',message)
        commit('original')
        py=sys.executable
        run(py,'-m','flowguard','init')
        commit('wire')
        run(py,'-m','flowguard','new-task')
        place(live,offline)
        fees=json.loads(run(py,'-c','from checkout.fees import late_fee; from batch.fees import export_fee;print([late_fee(5),export_fee(5)])').stdout)
        row={'scenario':case,'fees':fees}
        for label,mode in [('weak',('-p','no:flowguard.intent.plugin','test_shape.py')),('agreement',('test_shape.py',)),('amount',('-p','no:flowguard.intent.plugin','test_amount.py'))]:
            r=run(py,'-m','pytest','-q',*mode,ok=False)
            row[label]=r.returncode
            if label=='agreement':
                row['reds']=[s for s in r.stdout.splitlines() if s.startswith('red:')]
                assert '2 passed' in r.stdout,r.stderr+r.stdout
            elif label=='amount' and live==3:
                assert 'assert 106 == 104' in r.stdout,r.stdout
        print(row,flush=True)
        all_results.append(row)
assert [(r['weak'],r['agreement'],r['amount']) for r in all_results]==[(0,0,0),(0,1,0),(0,0,1)]
assert 'on days=5:' in all_results[1]['reds'][0]
with Path(__file__).with_name('observations.json').open('x') as f:json.dump({'tree':tree,'outcomes':all_results},f,indent=2)
