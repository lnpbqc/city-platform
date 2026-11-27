<script setup lang="ts">
import { computed } from 'vue'
import { LoaderCircle, X } from '@lucide/vue'
import UiTooltip from '../components/common/UiTooltip.vue'
const props = defineProps<{ progress: { stage: string; done: number | null; total: number | null } }>()
const emit = defineEmits<{ cancel: [] }>()
const percent = computed(() => props.progress.done != null && props.progress.total && props.progress.total > 0
  ? Math.min(100, Math.round(props.progress.done / props.progress.total * 1000) / 10) : null)
const description = computed(() => percent.value == null ? `${props.progress.stage}，暂无可计量进度`
  : `${percent.value}% · ${props.progress.done}/${props.progress.total} 张瓦片`)
</script>

<template>
  <aside class="preparation-progress" aria-label="影像准备进度">
    <header><UiTooltip :text="description"><button class="preparation-label" :aria-label="`${progress.stage}，${description}`"><LoaderCircle :size="15" class="spin" />{{ progress.stage }}</button></UiTooltip><button class="cancel-preparation" aria-label="取消准备影像" title="取消准备影像" @click="emit('cancel')"><X :size="16" /></button></header>
    <div class="progress-track" :class="{ indeterminate: percent == null }" role="progressbar" :aria-label="progress.stage" :aria-valuenow="percent ?? undefined" :aria-valuemin="percent == null ? undefined : 0" :aria-valuemax="percent == null ? undefined : 100"><span :style="{ width: percent == null ? '35%' : `${percent}%` }" /></div>
  </aside>
</template>

<style scoped>
.preparation-progress { position: absolute; z-index: 5; top: 16px; right: 16px; width: 260px; max-width: calc(100% - 32px); padding: 10px 12px 13px; border: 1px solid #cfdaea; border-radius: 8px; background: white; color: #213047; box-shadow: 0 5px 18px #23345024; }
header { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.preparation-label, .cancel-preparation { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 30px; padding: 3px; font-size: 12px; }
.cancel-preparation { width: 28px; border-radius: 5px; }
.cancel-preparation:hover { background: #edf3ff; color: var(--blue); }
.progress-track { height: 5px; border-radius: 4px; overflow: hidden; background: #e3e9f2; }
.progress-track span { display: block; height: 100%; background: var(--blue); transition: width .15s; }
.indeterminate span { animation: preparation-wait 1.2s ease-in-out infinite alternate; }
@keyframes preparation-wait { from { transform: translateX(-20%); } to { transform: translateX(230%); } }
@media(prefers-reduced-motion: reduce) { .indeterminate span { animation: none; } .progress-track span { transition: none; } }
</style>
