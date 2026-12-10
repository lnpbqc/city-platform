<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Download, Film, RefreshCw, X } from '@lucide/vue'
import type { VideoProgress } from './videoRenderer'
defineProps<{
  generating: boolean; progress?: VideoProgress; stream: MediaStream | null; error: string
  clip?: { url: string; filename: string; schemeName: string; runId: string }
}>()
const emit = defineEmits<{ close: []; generate: [] }>()
const dialog = ref<HTMLDialogElement>()
onMounted(() => dialog.value?.showModal())
</script>

<template>
  <dialog ref="dialog" class="drainage-video-dialog" aria-labelledby="drainage-video-title" @cancel.prevent="emit('close')">
    <header><div><span class="video-eyebrow">URBAN RAINFALL / SCENARIO FILM</span><h2 id="drainage-video-title"><Film :size="21" />城市雨洪 · 演示视频</h2></div><button aria-label="关闭视频" @click="emit('close')"><X :size="21" /></button></header>
    <div class="video-screen">
      <video v-if="generating && stream" key="preview" :srcObject="stream" autoplay muted playsinline aria-label="正在录制的场景预览" />
      <video v-else-if="clip" :key="clip.url" :src="clip.url" controls playsinline preload="metadata" aria-label="排水动态演示视频" />
      <div v-else class="video-placeholder"><Film :size="42" /><strong>{{ generating ? '正在准备三维场景' : '演示视频尚未生成' }}</strong><span>起雨总览 → 沿街推进 → 雨中水面 → 雨后排水 → 返回总览</span></div>
    </div>
    <div v-if="generating" class="video-generation" role="status" aria-live="polite"><div><strong>{{ progress?.stage ?? '准备视频' }}</strong><span>{{ progress?.preparing ? '准备中' : `${Math.floor(progress?.seconds ?? 0)} / 48 s` }}</span></div><progress :value="progress?.seconds ?? 0" max="48" /><p>正在录制平台场景，约需一分钟。请保持此页可见；关闭可取消。</p></div>
    <p v-if="error" class="video-error" role="alert">{{ error }}</p>
    <footer><div><strong>{{ clip && !generating ? clip.schemeName : '48 秒 · 1280 × 720 · 无声演示' }}</strong><p>{{ clip && !generating ? `运行 ${clip.runId}` : '模拟演示；水面表达节点待排量，非实测淹水范围或水深。' }}</p><p v-if="clip && !generating">模拟演示 · 原计算中的剩余待排水量保留至片尾</p></div><div class="video-actions"><button v-if="generating" @click="emit('close')">取消生成</button><template v-else><button @click="emit('generate')"><RefreshCw :size="15" />{{ clip ? '重新生成' : '生成视频' }}</button><a v-if="clip" :href="clip.url" :download="clip.filename"><Download :size="16" />下载 {{ clip.filename.endsWith('.mp4') ? 'MP4' : 'WebM' }}</a></template></div></footer>
  </dialog>
</template>

<style scoped>
.drainage-video-dialog { width: min(1100px, calc(100vw - 40px)); max-height: calc(100dvh - 32px); padding: 0; overflow: auto; border: 1px solid #497584; border-radius: 14px; background: #081b2a; color: #d8edf4; box-shadow: 0 32px 100px #000a; }
.drainage-video-dialog::backdrop { background: #020b16df; backdrop-filter: blur(8px); }
header { padding: 18px 24px; display: flex; align-items: center; justify-content: space-between; }
h2 { display: flex; align-items: center; gap: 10px; margin: 6px 0 0; font-size: 20px; font-weight: 500; }
.video-eyebrow { color: #66d8c9; font-size: 10px; letter-spacing: 2px; }
button, a { display: inline-flex; align-items: center; justify-content: center; gap: 7px; padding: 9px 13px; border: 1px solid #49758466; border-radius: 7px; background: #163546; color: #cce8ee; font-size: 13px; cursor: pointer; text-decoration: none; }
header button { border: 0; padding: 6px; background: transparent; }
.video-screen { aspect-ratio: 16/9; background: #020c15; display: grid; place-items: center; overflow: hidden; }
video { display: block; width: 100%; height: 100%; object-fit: contain; }
.video-placeholder { display: grid; justify-items: center; gap: 16px; color: #729aa9; text-align: center; padding: 20px; }
.video-placeholder strong { color: #c1dfe9; font-weight: 400; }.video-placeholder span { font-size: 12px; }
.video-generation { padding: 15px 24px 0; font-size: 13px; }.video-generation > div { display: flex; justify-content: space-between; }.video-generation strong { font-weight: 400; color: #96e7d7; }
progress { width: 100%; height: 5px; accent-color: #57dcc0; margin-top: 10px; }
p { color: #8eb0bf; font-size: 11px; margin: 7px 0 0; line-height: 1.6; overflow-wrap: anywhere; }
.video-error { padding: 12px 24px; color: #ffbf9e; }
footer { display: flex; justify-content: space-between; align-items: center; gap: 14px; padding: 18px 24px; }footer strong { font-size: 13px; font-weight: 400; }
.video-actions { display: flex; flex-wrap: wrap; gap: 10px; flex-shrink: 0; }.video-actions a { background: #16594f; color: #c9ffed; border-color: #5cc4a5; }
@media(max-width:650px) { .drainage-video-dialog { width: calc(100vw - 16px); }header, footer { padding: 14px; }h2 { font-size: 16px; }footer { flex-direction: column; align-items: stretch; }.video-generation { padding: 14px 14px 0; } }
</style>
