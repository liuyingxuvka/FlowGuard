"""Offline demonstration for the dynamic draft, entirely synthetic."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


OLD = '1978ef770b86001ab427941ea8888c304fefbe3d'
NEW = 'a' * 40
TEST_RUNS = ('init', 'brief_fresh', 'brief_pemel', 'clean_fresh', 'clean_demo', 'clean_pemel', 'dirty_demo')
PREFLIGHT = Path(__file__).with_name('dynamic-preflight.py')
DIGEST = sha256(b'synthetic identity').hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True).encode()


def sample(directory):
    def artifact(name, content):
        data = content if isinstance(content, bytes) else encode(content)
        (directory / name).write_bytes(data)
        return {'path': name, 'sha256': sha256(data).hexdigest()}

    interpreter = dict(implementation='synthetic', version='3.11.0', platform='offline',
                       binary_sha256=DIGEST, ordinary_dependencies_sha256=DIGEST)
    runs = {}
    for name in TEST_RUNS:
        fixture = dict(commit='d' * 40, contents_sha256=DIGEST)
        runs[name] = dict(fixture=fixture, argv=['synthetic-command', name], extraction='whole',
                          method='The complete synthetic capture is the evidence.', allow_no_project_tests=False)
        if name in ('brief_pemel', 'clean_pemel'):
            fixture['origin_commit'] = 'dd5966b4' + '1' * 32
            runs[name]['project_basis'] = dict(kind='historical')
    runs['clean_demo']['allow_no_project_tests'] = True
    runs['clean_demo']['extraction'] = 'line-span'
    runs['init']['disposable_additions'] = {'.flowguard/cache': 'directory'}
    declaration = dict(reference=OLD, candidate=NEW, candidate_version='8.0.0', interpreter=interpreter,
                       runs=runs, cli_option_count='public-distinct', form_count='forms-only',
                       form_convention='Sample counts writable forms, with controls separately reported.',
                       output={'newlines': 'crlf-to-lf', 'terminal_lf': 'exclude-one'},
                       brief_facts={'known_ageing': ' ageing [0-9]+', 'a2_expired_counts': ' expired [0-9]+'},
                       review={name: artifact(f'{name}.review.txt', b'Offline review stand-in.\n')
                               for name in ('workflow', 'cli', 'forms', 'brief_spans')})
    workflow = {'sources': ['AGENTS.md', 'SKILL.md', 'README.md', 'reference.md'], 'required_per_task': ['new-task']}
    cli = dict(command_names=['show', 'known'], operations=[dict(scope='known', name='add')],
               visible_options=[dict(scope='show', spelling='--last')],
               manually_parsed_public_options=[dict(scope='', spelling='--root')],
               compatibility_only_options=[], refusal_only_options=[])
    forms = dict(forms=[dict(id='example', syntax='example', owner='writer.py', evidence='test_writer.py')],
                 within_form_controls=[], read_only_or_out_of_scope=[])

    def file(data):
        return {'kind': 'file', 'bytes': len(data), 'sha256': sha256(data).hexdigest()}

    initial = {'AGENTS.md': file(b'start'), 'pyproject.toml': file(b'toml')}
    after_init = {name: file(b'wrote') for name in ('AGENTS.md', 'pyproject.toml', 'conftest.py',
                  '.flowguard/pytest-enabled', 'tests/test_flowguard_intent.py', '.flowguard/ci.yml')}
    after_init['.flowguard/cache'] = {'kind': 'directory'}
    outside = {'canary': file(b'unchanged')}
    git = {'HEAD': file(b'unchanged')}
    evidence = {'arms': {}, 'report_only': 'simulated only'}
    for role, source, version in (('reference', OLD, '7.0.0'), ('candidate', NEW, '8.0.0')):
        arm = dict(committed_source=source, source_clean=True, version=version, interpreter=interpreter,
                   reviewed_complete=True, workflow=artifact(f'{role}.workflow.json', dict(workflow, source=source)),
                   cli=artifact(f'{role}.cli.json', dict(cli, source=source)),
                   forms=artifact(f'{role}.forms.json', dict(forms, source=source)), runs={})
        evidence['arms'][role] = arm
        for name, planned in runs.items():
            rec = dict(fixture=deepcopy(planned['fixture']), argv=planned['argv'], exit=0)
            if name == 'init':
                rec.update(checkout=artifact(f'{role}.init-checkout.json', dict(before=initial, after=after_init)),
                           outside=artifact(f'{role}.init-outside.json', dict(before=outside, after=outside)),
                           git=artifact(f'{role}.init-git.json', dict(before=git, after=git)))
                content = b'disposable initialization\n'
            elif 'brief' in name:
                content = f'FlowGuard {version[:3]} brief, synthetic\r\n'.encode()
                if name == 'brief_pemel':
                    rec['allow_spans'] = dict(known_ageing=[], a2_expired_counts=[])
                    if role == 'candidate':
                        row = b' ageing 2'
                        start = len(content.replace(b'\r\n', b'\n'))
                        rec['allow_spans']['known_ageing'] = [[start, start + len(row)]]
                        content += row + b'\r\n'
            else:
                title = f'FlowGuard {version[:3]} (synthetic): '.encode()
                if name == 'dirty_demo':
                    content = title + b'2 red; fixture\nred: ledger synthetic\nred: same synthetic\n'
                    rec.update(native_exit=0, guard_exit=1)
                else:
                    content = title + b'0 red'
                    if role == 'candidate' and name == 'clean_demo':
                        content += b'; no project tests run'
                    content += b'; fixture\n'
                    if name == 'clean_demo':
                        header = b'full runner text\n'
                        rec['span'] = [len(header), len(header) + len(content)]
                        content = header + content + b'unrelated trailing output\n'
            rec['raw_output'] = artifact(f'{role}.{name}.stdout', content)
            arm['runs'][name] = rec
    return declaration, evidence, artifact


def main():
    with TemporaryDirectory(prefix='synthetic-gw-', dir=PREFLIGHT.parent) as scratch:
        root = Path(scratch)
        declaration, evidence, artifact = sample(root)

        def check(name, expected, plan=None, output=None, contains=None):
            plan = deepcopy(declaration if plan is None else plan)
            output = deepcopy(evidence if output is None else output)
            declared = artifact('declaration.json', plan)
            output['declaration_sha256'] = declared['sha256']
            artifact('evidence.json', output)
            run = subprocess.run([sys.executable, str(PREFLIGHT), str(root / 'declaration.json'),
                                  str(root / 'evidence.json')], capture_output=True, text=True)
            assert run.returncode == expected, (name, run.returncode, run.stdout, run.stderr)
            assert contains is None or contains in run.stdout + run.stderr, (name, contains)
            print(name, run.returncode)

        check('historic matched positive', 0, contains='added_note_allowance_bytes": 22')
        paired = deepcopy(declaration)
        data = deepcopy(evidence)
        for case in ('brief_pemel', 'clean_pemel'):
            paired['runs'][case]['fixture']['origin_commit'] = 'b' * 40
            paired['runs'][case]['project_basis'] = dict(kind='authorized-replacement', reason='Synthetic approval',
                authorization=artifact('approval.txt', b'Synthetic record of approval.\n'))
            for arm in data['arms'].values():
                arm['runs'][case]['fixture'] = paired['runs'][case]['fixture']
        check('authorized replacement positive', 0, paired, data, 'authorized-replacement')
        without_approval = deepcopy(paired)
        del without_approval['runs']['brief_pemel']['project_basis']['authorization']
        check('missing replacement approval', 2, without_approval, data)
        dirty = deepcopy(evidence)
        dirty['arms']['candidate']['runs']['dirty_demo']['raw_output'] = artifact(
            'dirty.too-long.txt', b'FlowGuard 8.0 (synthetic): 2 red; fixture\ntests: none\nred: ledger one\nred: same two\n')
        check('measured over-cap negative', 1, output=dirty, contains='GW7 FAIL')
        missing = deepcopy(evidence)
        del missing['arms']['candidate']['runs']['brief_fresh']
        check('missing measurement', 2, output=missing)
        mismatched = deepcopy(evidence)
        mismatched['arms']['candidate']['runs']['init']['fixture']['contents_sha256'] = '9' * 64
        check('mismatched fixture', 2, output=mismatched, contains='fixture/argv mismatch')
        differing = deepcopy(evidence)
        differing['arms']['candidate']['interpreter'] = dict(declaration['interpreter'], version='3.12.1')
        check('mismatched Python minor', 2, output=differing, contains='Python minor or fixed interpreter inputs differ')
        patch_difference = deepcopy(evidence)
        patch_difference['arms']['candidate']['interpreter'] = dict(declaration['interpreter'], version='3.11.1',
                                                                   binary_sha256='e' * 64)
        check('same minor, patch and binary differences reported', 0, output=patch_difference,
              contains='"version": {"candidate": "3.11.1", "reference": "3.11.0"}')
        tampered = deepcopy(evidence)
        tampered['arms']['candidate']['runs']['brief_fresh']['raw_output']['sha256'] = '0' * 64
        check('tampered raw capture', 2, output=tampered, contains='digest mismatch')
        bad_span = deepcopy(evidence)
        bad_span['arms']['candidate']['runs']['brief_pemel']['allow_spans']['known_ageing'][0][0] -= 1
        check('incorrect allowance span', 2, output=bad_span, contains='does not match the declared phrase')
        over_allowance = deepcopy(evidence)
        brief_run = over_allowance['arms']['candidate']['runs']['brief_pemel']
        brief = b'FlowGuard 8.0 brief, synthetic\n'
        word = b' ageing ' + b'0' * 40
        brief_run['raw_output'] = artifact('brief.too-long.txt', brief + word + b'\n')
        brief_run['allow_spans']['known_ageing'] = [[len(brief), len(brief) + len(word)]]
        check('named brief fact over its cap', 1, output=over_allowance, contains='GW5/brief_pemel FAIL')
        no_allowance = deepcopy(declaration)
        no_allowance['runs']['clean_demo']['allow_no_project_tests'] = False
        check('GW6 note cannot earn an undeclared allowance', 1, plan=no_allowance, contains='GW6/clean_demo FAIL')
        report = deepcopy(evidence)
        report['report_only'] = {'code_lines': 10**12, 'dist_bytes': 10**12}
        check('GW12 large values stay report only', 0, output=report, contains='GW12 REPORT')


if __name__ == '__main__':
    main()
