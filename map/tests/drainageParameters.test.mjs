import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ApiError } from '../src/api/api.ts'
import { validateDrainageParameters, drainageParameterError, revealDrainageParameter, clearDrainageParameter } from '../src/drainage/parameterValidation.ts'

function field(name, value, min = '10', max = '300', label = '') {
  const attrs = { type: 'number', min, max }
  return { name, value: String(value), disabled: false, tagName: 'INPUT',
    closest: () => ({ childNodes: [{ nodeType: 3, textContent: label }] }),
    getAttribute: key => attrs[key] ?? null, hasAttribute: key => key in attrs,
    setAttribute: (key, value) => { attrs[key] = value }, removeAttribute: key => { delete attrs[key] },
  }
}
const root = (...fields) => ({ querySelectorAll: () => fields })
const design = value => field('planning_options.design_rain_mm_h', value)

test('design rain beyond 300 identifies the separate field and never changes either rainfall value', () => {
  const a = design(350), b = field('peak_rain_mm_h', 200, '0', '200')
  const issue = validateDrainageParameters(root(a, b))
  assert.equal(issue.field, a)
  assert.match(issue.message, /设计雨强（mm\/h）当前为 350，允许范围为 10–300/)
  assert.match(issue.message, /峰值雨强用于模拟降雨/)
  assert.equal(a.value, '350')
  assert.equal(b.value, '200')
})

test('both design boundaries and peak 200 are allowed, default fractional slope is valid', () => {
  for (const value of [10, 100, 200, 300]) {
    assert.equal(validateDrainageParameters(root(design(value), field('peak_rain_mm_h', 200, '0', '200'),
      field('planning_options.assumed_slope', .003, '.0001', '.1'))), undefined)
  }
  for (const value of ['', 'NaN', 'Infinity']) assert.match(validateDrainageParameters(root(design(value))).message, /有效数值/)
  assert.match(validateDrainageParameters(root(design(9))).message, /10–300/)
  assert.match(validateDrainageParameters(root(field('planning_options.distributed_outlet_count', 3.5, '2', '12', '分散式排口数'))).message, /整数/)
})

test('server nested validation keeps its field, actual value and trace even with the sidebar closed', () => {
  const cause = new ApiError('Input should be less than or equal to 300', 422,
    [{ loc: ['body', 'planning_options', 'design_rain_mm_h'], type: 'less_than_equal', input: 350, ctx: { le: 300 } }],
    'VALIDATION_ERROR', 'server-trace')
  const issue = drainageParameterError(cause)
  assert.match(issue.message, /设计雨强（mm\/h）当前为 350，应不大于 300/)
  assert.match(issue.message, /server-trace/)
  assert.equal(cause.detail[0].input, 350)
  assert.equal(drainageParameterError(new ApiError('网络中断', 0, null, 'NETWORK_ERROR')).message, '网络中断')
})

test('invalid controls inside details are revealed and focused; editing clears the highlight', () => {
  const details = { tagName: 'DETAILS', open: false }, a = design(350)
  a.parentElement = { tagName: 'LABEL', parentElement: details }
  let focused = false, scrolled = false
  a.scrollIntoView = () => { scrolled = true }
  a.focus = () => { focused = true }
  revealDrainageParameter(a)
  assert.equal(details.open, true)
  assert.ok(focused && scrolled)
  assert.equal(a.getAttribute('aria-invalid'), 'true')
  clearDrainageParameter({ target: a })
  assert.equal(a.getAttribute('aria-invalid'), null)
})

test('all numeric parameter controls have backend field names for nested error localization', () => {
  const source = readFileSync(new URL('../src/views/DrainageWorkspace.vue', import.meta.url), 'utf8')
  for (const input of source.match(/<input\b[^>]*type="number"[^>]*>/g)) assert.match(input, /(?:\s|:)name=/)
})
