import { expect, test } from 'vitest'

test('01 fixture passes', () => expect(2).toBe(2))
test('02 fixture fails', () => expect(2).toBe(3))
test('03 fixture runs last', () => expect(3).toBe(3))
test.skip('04 declared skip', () => expect(0).toBe(1))
