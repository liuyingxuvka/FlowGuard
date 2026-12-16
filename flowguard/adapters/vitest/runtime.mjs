// One worker bootstrap, loaded before user setup files. Real calls are never replayed here.
import * as runner from 'vitest';

const proc = globalThis.process;
const builtin = typeof proc.getBuiltinModule === 'function' ? proc.getBuiltinModule.bind(proc) : null;
const writeData = builtin?.('fs').writeFileSync;
const join = builtin?.('path').join, basename = builtin?.('path').basename;
const thread = builtin?.('worker_threads').threadId;
const uuid = builtin?.('crypto').randomUUID;
const ticks = proc.hrtime.bigint;
const clock = builtin?.('perf_hooks').performance;
const now = clock?.now.bind(clock);
const stringify = JSON.stringify.bind(JSON);
const finite = Number.isFinite;
const apply = Reflect.apply, read = Reflect.get, own = Object.hasOwn;
const create = Object.create, keys = Object.keys;
const source = Function.prototype.toString;
const Wrapper = Proxy;
const testState = runner.expect.getState;
const dir = proc.env.FLOWGUARD_VITEST_OBS, pid = proc.pid;
const enabled = builtin && !proc.env.FLOWGUARD_VITEST_OBS_UNWRITABLE;
const KEY = '__flowguard_vitest_runtime__';
const S = globalThis[KEY] ?? (globalThis[KEY] = { seen: new Map(), out: null, seconds: 0 });
S.originals ??= new WeakMap();      // each recorder's function, whose source its toString gives
S.hookSeconds ??= 0;
S.observationSeconds ??= new Map();
S.argumentRefusals ??= new Map();
// The points called again after twenty distinct inputs were recorded: those calls are neither recorded nor counted, so
// the report never says their copies agree on every call (vitest.judge's `recording_stopped`).
S.recordingStopped ??= new Set();
S.faults ??= new Map();
if (enabled && typeof runner.aroundEach === 'function') {
  const { AsyncLocalStorage } = builtin('async_hooks');
  S.testContext ??= new AsyncLocalStorage();
  S.pointTests ??= new Map();
  const modules = runner.inject('flowguardHandlerReach') && runner.inject('flowguardTestEvidence')?.modules;
  if (modules) {
    S.handlerTests = create(null);
    S.handlerSites = create(null);
    const currentTest = S.testContext.getStore.bind(S.testContext);
    S.registerHandlers = (ids) => {
      for (const id of ids) S.handlerSites[id] ??= create(null);
      return S.reach;
    };
    S.reach = (id) => {
      const test = currentTest();
      // A cycle can call a hoisted function before its module registers the remaining sites.
      if (test?.open && own(S.handlerTests, test.id)) (S.handlerSites[id] ??= create(null))[test.id] = true;
    };
  }
  runner.aroundEach(async (run, { task }) => {
    S.testsRan = true;
    // Include workers that loaded no observed modules, excluding FlowGuard's own static and session files.
    if (modules && own(modules, task.file.id)) S.handlerTests[task.id] = true;
    const location = create(null);
    location.file = task.file.filepath;
    location.name = task.fullTestName ?? task.name;
    const active = { id: task.id, location, open: true };
    try { await S.testContext.run(active, run); }
    finally { active.open = false; }
  }, Infinity);
}
const primitive = (value) => value === null || typeof value === 'boolean' || typeof value === 'string'
  || (typeof value === 'number' && finite(value) && !(value === 0 && 1 / value === -Infinity));
const types = builtin?.('util').types;
const prototypeOf = Object.getPrototypeOf, descriptorsOf = Object.getOwnPropertyDescriptors;
const descriptorOf = Object.getOwnPropertyDescriptor, ownKeys = Reflect.ownKeys, isArray = Array.isArray;
const defineProperty = Object.defineProperty, setPrototypeOf = Object.setPrototypeOf;
const assign = Object.assign;
const ObjectPrototype = Object.prototype, ArrayPrototype = Array.prototype;
const DatePrototype = Date.prototype, dateTime = DatePrototype.getTime;
const NO_DATA = Symbol('no data');
// Only a top-level return can be undefined. Arguments and nested data keep the JSON contract.
const UNDEFINED_RETURN = Object.freeze({ __proto__: null, $undefined: true });

function dateData(value, prototype) {
  const constructorOnly = (item) => ownKeys(item).every((key) => key === 'constructor');
  if (!constructorOnly(value)) return NO_DATA;
  for (let layer = prototype; layer !== DatePrototype; layer = prototypeOf(layer)) {
    if (layer === null || types.isProxy(layer) || !constructorOnly(layer)) return NO_DATA;
  }
  const time = apply(dateTime, value, []);
  if (!finite(time)) return NO_DATA;
  const out = create(null);
  out.$date = time;
  return out;
}

