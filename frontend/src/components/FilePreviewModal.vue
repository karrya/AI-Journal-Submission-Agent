<script setup lang="ts">
import { nextTick, onUnmounted, ref, watch } from 'vue'
import { renderAsync } from 'docx-preview'
import { getSafeRequestId } from '../api/client'
import { downloadFile, type ManuscriptFile } from '../api/files'
import AppModal from './AppModal.vue'

const props = defineProps<{
  modelValue: boolean
  file: ManuscriptFile
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  download: [file: ManuscriptFile]
}>()

type PreviewKind = 'pdf' | 'docx' | 'image' | 'text' | 'unsupported'

const loading = ref(false)
const error = ref('')
const objectUrl = ref('')
const textContent = ref('')
const previewKind = ref<PreviewKind>('unsupported')
const docxContainer = ref<HTMLElement | null>(null)
let loadVersion = 0

function kindFor(file: ManuscriptFile): PreviewKind {
  const extension = file.extension.toLowerCase()
  if (extension === '.pdf' || file.mime_type === 'application/pdf') return 'pdf'
  if (extension === '.docx') return 'docx'
  if (['.png', '.jpg', '.jpeg'].includes(extension)) return 'image'
  if (['.txt', '.tex', '.csv'].includes(extension)) return 'text'
  return 'unsupported'
}

function releaseObjectUrl(): void {
  if (!objectUrl.value) return
  URL.revokeObjectURL(objectUrl.value)
  objectUrl.value = ''
}

function clearPreview(): void {
  loadVersion += 1
  releaseObjectUrl()
  textContent.value = ''
  error.value = ''
  loading.value = false
  if (docxContainer.value) docxContainer.value.replaceChildren()
}

function readText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error ?? new Error('Unable to read text preview'))
    reader.readAsText(blob)
  })
}

function readArrayBuffer(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      if (reader.result instanceof ArrayBuffer) resolve(reader.result)
      else reject(new Error('Unable to read DOCX preview'))
    }
    reader.onerror = () => reject(reader.error ?? new Error('Unable to read DOCX preview'))
    reader.readAsArrayBuffer(blob)
  })
}

async function loadPreview(): Promise<void> {
  clearPreview()
  if (!props.modelValue) return
  previewKind.value = kindFor(props.file)
  if (previewKind.value === 'unsupported') return

  const version = loadVersion
  const file = props.file
  loading.value = true
  try {
    const blob = await downloadFile(file.id)
    if (version !== loadVersion || !props.modelValue) return

    if (previewKind.value === 'text') {
      textContent.value = await readText(blob)
    } else if (previewKind.value === 'docx') {
      const data = await readArrayBuffer(blob)
      if (version !== loadVersion || !props.modelValue) return
      loading.value = false
      await nextTick()
      if (!docxContainer.value) throw new Error('DOCX preview container unavailable')
      await renderAsync(data, docxContainer.value, undefined, {
        className: 'docx-preview',
        inWrapper: true,
        breakPages: true,
        ignoreLastRenderedPageBreak: false,
        renderHeaders: true,
        renderFooters: true,
        renderFootnotes: true,
        renderEndnotes: true,
      })
    } else {
      const typedBlob = blob.type === file.mime_type
        ? blob
        : blob.slice(0, blob.size, file.mime_type)
      objectUrl.value = URL.createObjectURL(typedBlob)
    }
    if (version !== loadVersion || !props.modelValue) releaseObjectUrl()
  } catch (caught) {
    if (version !== loadVersion) return
    releaseObjectUrl()
    const requestId = getSafeRequestId(caught)
    error.value = requestId ? `无法预览文件。请求 ID：${requestId}` : '无法预览文件，请稍后重试或下载后查看。'
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

watch(
  () => [props.modelValue, props.file.id] as const,
  () => { void loadPreview() },
  { immediate: true, flush: 'sync' },
)

onUnmounted(() => {
  loadVersion += 1
  releaseObjectUrl()
})
</script>

<template>
  <AppModal
    :model-value="modelValue"
    :title="`预览 ${file.original_filename}`"
    :error="error"
    width="1100px"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="file-preview" aria-live="polite">
      <p v-if="loading" class="file-preview__status">正在加载预览…</p>
      <template v-else-if="!error">
        <iframe
          v-if="previewKind === 'pdf' && objectUrl"
          class="file-preview__pdf"
          data-test="file-preview-pdf"
          :src="objectUrl"
          :title="`${file.original_filename} PDF 预览`"
        />
        <div
          v-else-if="previewKind === 'docx'"
          class="file-preview__document"
        >
          <div ref="docxContainer" data-test="file-preview-docx" />
        </div>
        <div v-else-if="previewKind === 'image' && objectUrl" class="file-preview__image-wrap">
          <img class="file-preview__image" data-test="file-preview-image" :src="objectUrl" :alt="file.original_filename">
        </div>
        <pre v-else-if="previewKind === 'text'" class="file-preview__text" data-test="file-preview-text">{{ textContent }}</pre>
        <div v-else-if="previewKind === 'unsupported'" class="file-preview__unsupported">
          <p>暂不支持在线预览。为保持原格式，请下载后使用对应应用查看。</p>
          <button
            class="action-button action-button--download"
            data-test="preview-download"
            type="button"
            @click="emit('download', file)"
          >下载原文件</button>
        </div>
      </template>
    </div>
  </AppModal>
</template>

<style scoped>
.file-preview { min-height: 240px; }
.file-preview__status, .file-preview__unsupported { color: var(--ink-secondary); text-align: center; }
.file-preview__pdf { display: block; width: 100%; height: min(72vh, 900px); border: 0; background: #fff; }
.file-preview__document { max-height: 72vh; padding: 18px; overflow: auto; background: #e8ebef; }
.file-preview__document :deep(.docx-preview-wrapper) { padding: 0; background: transparent; }
.file-preview__document :deep(.docx-preview-wrapper > section.docx-preview) { margin: 0 auto 18px; box-shadow: 0 2px 10px rgb(30 41 59 / 16%); }
.file-preview__image-wrap { max-height: 72vh; overflow: auto; text-align: center; }
.file-preview__image { display: block; max-width: 100%; height: auto; margin: 0 auto; }
.file-preview__text { max-height: 72vh; margin: 0; padding: 18px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--ink-primary); background: #fff; border: 1px solid var(--line); border-radius: 6px; font: 14px/1.6 ui-monospace, SFMono-Regular, Consolas, monospace; tab-size: 4; }
</style>
