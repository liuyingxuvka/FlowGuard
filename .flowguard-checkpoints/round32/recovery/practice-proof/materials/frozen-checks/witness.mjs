// Test-only evidence. Observe final public reporter results in the Vitest coordinator.
import {createRequire} from 'node:module'
import {pathToFileURL} from 'node:url'
import fs from 'node:fs'
import {createHash} from 'node:crypto'
import path from 'node:path'
const entry = process.argv[1]
const root = process.cwd()
const dest = process.env.CASE_LIST
if (entry && dest && ['vitest','vitest.mjs'].includes(path.basename(entry)) && fs.realpathSync(entry) === path.join(fs.realpathSync(path.join(root, 'node_modules/vitest')), 'vitest.mjs')) {
  const require = createRequire(path.join(root, 'package.json'))
  const {DefaultReporter, DotReporter} = await import(pathToFileURL(require.resolve('vitest/reporters')).href)
  let delivered = false
  function observe(modules, errors) {
    if (delivered) return
    delivered = true
    try {
      const files = modules.map(mod => ({
        file: path.relative(root, mod.moduleId).replaceAll('\\', '/'),
        status: mod.state(),
        tests: [...mod.children.allTests()].map(test => {
          const result = test.result()
          return [test.fullName, result.state, result.errors?.map(error => {
            const local = String(error.stack || '').split('\n').find(line => line.includes(mod.moduleId))
            const key = JSON.stringify([error.name, String(error.message).replaceAll(root, '<root>'),
              (local || '').replaceAll(root, '<root>')])
            return createHash('sha256').update(key).digest('hex')
          }) ?? []]
        })
      }))
      fs.writeFileSync(dest, JSON.stringify({errors:errors.length,files}), {flag:'wx',mode:0o600})
    } catch {
      // No receipt may ever validate after a failure. The real reporter still runs normally.
      process.stderr.write('Could not record external observation.\n')
    }
  }
  for (const Reporter of [DefaultReporter, DotReporter]) {
    const report = Reporter.prototype.onTestRunEnd
    Reporter.prototype.onTestRunEnd = function (...args) {
      const answer = Reflect.apply(report, this, args)
      observe(args[0], args[1])
      return answer
    }
  }
}