// Read the JSON shape through descriptors and encode Date by its native milliseconds. The encoder's arrays and
// objects have no prototypes, so stringifying them cannot run the project's toJSON or a getter.
function data(value, budget = { left: 200 }, depth = 0) {
  if (primitive(value)) return value;
  if (value === null || typeof value !== 'object' || depth > 6 || --budget.left < 0 || types.isProxy(value)) return NO_DATA;
  const array = isArray(value), prototype = prototypeOf(value);
  if (types.isDate(value)) return dateData(value, prototype);
  if (array ? prototype !== ArrayPrototype : prototype !== ObjectPrototype && prototype !== null) return NO_DATA;
  if (descriptorOf(ObjectPrototype, 'toJSON') || (array && descriptorOf(ArrayPrototype, 'toJSON'))) return NO_DATA;
  const fields = descriptorsOf(value), encoded = array ? setPrototypeOf([], null) : create(null);
  for (const key of ownKeys(fields)) {
    if (typeof key === 'symbol') return NO_DATA;
    if (array && key === 'length') continue;
    const field = fields[key];
    if (key.startsWith('$') || !own(field, 'value') || !field.enumerable) return NO_DATA;
    const item = data(field.value, budget, depth + 1);
    if (item === NO_DATA) return NO_DATA;
    encoded[key] = item;
  }
  if (array) for (let index = 0; index < value.length; index++) if (!own(fields, index)) return NO_DATA;
  return encoded;
}

function incomplete(phase, error, file = '') {
  // Native errors carry the syscall's own text. Do not call a thrown object's getters or string conversion.
  const native = types.isNativeError(error);
  const message = native ? descriptorOf(error, 'message')?.value : undefined;
  const code = native ? descriptorOf(error, 'code')?.value : undefined;
  const text = typeof message === 'string' ? message : typeof error === 'string' ? error : 'an error without a message';
  const original = typeof code === 'string' && !text.includes(code) ? `${code}: ${text}` : text;
  // The recorder's envelope, like an encoded sample, has no project-supplied toJSON.
  const notice = assign(create(null), { phase, message: original, file });
  S.faults.set(stringify(notice), notice);
}

function write(record, phase) {
  if (S.writeFailed) return;
  try {
    if (!dir) throw new Error('flowguard: FLOWGUARD_VITEST_OBS is not set; globalSetup did not run');
    // globalSetup owns this directory; the worker must neither create it nor use a project's fs mock.
    // The same worker can receive another isolated module with a new runtime.
    S.out ??= join(dir, `obs-${pid}-${thread}-${ticks().toString().padStart(20, '0')}-${uuid()}.jsonl`);
    // Node's native UTF-8 path writes directly; appendFileSync delegates through mutable fs exports.
    writeData(S.out, stringify(assign(create(null), record)) + '\n', { encoding: 'utf8', flag: 'a' });
  } catch (error) {
    // An append can have written a fragment. Do not join later samples to that fragment.
    S.writeFailed = true;
    incomplete(phase, error, S.out ? basename(S.out) : '');
  }
}

function testSite(id) {
  if (!S.pointTests) return null;
  const tests = S.pointTests.get(id) ?? new Map();
  S.pointTests.set(id, tests);
  return tests;
}

function recordTest(tests) {
  const current = S.testContext.getStore();
  if (current?.open) tests.set(current.id, current.location);
}

if (enabled) runner.afterAll(function flush({}, suite) {
  try {
    const result = { record_seconds: S.seconds, hook_seconds: S.hookSeconds, observation_seconds: [...S.observationSeconds] };
    if (S.argumentRefusals.size) {
      const counts = create(null);
      for (const [id, count] of S.argumentRefusals) counts[id] = count;
      result.argument_refusals = counts;
    }
    if (S.recordingStopped.size) result.recording_stopped = [...S.recordingStopped];
    if (S.testsRan) {
      const coverage = create(null);
      for (const [site, tests] of S.pointTests) {
        const byId = create(null);
        for (const [id, location] of tests) byId[id] = location;
        coverage[site] = byId;
        tests.clear();
      }
      result.function_tests = coverage;
    }
    const handlers = S.handlerTests && keys(S.handlerTests);
    if (handlers?.length) {
      result.handler_tests = setPrototypeOf(handlers, null);
      result.handler_sites = create(null);
      for (const id of keys(S.handlerSites)) result.handler_sites[id] = setPrototypeOf(keys(S.handlerSites[id]), null);
    }
    write(result, 'write the observation summary');
  } catch (error) {
    incomplete('collect the observation summary', error);
  }
  if (S.faults.size) {
    // Vitest 4.0 passes the suite first. Vitest 4.1 passes fixture context first.
    const task = suite ?? arguments[0];
    task.meta.flowguardObservationFaults = [...S.faults.values()];
    S.faults.clear();
  }
  S.testsRan = false;
  S.seconds = 0;
  S.hookSeconds = 0;
  S.observationSeconds.clear();
  S.argumentRefusals.clear();
  S.recordingStopped.clear();
});

