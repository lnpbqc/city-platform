<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { LoaderCircle, RefreshCw } from '@lucide/vue'
import { getOemOperations, retryOemOperation } from './api'
import type { OemOperation } from './types'
const props = defineProps<{ active: boolean }>()
const emit = defineEmits<{ changed: [operations: OemOperation[]] }>()
const records = ref<OemOperation[]>([]), error = ref(''), retrying = ref('')
let timer: ReturnType<typeof setInterval> | undefined, loading = false, alive = true, fingerprint = ''
async function refresh() {
  if (!props.active || loading) return
  loading = true
  try {
    const result = await getOemOperations()
    if (!alive) return
    const next = result.map(row => `${row.id}:${row.status}:${row.stage}`).join('|')
    records.value = result; error.value = ''
    if (next !== fingerprint) { fingerprint = next; emit('changed', result) }
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '读取管理操作失败' }
  finally { loading = false }
}
async function retry(id: string) {
  retrying.value = id; error.value = ''
  try { await retryOemOperation(id); await refresh() }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '重试失败' }
  finally { retrying.value = '' }
}
function assetName(item: OemOperation, id: string) {
  return [...item.detail.preview.cleanup_assets, ...item.detail.preview.retained_assets].find(asset => asset.id === id)?.name ?? id
}
watch(() => props.active, value => {
  clearInterval(timer)
  if (value) { void refresh(); timer = setInterval(refresh, 2000) }
}, { immediate: true })
onBeforeUnmount(() => { alive = false; clearInterval(timer) })
defineExpose({ refresh })
</script>
<template>
  <section v-if="records.length || error" class="oem-operations" aria-label="任务管理操作">
    <p v-if="error" role="alert">{{ error }}<button @click="refresh">重试读取</button></p>
    <div v-for="item in records" :key="item.id" :class="{ failed: item.status === 'failed' }" :role="item.status === 'failed' ? 'alert' : 'status'">
      <LoaderCircle v-if="item.status !== 'failed'" :size="16" class="spin" /><div><strong>{{ item.detail.preview.name }}</strong> · {{ item.stage }}<small v-if="item.error">{{ item.error }}</small>
        <details v-if="item.status === 'failed' && (item.detail.cleanup_pending.length || item.detail.remote_jobs.length)"><summary>查看待清理项</summary><ul><li v-for="id in item.detail.cleanup_pending" :key="id">本地资产：{{ assetName(item, id) }}</li><li v-for="id in item.detail.remote_jobs" :key="id">远端任务：{{ id }}</li></ul></details>
      </div>
      <button v-if="item.status === 'failed'" :disabled="!!retrying" @click="retry(item.id)"><RefreshCw :size="14" />{{ retrying === item.id ? '重试中…' : '重试处理' }}</button>
    </div>
  </section>
</template>
<style scoped>
.oem-operations { margin: 10px 0; font-size: 13px; }
.oem-operations > div { display: flex; align-items: center; gap: 10px; padding: 12px 16px; color: #1e3a70; background: #edf3ff; border: 1px solid #c3d5ff; border-radius: 6px; margin: 6px 0; }
.oem-operations > .failed { background: #fff4ed; color: #873b17; border-color: #eac4a3; }
small { display: block; margin-top: 4px; }
button { display: inline-flex; align-items: center; gap: 4px; margin-left: auto; min-height: 32px; white-space: nowrap; text-decoration: underline; }
</style>
