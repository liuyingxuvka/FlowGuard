// The root reporter owns this Vitest run's observations, worker verdict and native test evidence.
// Global setup provides the observations before either worker pool starts. Root close also sees a run
// that selected no files, for which Vitest never invokes global setup. Only one route delivers the block.
const builtin = typeof process.getBuiltinModule === 'function' ? process.getBuiltinModule.bind(process) : null;
const fs = builtin?.('fs'), path = builtin?.('path');
const remove = fs?.rmSync, mkdir = fs?.mkdirSync;
const spawn = builtin?.('child_process').spawnSync;
const ROOT_REPORTER = Symbol.for('flowguard.vitest.root-reporter');
const SESSION_TEST = 'session.test.mjs';
const STATIC_TEST = 'flowguard.static.test.mjs';
const STATIC_RED = /^FlowGuard: [1-9]\d* red, see the FlowGuard block at the end$/;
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

function normalized(name) {
  const file = path.normalize(name);
  return process.platform === 'win32' ? file.toLowerCase() : file;
}

function nativeName(test) {
  // Vitest matches space-joined suite names. Its reporter's fullName uses " > ".
  const parts = [test.name];
  for (let parent = test.parent; parent?.type === 'suite'; parent = parent.parent) parts.unshift(parent.name);
  return parts.join(' ');
}

function staticAgreementFailure(module) {
  for (const test of module.children.allTests('failed')) {
    if (test.name === 'FlowGuard check --static' && test.result().errors.some(error => STATIC_RED.test(error.message))) return true;
  }
  return false;
}

function selection(vitest, specifications, pattern) {
  const config = vitest.config;
  const active = {
    file: vitest.filenamePattern?.length,
    name: pattern || specifications.some(spec => spec.testNamePattern || spec.project.config.testNamePattern),
    project: config.project?.length,
    shard: config.shard,
    location: specifications.some(spec => spec.testLines?.length),
    'test-id': specifications.some(spec => spec.testIds?.length),
    tags: specifications.some(spec => spec.testTagsFilter),
    changed: config.changed,
    related: config.related?.length,
  };
  return Object.keys(active).filter(name => active[name]);
}

class RootReporter {
  [ROOT_REPORTER] = true;
  observations = null;
  setupFaults = [];
  recordingFaults = [];
  tests = null;
  closing = false;
  finished = false;

  constructor(vitest) {
    this.vitest = vitest;
  }

  onInit() {
    if (this.closing) return;
    this.closing = true;
    this.vitest.onClose(() => teardown(this));
  }

  async onTestRunStart(specifications) {
    this.finished = false;
    this.sessionVerdict = null;
    this.cancelReasons = null;
    this.recordingFaults.splice(0, this.recordingFaults.length, ...this.setupFaults);
    this.tests = { total_files: null, selection_known: specifications !== null, filters: [], modules: Object.create(null), end: null };
    if (!builtin) return;
    this.sessionFile = process.env.FLOWGUARD_VITEST_SESSION && normalized(process.env.FLOWGUARD_VITEST_SESSION);
    this.staticFile = normalized(path.join(process.env.FLOWGUARD_VITEST_PACKAGE, STATIC_TEST));
    this.namePattern = this.vitest.getGlobalTestNamePattern();
    this.patterns = new Map();
    const selected = specifications ?? [];
    this.tests.filters = selection(this.vitest, selected, this.namePattern);
    for (const spec of selected) {
      if (this.isOwn(spec.project, spec.moduleId)) continue;
      this.patterns.set(spec.taskId, spec.testNamePattern ?? this.namePattern ?? spec.project.config.testNamePattern);
      this.tests.modules[spec.taskId] = {
        project: spec.project.name, file: path.relative(spec.project.config.root, spec.moduleId).replace(/\\/g, '/'),
        state: null, errors: null, cases: {},
      };
    }
    const projects = this.vitest.projects.filter(project => !this.isSession(project, path.join(project.config.root, SESSION_TEST)));
    const totals = await Promise.all(projects.map(project => this.inventory(project)));
    if (totals.every(total => total !== null)) this.tests.total_files = totals.reduce((sum, total) => sum + total, 0);
    if (this.observations !== null) this.vitest.getRootProject().provide('flowguardTestEvidence', this.tests);
  }

