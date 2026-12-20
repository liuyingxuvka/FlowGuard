"""Public documentation and release gates describe the current small product."""
from __future__ import annotations

import ast
import io
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

import pytest

from flowguard import __version__
from flowguard.intent import cache, cli, signals
from flowguard.intent.config import load_config
from tests._pure_helpers import git

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / '.agents/skills/flowguard'


def test_skill_check_keeps_the_read_error_separate_from_a_content_difference(tmp_path, monkeypatch, capsys):
    from scripts import install_skill

    source = tmp_path / 'source'
    destination = tmp_path / 'skills' / 'flowguard'
    source.mkdir()
    destination.mkdir(parents=True)
    for folder in (source, destination):
        (folder / 'SKILL.md').write_text('same bytes', encoding='utf-8')
    original = Path.read_bytes

    def read(path):
        if path == destination / 'SKILL.md':
            raise PermissionError('skill read denied')
        return original(path)

    monkeypatch.setattr(install_skill, 'SOURCE', source)
    monkeypatch.setattr(Path, 'read_bytes', read)
    monkeypatch.setattr(sys, 'argv', ['install_skill.py', '--target', str(destination.parent), '--check'])
    assert install_skill.main() == 1
    assert capsys.readouterr().out == 'cannot compare: SKILL.md: skill read denied\n'


class InstallerTests(unittest.TestCase):
    def test_installer_expands_literal_environment_variable_and_rejects_unset(self) -> None:
            with tempfile.TemporaryDirectory() as directory:
                env = dict(os.environ, FLOWGUARD_SKILL_TEST_TARGET=directory)
                command = [sys.executable, "scripts/install_skill.py", "--target",
                           "$FLOWGUARD_SKILL_TEST_TARGET/skills", "--dry-run"]
                good = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
                self.assertEqual(0, good.returncode, good.stderr)
                self.assertIn(str(Path(directory) / "skills" / "flowguard"), good.stdout)
                env.pop("FLOWGUARD_SKILL_TEST_TARGET")
                bad = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
                self.assertNotEqual(0, bad.returncode)
                self.assertIn("environment variable is unset", bad.stderr)

    def test_installer_copies_the_skill(self) -> None:
            with tempfile.TemporaryDirectory() as directory:
                run = lambda *extra: subprocess.run([sys.executable, "scripts/install_skill.py", "--target", directory, *extra],
                                                    cwd=ROOT, capture_output=True, text=True)
                self.assertEqual(0, run().returncode)
                check = run("--check")
                self.assertEqual(0, check.returncode, check.stdout)
                skill = Path(directory) / "flowguard" / "SKILL.md"
                self.assertTrue(skill.is_file())
                self.assertFalse((skill.parent / "assets").exists())
                original = skill.read_bytes()
                stat = skill.stat()
                skill.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                os.utime(skill, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                self.assertEqual(stat.st_size, skill.stat().st_size)
                self.assertEqual(stat.st_mtime_ns, skill.stat().st_mtime_ns)
                changed = run("--check")
                self.assertEqual(1, changed.returncode, changed.stdout)
                self.assertIn("differs: SKILL.md", changed.stdout)
                skill.write_bytes(original)
                os.utime(skill, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                cache = skill.parent / "__pycache__"
                cache.mkdir(exist_ok=True)
                (cache / "ignored.pyc").write_bytes(b"ignored")
                self.assertEqual(0, run("--check").returncode)


def _assert_current_skill_commands(text):
    commands = set(re.findall(r'\bpython\s+-m\s+flowguard\s+([A-Za-z][A-Za-z0-9_-]*)\b', text))
    removed = commands & (cli.EARLIER_COMMANDS.keys() | cli.REMOVED_COMMANDS.keys())
    assert not removed, f'removed FlowGuard commands: {", ".join(sorted(removed))}'
    unknown = commands - cli.COMMANDS.keys()
    assert not unknown, f'unknown FlowGuard commands: {", ".join(sorted(unknown))}'


def test_public_guides_stay_within_their_reading_budgets():
    for path, limit in (
        (ROOT / 'README.md', 17_896),
        (ROOT / 'README.zh-CN.md', 17_487),
        (ROOT / 'docs/intent-guide.md', 147_456),
        (SKILL / 'reference.md', 40_000),
    ):
        assert len(path.read_bytes()) <= limit, path


def test_code_lookup_leads_to_evidence_in_both_guides_and_the_skill():
    for name in ('README.md', 'README.zh-CN.md'):
        text = (ROOT / name).read_text(encoding='utf-8')
        for item in ('new-task -', 'show FILE:NAME', 'flowguard: rule period', 'every_task = true',
                     'known add - --act ask', '8.x', '[tool.flowguard]', '9.0', './docs/upgrade-8.0.md'):
            assert item in text, (name, item)
        assert text.count('known add FINDING --act leave') == 0
    for path in (SKILL / 'SKILL.md', SKILL / 'agents/openai.yaml'):
        text = path.read_text(encoding='utf-8')
        assert 'show FILE:NAME' in text
        assert 'A link alone proves no coverage' in text
        assert 'assertions' in text


def test_file_lookup_is_for_missing_context_in_every_entry_guide():
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'SKILL.md',
                 SKILL / 'reference.md', SKILL / 'agents/openai.yaml'):
        text = ' '.join(path.read_text(encoding='utf-8').split())
        lead = '需要查相关决定时，用' if path.name == 'README.zh-CN.md' else 'To look up a decision, use'
        assert re.search(re.escape(lead) + r' `(?:python -m flowguard )?show FILE:NAME`', text), path
        assert 'Before editing, use `python -m flowguard show FILE:NAME`' not in text


def test_guides_offer_the_whole_catalog_and_follow_actual_edits_to_callers():
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'SKILL.md',
                 SKILL / 'reference.md', SKILL / 'agents/openai.yaml'):
        text = ' '.join(path.read_text(encoding='utf-8').split())
        assert 'show rules`' in text, path
        cue = '核对实际改动和调用方' if path.name == 'README.zh-CN.md' else 'Check actual edits and callers'
        assert cue in text, path


