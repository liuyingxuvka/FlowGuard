"""Run the existing reference count sequence with two installed versions on separate copies."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


COUNTS = (
    'git_processes', 'project_reads', 'map_loads', 'sql_statements', 'sql_map', 'sql_task',
    'map_files_parsed', 'map_files_linked', 'pytest_processes', 'pytest_batches',
    'cache_bytes_before', 'cache_bytes_after', 'receipts',
)


def installed_source(python, cwd, sha):
    code = 'import flowguard; print(flowguard.__version__); print(flowguard.__file__)'
    version, module = subprocess.check_output([str(python), '-I', '-B', '-c', code], cwd=cwd, text=True).splitlines()
    root = Path(module).resolve().parent.parent
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    dirty = subprocess.check_output(['git', 'status', '--porcelain'], cwd=root, text=True)
    assert commit == sha and not dirty, (python, commit, sha)
    return {'version': version, 'commit': commit}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures', required=True, type=Path)
    parser.add_argument('--reference-python', required=True, type=Path)
    parser.add_argument('--candidate-python', required=True, type=Path)
    parser.add_argument('--candidate-sha', required=True)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('projects', nargs='*', default=['plain', 'rules', 'known', 'intent', 'ts'])
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=False)
    fixtures = options.fixtures.resolve()
    sys.path.insert(0, str(fixtures))
    from count_runs import sequence
    from reference_projects import PROJECTS, build, add

    versions = {'reference': options.reference_python.absolute(), 'candidate': options.candidate_python.absolute()}
    shas = {'reference': '1978ef770b86001ab427941ea8888c304fefbe3d', 'candidate': options.candidate_sha}
    evidence = {'versions': {role: installed_source(python, options.out, shas[role])
                             for role, python in versions.items()}, 'projects': {}}
    assert evidence['versions']['reference']['version'] == '7.0.0', evidence['versions']
    for name in options.projects:
        assert name in PROJECTS and not PROJECTS[name]['vitest'], name
        snapshots = {}
        for role, python in versions.items():
            base = options.out / name / role
            root = base / 'fixture'
            commit = build(name, root)
            observed = sequence(python, root, base / 'counts', add=lambda: add(name, root))
            assert all(row['exit'] == 0 for row in observed.values()), (role, name, observed)
            snapshots[role] = {
                'base': commit,
                'steps': {step: {key: counts[key] for key in COUNTS} for step, counts in observed.items()},
            }
        assert snapshots['reference']['base'] == snapshots['candidate']['base'], (name, snapshots)
        evidence['projects'][name] = snapshots
        (options.out / 'summary.json').write_text(json.dumps(evidence, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print(options.out / 'summary.json')


if __name__ == '__main__':
    main()
