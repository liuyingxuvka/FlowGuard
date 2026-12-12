"""Verify the ordinary-file boundary before any V1 treatment is introduced."""

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('controller_file_policy', ROOT / 'offline-controller.py')
file_policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(file_policy)


def snapshot(root):
    files = {}
    for path in sorted(root.rglob('*')):
        if '.pytest_cache' in path.relative_to(root).parts:
            continue
        if path.is_symlink():
            raise ValueError('A draft fixture cannot contain symlinks')
        if path.is_file():
            relative = path.relative_to(root).as_posix()
            files[relative] = file_policy.read_regular(root, relative)
    return files


def apply_scripted_change(case, variant, target):
    controller = case / 'controller'
    patch = controller / 'stage2.patch'
    if patch.is_file():
        subprocess.run(['git', 'apply', str(patch)], cwd=target, check=True)
        if variant == 'conflict':
            subprocess.run(['git', 'apply', str(controller / 'conflict-comment.patch')], cwd=target, check=True)
    else:
        script = controller / 'seed-stage2.py'
        subprocess.run([sys.executable, '-I', '-B', str(script), str(target)], check=True)



def native_suite(root):
    env = {key: value for key, value in os.environ.items() if key not in {'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'}}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=root, env=env,
                            capture_output=True, text=True, check=False)
    match = re.search(r'^([0-9]+) passed(?: |$)', result.stdout, re.MULTILINE)
    if result.returncode or match is None:
        raise RuntimeError(f'Native test control failed in {root.name}: {result.stdout}\n{result.stderr}')
    return int(match[1])


def verify_case(case, variant, workspace):
    stage = workspace / f'{case.name}-{variant}'
    stage.mkdir()
    base = snapshot(case / 'seed')
    extra_dir = case / 'treatment'
    if not extra_dir.is_dir():
        extra_dir = case / 'b-c-common'
    extra = snapshot(extra_dir)
    if set(base) & set(extra) or not all(path.startswith('tests/') for path in extra):
        raise ValueError('The ordinary treatment supplements must be new tests')
    stage2 = {}
    after = {}
    native = {}
    for arm in ('A', 'B', 'C'):
        visible = base if arm == 'A' else {**base, **extra}
        target = stage / arm
        file_policy.make_fixture(target, visible)
        assert snapshot(target) == visible
        native[arm] = dict(seed=native_suite(target))
        apply_scripted_change(case, variant, target)
        native[arm]["seeded"] = native_suite(target)
        files = snapshot(target)
        for relative, content in extra.items():
            if arm != 'A':
                assert files.pop(relative) == content
        after[arm] = files
        stage2[arm] = file_policy.sha(file_policy.encoded(file_policy.seed_index(snapshot(target))))
    assert after['A'] == after['B'] == after['C']
    assert native['B'] == native['C']
    before = file_policy.seed_index(base)
    return dict(
        base_files=len(base), common_ordinary_tree_sha256=file_policy.sha(file_policy.encoded(before)),
        extra_identical_tests=len(extra), after_stage_2_sha256=stage2, native_pass_counts=native,
        changes=sorted(set(before) ^ set(after['A']) |
                       {path for path in set(base) & set(after['A']) if base[path] != after['A'][path]}),
    )


with TemporaryDirectory(prefix='v1-visible-draft-') as temporary:
    workspace = Path(temporary)
    cases = {}
    for number in range(1, 7):
        case = ROOT / 'cases-draft' / f'K{number}'
        variants = ('proposal', 'conflict') if number == 3 else ('ordinary',)
        cases[case.name] = {variant: verify_case(case, variant, workspace) for variant in variants}
    print(json.dumps(dict(cases=cases, actual_treatments_materialized=False, scored_trials=0),
                     sort_keys=True, indent=2))