// R85: the project's tests see the function they would see without FlowGuard. The recorder is a Proxy of it whose
// only own behaviour is a call: every property (also one set with `Object.assign(f, ...)` or `f.x = ...` before or
// after wrapping), its prototype, `new` and `instanceof` are the function's own, and `f.toString()`, `String(f)` and
// `${f}` give its source (only Function.prototype.toString.call(f) says [native code], as for any Proxy).
export function wrap(point, fn) {
  if (!enabled) return fn;
  const hooking = now();
  if (typeof fn !== 'function') throw new Error(`flowguard: ${point.rel}:${point.line} ${point.fn} is not a function`);
  const seen = S.seen.get(point.id) ?? new Set();
  const tests = point.testCoverage ? testSite(point.id) : null;
  const site = `${point.rel}:${point.fn}`;
  S.seen.set(point.id, seen);
  let unsupported = false;
  const called = (target, self, args) => {
    let encoded, key, start, ready = false;
    try {
      if (tests) recordTest(tests);
      if (!S.writeFailed && seen.size < 20) {
        start = now();
        encoded = setPrototypeOf([], null);
        for (let index = 0; index < args.length; index++) {
          const item = data(args[index]);
          if (item === NO_DATA) { encoded = null; break; }
          encoded[index] = item;
        }
        key = encoded === null ? null : stringify(encoded);
        ready = true;
      } else if (!S.writeFailed) {
        // Twenty distinct encoded inputs are recorded (a call whose arguments are no JSON data never takes one): this
        // call is neither recorded nor counted.
        S.recordingStopped.add(point.id);
      }
    } catch (error) {
      incomplete('encode observation arguments', error);
    }
    if (!ready) return apply(fn, self, args);
    const inputSeconds = (now() - start) / 1000;
    let result, threw = false, error;
    try { result = apply(fn, self, args); }
    catch (caught) { threw = true; error = caught; }
    const finish = now();
    try {
      // A same copy's input rejection has its own count only when it returned supported data.
      const answer = threw || (encoded === null && !point.sameGroup) ? NO_DATA
        : result === undefined ? UNDEFINED_RETURN : data(result);
      if (encoded === null && point.sameGroup && answer !== NO_DATA) {
        S.argumentRefusals.set(point.id, (S.argumentRefusals.get(point.id) ?? 0) + 1);
      } else if (encoded === null || (!threw && answer === NO_DATA)) {
        if (!unsupported) {
          write({ id: point.id, reason: 'only JSON data arguments and results are recorded' }, 'write an observation');
          unsupported = true;
        }
      } else if (!seen.has(key) && seen.size >= 20) {
        // a call that started under the cap and returned after it (a recursive copy's outer call): not recorded
        S.recordingStopped.add(point.id);
      } else if (!seen.has(key)) {
        seen.add(key);
        const record = { id: point.id, test: testState().currentTestName ?? '', args: encoded };
        const current = point.sameGroup && S.testContext?.getStore();
        if (current?.open) record.test_file = current.location.file;
        if (threw) record.raised = true;
        else record.result = answer;
        write(record, 'write an observation');
      }
    } catch (failure) {
      incomplete('encode an observation result', failure);
    }
    const elapsed = inputSeconds + (now() - finish) / 1000;
    S.seconds += elapsed;
    S.observationSeconds.set(site, (S.observationSeconds.get(site) ?? 0) + elapsed);
    if (threw) throw error;
    return result;
  };
  const wrapped = new Wrapper(fn, {
    apply: called,
    get(target, key, receiver) {
      const found = read(target, key, receiver);
      return key === 'toString' && found === source && !own(target, key) ? shown : found;
    },
  });
  S.originals.set(wrapped, fn);
  S.hookSeconds += (now() - hooking) / 1000;
  return wrapped;
}
const shown = { toString() { return apply(source, S.originals.get(this) ?? this, []); } }.toString;
S.wrap = wrap;

// Keep the member's attributes and position among its holder's keys.
export function member(point, holder, key) {
  if (!enabled) return;
  const field = descriptorOf(holder, key);
  if (!field?.writable || typeof field.value !== 'function') {
    throw new Error(`flowguard: ${point.rel}:${point.line} ${point.fn} is not a function its object holds`);
  }
  defineProperty(holder, key, { value: wrap(point, field.value) });
}
S.member = member;
