// FlowGuard vitest adapter (minimal: vitest, ESM only). Python (`python -m flowguard.intent.vitest prepare`)
// writes a plan of real calls to record. The plugin attaches recorders as their function bindings become available.
// A planned const function becomes let so its recorder can be assigned. No old or copy module is imported.
// It also adds FlowGuard's own test project (session.test.mjs), run after the project's tests
// (sequence.groupOrder): its one test case fails on a red, so the red is in vitest's results (JSON, junit) too.
// A run whose path filters, -t or --project leave that test out is judged by the global setup's teardown: its red
// reaches the exit status and the block, not the JSON or junit results, which vitest writes before any teardown.
// That is a limit of vitest 4: every project's files pass through the CLI filters (TestProject.filterFiles), -t is
// one pattern for every project (configOverride.testNamePattern), --project filters injected projects too, and no
// plugin hook adds a test or a result between the last test and the reporters' onTestRunEnd.
// It applies only to the vite servers vitest itself starts for a run (R85): what `vite build` and the dev server
// serve is never changed, nor a build or server that a test or a global setup starts inside a vitest run.
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { registerRootReporter } from './global-setup.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const RUNTIME = path.join(HERE, 'runtime.mjs');
const GLOBAL_SETUP = path.join(HERE, 'global-setup.mjs');
const SESSION = 'session.test.mjs';
const SESSION_FOLDER = ['node_modules', '.cache', 'flowguard'];
const LAST = 1000;               // the session project's group comes after the others (vitest spreads its groups: keep it small)
const LINE_END = /\r\n|[\r\n\u2028\u2029]/g;
const WORKER = 'globalThis.process?.env.VITEST_WORKER_ID';
const RECORDER = 'globalThis.__flowguard_vitest_runtime__';