  isSession(project, file) {
    return Boolean(this.sessionFile && project.name === 'flowguard' && normalized(file) === this.sessionFile);
  }

  isOwn(project, file) {
    return this.isSession(project, file) || normalized(file) === this.staticFile;
  }

  async inventory(project) {
    if (typeof project.globTestFiles !== 'function') return null;
    // Vitest has already discovered files with its filters. Read its cached unfiltered inventory once.
    const { testFiles, typecheckTestFiles = [] } = await project.globTestFiles();
    return new Set([...testFiles, ...typecheckTestFiles].filter(file => !this.isOwn(project, file)).map(normalized)).size;
  }

  onTestModuleQueued() {
    if (this.cancelReasons || typeof this.vitest.onCancel !== 'function') return;
    // Vitest clears cancellation listeners after onTestRunStart, before it queues modules.
    const reasons = this.cancelReasons = new Set();
    this.vitest.onCancel(reason => { reasons.add(reason); });
  }

  onTestModuleEnd(module) {
    const metadata = module.meta();
    for (const fault of metadata.flowguardObservationFaults ?? []) this.recordingFaults.push(fault);
    delete metadata.flowguardObservationFaults;
    if (!builtin) return;
    if (normalized(module.moduleId) === this.staticFile) {
      // The later session test can see this native result before Vitest reports the run's end.
      if (staticAgreementFailure(module)) this.tests.agreement_failure = true;
      return;
    }
    if (this.isSession(module.project, module.moduleId)) return;
    const pattern = this.patterns.get(module.id) ?? this.namePattern ?? module.project.config.testNamePattern;
    const cases = Object.fromEntries(Array.from(module.children.allTests(), test => [test.id, {
      name: test.fullName, state: test.result().state,
      // A declared skip and a case excluded by another selector can have the same native result.
      name_match: pattern == null ? null : Boolean(nativeName(test).match(pattern)),
    }]));
    this.tests.modules[module.id] = {
      project: module.project.name, file: module.relativeModuleId.replace(/\\/g, '/'),
      state: module.state(), errors: module.errors().length, cases,
    };
  }

  onTestCaseResult(test) {
    if (!builtin || !this.isSession(test.module.project, test.module.moduleId) || test.name !== 'FlowGuard execution side') return;
    // Consume private transport before other reporters can render it as public case metadata.
    const metadata = test.meta();
    this.sessionVerdict = metadata.flowguardSessionVerdict;
    delete metadata.flowguardSessionVerdict;
  }

  onTestRunEnd(modules, errors, reason) {
    this.tests.end = { reason, unhandled_errors: errors.length };
    if (!builtin) return;
    const failureStop = reason === 'interrupted' && this.cancelReasons?.size === 1 && this.cancelReasons.has('test-failure');
    const agreementMayExplainFailure = reason === 'failed' || failureStop;
    if (!agreementMayExplainFailure) delete this.tests.agreement_failure;
    for (const module of modules) {
      if (normalized(module.moduleId) === this.staticFile) {
        if (agreementMayExplainFailure && !this.tests.agreement_failure && staticAgreementFailure(module)) {
          this.tests.agreement_failure = true;
        }
      } else if (this.tests.modules[module.id]?.state == null && !this.isSession(module.project, module.moduleId)) {
        this.onTestModuleEnd(module);
      }
    }
  }

}

export function registerRootReporter(vitest) {
  // Vitest creates its actual reporters after configureVitest. Prepending here also keeps private metadata
  // consumption ahead of native machine reporters.
  const existing = vitest.config.reporters.find(reporter => reporter?.[ROOT_REPORTER]);
  if (existing) return existing;
  const reporter = new RootReporter(vitest);
  vitest.config.reporters.unshift(reporter);
  return reporter;
}

