"""Filesystem directory aliases retain the configured intent collection."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from flowguard.intent.config import load_config
from flowguard.intent.plugin import _intent_path
from tests.test_sentinel_anchor_case import _sentinel_project


def test_real_and_directory_alias_collect_the_same_intent_and_preserve_leaf_roles(tmp_path):
    real = tmp_path / 'real'
    _sentinel_project(real, 'test_sentinel.py')
    alias = tmp_path / 'alias'
    alias.symlink_to(real, target_is_directory=True)
    phase = real / 'tests/intent/phase.py'
    sdk = Path(__file__).resolve().parents[2]
    launch = ('import sys;sys.path.insert(0,sys.argv.pop(1));import pytest;'
              'raise SystemExit(pytest.main(sys.argv[1:]))')
    for entry in (real, alias):
        command = [sys.executable, '-c', launch, str(sdk), '-q', '--tb=short',
                   '-p', 'no:cacheprovider', '-p', 'flowguard.intent.plugin',
                   '-c', str(entry / 'pyproject.toml'), str(entry / 'tests')]
        result = subprocess.run(command, cwd=sdk, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        assert '4 passed' in result.stdout, result.stdout
    config = SimpleNamespace(_flowguard_intent=SimpleNamespace(cfg=load_config(real)))
    assert _intent_path(phase, config)
    assert _intent_path(alias / 'tests/intent/phase.py', config)
    outside = real / 'tests/outside.py'
    outside.write_text('VALUE = 1\n')
    assert not _intent_path(outside, config)
    outside_link = real / 'tests/outside_link.py'
    outside_link.symlink_to(phase)
    assert not _intent_path(outside_link, config)
    inside_link = real / 'tests/intent/inside_link.py'
    inside_link.symlink_to(outside)
    assert _intent_path(inside_link, config)
