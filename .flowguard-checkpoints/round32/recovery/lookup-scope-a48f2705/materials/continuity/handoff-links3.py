"""Synthetic authority handoff. Read only the independent example under a new temporary directory."""
import json,os,sys,tempfile,subprocess,contextlib,io
from pathlib import Path
source=Path(__file__).resolve().parents[1]/'boundary'/'unit'
sys.path.insert(0,str(source))
from flowguard.intent import cli
assert Path(cli.__file__).resolve().is_relative_to(source)
from flowguard.map.requests import store_request
from collections import Counter
stats=Counter()
def command(*argv):
    with contextlib.redirect_stdout(io.StringIO()) as out,contextlib.redirect_stderr(io.StringIO()) as err:
        status=cli.main(list(argv))
    assert status==0, (status,err.getvalue())
    stats[argv[0]]+=1
    return out.getvalue()
def commit():
    subprocess.run(['git','add','-A'],check=True)
    subprocess.run(['git','commit','-qm','Artificial handoff example'],check=True)
start=Path.cwd()
with tempfile.TemporaryDirectory() as d:
    root=Path(d).resolve()
    os.chdir(root)
    subprocess.run(['git','init','-q','-b','main'],check=True)
    (root/'.gitignore').write_text('.flowguard/cache/\n')
    rules=root/'.flowguard/rules.toml'
    old='Preserve the alpha label.'
    live='Keep the beta value visible.'
    new='Replace with a gamma label.'
    def entry(code,words,source):
        return f'[rule.{code}]\ntext = "{words}"\nsource = \'{source} "{words}"\'\n'
    store_request(root,old.encode(),identifier='R9201')
    store_request(root,live.encode(),identifier='R9202')
    rules.write_text(entry('title',old,'R9201')+entry('detail',live,'R9202'))
    (root/'matrix.py').write_text('# flowguard: rule title\ndef decorate(): return 1\n# flowguard: rule detail\ndef display(): return 2\n')
    tests=root/'tests';tests.mkdir()
    (tests/'test_links.py').write_text('class TestPanel:\n    # flowguard: rule title\n    def test_title(self): pass\n')
    commit()
    selectors=['matrix.py:decorate','decorate','matrix.py']
    for q in selectors:
        assert old in command('show',q)
        stats['current_visible']+=1
    store_request(root,new.encode(),identifier='R9203',supersedes=['R9201'])
    commit()
    for q in selectors:
        words=command('show',q)
        stats['inline_old_number']+=int('R9201' in words)
        stats['inline_new_number']+=int('R9203' in words)
        stats['named_rule']+=int('rule.title' in words)
        print(q,*[line for line in words.splitlines() if line.startswith('rule.title')])
        assert old not in words and 'rule.title' in words and 'R9201' in words and 'R9203' in words
        stats['no_longer_operative']+=1
    assert live in command('show','matrix.py:display')
    record=command('show','rule.title')
    print(record[:512])
    assert 'R9203' in record and 'R9201' in record
    stats['other_preserved']+=1
    rules.write_text(entry('title',new,'R9203')+entry('detail',live,'R9202'))
    commit()
    for q in selectors:
        words=command('show',q)
        assert old not in words and new in words
        stats['confirmed_update']+=1
    assert 'rule.title' in command('show','tests/test_links.py::TestPanel::test_title')
    assert 'R9201' in command('show','R9201')
    print(json.dumps(stats,sort_keys=True))
    os.chdir(start)

