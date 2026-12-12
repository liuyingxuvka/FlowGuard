"""Read the public FB19 sites and check the pinned ordinary inputs in one private process."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(sys.argv[1]).resolve()
OUTPUT = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(ROOT))

from flowguard import __version__
from flowguard.intent import anchors, calibration, loader, probe, sites, sources
from flowguard.intent.config import load_config
from flowguard.structure import paths
from tests.intent_engine.test_sources_strict import test_the_intent_forms_keep_their_colours_and_an_old_gone_quote_is_before
from tests.intent_support import QuoteCase, project_paths, quoted_document
from tests.structure.test_fact_parts import test_one_listing_of_the_project_boundary_answers_as_each_file_alone
from tests.test_anchor_self_rules import PATH_ROLES, test_authority_anchor_case, test_project_anchor_case

PIN = '1978ef770b86001ab427941ea8888c304fefbe3d'
PATH_EXPECTED = dict(source=True, empty=False, sibling=False, environment=False, site_packages=False,
                     interpreter=False, ordinary_dot_directory=True, relative=False)
QUOTE_EXPECTED = dict(EXACT=True, WHITESPACE=True, ELISION=True, REVERSED=False,
                      CHANGED=False, EMPTY=False, ONLY_ELISION=False)
TARGETS = (
    ('flowguard.structure.paths:project_code', paths.project_code, 15, PATH_ROLES),
    ('flowguard.structure.paths:_lexical', paths._lexical, 32, PATH_ROLES),
    ('flowguard.intent.sources:authority', sources.authority, 271, tuple(c.name for c in QuoteCase)),
)


def git(*command):
    return subprocess.check_output(('git', '-C', str(ROOT), *command)).decode().strip()


def original_cases():
    values = {}
    with project_paths() as candidates:
        for case in PATH_ROLES:
            values[case] = paths.project_code(*candidates[case])
    for case in QuoteCase:
        with quoted_document(case.value) as (source, config):
            values[case.name] = sources.authority(source, None, config, None)[0]
    return values


def scenario_inventory():
    model = loader.Model(load_config(ROOT))
    model.anchor_index = anchors.collect_sources(ROOT, [
        ('flowguard/structure/paths.py', 'flowguard.structure.paths'),
        ('flowguard/intent/sources.py', 'flowguard.intent.sources'),
        ('flowguard/map/requests.py', 'flowguard.map.requests'),
        ('tests/test_anchor_self_rules.py', 'tests.test_anchor_self_rules', True),
    ])
    for name, slot in (
        ('archive_and_sources.py', model.rules), ('anchor_connections.py', model.flows),
    ):
        module = loader._private_module(ROOT / 'tests/intent' / name)
        slot.update((item.id, item) for item in module._flowguard_declarations)
    loader._bind_scenarios(model)
    result = {name: [dict(target=home.target, flow=home.flow.id, native_test=home.testnode,
                          rule_fields=list(home.rule.fields), measured_homes=list(home.targets))
                     for home in model.rules[name].homes]
              for name in ('PROJECT_CODE', 'QUOTE_WORDS')}
    assert len(result['PROJECT_CODE']) == 1 and result['PROJECT_CODE'][0]['target'] == TARGETS[0][0], result
    assert len(result['QUOTE_WORDS']) == 2 and {row['target'] for row in result['QUOTE_WORDS']} == {
        TARGETS[2][0], 'flowguard.map.requests:quote_matches'}, result
    return result


def site_probe():
    registered = [
        [s for s in sites.sites_of(function) if s.line == line]
        for _, function, line, _ in TARGETS
    ]
    assert [len(group) for group in registered] == [1, 3, 1], registered
    probe.start()
    guard = {}
    try:
        with ExitStack() as stack:
            for index, (target, function, _, _) in enumerate(TARGETS):
                assert not calibration._instrumented([target])
                code = sites.probe_code(function, index, registered[index], home=index != 1)
                stack.enter_context(sites.installed(function, code))
                guard[target] = calibration._instrumented([target])
                assert guard[target]
            for index, case in enumerate(PATH_ROLES):
                probe.CASE = index
                test_project_anchor_case(case)
            for index, case in enumerate(QuoteCase, len(PATH_ROLES)):
                probe.CASE = index
                test_authority_anchor_case(case)
    finally:
        measurements = probe.take()
    labels = tuple(PATH_ROLES) + tuple(c.name for c in QuoteCase)
    results = []
    for index, items in enumerate(registered):
        for offset, site in enumerate(items):
            points = {labels[i]: sorted(values[0]) for i, values in measurements[(index, offset)].items()}
            assert {True, False} == {state for flags in points.values() for state in flags}, points
            choices = sites.mutants_of([site], {site.key})
            assert len(choices) == 1
            mutant = choices[0]
            target, function, _, relevant = TARGETS[index]
            with sites.installed(function, sites.mutant_code(function, mutant)):
                measured = original_cases()
            direct = PATH_EXPECTED | QUOTE_EXPECTED
            killed_by = [name for name in relevant if measured[name] != direct[name]]
            assert killed_by, mutant
            results.append(dict(target=target, line=site.line, kind=site.kind, source=site.text,
                                site_key=site.key, reached_by=points, in_memory_mutant=mutant.how,
                                ordinary_inputs_that_change_answer=killed_by))
    return results, guard


def main():
    assert __version__ == '7.0.0' and git('rev-parse', 'HEAD') == PIN and not git('status', '--porcelain')
    before = {file: hashlib.sha256((ROOT / file).read_bytes()).hexdigest() for file in (
        'flowguard/structure/paths.py', 'flowguard/intent/sources.py', 'flowguard/intent/calibration.py',
        'tests/intent/archive_and_sources.py', 'tests/intent/anchor_connections.py', 'tests/test_anchor_self_rules.py')}
    scenarios = scenario_inventory()
    path_fixture = OUTPUT / 'native-path-test'
    path_fixture.mkdir()
    test_one_listing_of_the_project_boundary_answers_as_each_file_alone(path_fixture)
    quote_fixture = OUTPUT / 'native-quote-test'
    quote_fixture.mkdir()
    test_the_intent_forms_keep_their_colours_and_an_old_gone_quote_is_before(quote_fixture)
    answers = original_cases()
    assert answers == PATH_EXPECTED | QUOTE_EXPECTED, answers
    measurements, guard = site_probe()
    assert original_cases() == answers, 'in-memory probes were not restored'
    assert not git('status', '--porcelain')
    assert all(hashlib.sha256((ROOT / file).read_bytes()).hexdigest() == digest for file, digest in before.items())
    result = dict(commit=PIN, version=__version__, scope='read-only direct/ordinary tests, not D3',
                  source_sha256=before, scenario_homes=scenarios, ordinary_expected_controls=answers,
                  standalone_ordinary_test_invocations=[
                      'tests/structure/test_fact_parts.py::test_one_listing_of_the_project_boundary_answers_as_each_file_alone',
                      'tests/intent_engine/test_sources_strict.py::test_the_intent_forms_keep_their_colours_and_an_old_gone_quote_is_before'],
                  site_measurements=measurements, calibration_detects_in_memory_instrumentation=guard)
    (OUTPUT / 'proof.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Exact model homes and all five FB19 sites verified')
    for row in measurements:
        print(f"{row['target']}:{row['line']} {row['kind']}: both decisions reached; mutation witness "
              f"{row['ordinary_inputs_that_change_answer'][0]}")
    print('Two ordinary tests directly invoked and passed; pinned worktree clean')


if __name__ == '__main__':
    main()