// One spelling of a file for plan lookups: forward slashes, no query, a lower-case drive letter on Windows.
export function normalize(file, windows = process.platform === 'win32') {
  let text = String(file).split('?')[0].replace(/\\/g, '/');
  if (text.startsWith('/@fs/')) text = text.slice(4);
  if (windows && /^\/[A-Za-z]:\//.test(text)) text = text.slice(1);
  if (windows && /^[A-Za-z]:\//.test(text)) text = text[0].toLowerCase() + text.slice(1);
  return windows ? text.toLowerCase() : text;
}

// Whether a vite config being resolved is one of vitest's own servers (the root's or a project's): vitest passes its
// plugin (`vitest`, `vitest:project`) among the inline plugins of exactly those. A build, a dev server, and a server
// or build a test or a global setup starts read the same config file without it, also with VITEST in their
// environment (a worker's child process inherits it).
export function vitestServer(config) {
  const pending = [...(config.plugins ?? [])];
  while (pending.length) {
    const item = pending.pop();
    if (Array.isArray(item)) pending.push(...item);
    else if (item && typeof item === 'object' && (item.name === 'vitest' || item.name === 'vitest:project')) return true;
  }
  return false;
}

function sourceMap(code, file, starts, inserts) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  const vlq = (number) => {
    let value = Math.abs(number) * 2 + (number < 0 ? 1 : 0), out = '';
    do { const part = value & 31; value = Math.floor(value / 32); out += alphabet[part + (value ? 32 : 0)]; } while (value);
    return out;
  };
  let previous = 0;
  // lines as JavaScript counts them (CR LF, LF, CR, U+2028, U+2029): stack positions are read in those lines
  const mappings = code.split(LINE_END).map((line, index) => {
    let generated = 0, shift = 0;
    const segments = [];
    for (let column = 0; column <= line.length; column++) {
      shift += inserts.get(starts[index] + column)?.length ?? 0;
      const position = column + shift;
      segments.push(vlq(position - generated) + 'A' + (column ? 'A' : index ? 'C' : 'A') + vlq(column - previous));
      generated = position;
      previous = column;
    }
    return segments.join(',');
  }).join(';');
  return { version: 3, sources: [file], sourcesContent: [code], names: [], mappings };
}

function insertReach(code, handlers, edits, offset, add, reporter) {
  // An earlier plugin may have changed this module since preparation. Register only the exact parsed source.
  const source = code.replace(/^\ufeff/, '').replace(/\r\n?/g, '\n');
  const digest = createHash('sha256').update(source).digest('hex');
  // Another instance (for example ?variant) may also have registered the same file.
  // Its empty observation cannot stand for this instance.
  if (edits && edits.sha !== digest && reporter?.tests) reporter.tests.edit_variant = true;
  const reach = handlers || edits;
  if (reach.sha !== digest || !reach.entry) return;
  const start = offset(reach.entry);
  if (!(start >= 0 && start < code.length)) return;
  const sites = [];
  if (handlers && handlers.sites.every(({ at }) => at && code[offset(at) - 1] === '{')) sites.push(...handlers.sites);
  if (edits && edits.sha === digest) sites.push(...edits.sites);
  if (!sites.length) return;

  // A catch parameter or a block binding can shadow globalThis. Use a fresh module binding, hoisted for cycles.
  const identifiers = code.replace(/\\u(?:\{([0-9a-fA-F]+)\}|([0-9a-fA-F]{4}))/g,
    (_, wide, unit) => String.fromCharCode(parseInt(wide ?? unit, 16)));
  let name = '__flowguardReach';
  while (identifiers.includes(name)) name += '_';
  const ids = sites.map(({ id }) => JSON.stringify(id).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029'));
  // Capture the worker callback before tests can replace globals. A function copied as text has no module binding.
  const install = `${RECORDER}?.registerHandlers?.([${ids.join(',')}])`;
  add(start, `;function ${name}(id){${RECORDER}?.reach?.(id)};${name}=${install};`);
  sites.forEach(({ at, end }, index) => {
    const hit = `typeof ${name}==="function"&&${name}(${ids[index]})`;
    if (end) {
      // A concise arrow still returns its original expression, including an object literal.
      add(offset(at), `(${hit},`);
      add(offset(end), ')');
    } else add(offset(at), `;${hit};`);
  });
}

export function flowguardPlugin({ plan: planFile, python, root, prepareSeconds, runStarted }) {
  const plan = JSON.parse(fs.readFileSync(planFile, 'utf8'));
  const preparation = prepareSeconds ?? plan.prepare_seconds;
  if (typeof preparation !== 'number' || !Number.isFinite(preparation) || preparation < 0) {
    throw new Error('flowguard: this plan has no current preparation timing; run prepare again');
  }
  const windows = process.platform === 'win32';
  const files = new Map(Object.entries(plan.files).map(([file, entry]) => [normalize(file, windows), { file, ...entry }]));
  const own = new Set([RUNTIME, GLOBAL_SETUP].map((file) => normalize(file, windows)));
  const runtimePath = normalize(RUNTIME, windows);
  let viteRoot = root, injected = false, reporter;
  const available = typeof process.getBuiltinModule === 'function';
  const provide = { flowguardRunStarted: runStarted ?? null };
  if (plan.reach || Object.values(plan.files).some(entry => entry.edits)) provide.flowguardHandlerReach = true;
  const lookup = (id) => {
    const key = normalize(id, windows);
    if (files.has(key)) return files.get(key);
    // vite 6 hands an absolute file inside its root on as `/src/x.ts`
    return key.startsWith('/') ? files.get(normalize(path.join(viteRoot, key), windows)) : undefined;
  };
  const digest = (value) => createHash('sha1').update(JSON.stringify(value)).digest('hex');
  return {
    name: 'flowguard',
    enforce: 'pre',
    // vitest sets VITEST before it reads the config; only its own servers serve the test modules (`vitestServer`): a
    // build or dev server never applies this plugin, also through a flowguard.vitest.mjs written by an older init
    apply: (config, env) => Boolean(process.env.VITEST) && env.command === 'serve' && vitestServer(config),
    config() {
      process.env.FLOWGUARD_VITEST_PLAN = planFile;
      process.env.FLOWGUARD_VITEST_PYTHON = JSON.stringify(python);
      process.env.FLOWGUARD_VITEST_NODE = JSON.stringify([process.execPath, process.versions]);
      process.env.FLOWGUARD_VITEST_ROOT = root;
      process.env.FLOWGUARD_VITEST_PREPARE_SECONDS = String(preparation);
      return { test: { globalSetup: [GLOBAL_SETUP], provide } };
    },
    configResolved(config) {
      viteRoot = config.root;
      if (available) {
        const test = config.test ??= {};
        const setup = test.setupFiles == null ? [] : Array.isArray(test.setupFiles) ? test.setupFiles : [test.setupFiles];
        test.setupFiles = [RUNTIME, ...setup.filter((file) => normalize(file, windows) !== normalize(RUNTIME, windows))];
        const filter = test.onStackTrace;
        test.onStackTrace = function (error, frame) {
          if (normalize(frame.file ?? '', windows) === runtimePath) return false;
          return filter ? filter.call(this, error, frame) : true;
        };
      }
      // the package whose tests run: a planned point in another package is not "not reached" by them
      process.env.FLOWGUARD_VITEST_PACKAGE = config.root;
    },
    // Vitest 4.1 caches transforms on disk: the plan and runtime location belong to that key
    configureVitest(context) {
      reporter = registerRootReporter(context.vitest);
      context.experimental_defineCacheKeyGenerator?.(({ id }) => {
        const entry = lookup(id);
        if (!entry) return '';
        // A disk cache hit would bypass the check for a transformed second instance in this run.
        if (entry.edits?.safe) return false;
        const key = [entry, plan.key, RUNTIME, available];
        if (entry.points.some((point) => point.anchored)) key.push('record same-group test files');
        return digest(key);
      });
      if (injected || !available) return;
      injected = true;
      // vitest names a test file in its results (junit's testsuite and classname) by its path from the vitest root: the
      // session test runs from the package's tool cache, node_modules/.cache/flowguard (git-ignored everywhere), so its
      // name is the same in every project and on every machine, never a path into FlowGuard's install
      const session = path.join(viteRoot, ...SESSION_FOLDER);
      const sessionFile = path.join(session, SESSION);
      delete process.env.FLOWGUARD_VITEST_SESSION;
      delete process.env.FLOWGUARD_VITEST_SESSION_UNAVAILABLE;
      // Vitest runs its one-worker isolated default group after explicitly ordered projects.
      // Keep that application schedule. Teardown can judge its results after the last project runs.
      if (context.vitest.projects.some(({ config }) => config.maxWorkers === 1 && config.isolate
          && config.sequence.groupOrder === 0)) return;
      try {
        fs.mkdirSync(session, { recursive: true });
        fs.copyFileSync(path.join(HERE, SESSION), sessionFile);
      } catch (error) {
        if (!['EACCES', 'EPERM', 'EROFS', 'ENOSPC'].includes(error?.code)) throw error;
        // The root teardown judges this run just as for one that filtered out the session test.
        process.env.FLOWGUARD_VITEST_SESSION_UNAVAILABLE = error.message.includes(error.code)
          ? error.message : `${error.code}: ${error.message}`;
        return;
      }
      process.env.FLOWGUARD_VITEST_SESSION = sessionFile;
      return context.injectTestProjects?.({
        test: { name: 'flowguard', root: session, include: [SESSION], exclude: [], globals: true, environment: 'node', setupFiles: [],
          globalSetup: [], sequence: { groupOrder: LAST }, provide },
      });
    },
    async resolveId(id, importer) {
      if (normalize(id, windows) === normalize(RUNTIME, windows)) return RUNTIME;
      if (id === 'vitest' && importer && own.has(normalize(importer, windows))) {
        // the adapter ships with Python, outside node_modules: it uses the project's own vitest
        return this.resolve('vitest', path.join(viteRoot, 'package.json'), { skipSelf: true });
      }
      return null;
    },
    load(id) {
      if (normalize(id, windows) === normalize(RUNTIME, windows)) return fs.readFileSync(RUNTIME, 'utf8');
      return null;
    },
    transform(code, id) {
      if (!available || id.includes('\0')) return null;
      const entry = lookup(id);
      if (!entry) return null;
      const handlers = plan.reach && entry.reach?.safe && entry.reach;
      const edits = entry.edits?.safe && entry.edits;
      // A query may import a second instance of the same source. Observe exact matches only, never wrap variants.
      const points = id.includes('?') ? [] : entry.points;
      if (!handlers && !edits && !points.some((point) => point.recordable !== false)) return null;
      const starts = [0, ...Array.from(code.matchAll(LINE_END), (ending) => ending.index + ending[0].length)];
      const offset = ([line, column]) => starts[line - 1] + column + (line === 1 && code.startsWith('\ufeff') ? 1 : 0);
      const inserts = new Map(), bindings = new Set();
      const add = (at, text) => inserts.set(at, (inserts.get(at) ?? '') + text);
      if (handlers || edits) insertReach(code, handlers, edits, offset, add, reporter);
      for (const point of points) {
        if (point.recordable === false) continue;
        if (point.form === 'const') {
          const at = offset(point.const_at);
          if (code.slice(at, at + 5) !== 'const') {
            throw new Error(`flowguard: ${point.rel}:${point.line} is not the const declaration of ${point.fn}`);
          }
          bindings.add(at);
        }
        const meta = JSON.stringify({
          id: point.id, rel: point.rel, fn: point.fn, line: point.line, testCoverage: point.test_coverage,
          sameGroup: point.anchored || undefined,
        });
        const install = point.form === 'member'
          ? `${RECORDER}.member(${meta}, ${point.holder}, ${JSON.stringify(point.key)})`
          : `${point.fn} = ${RECORDER}.wrap(${meta}, ${point.fn})`;
        add(offset(point.insert), `;if (${WORKER}) ${install};`);
      }
      if (!inserts.size) return null;
      const parts = [];
      let from = 0;
      const offsets = new Set([...bindings, ...inserts.keys()]);
      for (const at of [...offsets].sort((a, b) => a - b)) {
        parts.push(code.slice(from, at), inserts.get(at) ?? '');
        if (bindings.has(at)) parts.push('let  ');
        from = at + (bindings.has(at) ? 5 : 0);
      }
      parts.push(code.slice(from));
      return { code: parts.join(''), map: sourceMap(code, id, starts, inserts) };
    },
  };
}
