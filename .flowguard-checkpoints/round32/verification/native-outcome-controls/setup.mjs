import { appendFileSync } from 'node:fs'

export default () => {
  appendFileSync(process.env.FG32_VITEST_OUTCOMES, '{"type":"global-setup"}\n')
}