export async function setup(project) {
  if (!project.isRootProject()) return;
  let reporter = project.vitest.reporters.find(entry => entry?.[ROOT_REPORTER]);
  if (!reporter) {
    // Standalone projects do not run the root config's configureVitest hook. At global setup the live
    // reporters already exist, but their native start event has passed.
    reporter = new RootReporter(project.vitest);
    project.vitest.reporters.unshift(reporter);
    reporter.onInit();
    await reporter.onTestRunStart(null);
  }
  if (!builtin || reporter.observations !== null) return;
  const plan = process.env.FLOWGUARD_VITEST_PLAN;
  reporter.observations = path.join(path.dirname(plan), `obs-${process.pid}-${Date.now()}`);
  const sessionFailure = process.env.FLOWGUARD_VITEST_SESSION_UNAVAILABLE;
  if (sessionFailure) reporter.setupFaults.push({ phase: 'prepare the session test', message: sessionFailure, file: '' });
  try {
    mkdir(reporter.observations, { recursive: true });
    process.env.FLOWGUARD_VITEST_OBS = reporter.observations;
    delete process.env.FLOWGUARD_VITEST_OBS_UNWRITABLE;
  } catch (error) {
    if (!UNWRITABLE.has(error?.code)) throw error;
    const message = error.message.includes(error.code) ? error.message : `${error.code}: ${error.message}`;
    reporter.setupFaults.push({ phase: 'create the observations directory', message, file: '' });
    delete process.env.FLOWGUARD_VITEST_OBS;
    process.env.FLOWGUARD_VITEST_OBS_UNWRITABLE = '1';
  }
  reporter.recordingFaults.push(...reporter.setupFaults);
  project.provide('flowguardObservationsDirectory', reporter.observations);
  // The later session project gets these references until Vitest sends its context to the worker.
  project.provide('flowguardObservationFaults', reporter.recordingFaults);
  project.provide('flowguardTestEvidence', reporter.tests);
  return () => teardown(reporter);
}

async function teardown(reporter) {
  if (reporter.tests === null || reporter.finished) return;
  reporter.finished = true;
  const print = toStderr(reporter.vitest.config) ? console.error : console.log;
  if (!builtin) {
    print('\nnot compared: this Node.js has no process.getBuiltinModule; call recording is unavailable');
    return;
  }
  if (reporter.observations === null) await setup(reporter.vitest.getRootProject());
  const verdict = reporter.sessionVerdict ?? reportUnfiltered(reporter);
  if (verdict.text) print('\n' + verdict.text);
  if (verdict.stderr) console.error(verdict.stderr);
  if (verdict.status === 1 && !process.exitCode) process.exitCode = 1;
  try {
    remove(reporter.observations, { recursive: true, force: true });
  } catch (error) {
    // Cleanup must not stand between the completed verdict and the user.
    if (!UNWRITABLE.has(error?.code)) throw error;
    console.error(`FlowGuard: could not remove the observations directory: ${error.message}`);
  }
}

// A filter, an empty file selection or a worker stop can leave the session test out.
function reportUnfiltered({ vitest, observations, recordingFaults: faults, tests }) {
  const [command, ...prefix] = JSON.parse(process.env.FLOWGUARD_VITEST_PYTHON);
  const { flowguardRunStarted: runStarted } = vitest.getRootProject().getProvidedContext();
  const env = { ...process.env, PYTHONIOENCODING: 'utf-8' };
  if (runStarted == null) delete env.FLOWGUARD_VITEST_STARTED;
  else env.FLOWGUARD_VITEST_STARTED = String(runStarted);
  const run = spawn(command, [...prefix, '-m', 'flowguard.intent.vitest', 'report', '--root', process.env.FLOWGUARD_VITEST_ROOT,
    '--plan', process.env.FLOWGUARD_VITEST_PLAN, '--observations', observations, '--package', process.env.FLOWGUARD_VITEST_PACKAGE,
    '--worker-verdict'], {
    input: JSON.stringify({ faults, tests }), encoding: 'utf8', maxBuffer: 64 * 1024 * 1024,
    env,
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