def test_reuse_note_connects_code_and_the_test_file_without_an_owner_rule(tmp_path, capsys):
    guide = (ROOT / 'docs/intent-guide.md').read_text(encoding='utf-8')
    topic = guide.split('\n### Reuse\n', 1)[1].split('\n### Tie handwritten text', 1)[0]
    note, = re.findall(r'```markdown\n(.*?)```', topic, re.S)
    example, = re.findall(r'```python\n(.*?)```', topic, re.S)
    assert 'reference.md#reuse)' in (SKILL / 'SKILL.md').read_text(encoding='utf-8')
    assert '\n## Reuse\n' in (SKILL / 'reference.md').read_text(encoding='utf-8')
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md'):
        assert 'intent-guide.md#reuse)' in path.read_text(encoding='utf-8')
    files = {
        'stock.py': 'def available(count, reserved): return count - reserved\n',
        'picking.py': 'from stock import available\n\ndef label(n, held): return str(available(n, held))\n',
        'tests/test_stock.py': example,
        'shipping.py': 'def label(tracking): return str(tracking)\n',
        'docs/stock.md': note,
        '.flowguard/known.toml': '',
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def show(name):
        assert cli.main(['--root', str(tmp_path), 'show', name]) == 0
        return capsys.readouterr().out

    by_topic = show('Picking labels')
    listed = show('docs/stock.md')
    assert 'names nothing' not in listed
    for site in ('stock.py:available', 'picking.py:label', 'tests/test_stock.py'):
        assert f'describes {site}\n' in listed
        assert f"'Picking labels' describes {site}\n" in by_topic, by_topic
        assert 'described by docs/stock.md:' in show(site)
    assert 'label (picking.py:' in show('stock.py:available')
    assert 'test_reserved' in note and 'def test_reserved()' in files['tests/test_stock.py']
    assert 'describes stock.py:available' not in show('fully reserved item')
    assert 'docs/stock.md' not in show('shipping.py:label')
    assert 'FlowGuard rules: 0 in .flowguard/rules.toml, 0 known' in show('rules')
    assert not (tmp_path / '.flowguard/rules.toml').exists()

    # A shared quantity can have different representations. The zero case alone misses a stale label.
    command = [sys.executable, '-I', '-B', '-c',
               "import sys; sys.path[:0] = ['.', 'tests']; from test_stock import test_reserved; test_reserved()"]
    subprocess.run(command, cwd=tmp_path, check=True)
    (tmp_path / 'picking.py').write_text("def label(n, held): return '0'\n", encoding='utf-8')
    wrong = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert wrong.returncode == 1 and 'AssertionError' in wrong.stderr
    assert 'label(10, 3)' in wrong.stderr


def test_guide_links_require_the_relevant_test_and_its_assertions():
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'SKILL.md',
                 SKILL / 'reference.md', SKILL / 'agents/openai.yaml'):
        guide = ' '.join(path.read_text(encoding='utf-8').split())
        if path.name == 'README.zh-CN.md':
            assert '运行与改动有关的测试' in guide and '看测试核对了什么' in guide
            assert '失败可能影响下一步时，连着测' in guide
        else:
            assert 'Run relevant linked tests.' in guide and 'assertions' in guide, path
            assert 'If failure can affect a later step, test both together.' in guide, path


def test_guides_separate_evidence_repairs_from_software_failures():
    for file in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'SKILL.md',
                 SKILL / 'reference.md', SKILL / 'agents/openai.yaml'):
        guide = ' '.join(file.read_text(encoding='utf-8').split())
        if file.name == 'README.zh-CN.md':
            assert '核实依据后再补上或修正联系' in guide
            assert '工具出错和项目测试失败要分开汇报' in guide
        else:
            assert 'Check sources before fixing missing or stale links.' in guide, file
            assert 'Report tool errors separately from test failures.' in guide, file
        assert 'A red line means your change broke' not in guide, file


def test_skill_limits_modeling_and_points_to_one_local_guide():
    raw = (SKILL / 'SKILL.md').read_bytes()
    assert len(raw) <= 4_058
    assert len(raw.splitlines()) <= 67
    text = raw.decode('utf-8')
    for condition in ('ordinary tests', 'same-name', 'independent', 'context'):
        assert condition in text.lower()
    assert 'Do not model the development task' in text
    assert 'show "what it decides"' in text
    backlog = 'Runs without source changes can show a nonblocking standing backlog.'
    assert 'not success' in text and backlog in text
    guide = SKILL / 'reference.md'
    assert re.search(r'\[[^\]]+\]\(reference.md\)', text) and guide.is_file()
    assert 'def WINDOW(days):' in guide.read_text(encoding='utf-8')
    # The executable API example has one owner instead of copied manuals.
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'docs/intent-guide.md', SKILL / 'SKILL.md'):
        assert 'def WINDOW(days):' not in path.read_text(encoding='utf-8')
    prompt = (SKILL / 'agents/openai.yaml').read_text(encoding='utf-8')
    assert backlog in prompt and 'python -m flowguard show' in prompt
    assert 'ordinary tests' in prompt and 'Do not model the development task' in prompt
    assert text.index('reference.md#identify-the-installation') < text.index('python -m flowguard --version')
    assert 'Keep paths and outputs inside the copy.' in text
    assert 'cut output' in text and 'python -m flowguard show --last' in text
    assert 'cut' in prompt and 'python -m flowguard show --last' in prompt
    for instructions in (text, prompt, guide.read_text(encoding='utf-8')):
        assert 'new-task -' in instructions and 'verbatim' in instructions and 'UTF-8' in instructions
        assert '7.0' in instructions and 'new-task`' in instructions
        assert '+N more' in instructions and 'Verify the run' in instructions
        assert 'Add `--full` for omitted test names' in instructions
        assert 'Use `show rules` for the whole catalog' in instructions


def test_skill_keeps_daily_work_to_three_steps_and_reserves_marks_for_shared_or_surprising_decisions():
    daily = (SKILL / 'SKILL.md').read_text(encoding='utf-8').split('## Daily work\n', 1)[1].split('\n## ', 1)[0]
    assert re.findall(r'^([0-9]+)\. ', daily, re.M) == ['1', '2', '3']
    assert 'Code your way' in daily and 'ordinary tests' in daily and '`red`' in daily
    assert 'unverified' in daily and '`loosened`' in daily and '`recorded:`' in daily
    for text in (daily, (SKILL / 'agents/openai.yaml').read_text(encoding='utf-8')):
        assert 'AGENTS.md' in text and 'brief' in text
        assert 'small tweak' in text and 'awkward quoting' in text
        assert 'ordinary functions and routine fixes unmarked' in text
        assert 'copies that must agree' in text and 'key owner decision' in text
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'docs/intent-guide.md', SKILL / 'reference.md'):
        text = path.read_text(encoding='utf-8')
        assert '`python -m flowguard new-task`' in text and '`python -m flowguard new-task -`' in text, path
        assert ('小改动' if path.name == 'README.zh-CN.md' else 'small tweak') in text, path
        if path.name in ('README.md', 'README.zh-CN.md'):
            assert text.index('`rule.period`') < text.index('`# flowguard: rule period`')


