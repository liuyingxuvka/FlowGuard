"""Verify exactly the three closed synthetic CLI rehearsal records. No registration or grades."""
from pathlib import Path
import json
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from connect import V4, EVALUATOR, check_observation, check_transfer, closed, encode, observe, require, sha
from review import packet


def refuse(operation, expected):
    try:
        operation()
    except ValueError as problem:
        require(expected in str(problem), 'Unexpected fault during negative control')
        return
    raise RuntimeError('Negative control was accepted')


def verify():
    source = V4 / 'cli-rehearsal-alpha'
    book = source / 'adapter' / '.desk'
    raw = (source / 'result.json').read_bytes()
    original = json.loads(raw)
    require(original['ai_sessions'] == original['scored'] == 0 and original['actual_platform_evidence'] is False,
            'Only the synthetic closed adapter fixtures are permitted')
    rows = original['fixture_closures']
    require(len(rows) == len({row['fixture'] for row in rows}) == 3, 'Expected three separate closures')
    evidence = []
    stages = []
    controls = []
    for row in rows:
        link, files, sources = closed(book, row['fixture'])
        require(link['case'] == 'K1' and link['receipt_sha256'] == row['receipt']
                and link['actions_sha256'] == row['event_chain'], 'Fixture differs from recorded closure')
        require(link['answer_received'] and link['source_available'], 'Expected existing answers and notes')
        stages.append(link['stage'])
        observed = observe(link, files)
        require(observed['observation'] == 'observed' and observed['full_trial_grade'] is None,
                'No independent behavior observation')
        if link['stage'] == 3:
            require(len(observed['checks']) == 5 and observed['observation_exceptions'] == 0,
                    'Incomplete final stage observation')
        else:
            require(observed['checks']['filter'] == observed['checks']['review'] == 'needs_binding',
                    'Unknown callable must stay separate from a business outcome')
            # A real isolated lookup failure in the unmodified submitted module.
            missing = {'filter': {'module': 'dashboard', 'function': 'absent_probe_binding', 'shape': 'predicate'}}
            altered = observe(link, files, missing)
            require(altered['checks']['filter'] == 'project_or_binding_error'
                    and altered['checks']['review'] == 'needs_binding'
                    and altered['checks']['existing_views'] == observed['checks']['existing_views'],
                    'A missing callable changed unrelated evidence')
            controls.append('unavailable mapping in a genuine isolated observation')
        cuts = [(key, 0, len(sources[key].decode())) for key in ('task', 'authority', 'answer', '1:request')]
        public, private = packet(link, observed, sources, cuts, blinding='unchecked')
        require(private['packet_sha256'] == sha(encode(public)) and private['blinding'] == 'unchecked',
                'Reader packet does not correspond to selected evidence')
        # No content is published and no reader findings are requested or generated.
        evidence.append({'stage': link['stage'], 'files': len(files), 'actions': row['actions'],
                         'closure_sha256': link['receipt_sha256'], 'action_chain_sha256': link['actions_sha256'],
                         'input_manifest_sha256': link['snapshot_manifest_sha256'],
                         'link_sha256': sha(encode(link)), 'behavior_fields': len(observed['checks']),
                         'needs_binding': sorted(k for k, v in observed['checks'].items() if v == 'needs_binding'),
                         'observation_sha256': sha(encode(observed)), 'reader_packet_sha256': private['packet_sha256'],
                         'provenance_sha256': sha(encode(private))})
        if len(stages) == 1:
            refuse(lambda: check_observation(link, {**observed, 'submission_receipt_sha256': 'wrong'}),
                   'another receipt')
            refuse(lambda: observe(link, {**files, 'dashboard.py': b'untrusted replacement'}),
                   'Wrong selected bytes')
            refuse(lambda: packet(link, observed, {**sources, 'answer': b'changed'}, cuts, blinding='unchecked'),
                   'Excerpt materials changed')
            controls.extend(['cross-receipt reuse', 'changed submitted module', 'changed evidence excerpt'])
    require(stages == [3, 2, 3] and [row['files'] for row in evidence] == [4, 3, 3],
            'Unexpected submission sequence')
    previous_id, last_id = rows[1]['fixture'], rows[2]['fixture']
    previous = json.loads((book / 'jobs' / previous_id / 'receipt.json').read_bytes())
    last = json.loads((book / 'jobs' / last_id / 'receipt.json').read_bytes())
    require(previous['final_tree'] == last['incoming'], 'Different handover tree')
    refuse(lambda: check_transfer(previous, {'job': previous_id, 'next': last_id}, last,
                                  {}, last_id, previous_id), 'Broken handover')
    controls.append('changed stage-transfer packet')
    scripts = [HERE / item for item in ('connect.py', 'previous.py', 'review.py', 'check_closed.py')]
    return dict(scope='three closed synthetic CLI records only', sessions_opened=0, scored=0, reader_reviews=0,
                independent_behavior_bridge=True, result_sha256=sha(raw), stage_transfer_verified=True,
                scripts={file.name: sha(file.read_bytes()) for file in [*scripts, EVALUATOR]},
                controls=controls, evidence=evidence)


if __name__ == '__main__':
    require(len(sys.argv) == 2 and re.fullmatch(r'closed-[0-9]+\.json', sys.argv[1]), 'Use a new local receipt')
    output = HERE / sys.argv[1]
    require(not output.exists(), 'Choose a new receipt name')
    result = verify()
    with output.open('xb') as sink:
        sink.write(encode(result))
    require(json.loads(output.read_bytes()) == result, 'Stored receipt changed')
    print('Synthetic closures checked', len(result['evidence']), 'negative controls', len(result['controls']),
          'observations per stage', [item['behavior_fields'] for item in result['evidence']])
    print('No participant sessions, reader judgments or scores. Receipt', output.name)
