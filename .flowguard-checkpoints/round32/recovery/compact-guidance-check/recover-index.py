"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = '779cde1e595771b2930cb8db8eacedebc245653f'
TREE = '6a84a4374b9d873c5720c284cfcc3e7669818dbc'
EDITS = {'flowguard/intent/anchors.py': (False, [(854, 855, '    return _parse_anchor(path, anchor, _anchor_bytes(path, anchor))\n\n\ndef _anchor_bytes(path, anchor):\n    raw = path.read_bytes() if anchor.source_digest else None\n    if raw is None or content_digest(path, data=raw) != anchor.source_digest:\n'), (856, 857, '    return raw\n\n\ndef _parse_anchor(path, anchor, raw):\n    text = read_source(path, data=raw)\n'), (1041, 1042, '        raw = _anchor_bytes(source_file, anchor)\n        digest = anchor.source_digest\n'), (1044, 1045, '            path, tree, function = _session_fact(key, lambda: _parse_anchor(source_file, anchor, raw))\n'), (1050, 1051, '                preparation.sources[key] = _parse_anchor(source_file, anchor, raw)\n')]), 'flowguard/structure/roots.py': (False, [(23, 24, '# the TOML type it reads there, which the shared configuration reader judges.\n'), (32, 33, '    it), read as every reader of a pyproject.toml reads one (`store._project_sections`): bytes that are no UTF-8\n'), (36, 38, '    from .store import _project_sections\n    return _project_sections(root, rel, PACKAGING)\n')]), 'flowguard/structure/store.py': (False, [(424, 424, '    return _project_sections(root, path, {section: keys}, data=data)[section]\n\n\ndef _project_sections(root, path, sections, *, data=None):\n    """Check related tables against one read of the file, without sharing across calls."""\n'), (429, 430, '            return {section: {} for section in sections}\n'), (436, 436, '    return {name: _section(document, subject, name, keys, historical=data is not None)\n            for name, keys in sections.items()}\n\n\ndef _section(document, subject, section, keys, *, historical):\n'), (437, 438, '        types = FLOWGUARD_KEYS if not historical else _HISTORICAL_FLOWGUARD_KEYS\n'), (445, 446, "    if section == 'flowguard' and not historical and 'check_lines' in settings and (read is None or 'check_lines' in read):\n")]), 'tests/intent_engine/test_anchors.py': (False, [(41, 41, "\n\ndef test_observation_parses_the_bytes_it_checked_and_rechecks_each_input(tmp_path, monkeypatch):\n    root, index = source(tmp_path, GOOD)\n    anchor, = index.entries\n    path = root / anchor.file\n    reads = []\n    original = Path.read_bytes\n\n    def read(file):\n        if file == path:\n            reads.append(file)\n        return original(file)\n\n    monkeypatch.setattr(Path, 'read_bytes', read)\n    with A._execution_session(root):\n        # Stop after the verified parse, before importing any code.\n        for count in (1, 2):\n            assert A.observe(root, anchor, {}).reasons == ('observation fields differ from the real anchor parameters',)\n            assert reads == [path] * count\n        path.write_text(GOOD.replace('18', '19'), encoding='utf-8')\n        result = A.observe(root, anchor, {})\n        assert result.status == 'red' and 'anchor source changed' in result.reasons[0]\n        assert reads == [path] * 3\n")]), 'tests/intent_engine/test_vitest_adapter.py': (False, [(13, 13, 'import tempfile\n'), (1641, 1642, ''), (1647, 1648, '        from tempfile import NamedTemporaryFile\n'), (1651, 1653, "            # Inherited projects can report concurrently. On Windows two appends can write at the same offset.\n            with NamedTemporaryFile(dir=os.environ['FLOWGUARD_TEST_WORKER_STDIN'], delete=False) as stream:\n                stream.write(raw)\n"), (1655, 1656, ''), (1659, 1660, "        messages = Path(tempfile.mkdtemp(dir=tmp_path))\n        monkeypatch.setenv('FLOWGUARD_TEST_WORKER_STDIN', str(messages))\n"), (1670, 1671, '        envelopes = [json.loads(message.read_bytes()) for message in messages.iterdir()]\n')]), 'tests/structure/test_reading.py': (False, [(156, 157, '    # by `store._project_sections`, which judges each table and key config_roots reads and names the file.\n'), (197, 197, '\n\ndef test_packaging_sections_share_one_read_but_never_an_earlier_file(tmp_path, monkeypatch):\n    from pathlib import Path\n    import pytest\n    from flowguard.structure import roots\n    from flowguard.structure.store import UnreadableConfig\n\n    path = tmp_path / \'pyproject.toml\'\n    path.write_text(\'[tool.pytest.ini_options]\\npythonpath = ["app"]\\n\', encoding=\'utf-8\')\n    original = Path.read_text\n    reads = []\n\n    def read(file, *args, **kwargs):\n        if file == path:\n            reads.append(file)\n        return original(file, *args, **kwargs)\n\n    monkeypatch.setattr(Path, \'read_text\', read)\n    assert roots._tool(tmp_path, path.name) == {\n        \'setuptools\': {}, \'poetry\': {}, \'pytest\': {\'ini_options\': {\'pythonpath\': [\'app\']}}}\n    assert reads == [path]\n    path.write_text(\'[tool.poetry]\\npackages = 1\\n\', encoding=\'utf-8\')\n    with pytest.raises(UnreadableConfig, match=r\'pyproject\\.toml: tool\\.poetry\\.packages\'):\n        roots._tool(tmp_path, path.name)\n    assert reads == [path, path]\n')])}


def git(*args, data=None):
    return subprocess.check_output(['git', *args], input=data, env=env)


with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / 'index'))
    git('read-tree', BASE)
    for path, (create, parts) in EDITS.items():
        if parts is None:
            git('update-index', '--force-remove', '--', path)
            continue
        lines = [] if create else git('show', BASE + ':' + path).decode('utf-8').splitlines(keepends=True)
        for start, end, replacement in reversed(parts):
            lines[start:end] = [replacement]
        blob = git('hash-object', '-w', '--stdin', data=''.join(lines).encode('utf-8')).decode().strip()
        git('update-index', '--add', '--cacheinfo', '100644', blob, path)
    got = git('write-tree').decode().strip()
    if got != TREE:
        raise SystemExit('Tree mismatch')
    print(got)
