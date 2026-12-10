<script setup lang="ts">
import { computed, ref } from 'vue'
import type { DrainageRun, SchemeId, DrainagePayback } from './types'

const props = defineProps<{ run: DrainageRun; selected: SchemeId; docked?: boolean }>()
const emit = defineEmits<{ select: [value: SchemeId]; close: [] }>()
const assessment = computed(() => props.run.assessment!)
const selectedScheme = computed(() => props.run.schemes.find(item => item.id === props.selected)!)
const selected = computed(() => selectedScheme.value.assessment!)
const measure = ref<'net' | 'carbon' | 'internal'>('net')
const format = (value = 0, digits = 1) => value.toLocaleString('zh-CN', { maximumFractionDigits: digits })
const money = (value = 0) => format(value / 10000)
const title = (id: string) => `${id.startsWith('centralized') ? '集中' : '分散'} · ${id.endsWith('_lid') ? '灰绿' : '灰色'}`
const payback = (value: DrainagePayback) => value.status === 'recovered' ? `约 ${format(value.years ?? 0)} 年`
  : value.status === 'no_additional_investment' ? '无新增初始投入' : `${assessment.value.horizon_years} 年内未回收`
const chart = computed(() => {
  const values = assessment.value.comparisons.flatMap(item => item.cashflow.map(row => row.cumulative_npv_cny))
  const minimum = Math.min(0, ...values), maximum = Math.max(0, ...values)
  const span = Math.max(1, maximum - minimum)
  const y = (value: number) => 142 - (value - minimum) / span * 120
  return { minimum, maximum, zero: y(0), curves: assessment.value.comparisons.map(item => ({ id: item.id,
    points: item.cashflow.map(row => `${35 + row.year / assessment.value.horizon_years * 580},${y(row.cumulative_npv_cny)}`).join(' ') })) }
})
const bars = computed(() => {
  const rows = props.run.schemes.map(item => ({ id: item.id, value: measure.value === 'carbon' ? item.assessment!.carbon.total_kgco2e / 1000
    : (measure.value === 'net' ? item.assessment!.net_lifecycle_cost_cny : item.assessment!.internal_lcc_cny) / 10000 }))
  const minimum = Math.min(0, ...rows.map(item => item.value)), maximum = Math.max(0, ...rows.map(item => item.value))
  const span = Math.max(1, maximum - minimum)
  return rows.map(row => ({ ...row, left: (Math.min(0, row.value) - minimum) / span * 100,
    zero: -minimum / span * 100, width: Math.abs(row.value) / span * 100 }))
})
const stageNames: Record<string, string> = { materials: '材料', transport_construction: '运输与施工', operation_maintenance: '运行维护', disposal: '拆除处理' }
const selectedComparison = computed(() => assessment.value.comparisons.find(item => item.scheme_id === props.selected))
</script>

