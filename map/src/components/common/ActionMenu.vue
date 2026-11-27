<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { Ellipsis } from '@lucide/vue'
defineProps<{ label: string }>()
const menu = ref<HTMLDetailsElement>()
function close(focus = false) {
  if (!menu.value) return
  menu.value.open = false
  if (focus) menu.value.querySelector('summary')?.focus()
}
function outside(event: PointerEvent) { if (menu.value?.open && !menu.value.contains(event.target as Node)) close() }
onMounted(() => document.addEventListener('pointerdown', outside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', outside))
</script>

<template>
  <details ref="menu" class="action-menu" @keydown.esc.stop.prevent="close(true)">
    <summary :aria-label="label" title="更多操作"><Ellipsis :size="17" aria-hidden="true" /></summary>
    <div class="action-menu-items" @click="close()"><slot /></div>
  </details>
</template>

<style scoped>
.action-menu { position: relative; display: inline-block; margin: 0; }
summary { display: flex; align-items: center; justify-content: center; width: 32px; height: 32px; border-radius: 6px; color: #475569; cursor: pointer; list-style: none; }
summary::-webkit-details-marker { display: none; }
summary:hover, .action-menu[open] > summary { color: var(--blue); background: #e8efff; }
summary:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.action-menu-items { position: absolute; z-index: 20; top: calc(100% + 4px); right: 0; min-width: 160px; padding: 5px; border: 1px solid #d2ddeb; border-radius: 7px; background: white; box-shadow: 0 8px 24px #23345024; }
.action-menu-items :deep(button), .action-menu-items :deep(a) { display: flex; width: 100%; align-items: center; justify-content: flex-start; gap: 7px; padding: 8px 10px; min-height: 34px; border-radius: 4px; white-space: nowrap; color: #334155; font-size: 12px; }
.action-menu-items :deep(button:hover), .action-menu-items :deep(a:hover) { background: #edf3ff; color: var(--blue); }
.action-menu-items :deep(.danger) { color: #a52b2b; }
</style>