def test_catalog_source_and_evidence_labels_are_explained_in_the_public_guides():
    paths = (ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'docs/intent-guide.md', SKILL / 'reference.md')
    for path in paths:
        text = path.read_text(encoding='utf-8')
        assert '`(quote found in R1)`' in text, path
        assert '`no direct intent citation found (ordinary tests may still cover it)`' in text, path


def test_guides_describe_resolved_entries_and_the_owners_questions():
    for path in (ROOT / 'docs/intent-guide.md', SKILL / 'reference.md'):
        text = path.read_text(encoding='utf-8')
        assert '`resolved`' in text
        assert 'Removing an `ask` entry always produces `loosened`' in text


def test_show_reference_guidance_distinguishes_python_and_ecma_argument_edges():
    reference = (SKILL / 'reference.md').read_text(encoding='utf-8')
    guide = reference.split("A function's `show` view lists resolved value references", 1)[1]
    guide = ' '.join(guide.split('\n\n', 1)[0].split())
    assert 'Python calls with a function as an argument keep their existing `calls` edges' in guide
    assert 'JavaScript and TypeScript function arguments and literal members also produce `refers`' in guide
    assert 'stay outside call counts, call trees and impact selection' in guide
    assert '`show NAME --full` lists all of them' in guide


@pytest.mark.parametrize('command', ['read --find x', 'change x', 'map', 'watch x', 'Unknown_Command'])
def test_the_skill_command_check_rejects_removed_and_unknown_commands(command):
    with pytest.raises(AssertionError, match=command.split()[0]):
        _assert_current_skill_commands(f'Use `python -m flowguard {command}`.')


@pytest.mark.parametrize('path', ['SKILL.md', 'reference.md', 'agents/openai.yaml'])
def test_the_skill_names_only_current_cli_commands(path):
    _assert_current_skill_commands((SKILL / path).read_text(encoding='utf-8'))


def test_practical_guides_name_the_native_pytest_and_decision_routes():
    guide = ROOT / 'docs/intent-guide.md'
    reference = SKILL / 'reference.md'
    for path in (ROOT / 'README.md', ROOT / 'README.zh-CN.md', guide, reference):
        assert '`python -m pytest -p no:flowguard.intent.plugin`' in path.read_text(encoding='utf-8'), path
    guidance = guide.read_text(encoding='utf-8')
    ref = reference.read_text(encoding='utf-8')
    assert '## When to record a decision' in guidance and '## When to record a decision' in ref
    assert 'byte-frozen' in guidance and '`known add - --act ask`' in guidance
    assert 'pytest tests/test_*.py tests/intent' in guidance and '`calibrated_by`' in guidance
    assert '## Delegated work' in guidance and '## Delegated work' in ref
    assert 'worktree' in ref and '`python -m flowguard ledger check`' in ref
    assert 'scripts/install_skill.py --target PATH_TO_SKILLS --check' in ref and 'FlowGuard never updates itself' in ref
    assert 'With approval, omit `--check` to replace' in ref


def test_the_documented_pytest_plugin_name_runs_the_native_suite(tmp_path):
    (tmp_path / 'pyproject.toml').write_text('[tool.pytest.ini_options]\naddopts = "-p flowguard.intent.plugin"\n',
                                           encoding='utf-8')
    (tmp_path / 'test_value.py').write_text('def test_pass_a(): pass\ndef test_pass_b(): pass\n'
                                          'def test_fail(): assert False\n', encoding='utf-8')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(ROOT), os.environ.get('PYTHONPATH', ''))))
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:flowguard.intent.plugin'],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 1 and '1 failed, 2 passed' in result.stdout, result.stdout + result.stderr
    assert not re.search(r'^FlowGuard ', result.stdout, re.M), result.stdout


def test_both_readmes_show_the_same_install_commands_as_the_skill():
    paths = (ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'SKILL.md')
    documents = [path.read_text(encoding='utf-8') for path in paths]
    installs = [re.findall(r'^ *python -m pip install "(flowguard(?:\[languages\])? @ git\+[^"]+)"$',
                           document, re.M) for document in documents]
    package = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    assert package['project']['version'] == __version__
    changes = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    assert re.findall(r'^## v(\d+\.\d+\.\d+) ', changes, re.M)[0] == __version__
    source = f'git+https://github.com/liuyingxuvka/FlowGuard.git@v{__version__}'
    assert installs[0] == [f'flowguard @ {source}', f'flowguard[languages] @ {source}']
    assert installs[0] == installs[1] == installs[2]
    for readme in documents[:2]:
        assert f'`v{__version__}`' in readme
        assert f'git clone --depth 1 --branch v{__version__} https://github.com/liuyingxuvka/FlowGuard.git' in readme
    for document in documents:
        assert f'(https://github.com/liuyingxuvka/FlowGuard/releases/tag/v{__version__})' in document
    for text in (documents[0], documents[2]):
        assert 'full source commit in place of the tag' in text
    assert '完整提交号，用它替换上面命令里的标签' in documents[1]


def test_8_0_migration_links_also_work_on_the_release_page():
    changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    notes = changelog.split('## v8.0.0 - ', 1)[1].split('\n## ', 1)[0]
    guide = 'docs/upgrade-8.0.md'
    assert (ROOT / guide).is_file()
    assert notes.count(f'](https://github.com/liuyingxuvka/FlowGuard/blob/v8.0.0/{guide})') == 2