<template>
  <section class="assessment-panel" :class="{ docked }" aria-label="排水全寿命评价">
    <header class="assessment-header"><div><p>四情景 · 同一区域 · {{ assessment.horizon_years }} 年</p><h2>环境、成本与收益</h2></div><button aria-label="收起全寿命评价" @click="emit('close')">返回地图 ×</button></header>
    <p class="assessment-disclosure">按本次情景参数估算费用与入渗收益。环境指标采用碳足迹筛查。</p>
    <div class="assessment-kpis"><div><span>当前方案</span><strong>{{ title(selectedScheme.id) }}</strong></div><div><span>全寿命碳足迹</span><strong>{{ format(selected.carbon.total_kgco2e / 1000) }}<small> t CO₂e</small></strong></div><div><span>年入渗收益（假设）</span><strong>{{ money(selected.benefit.annual_cny) }}<small> 万元/年</small></strong></div></div>

    <div class="assessment-table-scroll"><table class="assessment-matrix"><caption>四情景对比 · 金额为现值（万元），碳足迹为累计排放。选择情景可切换地图。</caption><thead><tr><th>情景</th><th>内部LCC</th><th>碳足迹<br />t CO₂e</th><th>碳外部费</th><th>收益现值</th><th>净综合费用</th></tr></thead><tbody><tr v-for="item in run.schemes" :key="item.id" :class="{ selected: item.id === selectedScheme.id }"><th><button :aria-pressed="item.id === selectedScheme.id" @click="emit('select', item.id)">{{ title(item.id) }}</button></th><td>{{ money(item.assessment!.internal_lcc_cny) }}</td><td>{{ format(item.assessment!.carbon.total_kgco2e / 1000) }}</td><td>{{ money(item.assessment!.external_carbon_npv_cny) }}</td><td>{{ money(item.assessment!.benefit.npv_cny) }}</td><td>{{ money(item.assessment!.net_lifecycle_cost_cny) }}</td></tr></tbody></table></div>
    <p class="assessment-note">按本次计价参数，净综合费用最低的是<strong>{{ title(assessment.ranking[0]!) }}</strong>。</p>

    <details class="assessment-details">
      <summary>费用、指标图与回收期</summary>
      <p class="assessment-note">净综合费用＝内部全寿命费用＋碳外部费用现值−入渗收益现值。灰绿收益以同结构灰色方案为参照，只计已入渗水量。</p>
      <div class="assessment-chart-heading"><h3>方案指标对照</h3><select v-model="measure" aria-label="全寿命对比指标"><option value="net">净综合费用 · 万元</option><option value="carbon">碳足迹 · t CO₂e</option><option value="internal">内部LCC · 万元</option></select></div>
      <div class="assessment-bars"><button v-for="bar in bars" :key="bar.id" @click="emit('select', bar.id)"><span>{{ title(bar.id) }}</span><i><em :style="{ left: `${bar.zero}%` }" /><b :style="{ left: `${bar.left}%`, width: `${bar.width}%`, background: bar.id.endsWith('_lid') ? '#25865b' : '#2563eb' }" /></i><strong>{{ format(bar.value) }}</strong></button></div>

      <h3>灰绿增量折现回收期</h3>
      <p class="assessment-note">灰绿方案与同结构的灰色方案比较。回收期计入增量建设、维护、碳费用和期末拆除，超过评价期显示「未回收」。</p>
      <div class="assessment-paybacks"><article v-for="item in assessment.comparisons" :key="item.id"><span>{{ item.name }}</span><strong>{{ payback(item.payback) }}</strong><small>增量净现值 {{ money(item.incremental_npv_cny) }} 万元</small></article></div>
      <svg class="assessment-cashflow" viewBox="0 0 650 180" role="img" aria-label="灰绿相对灰色的累计增量净现值曲线"><line x1="35" x2="615" :y1="chart.zero" :y2="chart.zero" stroke="#cbd5e1" stroke-dasharray="4 4" /><polyline v-for="curve in chart.curves" :key="curve.id" :points="curve.points" fill="none" :stroke="curve.id === 'centralized' ? '#c26714' : '#2563eb'" stroke-width="2.5" /><text x="35" y="13">累计增量净现值 / 万元</text><text x="35" y="167">0年</text><text x="570" y="167">{{ assessment.horizon_years }}年</text><text x="38" :y="Math.max(24, chart.zero - 5)">0</text><text x="420" y="13" fill="#c26714">集中</text><text x="470" y="13" fill="#2563eb">分散</text><text x="35" y="151">最低 {{ money(chart.minimum) }} · 最高 {{ money(chart.maximum) }}</text></svg>
      <p class="assessment-note">覆盖率、LID 造价和收益相同时，两种结构的累计增量净现值曲线重合。</p>
      <p v-if="selectedComparison" class="assessment-note">当前灰绿方案相对基准新增初始投入 {{ money(selectedComparison.incremental_initial_cny) }} 万元，新增年费用 {{ money(selectedComparison.incremental_annual_cost_cny) }} 万元，年收益 {{ money(selectedComparison.annual_benefit_cny) }} 万元。</p>
    </details>

    <details class="assessment-details"><summary>当前方案：阶段清单与计算依据</summary>
      <div class="assessment-stages"><div v-for="(value, key) in selected.carbon.stages_kgco2e" :key="key"><span>{{ stageNames[key] ?? key }}</span><strong>{{ format(value / 1000) }} t CO₂e</strong></div></div>
      <div class="assessment-table-scroll"><table><thead><tr><th>清单</th><th>数量</th><th>材料因子 kgCO₂e/单位</th><th>年维护因子 kgCO₂e/单位/年</th></tr></thead><tbody><tr v-for="row in selected.carbon.inventory" :key="row.id"><td>{{ row.name }}</td><td>{{ format(row.quantity) }} {{ row.unit }}</td><td>{{ row.factor }}</td><td>{{ row.annual_factor }}</td></tr></tbody></table></div>
      <p>{{ selected.carbon.method }}。材料量代理＝Σ管长×(D/0.3)²；运输施工为材料碳的 {{ format(assessment.options.transport_construction_fraction * 100) }}%，拆除为 {{ format(assessment.options.end_of_life_fraction * 100) }}%。</p>
      <p>入渗计价体积 {{ format(selected.benefit.event_credited_infiltration_m3) }} m³/次 × {{ assessment.options.annual_event_count }} 次/年 × {{ assessment.options.infiltration_value_cny_m3 }} 元/m³。窗口末LID蓄水 {{ format(selected.benefit.excluded_lid_end_storage_m3) }} m³不计收益。碳价 {{ assessment.options.carbon_value_cny_tonne }} 元/t CO₂e，折现率 {{ format(assessment.discount_rate * 100) }}%。</p>
      <p>因子来源与假设：{{ assessment.options.factor_source }}。</p><p>{{ assessment.annualization }}</p><p>{{ assessment.service_life_assumption }}</p><p>{{ assessment.payback_method }}</p>
    </details>
    <details class="assessment-details"><summary>敏感性：成本与收益假设变化</summary><p>{{ assessment.sensitivity_method }}</p><div v-for="comparison in assessment.comparisons" :key="comparison.id"><h4>{{ comparison.name }}</h4><div class="assessment-table-scroll"><table><thead><tr><th>情景</th><th>成本倍数</th><th>收益倍数</th><th>增量净现值/万元</th><th>回收期</th></tr></thead><tbody><tr v-for="item in comparison.sensitivity" :key="item.id"><td>{{ item.name }}</td><td>{{ format(item.cost_multiplier, 2) }}</td><td>{{ format(item.benefit_multiplier, 2) }}</td><td>{{ money(item.npv_cny) }}</td><td>{{ payback(item.payback) }}</td></tr></tbody></table></div></div></details>
    <details class="assessment-details"><summary>与论文的对应关系及当前范围</summary><p><a :href="assessment.reference.doi" target="_blank" rel="noreferrer">2023年指定论文</a> · 已核验 {{ assessment.reference.verified_scope }}。</p><p>借鉴的评价环节：{{ assessment.reference.concepts.join('、') }}。</p><p>尚未复现：{{ assessment.reference.not_reproduced.join('、') }}。</p><p v-for="item in assessment.exclusions" :key="item">{{ item }}</p></details>
  </section>
