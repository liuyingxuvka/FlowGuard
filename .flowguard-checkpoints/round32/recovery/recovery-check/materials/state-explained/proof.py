from pathlib import Path
from tempfile import TemporaryDirectory
import sys
sys.path.insert(0,sys.argv[1])
from tests.intent_engine import test_flow_model as m, test_cells as t
from flowguard.intent.flow import Flow, Node, finite_check
from flowguard.intent.cells import enumerate_cells, points, kind_of
checks=[m.test_small_model_matches_true_sequence_and_original_rule,
 m.test_call_is_not_success_and_publishing_old_value_is_red,
 m.test_old_payload_is_rejected_by_real_reading_relation,
 m.test_repeated_calls_are_not_deduplicated_or_last_wins,
 m.test_different_cases_cannot_supply_each_others_missing_steps,
 m.test_missing_edge_coverage_stays_grey,
 m.test_a_finite_invariant_over_a_state_field_stays_unverified,
 m.test_several_declared_state_instances_stay_grey]
for f in checks:
    with TemporaryDirectory() as d:
        f(Path(d))
    print('ok', f.__name__)
with TemporaryDirectory() as d:
    index,_=m.source(Path(d),m.BASIC)
    for tag,edges in [('normal',[('begin','save'),('save','publish')]),
                        ('stuck',[('begin','save'),('begin','publish')]),
                        ('unreachable',[('begin','publish')]),
                        ('exit_loop',[('begin','save'),('save','save'),('save','publish')]),
                        ('closed_loop',[('begin','save'),('begin','publish'),('save','save')])]:
        model=Flow('TEST_STATE','assumed: controller', ('begin','save',Node('publish',end=True)),edges)
        obs=finite_check(model,index)
        print(tag,obs['verdict'],obs['red'],obs['grey'],obs['exhausted'])
z=points(kind_of(int),[100]);print('threshold 100',z)
for n in (4,8,12):
    rows,mode,total=enumerate_cells({str(i):[False,True] for i in range(n)},True)
    print(n,total,mode)
    assert total==len(rows)==2**n