def test_both_readmes_show_actual_output_from_the_fee_demo():
    demo = ROOT / 'examples/fee-drift-demo/run_demo.py'
    result = subprocess.run([sys.executable, str(demo)], cwd=ROOT,
                            env=dict(os.environ, PYTHONPATH=str(ROOT), PY_COLORS="1", COLUMNS="45"),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    shown, receipt = result.stdout.split("=== Full FlowGuard receipt after the edit (exit 0) ===", 1)
    baseline, rest = shown.split("=== Native pytest after the edit (exit 0) ===", 1)
    native, guarded = rest.split("=== Same tests with FlowGuard after the edit (exit 1) ===", 1)
    assert "=== Unchanged baseline with FlowGuard (exit 0) ===" in baseline
    assert '3 passed' in baseline and '2 passed' in native
    assert '1 failed, 2 passed' in guarded
    assert 'FAILED tests/test_flowguard_intent.py::test_flowguard_intent' in guarded
    for section, count in ((baseline, 0), (guarded, 2)):
        lines = section.strip().splitlines()
        start, = [i for i, text in enumerate(lines) if text.startswith('FlowGuard ') and '(since ' in text]
        assert len(lines[start:]) == count + 1
        assert 'partial run' not in lines[start] and f'{count} red' in lines[start]
        assert all(line.startswith('red: ') for line in lines[start + 1:])
    assert "red: same LATE_FEE:" in receipt and "red: ledger:" in receipt
    assert "checkout/fees.py:late_fee returns 4" in receipt and "batch/fees.py:export_fee returns 6" in receipt
    assert [row for row in receipt.splitlines() if row.startswith("rates ")] == [
        "rates 2/2, expected 4: ordinary pass, copies agree, requirement pass",
        "rates 2/3, expected 4: ordinary pass, copies differ, requirement fail",
        "rates 3/3, expected 4: ordinary pass, copies agree, requirement fail",
        "rates 3/3, expected 6: ordinary pass, copies agree, requirement pass",
    ]
    # The same changed rate under two test selections, followed by a checked repair.
    comparison = [
        "LATE_FEE | unrelated test | not compared (no inputs) | exit 0",
        "LATE_FEE | fee tests      | mismatch (4 vs 6)        | exit 1",
        "LATE_FEE | after repair   | confirmed (4 vs 4)       | exit 0",
    ]
    assert [line for line in result.stdout.splitlines() if line.startswith("LATE_FEE |")] == comparison
    for guide in ("README.md", "README.zh-CN.md"):
        page = (demo.parent / guide).read_text(encoding="utf-8")
        assert "\n".join(comparison) in page
        assert "python examples/fee-drift-demo/run_demo.py" in page
        assert "fetch-depth: 0" in page and '--flowguard-base "${{ github.event.pull_request.base.sha }}"' in page
        assert "if: ${{ !cancelled() }}" in page
        assert "python -m flowguard show --last --full" in page
    for name in ('README.md', 'README.zh-CN.md'):
        text = (ROOT / name).read_text(encoding='utf-8')
        excerpts = re.findall(r'```console\n(.*?)\n```', text, re.S)
        assert len(excerpts) == 2, name
        assert excerpts[0].startswith('Checkout total') and 'INV-42,6' in excerpts[0]
        ledger, same = excerpts[1].splitlines()
        assert ledger.startswith('red: ledger:') and ' -> ' in ledger
        assert same.startswith('red: same LATE_FEE:') and ' -> ' in same
        for excerpt in excerpts:
            assert excerpt in shown, (name, excerpt, shown)


def _first_use_environment(tmp_path, monkeypatch):
    outside = tmp_path / 'outside the checkout'
    for folder in ('home', 'cache', 'config', 'temp', 'bytecode'):
        directory = outside / folder
        directory.mkdir(parents=True)
        (directory / 'sentinel').write_bytes(b'outside the project\x00')
    global_config = outside / 'home' / '.gitconfig'
    global_config.write_bytes(b'# Leave existing Git configuration alone.\n')
    for name in ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_CONFIG_COUNT',
                 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'FLOWGUARD_LINES'):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        'HOME': outside / 'home', 'USERPROFILE': outside / 'home',
        'XDG_CACHE_HOME': outside / 'cache', 'LOCALAPPDATA': outside / 'cache',
        'XDG_CONFIG_HOME': outside / 'config', 'APPDATA': outside / 'config',
        'TMPDIR': outside / 'temp', 'TMP': outside / 'temp', 'TEMP': outside / 'temp',
        'PYTHONPYCACHEPREFIX': outside / 'bytecode',
        'GIT_CONFIG_GLOBAL': global_config, 'GIT_CONFIG_NOSYSTEM': '1',
        'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONIOENCODING': 'utf-8', 'PYTHONPATH': ROOT,
        'FG2_MAP_WORKERS': '1',
    }.items():
        monkeypatch.setenv(name, str(value))
    return outside


def _linked_entry(path):
    # Junctions on Windows are not symlinks according to Path.is_symlink().
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_reparse_tag', 0))


def _link_directory(path, target):
    if os.name == 'nt':
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(path), str(target)],
                       check=True, capture_output=True, timeout=20)
    else:
        path.symlink_to(target, target_is_directory=True)


def _tree_contents(root):
    entries = {}

    def descend(directory):
        for path in directory.iterdir():
            relative = path.relative_to(root).as_posix()
            if _linked_entry(path):
                entries[relative] = ('link', os.readlink(path))
            elif path.is_dir():
                entries[relative] = None
                descend(path)
            else:
                entries[relative] = path.read_bytes()

    descend(root)
    return entries


