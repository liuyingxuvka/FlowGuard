"""Restore a proposed tree from its accepted parent without changing files or the real index.
Run from the FlowGuard clone. Use git diff BASE TREE to inspect the result.
Only additions and line ranges are stored, never the bodies of removed comments.
"""
import os
from pathlib import Path
import subprocess
import tempfile

BASE = '1032aad639c7fe30a25dd0a17b49513e3071fdfc'
TREE = '4114a51918b7d9b7c1bf8a20fd011b11175b8b2b'
EDITS = {'.agents/skills/flowguard/SKILL.md': (False, [(14, 16, '   python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\n   python -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\n'), (18, 19, '   See the [release](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.0) for the pinned command.\n')]), '.agents/skills/flowguard/reference.md': (False, [(533, 534, '`docs/upgrade-8.0.md` in the checkout. At the matching tag, verify the separate skill with\n`python scripts/install_skill.py --target PATH_TO_SKILLS --check`.\nWith approval, omit `--check` to replace `PATH_TO_SKILLS/flowguard`. Hosted copies may be managed separately.\n')]), 'CHANGELOG.md': (False, [(4, 5, '**Major release.** See the [8.0 upgrade guide](https://github.com/liuyingxuvka/FlowGuard/blob/v8.0.0/docs/upgrade-8.0.md) for migration.\n'), (10, 11, '  Older pins and each retired form have [migration steps](https://github.com/liuyingxuvka/FlowGuard/blob/v8.0.0/docs/upgrade-8.0.md).\n')]), 'README.md': (False, [(107, 108, 'git clone --depth 1 --branch v8.0.0 https://github.com/liuyingxuvka/FlowGuard.git\n'), (130, 131, 'Use Python 3.11+ and Git in a test environment. Install `v8.0.0` from this repository. PyPI has an unrelated namesake. Choose the second line for TS/JS. Both include Prisma and SQL.\n'), (133, 135, 'python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\npython -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\n'), (137, 138, 'To pin a commit, use the command in the [release notes](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.0) or the full source commit in place of the tag.\n')]), 'README.zh-CN.md': (False, [(106, 107, 'git clone --depth 1 --branch v8.0.0 https://github.com/liuyingxuvka/FlowGuard.git\n'), (129, 130, '在测试环境用 Python 3.11+ 和 Git 从本仓库安装 `v8.0.0`。PyPI 同名包是另一个项目。TS/JS 选第二条，两条都支持 Prisma 和 SQL。\n'), (132, 134, 'python -m pip install "flowguard @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\npython -m pip install "flowguard[languages] @ git+https://github.com/liuyingxuvka/FlowGuard.git@v8.0.0"\n'), (136, 137, '要固定到某次提交，请用[发布说明](https://github.com/liuyingxuvka/FlowGuard/releases/tag/v8.0.0)里的命令。若只给出完整提交号，用它替换上面命令里的标签。\n')]), 'flowguard/__init__.py': (False, [(2, 3, '__version__ = "8.0.0"\n')]), 'pyproject.toml': (False, [(6, 7, 'version = "8.0.0"\n')]), 'tests/test_public_docs.py': (False, [(13, 13, 'import tomllib\n'), (243, 243, "    assert 'With approval, omit `--check` to replace' in ref\n"), (262, 263, "    package = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))\n    assert package['project']['version'] == __version__\n    changes = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')\n    assert re.findall(r'^## v(\\d+\\.\\d+\\.\\d+) ', changes, re.M)[0] == __version__\n    source = f'git+https://github.com/liuyingxuvka/FlowGuard.git@v{__version__}'\n"), (265, 265, "    for readme in documents[:2]:\n        assert f'`v{__version__}`' in readme\n        assert f'git clone --depth 1 --branch v{__version__} https://github.com/liuyingxuvka/FlowGuard.git' in readme\n"), (266, 267, "        assert f'(https://github.com/liuyingxuvka/FlowGuard/releases/tag/v{__version__})' in document\n"), (270, 270, "\n\ndef test_8_0_migration_links_also_work_on_the_release_page():\n    changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')\n    notes = changelog.split('## v8.0.0 - ', 1)[1].split('\\n## ', 1)[0]\n    guide = 'docs/upgrade-8.0.md'\n    assert (ROOT / guide).is_file()\n    assert notes.count(f'](https://github.com/liuyingxuvka/FlowGuard/blob/v8.0.0/{guide})') == 2\n")])}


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