</template>

<style scoped>
.assessment-panel { position: absolute; z-index: 6; left: 350px; right: 24px; top: 155px; bottom: 205px; overflow-y: auto; padding: 20px; background: var(--surface); border: 1px solid var(--line); border-radius: 8px; color: var(--text); box-shadow: 0 15px 45px #1c35551a; scrollbar-width: thin; }
.assessment-header { display: flex; justify-content: space-between; gap: 12px; align-items: center; }.assessment-header p { font-size: 10px; color: var(--blue); }.assessment-header h2 { font-size: 20px; margin: 4px 0; }.assessment-header button { color: #475569; font-size: 11px; white-space: nowrap; }
.assessment-disclosure { font-size: 11px; line-height: 1.7; color: #475569; padding: 10px; background: #f8faff; border-radius: 6px; margin: 12px 0; }.assessment-kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 15px; }.assessment-kpis span { display: block; font-size: 10px; color: #64748b; }.assessment-kpis strong { display: block; font-size: 19px; margin-top: 6px; color: var(--text); }.assessment-kpis small { font-size: 10px; }
.assessment-table-scroll { max-width: 100%; overflow-x: auto; }table { width: 100%; border-collapse: collapse; font-size: 10px; min-width: 560px; }caption { text-align: left; color: #64748b; padding: 6px 0; }th,td { text-align: right; padding: 10px 7px; border-bottom: 1px solid var(--line); white-space: nowrap; }th:first-child,td:first-child { text-align: left; }thead { color: #64748b; }.selected { background: #edf3ff; }.selected button { color: var(--blue); }th button { color: var(--text); }
.assessment-note { font-size: 10px; line-height: 1.7; color: #64748b; margin: 10px 0; }h3 { font-size: 13px; color: var(--text); margin: 20px 0 10px; }h4 { font-size: 11px; margin: 12px 0 5px; }.assessment-chart-heading { display: flex; align-items: center; justify-content: space-between; gap: 10px; }.assessment-chart-heading select { font-size: 10px; background: var(--surface); color: #475569; padding: 6px; border-radius: 4px; }.assessment-bars { display: grid; gap: 8px; }.assessment-bars button { display: flex; align-items: center; gap: 10px; font-size: 10px; }.assessment-bars span { width: 75px; text-align: left; }.assessment-bars i { flex: 1; height: 9px; background: #e2e8f0; border-radius: 4px; overflow: hidden; }.assessment-bars b { display: block; height: 100%; }.assessment-bars strong { width: 70px; text-align: right; font-weight: 500; }.assessment-paybacks { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }.assessment-paybacks article { display: grid; gap: 7px; padding: 12px; background: #f8faff; border-radius: 7px; }.assessment-paybacks span,.assessment-paybacks small { font-size: 10px; color: #64748b; }.assessment-paybacks strong { font-size: 16px; color: #246343; }.assessment-cashflow { display: block; width: 100%; margin: 12px 0; }.assessment-cashflow text { fill: #64748b; font-size: 10px; }.assessment-details { border-top: 1px solid var(--line); padding: 13px 0; font-size: 10px; line-height: 1.8; color: #475569; }.assessment-details summary { cursor: pointer; color: #475569; }.assessment-details p { margin: 8px 0; overflow-wrap: anywhere; }.assessment-details a { color: var(--blue); }.assessment-stages { display: grid; grid-template-columns: repeat(4,1fr); gap: 8px; margin-top: 10px; }.assessment-stages div { display: grid; gap: 4px; }
@media(max-width:1000px) { .assessment-panel { left: 345px; padding: 14px; }.assessment-kpis strong { font-size: 15px; }.assessment-kpis { grid-template-columns: 1fr; }.assessment-kpis > div { display: flex; align-items: center; justify-content: space-between; }.assessment-kpis strong { margin: 0; } }
@media(max-width:700px) { .assessment-panel { left: 10px; right: 10px; top: 135px; bottom: 180px; }.assessment-header h2 { font-size: 17px; }.assessment-stages { grid-template-columns: 1fr 1fr; }.assessment-paybacks { grid-template-columns: 1fr; } }
.assessment-bars i { position: relative; }.assessment-bars b { position: absolute; top: 0; }.assessment-bars em { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--line); z-index: 1; }
.assessment-panel.docked { position: static; inset: auto; z-index: auto; min-width: 0; overflow: visible; padding: 0; background: transparent; border: 0; border-radius: 0; box-shadow: none; }
.docked .assessment-header { flex-wrap: wrap; }.docked .assessment-header h2 { font-size: 17px; }
.docked .assessment-kpis { grid-template-columns: 1fr; }.docked .assessment-kpis > div { display: flex; justify-content: space-between; align-items: center; gap: 8px; }.docked .assessment-kpis strong { margin: 0; font-size: 15px; }
.docked .assessment-stages { grid-template-columns: repeat(2, minmax(0, 1fr)); }.docked .assessment-paybacks { grid-template-columns: 1fr; }
.docked .assessment-table-scroll { scrollbar-width: thin; }.docked .assessment-chart-heading { flex-wrap: wrap; }
.docked .assessment-header h2 { font-size: 19px; }
.docked .assessment-disclosure, .docked .assessment-note { font-size: 12px; line-height: 1.85; color: #475569; }
.docked table { font-size: 12px; }.docked th, .docked td { padding: 11px 9px; }
.docked .assessment-details { font-size: 12px; line-height: 1.9; color: #475569; }
.docked h3 { font-size: 14px; }.docked h4 { font-size: 13px; }
.docked .assessment-kpis span, .docked .assessment-kpis small { font-size: 11px; }.docked .assessment-kpis strong { font-size: 17px; }
.docked .assessment-bars button, .docked .assessment-chart-heading select { font-size: 12px; }
.docked .assessment-bars span { width: 86px; flex-shrink: 0; }.docked .assessment-bars strong { width: 78px; flex-shrink: 0; }
.docked .assessment-paybacks span, .docked .assessment-paybacks small { font-size: 12px; line-height: 1.7; }

.assessment-cashflow text[fill] { fill: inherit; }
.assessment-cashflow text[fill="#c26714"] { fill: #c26714; }
.assessment-cashflow text[fill="#2563eb"] { fill: #2563eb; }
.assessment-chart-heading select { border: 1px solid var(--line); min-height: 34px; }
.assessment-details a:focus-visible, .assessment-panel button:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.assessment-panel button:hover:not(:disabled) { color: var(--blue); }
.assessment-paybacks article { border: 1px solid var(--line); }
</style>