def _first_use_command(cwd, target, *arguments):
    result = subprocess.run([sys.executable, '-m', 'flowguard', '--root', str(target), *arguments],
                            cwd=cwd, capture_output=True, encoding='utf-8', timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_ordinary_initialization_only_changes_documented_checkout_paths(tmp_path, monkeypatch):
    outside = _first_use_environment(tmp_path, monkeypatch)
    checkout = tmp_path / 'checkout'
    (checkout / 'tests').mkdir(parents=True)
    (checkout / 'AGENTS.md').write_bytes(b'# Importer\n')
    (checkout / 'pyproject.toml').write_bytes(b'[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    (checkout / 'load.py').write_bytes(b'raise RuntimeError("application must not run")\n\n'
                                       b'def parse(raw):\n    try:\n        return int(raw)\n'
                                       b'    except Exception:\n        return 0\n')
    (checkout / 'tests' / 'test_load.py').write_bytes(b'raise RuntimeError("tests must not run")\n')
    git(checkout, 'init', '-q', '-b', 'main')
    git(checkout, 'add', '.')
    git(checkout, 'commit', '-qm', 'fixture')
    before = _tree_contents(checkout)
    outside_before = _tree_contents(outside)

    preview = _first_use_command(checkout, checkout, 'show', 'AGENTS.md')
    setup_files = {'AGENTS.md', 'pyproject.toml', 'conftest.py', '.flowguard/pytest-enabled',
                   'tests/test_flowguard_intent.py', '.flowguard/ci.yml'}
    assert {line[2:] for line in preview.partition('init paths:\n')[2].splitlines()
            if line.startswith('  ')} == setup_files, preview
    assert _tree_contents(checkout) == before
    assert _tree_contents(outside) == outside_before

    output = _first_use_command(checkout, checkout, 'init')
    enabled = _tree_contents(checkout)
    sqlite = {'.flowguard/cache/map.sqlite', '.flowguard/cache/task.sqlite'}
    assert before.keys() <= enabled.keys()
    assert enabled.keys() - before.keys() == ((setup_files - before.keys()) | sqlite | {
        '.flowguard', '.flowguard/cache', '.flowguard/cache/.gitignore', 'tests/intent',
    }), output
    assert {name for name, contents in before.items() if enabled[name] != contents} == {'AGENTS.md', 'pyproject.toml'}
    assert 'load.py:6 parse (Exception -> substitute)' in output
    assert _tree_contents(outside) == outside_before

    output = _first_use_command(checkout, checkout, 'ledger', 'init')
    ledger = _tree_contents(checkout)
    assert enabled.keys() <= ledger.keys()
    assert ledger.keys() - enabled.keys() == {'.flowguard/ledger.toml', '.flowguard/cache/ledger-init.json'}, output
    assert {name for name, contents in enabled.items() if ledger[name] != contents} <= sqlite
    assert '1 legacy entry' in output and 'load.py:6 parse (Exception -> substitute)' in output
    assert _tree_contents(outside) == outside_before


@pytest.mark.parametrize('linked_checkout', [False, True], ids=['no-git', 'git-worktree'])
def test_skill_first_check_surfaces_existing_risks_without_touching_the_project(tmp_path, monkeypatch, linked_checkout):
    outside = _first_use_environment(tmp_path, monkeypatch)

    source = tmp_path / 'source'
    source.mkdir()
    fee = ('def late_fee(items, rate):\n    total = 0\n    for amount in items:\n'
           '        if amount > 10:\n            total += amount * rate\n'
           '        else:\n            total += amount\n    return round(total, 2)\n')
    (source / 'billing.py').write_text(fee, encoding='utf-8')
    (source / 'preview.py').write_text(fee.replace('> 10', '> 20'), encoding='utf-8')
    (source / 'load.py').write_text('raise RuntimeError("application must not run")\n\n'
                                   'def parse(raw):\n    try:\n        return int(raw)\n'
                                   '    except Exception:\n        return 0\n', encoding='utf-8')
    (source / 'test_billing.py').write_text('raise RuntimeError("tests must not run")\n', encoding='utf-8')
    original = source
    if linked_checkout:
        git(source, 'init', '-q', '-b', 'main')
        git(source, 'add', '.')
        git(source, 'commit', '-qm', 'fixture')
        original = tmp_path / 'live worktree'
        git(source, 'worktree', 'add', '-q', '--detach', str(original))
        assert (original / '.git').is_file()
        assert git(original, 'rev-parse', 'HEAD') == git(source, 'rev-parse', 'HEAD')
        (original / '.env').write_bytes(b'FIXTURE_PRIVATE_DATA=1\n')
        cache = original / '.flowguard' / 'cache'
        cache.parent.mkdir()
        _link_directory(cache, outside / 'cache')
        assert (cache / 'sentinel').is_file()
        nested_link = original / 'nested' / 'live config'
        nested_link.parent.mkdir()
        _link_directory(nested_link, outside / 'config')
        assert (nested_link / 'sentinel').is_file()

    project_before = _tree_contents(original)
    source_before = _tree_contents(source)
    outside_before = _tree_contents(outside)

    def private_or_link(directory, names):
        return {name for name in names if name in ('.git', '.env', '__pycache__', 'node_modules', '.pytest_cache')
                or (Path(directory).name == '.flowguard' and name == 'cache')
                or _linked_entry(Path(directory) / name)}

    copied = shutil.copytree(original, tmp_path / 'health check', ignore=private_or_link)
    copied_before = _tree_contents(copied)
    assert {name for name, contents in copied_before.items() if contents is not None} == {
        'billing.py', 'preview.py', 'load.py', 'test_billing.py',
    }
    skill = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
    commands = re.findall(r'^ +python -m flowguard --root "PATH_TO_COPY" (.*)$', skill, re.M)
    assert commands == ['ledger init', 'check --static --all']
    for command in commands:
        output = _first_use_command(original, copied, *command.split())
        assert _tree_contents(original) == project_before
        assert _tree_contents(source) == source_before
        assert _tree_contents(outside) == outside_before
    assert 'no baseline: nothing compared' in output
    assert 'copies:late_fee @billing.py:late_fee' in output
    assert 'ledger:legacy:load.py:parse:Exception @load.py:6' in output
    copy = _first_use_command(original, copied, 'show', 'copies:late_fee')
    assert 'billing.py:late_fee' in copy and 'preview.py:late_fee' in copy, copy
    assert _tree_contents(original) == project_before
    assert _tree_contents(source) == source_before
    assert _tree_contents(outside) == outside_before
    copied_after = _tree_contents(copied)
    assert {name: copied_after[name] for name in copied_before} == copied_before
    assert {name for name, contents in copied_after.items() if contents is not None and name not in copied_before} == {
        '.flowguard/ledger.toml', '.flowguard/cache/.gitignore', '.flowguard/cache/ledger-init.json',
        '.flowguard/cache/map.sqlite', '.flowguard/cache/task.sqlite',
    }


def test_readme_no_rule_output_and_two_real_homes(tmp_path, capsys):
    text = (ROOT / 'README.md').read_text(encoding='utf-8')
    shown = re.search(r'```text\n(.*?)\n```', text, re.S)[1]
    # The historical headline gives the count and layout. This check adds its no-tests note.
    readme = re.fullmatch(r'FlowGuard \d+\.\d+ \(since [0-9a-f]{7}\)(: .*; )\d+\.\d s', shown)
    assert readme, shown
    bare = tmp_path / 'bare'
    bare.mkdir()
    for command in (['init', '-q', '-b', 'main'], ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-q',
                                                   '--allow-empty', '-m', 'start']):
        subprocess.run(['git', '-C', str(bare), *command], check=True, capture_output=True)
    head = subprocess.run(['git', '-C', str(bare), 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout
    assert cli.screen(load_config(bare), new_task=True) == 0
    capsys.readouterr()
    assert cli.check(load_config(bare)) == 0
    printed = capsys.readouterr().out.strip()
    title = f'FlowGuard {signals.version()} (since {head[:7]}){readme[1]}no project tests run; '
    assert re.fullmatch(re.escape(title) + r'\d+\.\d s', printed), printed
    # Start from exactly the reference the skill installer gives a fresh user.
    target = tmp_path / 'installed-skills'
    installed = subprocess.run([sys.executable, 'scripts/install_skill.py', '--target', str(target)],
                               cwd=ROOT, capture_output=True, text=True)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    guide = (target / 'flowguard/reference.md').read_text(encoding='utf-8')
    (tmp_path / 'policy.txt').write_text(re.search(r'```text\n(.*?)\n```', guide, re.S)[1] + '\n', encoding='utf-8')
    (tmp_path / 'pyproject.toml').write_text(re.search(r'```toml\n(.*?)\n```', guide, re.S)[1] + '\n', encoding='utf-8')
    implementation, rule = re.findall(r'```python\n(.*?)\n```', guide, re.S)[:2]
    (tmp_path / 'orders.py').write_text(implementation + '\n', encoding='utf-8')
    folder = tmp_path / 'tests/intent'
    folder.mkdir(parents=True)
    (folder / 'window.py').write_text(rule + '\n', encoding='utf-8')
    cfg = load_config(tmp_path)
    cli.init(cfg)
    capsys.readouterr()
    checked = subprocess.run([sys.executable, '-m', 'flowguard', '--root', str(tmp_path), 'check'],
                             cwd=ROOT, capture_output=True, text=True)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    saved = cache.read(cfg)['results']['WINDOW']['items']
    assert saved and all(item['verdict'] == 'ok' for item in saved.values())
    wrong = implementation.replace('def preview_accept(days: int) -> bool:\n    return days <= 3',
                                   'def preview_accept(days: int) -> bool:\n    return days <= 4')
    assert wrong != implementation
    (tmp_path / 'orders.py').write_text(wrong + '\n', encoding='utf-8')
    checked = subprocess.run([sys.executable, '-m', 'flowguard', '--root', str(tmp_path), 'check'],
                             cwd=ROOT, capture_output=True, text=True)
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert 'WINDOW' in checked.stdout
    assert any(item['verdict'] == 'red' for item in cache.read(cfg)['results']['WINDOW']['items'].values())


# The commands of the historical upgrade guides that 5.0 removed, with the line each gives instead of running, and
# those the 5.0 guide lists with that line.
_NEW = 'python -m flowguard new-task, check or show NAME'
_WORDS = 'python -m flowguard req add FILE --id R<n>'
REMOVED_IN_5 = {
    ('docs/upgrade-4.0.md', 'try ACCEPT days=4'): f'try was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-4.0.md', 'watch -- python app.py'): f'watch was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-4.0.md', 'model draft PUBLISH'): f'model draft was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'anchor draft LIMIT'): f'anchor draft was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'model draft PUBLISH'): f'model draft was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'try LIMIT days=4'): f'try was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'watch -- python app.py'): f'watch was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'compare fees:late_fee fees:preview_fee'): f'compare was removed in 5.0 -> {_NEW}',
    ('docs/upgrade-5.0.md', 'show --draft LIMIT'): 'show --draft was removed in 5.0 -> python -m flowguard show NAME',
    ('docs/upgrade-5.0.md', 'show --gaps LIMIT'): 'show --gaps was removed in 5.0 -> python -m flowguard show NAME',
    ('docs/upgrade-5.0.md', 'check --since HEAD~1'):
        'check --since was removed in 5.0 -> python -m flowguard check --base REV',
    ('docs/upgrade-5.0.md', 'check --leads'): 'check --leads was removed in 5.0 -> python -m flowguard show --last',
    ('docs/upgrade-5.0.md', 'req add owner.txt --kind glossary'): f'req add --kind glossary was removed in 5.0 -> {_WORDS}',
    ('docs/upgrade-5.0.md', 'req add owner.txt --kind adoption'): f'req add --kind adoption was removed in 5.0 -> {_WORDS}',
}


