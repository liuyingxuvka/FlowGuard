// FlowGuard vitest adapter: its one test case follows the project's own tests (sequence.groupOrder).
// It judges the recorded facts, then returns the verdict to the root reporter in Vitest's own task metadata.
// A true red fails this case, so JSON and junit carry it. Root teardown prints the block after the summary.
import { inject, test } from 'vitest';

const { spawnSync } = process.getBuiltinModule('child_process');
let lastRun;

function readVerdict(observations, runStarted) {
  const [command, ...prefix] = JSON.parse(process.env.FLOWGUARD_VITEST_PYTHON);
  const env = { ...process.env, PYTHONIOENCODING: 'utf-8' };
  if (runStarted == null) delete env.FLOWGUARD_VITEST_STARTED;
  else env.FLOWGUARD_VITEST_STARTED = String(runStarted);
  const run = spawnSync(command, [...prefix, '-m', 'flowguard.intent.vitest', 'report', '--root', process.env.FLOWGUARD_VITEST_ROOT,
    '--plan', process.env.FLOWGUARD_VITEST_PLAN, '--observations', observations,
    '--package', process.env.FLOWGUARD_VITEST_PACKAGE, '--worker-verdict'], {
    input: JSON.stringify({ faults: inject('flowguardObservationFaults'), tests: inject('flowguardTestEvidence') }),
    encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, env,
  });
  const output = ((run.stdout || '') + (run.stderr || '')).trimEnd();
  if (run.error) throw run.error;
  if (run.status !== 0 && run.status !== 1) throw new Error(`FlowGuard report exit ${run.status}:\n${output}`);
  try {
    return { ...JSON.parse(run.stdout), stderr: run.stderr.trimEnd() };
  } catch (error) {
    throw new Error(`FlowGuard report exit ${run.status}:\n${output}`, { cause: error });
  }
}

test('FlowGuard execution side', ({ task }) => {
  const observations = inject('flowguardObservationsDirectory');
  const runStarted = inject('flowguardRunStarted');
  // Vitest can retry this case. Judging the same run again would release another plan lease.
  if (!lastRun || lastRun.observations !== observations || lastRun.runStarted !== runStarted) {
    lastRun = { observations, runStarted, verdict: readVerdict(observations, runStarted) };
  }
  const { verdict } = lastRun;
  task.meta.flowguardSessionVerdict = verdict;
  if (verdict.red) {
    // The full block follows the test summary.
    const error = new Error(`FlowGuard: ${verdict.red} red, see the FlowGuard block at the end`);
    error.stack = error.message;
    throw error;
  }
}, 600000);
