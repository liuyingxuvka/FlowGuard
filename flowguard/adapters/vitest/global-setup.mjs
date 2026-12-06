// The root project owns the observations directory and the final report. Its setup runs before vitest starts any
// worker and sets FLOWGUARD_VITEST_OBS, which vitest hands to the workers of both pools (forks and threads) with the
// rest of process.env; the recorders and the static test write into that folder. Its teardown runs after vitest's
// summary and prints the FlowGuard block there: on stdout, or on stderr when a machine-readable reporter writes its
// document to stdout (`toStderr`), which the block would otherwise follow and break.
const builtin = typeof process.getBuiltinModule === 'function' ? process.getBuiltinModule.bind(process) : null;
const fs = builtin?.('fs'), path = builtin?.('path');
const remove = fs?.rmSync, mkdir = fs?.mkdirSync;
const spawn = builtin?.('child_process').spawnSync;
let observations = '';
let active = false;
let print = console.log;
let recordingFaults, sessionVerdict;

const MACHINE = new Set(['json', 'junit', 'tap', 'tap-flat']);
const UNWRITABLE = new Set(['EACCES', 'EPERM', 'EROFS', 'ENOSPC']);

// Whether a reporter of this run writes a machine-readable document to stdout: json and junit without an output file
// (their own `outputFile` option, or the config's, one for all or one per reporter), tap and tap-flat always.
export function toStderr(config) {
  return (config.reporters ?? []).some((entry) => {
    const [name, options] = Array.isArray(entry) ? entry : [entry, {}];
    if (typeof name !== 'string' || !MACHINE.has(name)) return false;
    if (name.startsWith('tap')) return true;
    const shared = config.outputFile;
    return !(options?.outputFile ?? (typeof shared === 'string' ? shared : shared?.[name]));
  });
}

export function setup(project) {
  if (!project.isRootProject()) return;
  active = true;
  print = toStderr(project.vitest.config) ? console.error : console.log;
  if (!builtin) return;
  const plan = process.env.FLOWGUARD_VITEST_PLAN;
  observations = path.join(path.dirname(plan), `obs-${process.pid}-${Date.now()}`);
  const setupFaults = [];
  const sessionFailure = process.env.FLOWGUARD_VITEST_SESSION_UNAVAILABLE;
  if (sessionFailure) setupFaults.push({ phase: 'prepare the session test', message: sessionFailure, file: '' });
  sessionVerdict = null;
  try {
    mkdir(observations, { recursive: true });
    process.env.FLOWGUARD_VITEST_OBS = observations;
    delete process.env.FLOWGUARD_VITEST_OBS_UNWRITABLE;
  } catch (error) {
    if (!UNWRITABLE.has(error?.code)) throw error;
    const message = error.message.includes(error.code) ? error.message : `${error.code}: ${error.message}`;
    setupFaults.push({ phase: 'create the observations directory', message, file: '' });
    delete process.env.FLOWGUARD_VITEST_OBS;
    process.env.FLOWGUARD_VITEST_OBS_UNWRITABLE = '1';
  }
  const sessionFile = process.env.FLOWGUARD_VITEST_SESSION;
  const normalized = (name) => {
    const file = path.normalize(name);
    return process.platform === 'win32' ? file.toLowerCase() : file;
  };
  const isSession = (module) => sessionFile && module.project.name === 'flowguard'
    && normalized(module.moduleId) === normalized(sessionFile);
  recordingFaults = [...setupFaults];
  project.provide('flowguardObservationsDirectory', observations);
  // The later session project gets the same array by reference until Vitest sends it to its worker.
  project.provide('flowguardObservationFaults', recordingFaults);
  // Consume our private transport before other reporters can render it as public case metadata.
  project.vitest.reporters.unshift({
    onTestRunStart() {
      recordingFaults.splice(0, recordingFaults.length, ...setupFaults);
      sessionVerdict = null;
    },
    onTestModuleEnd(module) {
      const metadata = module.meta();
      for (const fault of metadata.flowguardObservationFaults ?? []) recordingFaults.push(fault);
      delete metadata.flowguardObservationFaults;
    },
    onTestCaseResult(test) {
      if (!isSession(test.module) || test.name !== 'FlowGuard execution side') return;
      const metadata = test.meta();
      sessionVerdict = metadata.flowguardSessionVerdict;
      delete metadata.flowguardSessionVerdict;
    },
  });
}

export function teardown() {
  if (!active) return;
  if (!builtin) {
    print('\nnot compared: this Node.js has no process.getBuiltinModule; call recording is unavailable');
    return;
  }
  const verdict = sessionVerdict ?? reportUnfiltered();
  if (verdict.text) print('\n' + verdict.text);
  if (verdict.stderr) console.error(verdict.stderr);
  if (verdict.status === 1 && !process.exitCode) process.exitCode = 1;
  try {
    remove(observations, { recursive: true, force: true });
  } catch (error) {
    // Cleanup must not stand between the completed verdict and the user.
    if (!UNWRITABLE.has(error?.code)) throw error;
    console.error(`FlowGuard: could not remove the observations directory: ${error.message}`);
  }
}

// A path/project/name filter may exclude the session test. The root then uses the same report API directly.
function reportUnfiltered() {
  const [command, ...prefix] = JSON.parse(process.env.FLOWGUARD_VITEST_PYTHON);
  const run = spawn(command, [...prefix, '-m', 'flowguard.intent.vitest', 'report', '--root', process.env.FLOWGUARD_VITEST_ROOT,
    '--plan', process.env.FLOWGUARD_VITEST_PLAN, '--observations', observations, '--package', process.env.FLOWGUARD_VITEST_PACKAGE,
    '--worker-verdict'], {
    input: JSON.stringify(recordingFaults), encoding: 'utf8', maxBuffer: 64 * 1024 * 1024,
    env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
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