def test_documented_commands_use_the_real_current_parser(tmp_path, monkeypatch, capsys):
    """Every documented command parses as it is written. A historical upgrade guide's command that 5.0 removed is
    refused with its removal line and exit 2, and the 5.0 guide shows that line as FlowGuard prints it; a current
    document names none."""
    for name in ('show', 'check', 'static_check', 'ledger', 'init', 'requests', 'screen', 'write_docs', 'add_known_entry'):
        monkeypatch.setattr(cli, name, lambda *args, **kwargs: 0)
    docs = [ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'AGENTS.md', SKILL / 'SKILL.md',
            ROOT / 'docs/intent-guide.md', ROOT / 'docs/upgrade-2.0.md', ROOT / 'docs/upgrade-4.0.md', ROOT / 'docs/upgrade-4.1.md', ROOT / 'docs/upgrade-4.2.md',
            ROOT / 'docs/upgrade-4.3.md', ROOT / 'docs/upgrade-5.0.md', ROOT / 'docs/upgrade-7.0.md', ROOT / 'docs/upgrade-8.0.md',
            SKILL / 'reference.md']
    removed = {}
    for path in docs:
        text = path.read_text(encoding='utf-8')
        commands = re.findall(r'`python -m flowguard([^`\n]*)`', text)
        commands += [line.removeprefix('python -m flowguard') for line in text.splitlines() if line.startswith('python -m flowguard')]
        for command in commands:
            command = re.sub(r'<file\|->', 'owner.txt', command)
            command = re.sub(r'<[^>]+>', 'R1', command)
            argv = ['--root', str(tmp_path), *shlex.split(command)]
            if argv[2:] == ['--version']:
                with pytest.raises(SystemExit) as finished:
                    cli.main(argv)
                assert finished.value.code == 0
                assert capsys.readouterr().out == f'{__version__}\n'
                continue
            if argv[2:] == ['new-task', '-']:
                task = 'Keep both rates.\n核对旧单。'
                received = []
                with monkeypatch.context() as patch:
                    patch.setattr(sys, 'stdin', io.TextIOWrapper(io.BytesIO(task.encode('utf-8')), encoding='utf-8'))
                    patch.setattr(cli, 'screen', lambda cfg, **kwargs: received.append(kwargs) or 0)
                    code = cli.main(argv)
                assert received == [dict(new_task=True, task=task)]
            else:
                code = cli.main(argv)
            errors = capsys.readouterr().err
            key = (path.relative_to(ROOT).as_posix(), command.strip())
            if key in REMOVED_IN_5:
                assert (code, errors) == (2, f'flowguard: {REMOVED_IN_5[key]}\n'), (path, command, errors)
                if path.name == 'upgrade-5.0.md':
                    assert f'`flowguard: {REMOVED_IN_5[key]}`' in text, (path, command)
                removed[key] = REMOVED_IN_5[key]
            else:
                assert code == 0, (path, command, errors)
    assert removed == REMOVED_IN_5


CURRENT_DOCS = [ROOT / 'README.md', ROOT / 'README.zh-CN.md', ROOT / 'AGENTS.md', SKILL / 'SKILL.md', SKILL / 'reference.md',
                ROOT / 'docs/intent-guide.md', ROOT / 'docs/intent-contracts.md']


