"""Cross-check a release-style skill archive against exactly the selected public Git tree."""
from zipfile import ZIP_DEFLATED,ZipFile
from pathlib import Path
import hashlib,json,re,sys,subprocess,tomllib
root=Path.cwd().resolve()
assert __debug__ and (root/'pyproject.toml').is_file()
skill=root/'.agents/skills/flowguard'
assert not any(p.is_symlink() for p in skill.rglob('*'))
paths={'flowguard/'+p.relative_to(skill).as_posix():p for p in skill.rglob('*') if p.is_file()}
assert sorted(paths)==['flowguard/SKILL.md','flowguard/agents/openai.yaml','flowguard/reference.md']
version=tomllib.loads((root/'pyproject.toml').read_text(encoding='utf8'))['project']['version']
file=Path(sys.argv[1]).resolve()
assert file.name==f'flowguard-skill-{version}.zip'
if sys.argv[2]=='preview':
    with ZipFile(file,'x',ZIP_DEFLATED) as z:
        for name,p in sorted(paths.items()):
            z.write(p,name)
else:
    release=json.loads(Path(sys.argv[2]).read_bytes())
    assert not release['draft'] and not release['prerelease'] and release['tag_name']=='v'+version
    asset,=[a for a in release['assets'] if a['name']==file.name]
    assert len(file.read_bytes())==asset['size']
    assert 'sha256:'+hashlib.sha256(file.read_bytes()).hexdigest()==asset['digest']
with ZipFile(file) as z:
    assert z.testzip() is None and sorted(z.namelist())==sorted(paths)
    for name,p in paths.items():
        assert z.read(name)==p.read_bytes()
        assert (z.getinfo(name).external_attr >> 16) & 0o170000 != 0o120000
    md=z.read('flowguard/SKILL.md').decode('utf-8')
    front=md.split('---\n')[1]
    assert 'name: flowguard\n' in front and re.search(r'^description: \S+',front,re.M)
    assert md.count('liuyingxuvka/FlowGuard.git@v'+version+'"')==2
    assert 'Use $flowguard' in z.read('flowguard/agents/openai.yaml').decode()
    refs=0
    for target in re.findall(r'\]\(([^)]+)\)',md):
        if target.startswith('https://'):continue
        name,_,anchor=target.partition('#')
        doc=z.read('flowguard/'+name).decode('utf8')
        if anchor:
            titles={re.sub('[^a-z0-9 -]', '',x.lower()).replace(' ','-') for x in re.findall(r'^#+ (.+)$',doc,re.M)}
            assert anchor in titles or ('id="'+anchor+'"') in doc,anchor
        refs+=1
    folder=file.parent/'disposable-preview'
    assert not folder.exists()
    z.extractall(folder)
cmd=[sys.executable,'-I','-B','scripts/install_skill.py','--target',str(folder),'--check']
assert subprocess.run(cmd,capture_output=True).returncode==0
p=folder/'flowguard'/'SKILL.md'
data=p.read_bytes()
p.write_bytes(data.replace(b'flowguard',b'flowguarX',1))
bad=subprocess.run(cmd,capture_output=True)
assert bad.returncode==1 and b'differs: SKILL.md' in bad.stdout
p.write_bytes(data)
assert subprocess.run(cmd,capture_output=True).returncode==0
print('skill files',len(paths),'local links',refs,'version pins',2,'archive checks (original, altered, restored)',0,1,0)

