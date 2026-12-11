from pathlib import Path
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile

work, inputs = map(Path, sys.argv[1:3])
interpreter = Path(sys.argv[3]) if len(sys.argv) == 4 else work / 'venv/bin/python'
verification = work / 'r6-validation'
run = Path(tempfile.mkdtemp(prefix='matrix-', dir=verification))
expected = json.loads((inputs / 'expected.json').read_text())
observed = {}

for variant in ('literal-only', 'marked'):
    root = run / variant
    shutil.copytree(inputs / variant, root)
    for args in (('init', '-q', '-b', 'main'), ('add', '.'),
                 ('-c', 'user.name=Synthetic reader fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'Fixture')):
        subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)
    result = subprocess.run([str(interpreter), '-m', 'flowguard', 'check', '--static', '--all'], cwd=root,
                            capture_output=True, text=True)
    (run / (variant + '.stdout')).write_text(result.stdout, encoding='utf-8')
    (run / (variant + '.stderr')).write_text(result.stderr, encoding='utf-8')
    reds = [line for line in result.stdout.splitlines() if line.startswith('red: ')]
    rows = []
    for line in reds:
        match = re.fullmatch(r'red: comment (.+):(\d+): (.+)', line)
        assert match, line
        file, line_number, message = match.groups()
        assert message == expected['refusal'], line
        rows.append((file, int(line_number)))
    wanted = [(row['path'], row['line']) for row in expected['marked_reds']] if variant == 'marked' else []
    shortened = [(Path(file).name, line) for file, line in wanted]
    assert sorted(rows) == sorted(shortened), {'variant': variant, 'observed': rows, 'expected': shortened}
    assert result.returncode == int(bool(wanted)), result.stderr
    dbpath = root / '.flowguard/cache/map.sqlite'
    with sqlite3.connect(f'{dbpath.as_uri()}?mode=ro', uri=True) as db:
        source_paths = {row[0] for row in db.execute('SELECT path FROM file')}
    receipt = root / '.flowguard/cache/task.sqlite'
    with sqlite3.connect(f'{receipt.as_uri()}?mode=ro', uri=True) as db:
        saved, = db.execute("SELECT v FROM meta WHERE k = 'last_lines:static'").fetchone()
    located = [record['places'] for record in json.loads(saved)['lines'] if record['kind'] == 'red']
    assert sorted(located) == sorted([[f'{file}:{line}'] for file, line in wanted]), located
    assert all(file in source_paths for file in expected['active_map_controls']), source_paths
    assert not any(file.startswith(('retired/', 'excluded/', 'gitignored/')) for file in source_paths), source_paths
    observed[variant] = {'exit': result.returncode, 'reds': sorted(wanted), 'active_map_files': sorted(source_paths)}

(verification / 'matrix-observed.json').write_text(json.dumps(observed, indent=2) + '\n', encoding='utf-8')
print({variant: {'finished': data['exit'], 'real_markers': len(data['reds']), 'active_files': len(data['active_map_files'])}
       for variant, data in observed.items()})