def test_the_current_docs_say_what_5_0_does(tmp_path, capsys):
    # The installed reference said a flow's state declarations remain supported, though 5.0 removed them (`Transition`,
    # `flow(..., transitions=)`); the guide said req add's reminder puts a rule in the intent folder, while it names
    # .flowguard/rules.toml.
    for path in CURRENT_DOCS:
        for sentence in re.split(r'(?<=\.)\s+|\n', path.read_text(encoding='utf-8')):
            if re.search(r'transition|state declaration', sentence, re.I):
                assert re.search(r'\b(?:removed|gone)\b', sentence), (path.name, sentence)
    words = tmp_path / 'words.txt'
    words.write_text('Late fees start after three days.\n', encoding='utf-8')
    assert cli.main(['--root', str(tmp_path), 'req', 'add', str(words), '--id', 'R1']) == 0
    reminder = capsys.readouterr().out.splitlines()[-1]
    target = re.fullmatch(r'if these words set a continuing rule, add it to (\S+): (\[rule\.<id>\]) .*', reminder)
    assert target, reminder
    guide = (ROOT / 'docs/intent-guide.md').read_text(encoding='utf-8')
    [said] = re.findall(r'`req add` ends with the reminder.*?\.(?=\s|$)', guide, re.M)
    assert f'`{target[1]}`' in said and f'`{target[2]}`' in said, said


def test_the_current_docs_quote_each_removal_line_as_flowguard_prints_it(tmp_path, monkeypatch, capsys):
    """A removal line a current document quotes is the line its command gives, with the release that removed it, among
    them the one a skill bundled for FlowGuard 0.7x meets: `read --find` (PEMEL17-22), which 5.0.1 met with argparse's
    `invalid choice`."""
    for name in ('show', 'check', 'static_check', 'ledger', 'init', 'requests', 'screen', 'write_docs', 'add_known_entry'):
        monkeypatch.setattr(cli, name, lambda *args, **kwargs: pytest.fail('a removed command ran'))
    quoted = {}
    for path in CURRENT_DOCS:
        for line in re.findall(r'`flowguard: ([^`]+? was removed in \d+\.\d+ -> [^`]+)`', path.read_text(encoding='utf-8')):
            quoted.setdefault(line, path.name)
    assert {line.partition(' was removed')[0] for line in quoted} >= {'read', 'try'}, quoted
    for line, name in quoted.items():
        code = cli.main(['--root', str(tmp_path), *line.partition(' was removed')[0].split()])
        assert (code, capsys.readouterr().err) == (2, f'flowguard: {line}\n'), (name, line)


def _publish_script():
    workflow = (ROOT / '.github/workflows/publish-release.yml').read_text(encoding='utf-8')
    script = workflow.split("python - <<'PY'\n", 1)[1].rsplit('\n          PY', 1)[0]
    script = '\n'.join(line[10:] if line.startswith('          ') else line for line in script.splitlines())
    return ast.parse(script).body


def _publish_gate():
    function = next(node for node in _publish_script()
                    if isinstance(node, ast.FunctionDef) and node.name == 'successful_ci')
    import importlib.util
    spec = importlib.util.spec_from_file_location('flowguard_ci_coverage', ROOT / '.github/scripts/ci_coverage.py')
    coverage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(coverage)
    return coverage.required_jobs(), function, coverage


@pytest.mark.parametrize(('tag', 'annotated'), [('v6.2.0', False), ('v6.3.0', True)])
def test_release_notes_use_the_checked_source_and_describe_lightweight_and_annotated_refs(tmp_path, tag, annotated):
    repo = tmp_path / 'disposable Git remote'
    repo.mkdir()
    git(repo, 'init', '-q')
    git(repo, 'commit', '-qm', tag, '--allow-empty', '--no-gpg-sign')
    git(repo, '-c', 'tag.gpgSign=false', 'tag', *(['-a', '-m', 'fixture'] if annotated else []), tag)
    git(repo, '-c', 'tag.gpgSign=false', 'tag', tag + '-rc1')
    source_sha = git(repo, 'rev-parse', 'HEAD').decode().strip()
    sha = git(repo, 'rev-parse', f'refs/tags/{tag}').decode().strip()

    script = _publish_script()
    renderer = next(node for node in script if isinstance(node, ast.FunctionDef) and node.name == 'release_notes')
    publish = next(node for node in script if isinstance(node, ast.With))
    assignments = {node.targets[0].id: node for node in publish.body if isinstance(node, ast.Assign)
                   and isinstance(node.targets[0], ast.Name)}
    write_notes = next(node for node in publish.body if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                       and ast.unparse(node.value.func) == 'notes_path.write_text')
    module = ast.Module(body=[renderer, assignments['notes_path'], write_notes, assignments['command']], type_ignores=[])
    repository = 'owner/FlowGuard'
    url = 'https://github.com/owner/FlowGuard.git'
    ci_url = 'https://github.com/owner/FlowGuard/actions/runs/42'
    version = tag.removeprefix('v')
    assets = [tmp_path / name for name in (f'flowguard-{version}-py3-none-any.whl',
                                           f'flowguard-{version}.tar.gz', f'flowguard-skill-{version}.zip')]
    outline = f'## {tag}\n\n- One tested change.'
    scope = dict(repository=repository, source_sha=source_sha, tag=tag, ci_url=ci_url,
                 work=tmp_path, notes=outline, assets=assets)
    exec(compile(module, '<release notes and command arguments, without publication>', 'exec'), scope)
    args = scope['command']
    assert args[:4] == ['gh', 'release', 'create', tag] and args[4:7] == list(map(str, assets))
    assert args[args.index('--target') + 1] == source_sha
    notes_file = Path(args[args.index('--notes-file') + 1])
    assert notes_file == tmp_path / 'release-notes.md'
    notes = notes_file.read_text(encoding='utf-8')
    assert notes.startswith(outline + f'\n\nSource commit: `{source_sha}`.\n')
    assert notes.count('Source commit:') == 1
    assert f'[Successful CI for this source]({ci_url})' in notes
    install = f'python -m pip install "flowguard @ git+{url}@{source_sha}"'
    assert [line for line in notes.splitlines() if line.startswith('python -m pip install ')] == [install]

    [line] = [line for line in notes.splitlines() if line.startswith('git ls-remote ')]
    ref = f'refs/tags/{tag}'
    verify = shlex.split(line)
    assert verify == ['git', 'ls-remote', '--exit-code', url, ref, ref + '^{}']
    assert 'If Git prints a `^{}` line, use its first field.' in notes
    assert 'Otherwise, use the first field of the tag line.' in notes
    verify[3] = repo.as_uri()
    found = subprocess.run(verify, capture_output=True, text=True, check=True, timeout=30)
    refs = {name: object_id for object_id, name in map(str.split, found.stdout.splitlines())}
    expected = {ref: sha, ref + '^{}': source_sha} if annotated else {ref: source_sha}
    assert refs == expected and (sha != source_sha) == annotated
    assert refs.get(ref + '^{}', refs[ref]) == source_sha
    missing = f'{ref}-missing'
    absent = subprocess.run([*verify[:4], missing, missing + '^{}'], capture_output=True, text=True, timeout=30)
    assert absent.returncode == 2 and not absent.stdout, absent


