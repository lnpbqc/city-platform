import { ApiError } from '../api/api.ts'

type ParameterField = HTMLInputElement | HTMLSelectElement
export interface ParameterIssue { message: string; field?: ParameterField }
const designRain = 'planning_options.design_rain_mm_h'
const labels: Record<string, string> = {
  [designRain]: '设计雨强（mm/h）', peak_rain_mm_h: '峰值雨强（mm/h）',
}
const rainHint = '设计雨强用于选管径；峰值雨强用于模拟降雨，两者可分别设置。'
const integerFields = new Set(['planning_options.distributed_outlet_count', 'comparison_options.distributed_sites_per_component'])
const fields = (root?: HTMLElement) => Array.from(root?.querySelectorAll<ParameterField>('input[name], select[name]') ?? [])

function fieldLabel(field: ParameterField | undefined, path: string) {
  const text = Array.from(field?.closest('label')?.childNodes ?? []).filter(node => node.nodeType === 3)
    .map(node => node.textContent).join('').trim()
  return labels[path] ?? (text || field?.getAttribute('aria-label') || '参数「' + path + '」')
}
function currentValue(value: unknown) {
  return typeof value === 'number' || typeof value === 'string' && value.length <= 50
    ? '当前为 ' + (value === '' ? '空' : value) + '，' : ''
}
function rangeMessage(field: ParameterField) {
  const min = field.getAttribute('min'), max = field.getAttribute('max')
  return min !== null && max !== null ? '允许范围为 ' + min + '–' + max
    : min !== null ? '应不小于 ' + min : max !== null ? '应不大于 ' + max : '请填写有效数值'
}

/** Only validate controls belonging to the active model. Never clamp values.
 * Backend float fields do not use HTML step offsets (e.g. slope min=.0001).
 */
export function validateDrainageParameters(root?: HTMLElement): ParameterIssue | undefined {
  for (const field of fields(root)) {
    if (field.disabled || field.tagName !== 'INPUT' || field.getAttribute('type') !== 'number') continue
    const value = Number(field.value)
    let reason = ''
    if (field.value.trim() === '' || !Number.isFinite(value)) reason = '请填写有效数值'
    else if (field.hasAttribute('min') && value < Number(field.getAttribute('min'))
      || field.hasAttribute('max') && value > Number(field.getAttribute('max'))) reason = rangeMessage(field)
    else if (integerFields.has(field.name) && !Number.isInteger(value)) reason = '请填写整数'
    if (reason) return { field, message: fieldLabel(field, field.name) + currentValue(field.value) + reason + '。' + (field.name === designRain ? rainHint : '') }
  }
}

export function drainageParameterError(cause: unknown, root?: HTMLElement): ParameterIssue {
  if (!(cause instanceof ApiError) || cause.code !== 'VALIDATION_ERROR' || !Array.isArray(cause.detail))
    return { message: cause instanceof Error ? cause.message : '计算失败' }
  let firstField: ParameterField | undefined
  const messages = cause.detail.map(item => {
    const path = Array.isArray(item.loc) ? item.loc.filter((part: unknown) => part !== 'body').join('.') : ''
    const field = fields(root).find(field => field.name === path)
    firstField ??= field
    const bounds: Record<string, string> = { less_than_equal: '应不大于', less_than: '应小于', greater_than_equal: '应不小于', greater_than: '应大于' }
    const bound = item.ctx?.le ?? item.ctx?.lt ?? item.ctx?.ge ?? item.ctx?.gt
    const reason = bounds[item.type] && typeof bound === 'number' ? bounds[item.type] + ' ' + bound
      : ['int_from_float', 'int_parsing', 'int_type'].includes(item.type) ? '请填写整数'
        : ['finite_number', 'float_parsing', 'float_type', 'missing'].includes(item.type) ? '请填写有效数值'
          : item.msg || '参数无效'
    return (path ? fieldLabel(field, path) : '情景参数') + currentValue(item.input) + reason + '。' + (path === designRain ? rainHint : '')
  })
  return { field: firstField, message: messages.join('；') + (cause.traceId ? '（诊断编号：' + cause.traceId + '）' : '') }
}

export function revealDrainageParameter(field?: ParameterField) {
  if (!field) return
  let parent = field.parentElement
  while (parent) {
    if (parent.tagName === 'DETAILS') (parent as HTMLDetailsElement).open = true
    parent = parent.parentElement
  }
  field.setAttribute('aria-invalid', 'true')
  field.scrollIntoView({ block: 'center', behavior: 'smooth' })
  field.focus({ preventScroll: true })
}
export function clearDrainageParameter(event: Event) {
  (event.target as ParameterField | null)?.removeAttribute('aria-invalid')
}
