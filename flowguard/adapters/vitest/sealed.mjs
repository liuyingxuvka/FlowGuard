// Source-only comparison after the test session. No project module is imported.
import fs from 'node:fs';
import { types } from 'node:util';
import vm from 'node:vm';

const limits = { timeout: 100, displayErrors: false };

function executionFailure(error) {
  // Never ask the thrown object to format itself or read through a proxy or accessor in the host.
  if (error === null || !['object', 'function'].includes(typeof error)) return 'sealed execution failed: ' + String(error);
  const own = key => types.isProxy(error) ? undefined : Object.getOwnPropertyDescriptor(error, key)?.value;
  if (own('code') === 'ERR_SCRIPT_EXECUTION_TIMEOUT') return 'sealed execution timed out (' + limits.timeout + ' ms limit)';
  const message = own('message');
  return 'sealed execution failed: ' + (typeof message === 'string' && message ? message : 'no readable message');
}

const setup = `
  'use strict';
  (() => {
  const NativeDate = globalThis.Date, ProxyType = Proxy, construct = Reflect.construct;
  const allowed = new Set(('globalThis undefined NaN Infinity Object Array Number String Boolean BigInt Symbol '
    + 'Math JSON Date RegExp Map Set WeakMap WeakSet parseInt parseFloat isNaN isFinite '
    + 'encodeURI decodeURI encodeURIComponent decodeURIComponent Error TypeError ReferenceError SyntaxError '
    + 'RangeError EvalError URIError AggregateError').split(' '));
  for (const name of Object.getOwnPropertyNames(globalThis)) if (!allowed.has(name)) delete globalThis[name];
  Math.random = () => { throw new ReferenceError('uses Math.random'); };
  NativeDate.now = () => { throw new ReferenceError('uses Date.now'); };
  const Date = new ProxyType(NativeDate, {
    apply() {
      throw new ReferenceError('uses Date without arguments');
    },
    construct(target, args, newTarget) {
      if (!args.length) throw new ReferenceError('uses Date without arguments');
      return construct(target, args, newTarget);
    },
  });
  Object.defineProperty(NativeDate.prototype, 'constructor', { value: Date });
  globalThis.Date = Date;
  const datePrototype = NativeDate.prototype;
  // A throw by the target is itself a result. Keep error subclasses, without invoking getters or toString.
  const descriptor = Object.getOwnPropertyDescriptor, parent = Object.getPrototypeOf, has = Object.hasOwn;
  const unreadable = {}, string = String;
  function field(value, key) {
    if (value === unreadable) return unreadable;
    for (; value != null; value = parent(value)) {
      const item = descriptor(value, key);
      if (item) return has(item, 'value') ? item.value : unreadable;
    }
  }
  const readable = part => part == null || (typeof part !== 'object' && typeof part !== 'function');
  function thrown(error) {
    const name = field(error, 'name') ?? 'Error';
    const type = field(field(error, 'constructor'), 'name') ?? name;
    const message = field(error, 'message') ?? error;
    if (!readable(name) || !readable(type)) return {reason: 'sealed execution failed: no readable error type'};
    if (!readable(message)) return {reason: 'sealed execution failed: no readable message'};
    return {error: {name: string(name), type: string(type), message: string(message)}};
  }
  return { thrown, restoreDate: Date, datePrototype, dateTime: datePrototype.getTime.call.bind(datePrototype.getTime) };
  })();
`;

function run(job) {
  const context = vm.createContext(undefined, { codeGeneration: { strings: false, wasm: false }, microtaskMode: 'afterEvaluate' });
  const program = (slot) => `
    JSON.stringify(((resolveTarget, { thrown, restoreDate, datePrototype, dateTime }) => {
      delete this[${slot}];
      try {
        const target = resolveTarget();
        const revive = (key, value) => value && typeof value === 'object' && typeof value.$date === 'number'
          ? new restoreDate(value.$date) : value;
        const result = target(...JSON.parse(${JSON.stringify(JSON.stringify(job.args))}, revive));
        if (result === undefined) return {value: {__proto__: null, $undefined: true}};
        if (result === 0 && 1 / result === -Infinity) return {reason: 'negative zero is not compared'};
        // JSON data, as the recorder reads it: primitives, arrays and plain objects of them, read through descriptors.
        const refused = {};
        // The sealed project source can declare a helper named Number.
        const finite = (value) => value === value && value !== Infinity && value !== -Infinity;
        const hasConstructorOnly = (item) => Object.getOwnPropertyNames(item).every((key) => key === 'constructor')
          && Object.getOwnPropertySymbols(item).length === 0;
        function encodeDate(value, prototype) {
          let layer = prototype;
          while (layer !== null && layer !== datePrototype && hasConstructorOnly(layer)) layer = Object.getPrototypeOf(layer);
          if (layer !== datePrototype) return refused;
          if (!hasConstructorOnly(value)) return refused;
          try {
            const time = dateTime(value);
            return finite(time) ? { $date: time } : refused;
          } catch (error) {
            if (error instanceof TypeError) return refused;
            throw error;
          }
        }
        const data = (value, budget, depth) => {
          if (value === null || typeof value === 'boolean' || typeof value === 'string') return value;
          if (typeof value === 'number') return finite(value)
            && !(value === 0 && 1 / value === -Infinity) ? value : refused;
          if (typeof value !== 'object' || depth > 6 || --budget.left < 0) return refused;
          const array = Array.isArray(value), prototype = Object.getPrototypeOf(value);
          if (array ? prototype !== Array.prototype : prototype !== Object.prototype && prototype !== null) {
            return encodeDate(value, prototype);
          }
          const own = Object.getOwnPropertyDescriptors(value);
          if (Object.getOwnPropertySymbols(own).length) return refused;
          const out = array ? Object.setPrototypeOf([], null) : Object.create(null);
          for (const key of Object.getOwnPropertyNames(own)) {
            if (array && key === 'length') continue;
            const field = own[key];
            if (key.startsWith('$') || !Object.hasOwn(field, 'value') || !field.enumerable) return refused;
            const item = data(field.value, budget, depth + 1);
            if (item === refused) return refused;
            out[key] = item;
          }
          if (array) for (let index = 0; index < value.length; index++) if (!Object.hasOwn(own, index)) return refused;
          return out;
        };
        const encoded = data(result, {left: 200}, 0);
        return encoded === refused ? {reason: 'only JSON data results are compared'} : {value: encoded};
      } catch (error) {
        return thrown(error);
      }
    })(() => ${job.fn}, this[${slot}]))`;
  // Compile outside the context so a parse error is the host compiler's own SyntaxError.
  let compiling = false;
  try {
    const codec = vm.runInContext(setup, context, limits);
    compiling = true;
    const copy = new vm.Script("'use strict';\n" + job.source, { filename: 'flowguard-sealed.js' });
    compiling = false;
    copy.runInContext(context, limits);
    // The codec removes the slot before calling project code.
    let slot = 'FlowGuard sealed Date';
    while (Object.hasOwn(context, slot)) slot += ' ';
    Object.defineProperty(context, slot, { value: codec, configurable: true });
    return JSON.parse(vm.runInContext(program(JSON.stringify(slot)), context, limits));
  }
  catch (error) {
    return {reason: compiling ? `the sealed source does not parse: ${error.message}` : executionFailure(error)};
  }
}

const jobs = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(jobs.map(run)));