@pytest.mark.parametrize('defect', [None, 'sha', 'branch', 'event', 'path', 'incomplete', 'failed', 'missing_job', 'skipped_job'])
def test_publication_requires_all_current_jobs_on_the_exact_source(defect):
    required, function, coverage = _publish_gate()
    platforms = [('ubuntu-latest', '3.11'), ('ubuntu-latest', '3.13'), ('windows-latest', '3.12')]
    assert required == {f'Complete tests ({platform}, py{python})' for platform, python in platforms}
    source_sha = 'a' * 40
    repository = 'owner/FlowGuard'
    current = dict(id=42, run_attempt=1, head_sha=source_sha, head_branch='main', event='push',
                   repository={'full_name': repository}, head_repository={'full_name': repository},
                   path='.github/workflows/ci.yml', status='completed', conclusion='success', html_url='https://example/42')
    steps = {'Verify the active virtual environment before installation',
             'Verify the frozen source before execution', 'Complete unsharded intent and project tests',
             'Verify the frozen source after execution'}
    jobs = [dict(name=name, status='completed', conclusion='success', head_sha=source_sha, run_id=42, run_attempt=1,
                 steps=[dict(name=step, status='completed', conclusion='success')
                        for step in sorted(steps | ({'Verify the distributable skill in a temporary directory'}
                                                   if name == 'Complete tests (ubuntu-latest, py3.11)' else set()))])
            for name in sorted(required)]
    if defect in {'sha', 'branch', 'event', 'path', 'incomplete', 'failed'}:
        key, value = {'sha': ('head_sha', 'b' * 40), 'branch': ('head_branch', 'other'),
                      'event': ('event', 'pull_request'), 'path': ('path', '.github/workflows/partial.yml'),
                      'incomplete': ('status', 'in_progress'), 'failed': ('conclusion', 'failure')}[defect]
        current[key] = value
    elif defect == 'missing_job':
        jobs.pop()
    elif defect == 'skipped_job':
        jobs[0]['conclusion'] = 'skipped'
    calls = []
    def api(path):
        calls.append(path)
        return {'jobs': jobs}
    namespace = dict(source_sha=source_sha, required_jobs=required, api=api, coverage=coverage,
                     repository=repository, ci_run_id=42, ci_run_attempt=1)
    module = ast.Module(body=[function], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), '<published CI gate>', 'exec'), namespace)
    if defect:
        with pytest.raises(AssertionError):
            namespace['successful_ci'](current)
    else:
        assert namespace['successful_ci'](current) == 'https://example/42'
        assert calls == ['actions/runs/42/attempts/1/jobs?per_page=100']


def test_each_supported_ci_platform_runs_the_full_pytest_route():
    text = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
    assert 'fetch-depth: 0' in text and 'ref: ${{ github.sha }}' in text
    plan = re.findall(r'- os: ([^\s]+)\s+python: "([^"]+)"', text)
    assert len(plan) == 3 and set(plan) == {
        ('ubuntu-latest', '3.11'), ('ubuntu-latest', '3.13'), ('windows-latest', '3.12')}
    assert 'run: python -m flowguard check --all' in text and '--deep' not in text
    assert all(step in text for step in ('Verify the active virtual environment before installation',
           'Verify the frozen source before execution', 'Complete unsharded intent and project tests',
           'Verify the frozen source after execution'))
    assert not any(old in text for old in ('--shard', 'aggregate', 'tests/native', 'playwright', 'tests/flow', 'cancel-in-progress: true'))
    assert 'matrix.full' not in text


def test_the_documented_choice_command_stores_a_choice(tmp_path, monkeypatch, capsys):
    """R105: the README, its mirror and the reference each give the command that stores the owner's pick among
    offered options, and each, run as written on the files it names, stores one choice record."""
    import json
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'reply.md').write_text('A\n', encoding='utf-8')
    (tmp_path / 'options.md').write_text('Which way?\nA. Keep one version\nB. Delete it\n', encoding='utf-8')
    for number, path in enumerate((ROOT / 'README.md', ROOT / 'README.zh-CN.md', SKILL / 'reference.md')):
        commands = [command for command in re.findall(r'`python -m flowguard([^`\n]*)`', path.read_text(encoding='utf-8'))
                    if ' --offer ' in command]
        assert commands, path
        for command in commands:
            root = tmp_path / f'project{number}'
            (root / '.flowguard').mkdir(parents=True, exist_ok=True)
            assert cli.main(['--root', str(root), *shlex.split(command)]) == 0, (path, command, capsys.readouterr().err)
            item = json.loads((root / '.flowguard/requests/R2.json').read_text(encoding='utf-8'))
            assert (item['kind'], item['picked'], item['reply']) == ('choice', ['A. Keep one version'], 'typed'), item
    capsys.readouterr()


def test_the_mirror_distinguishes_an_interface_selection_from_typed_owner_words():
    """R105-6: README.zh-CN.md said the reply file holds their 原话 (original words), a selected reply too, which is what
    the interface returned for a pick they did not type. Like the English, it holds their answer as it reached the agent;
    原话 names only their typed words, and both say what a selected reply holds."""
    english = next(line for line in (ROOT / 'README.md').read_text(encoding='utf-8').splitlines() if ' --offer ' in line)
    chinese = next(line for line in (ROOT / 'README.zh-CN.md').read_text(encoding='utf-8').splitlines() if ' --offer ' in line)
    assert 'The reply file holds their answer as it reached you' in english
    assert 'The reply file then holds the response the interface returned for their pick' in english
    reply = next(sentence for sentence in re.split('[。；]', chinese) if sentence.startswith('回答文件'))
    assert reply == '回答文件存收到的主人答复' and '原话' not in reply, reply
    assert '回答文件存界面返回的点选结果' in chinese


def test_ledger_reference_distinguishes_recorded_reasons_from_test_evidence():
    reference = (ROOT / '.agents/skills/flowguard/reference.md').read_text(encoding='utf-8')
    assert 'To verify handler behavior, exercise it with a test.' in reference
    assert 'Ordinary if defaults and Promise.allSettled rejected branches are outside that scope.' in reference
