import { appendFileSync } from 'node:fs'
import { relative } from 'node:path'
import { defineConfig } from 'vitest/config'

function observe(type, fields = {}) {
  appendFileSync(process.env.FG32_VITEST_OUTCOMES, JSON.stringify({ type, ...fields }) + '\n')
}

function identity(item) {
  return { path: item.module.relativeModuleId, name: item.fullName }
}

const reporter = {
  onTestRunStart(specifications) {
    observe('start', { files: specifications.map(spec => relative(process.cwd(), spec.moduleId)) })
  },
  onTestCaseReady(item) {
    observe('ready', identity(item))
  },
  onTestCaseResult(item) {
    observe('result', { ...identity(item), state: item.result().state })
  },
  onTestRunEnd(modules, errors, reason) {
    observe('end', {
      reason,
      errors: errors.length,
      modules: modules.map(module => ({
        path: module.relativeModuleId,
        errors: module.errors().length,
        cases: [...module.children.allTests()].map(item => ({ ...identity(item), state: item.result().state })),
      })),
    })
  },
}

export default defineConfig({
  test: { reporters: ['dot', reporter], globalSetup: './setup.mjs', maxWorkers: 1, fileParallelism: false },
})
