<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { ChevronDown, ChevronUp, CircleAlert, CloudUpload, FileArchive, LoaderCircle, X } from '@lucide/vue'
import { ApiError } from '../../api/api'
import {
  uploadRepresentationPackage,
  type RepresentationPackagePolicy,
  type RepresentationUploadResult,
} from '../../api/urbanRepresentation'

type UploadKind = 'model' | 'dataset'

const props = defineProps<{
  kind: UploadKind
  policy: RepresentationPackagePolicy | null
}>()
const emit = defineEmits<{ uploaded: [result: RepresentationUploadResult] }>()

const open = ref(false)
const name = ref('')
const description = ref('')
const file = ref<File | null>(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const phase = ref<'uploading' | 'validating' | ''>('')
const progress = ref(0)
const input = ref<HTMLInputElement>()
let controller: AbortController | null = null

const title = computed(() => props.kind === 'model' ? '模型注册与上传' : '上传数据包')
const itemLabel = computed(() => props.kind === 'model' ? '模型' : '数据')
const intro = computed(() => props.kind === 'model'
  ? '上传符合平台规范 v1.0 的模型包 ZIP；版本、运行时、任务和输入契约从包内 manifest.json 自动识别。'
  : '上传符合平台规范 v1.0 的数据包 ZIP；行数、特征、标签和空间信息从包内 manifest.json 自动识别。')
const nameLimit = computed(() => props.policy?.name_max_length ?? 80)
const descriptionLimit = computed(() => props.policy?.description_max_length ?? 500)
const accept = computed(() => (props.policy?.accepted_extensions ?? ['.zip']).join(','))
const maxLabel = computed(() => props.policy ? formatBytes(props.policy.archive_max_bytes) : '以上传时服务端校验为准')
const canSubmit = computed(() => !busy.value && Boolean(file.value) && name.value.trim().length > 0)
const primaryLabel = computed(() => {
  if (!busy.value) return '上传并登记'
  if (phase.value === 'validating') return '校验中…'
  return progress.value > 0 ? `上传中… ${progress.value}%` : '上传中…'
})
const secondaryLabel = computed(() => {
  if (!busy.value) return '收起'
  return phase.value === 'uploading' ? '取消上传' : '校验中…'
})
const secondaryDisabled = computed(() => busy.value && phase.value !== 'uploading')

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`
}

function toggle() {
  if (busy.value) return
  open.value = !open.value
  if (open.value) {
    error.value = ''
    notice.value = ''
  }
}

function chooseFile() {
  if (busy.value) return
  input.value?.click()
}

function acceptFile(chosen: File | null) {
  if (busy.value || !chosen) return
  error.value = ''
  notice.value = ''
  if (!chosen.name.toLowerCase().endsWith('.zip')) {
    file.value = null
    if (input.value) input.value.value = ''
    error.value = `仅支持 ${accept.value} 格式的${itemLabel.value}包`
    return
  }
  const limit = props.policy?.archive_max_bytes
  if (limit && chosen.size > limit) {
    file.value = null
    if (input.value) input.value.value = ''
    error.value = `文件超过 ${formatBytes(limit)} 上限，请压缩或拆分后重新上传`
    return
  }
  file.value = chosen
  if (!name.value.trim()) name.value = chosen.name.replace(/\.zip$/i, '').slice(0, nameLimit.value)
}

function onFileChange(event: Event) {
  const chosen = (event.target as HTMLInputElement).files?.[0] ?? null
  acceptFile(chosen)
}

function onDrop(event: DragEvent) {
  acceptFile(event.dataTransfer?.files?.[0] ?? null)
}

function removeFile() {
  if (busy.value) return
  file.value = null
  error.value = ''
  if (input.value) input.value.value = ''
}

function resetForm() {
  name.value = ''
  description.value = ''
  file.value = null
  error.value = ''
  notice.value = ''
  progress.value = 0
  if (input.value) input.value.value = ''
}

function secondaryAction() {
  if (busy.value) {
    if (phase.value === 'uploading') controller?.abort()
    return
  }
  open.value = false
  error.value = ''
  notice.value = ''
}

async function submit() {
  if (busy.value) return
  error.value = ''
  notice.value = ''
  const trimmedName = name.value.trim()
  if (!trimmedName) {
    error.value = `请输入${itemLabel.value}名称`
    return
  }
  if (trimmedName.length > nameLimit.value) {
    error.value = `名称不能超过 ${nameLimit.value} 个字符`
    return
  }
  if (description.value.trim().length > descriptionLimit.value) {
    error.value = `说明不能超过 ${descriptionLimit.value} 个字符`
    return
  }
  if (!file.value) {
    error.value = `请选择${itemLabel.value}包 ZIP`
    return
  }
  if (!file.value.name.toLowerCase().endsWith('.zip')) {
    error.value = `仅支持 ${accept.value} 格式的${itemLabel.value}包`
    return
  }
  if (props.policy && file.value.size > props.policy.archive_max_bytes) {
    error.value = `文件超过 ${formatBytes(props.policy.archive_max_bytes)} 上限`
    return
  }
  busy.value = true
  phase.value = 'uploading'
  progress.value = 0
  controller = new AbortController()
  try {
    const result = await uploadRepresentationPackage(
      props.kind,
      { name: trimmedName, description: description.value, file: file.value },
      {
        signal: controller.signal,
        onProgress: (loaded, total) => {
          progress.value = total ? Math.min(100, Math.round((loaded / total) * 100)) : 0
        },
        onUploaded: () => {
          progress.value = 100
          phase.value = 'validating'
        },
      },
    )
    open.value = false
    resetForm()
    emit('uploaded', result)
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') {
      notice.value = '上传已取消，填写内容已保留，可调整后重新提交。'
    } else if (cause instanceof ApiError) {
      error.value = cause.description || cause.message
    } else {
      error.value = cause instanceof Error ? cause.message : '上传失败，请重试'
    }
  } finally {
    busy.value = false
    phase.value = ''
    controller = null
  }
}

onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <div class="upload-widget">
    <button
      type="button"
      class="upload-toggle"
      :class="{ open }"
      :aria-expanded="open"
      :disabled="busy"
      @click="toggle"
    >
      <span class="toggle-title"><CloudUpload :size="15" />{{ title }}</span>
      <ChevronUp v-if="open" :size="15" />
      <ChevronDown v-else :size="15" />
    </button>

    <div v-if="open" class="upload-card">
      <p class="upload-intro">{{ intro }}</p>

      <label class="field" :for="`${kind}-name`">
        <span class="field-head">{{ itemLabel }}名称 <em>必填</em></span>
        <input
          :id="`${kind}-name`"
          v-model="name"
          type="text"
          autocomplete="off"
          :maxlength="nameLimit"
          :disabled="busy"
          placeholder="用于列表展示的名称"
        />
      </label>

      <label class="field" :for="`${kind}-description`">
        <span class="field-head">说明 <em>选填</em><small>{{ description.length }}/{{ descriptionLimit }}</small></span>
        <textarea
          :id="`${kind}-description`"
          v-model="description"
          rows="2"
          :maxlength="descriptionLimit"
          :disabled="busy"
          placeholder="用途、版本说明或注意事项"
        ></textarea>
      </label>

      <div class="field">
        <span class="field-head">{{ itemLabel }} ZIP <em>必填</em></span>
        <input
          ref="input"
          class="file-input"
          type="file"
          :accept="accept"
          tabindex="-1"
          :disabled="busy"
          @change="onFileChange"
        />
        <button
          v-if="!file"
          type="button"
          class="upload-drop"
          :disabled="busy"
          @dragover.prevent
          @drop.prevent="onDrop"
          @click="chooseFile"
        >
          <CloudUpload :size="20" />
          <span>点击选择或拖拽 ZIP 到此处</span>
          <small>单个 ZIP 最大 {{ maxLabel }}，上传后自动校验</small>
        </button>
        <div v-else class="selected-file">
          <FileArchive :size="18" />
          <div class="file-meta">
            <strong>{{ file.name }}</strong>
            <small>{{ formatBytes(file.size) }}</small>
          </div>
          <button type="button" class="file-remove" :disabled="busy" aria-label="移除已选文件" @click="removeFile">
            <X :size="14" />
          </button>
        </div>
      </div>

      <p class="upload-hint">
        包内根目录需包含 <code>manifest.json</code> 与 <code>checksums.sha256</code>；版本、任务、输入契约等由平台自动识别。
      </p>

      <div v-if="busy" class="upload-progress">
        <div class="progress-copy">
          <LoaderCircle :size="13" class="spin" />
          <span>{{ phase === 'uploading' ? `正在上传… ${progress}%` : '上传完成，正在校验结构、清单与校验和…' }}</span>
        </div>
        <div
          class="progress-track"
          role="progressbar"
          aria-label="上传或校验进度"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-valuenow="phase === 'uploading' ? progress : undefined"
        >
          <span :class="{ indeterminate: phase === 'validating' }" :style="{ width: phase === 'validating' ? '100%' : `${progress}%` }" />
        </div>
      </div>

      <p v-if="error" class="form-error" role="alert"><CircleAlert :size="13" /><span>{{ error }}</span></p>
      <p v-if="notice" class="form-notice" role="status">{{ notice }}</p>

      <div class="upload-actions">
        <button type="button" class="primary-button" :disabled="!canSubmit" @click="submit">{{ primaryLabel }}</button>
        <button type="button" class="secondary-button" :disabled="secondaryDisabled" @click="secondaryAction">{{ secondaryLabel }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.upload-widget { margin-bottom: 10px; }
.upload-toggle { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; min-height: 38px; padding: 8px 10px; color: var(--blue, #2453c0); background: #f7faff; border: 1px dashed #a9bdda; border-radius: 6px; font-size: 12px; font-weight: 600; text-align: left; }
.upload-toggle:hover { background: #edf3ff; border-color: #8ea9d3; }
.upload-toggle.open { border-style: solid; border-color: #b9c9e3; border-radius: 6px 6px 0 0; background: #f2f7ff; }
.upload-toggle:disabled { cursor: wait; opacity: .7; }
.toggle-title { display: inline-flex; align-items: center; gap: 6px; }
.upload-card { padding: 11px; background: #fff; border: 1px solid #d8e3ef; border-top: 0; border-radius: 0 0 6px 6px; }
.upload-intro { margin: 0 0 10px; color: #5c6f82; font-size: 11px; line-height: 1.65; }
.field { display: block; margin-bottom: 10px; }
.field-head { display: flex; align-items: baseline; gap: 5px; margin-bottom: 5px; color: #455d73; font-size: 11px; font-weight: 600; }
.field-head em { color: #2f73b6; font-size: 10px; font-style: normal; font-weight: 500; }
.field-head small { margin-left: auto; color: #93a2b1; font-size: 10px; font-weight: 400; }
.field input[type="text"], .field textarea { width: 100%; box-sizing: border-box; padding: 7px 8px; color: #2d4358; background: #fbfdff; border: 1px solid #cfdae7; border-radius: 5px; font: inherit; font-size: 12px; line-height: 1.5; outline: none; }
.field input[type="text"] { height: 32px; }
.field textarea { resize: vertical; min-height: 52px; max-height: 140px; }
.field input[type="text"]:focus, .field textarea:focus { border-color: #6f96d6; box-shadow: 0 0 0 2px #e3edff; }
.field input:disabled, .field textarea:disabled { color: #738496; background: #f3f6f9; cursor: wait; }
.upload-drop { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px; width: 100%; min-height: 92px; padding: 10px; color: #476b97; background: #f8fbff; border: 1px dashed #b6c8e0; border-radius: 6px; cursor: pointer; font: inherit; text-align: center; }
.upload-drop:hover:not(:disabled) { background: #eef5ff; border-color: #7da0d2; }
.upload-drop:focus-visible { outline: 2px solid #8fb2e6; outline-offset: 1px; }
.upload-drop:disabled { cursor: wait; opacity: .65; }
.upload-drop span { margin-top: 2px; font-size: 11px; font-weight: 600; }
.upload-drop small { color: #8093a7; font-size: 10px; line-height: 1.5; }
.file-input { position: fixed; top: 0; left: -10000px; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.selected-file { display: flex; align-items: center; gap: 8px; padding: 8px; color: #3e5b78; background: #f8fbff; border: 1px solid #cfdae7; border-radius: 6px; }
.file-meta { display: grid; gap: 2px; min-width: 0; flex: 1; }
.file-meta strong { overflow: hidden; color: #2f455b; font-size: 11px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.file-meta small { color: #8494a4; font-size: 10px; }
.file-remove { display: inline-grid; place-items: center; width: 24px; height: 24px; padding: 0; color: #75889c; background: transparent; border: 0; border-radius: 4px; flex: 0 0 auto; }
.file-remove:hover:not(:disabled) { color: #a33a2b; background: #fdf0ed; }
.upload-hint { margin: 0 0 9px; color: #7a8c9f; font-size: 10px; line-height: 1.6; }
.upload-hint code { padding: 1px 3px; color: #47617c; background: #eef3f8; border-radius: 3px; font-size: 10px; }
.upload-progress { margin: 9px 0; padding: 8px; background: #f6faff; border: 1px solid #dbe7f4; border-radius: 5px; }
.progress-copy { display: flex; align-items: flex-start; gap: 6px; color: #446584; font-size: 11px; line-height: 1.5; }
.progress-copy svg { flex: 0 0 auto; margin-top: 2px; }
.progress-track { height: 5px; margin-top: 7px; overflow: hidden; background: #e1ebf5; border-radius: 99px; }
.progress-track span { display: block; height: 100%; background: linear-gradient(90deg, #3f92b9, #348e83); border-radius: inherit; transition: width .2s ease; }
.progress-track span.indeterminate { width: 100%; background: linear-gradient(90deg, #dceaf6 0%, #4b95bb 45%, #dceaf6 100%); background-size: 200% 100%; animation: progress-sweep 1.2s linear infinite; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@keyframes progress-sweep { from { background-position: 200% 0; } to { background-position: -200% 0; } }
.form-error, .form-notice { display: flex; align-items: flex-start; gap: 6px; margin: 8px 0 0; padding: 7px 8px; border-radius: 5px; font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
.form-error { color: #a23a2b; background: #fff4f1; border: 1px solid #f5cfc6; }
.form-error svg { flex: 0 0 auto; margin-top: 2px; }
.form-notice { color: #2f7767; background: #f1faf6; border: 1px solid #c6e6da; }
.upload-actions { display: flex; gap: 7px; margin-top: 10px; }
.primary-button, .secondary-button { min-height: 32px; padding: 6px 11px; border-radius: 5px; font-size: 12px; font-weight: 500; }
.primary-button { flex: 1; color: #fff; background: #2f8b93; border: 1px solid #23727a; }
.primary-button:hover:not(:disabled) { background: #287d85; }
.primary-button:disabled { cursor: not-allowed; opacity: .55; }
.secondary-button { color: #51677d; background: #f7fafc; border: 1px solid #ccdae8; }
.secondary-button:hover:not(:disabled) { background: #eef4fa; }
.secondary-button:disabled { cursor: wait; opacity: .65; }
@media (prefers-reduced-motion: reduce) {
  .spin, .progress-track span.indeterminate { animation: none; }
  .progress-track span { transition: none; }
}
</style>
