<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { createManuscriptImport, type ImportJob } from '../../api/manuscriptPipeline'

const props = defineProps<{
  owners: Array<{ id: string; display_name: string }>
  manuscriptId?: string
  fixedOwnerId?: string
}>()
const emit = defineEmits<{ uploaded: [job: ImportJob] }>()
const archive = ref<File | null>(null)
const ownerChoice = ref(props.fixedOwnerId ?? '')
const uploading = ref(false)
const percent = ref(0)
const error = ref('')
let attemptKey = ''

const selectedOwner = computed({
  get: () => props.fixedOwnerId ?? ownerChoice.value,
  set: (value: string) => { ownerChoice.value = value; attemptKey = '' },
})

watch(() => props.fixedOwnerId, (value) => {
  if (value) ownerChoice.value = value
})

function chooseArchive(event: Event): void {
  archive.value = (event.target as HTMLInputElement).files?.[0] ?? null
  attemptKey = ''
}

function newAttemptKey(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID()
  return `manuscript-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

async function submitArchive(): Promise<void> {
  if (uploading.value) return
  error.value = ''
  if (!archive.value || !selectedOwner.value) {
    error.value = '请选择压缩包和所有者作者。'
    return
  }
  uploading.value = true
  percent.value = 0
  try {
    attemptKey ||= newAttemptKey()
    const job = await createManuscriptImport({
      archive: archive.value,
      ownerAuthorId: selectedOwner.value,
      manuscriptId: props.manuscriptId,
      idempotencyKey: attemptKey,
      onUploadProgress: (event) => {
        if (event.total) percent.value = Math.round(event.loaded * 100 / event.total)
      },
    })
    emit('uploaded', job)
  } catch {
    error.value = '无法上传压缩包，请检查格式、权限和网络后重试。'
  } finally {
    uploading.value = false
  }
}
</script>

<template>
  <form class="archive-form" @submit.prevent="submitArchive">
    <label>压缩包
      <input
        data-test="archive-file"
        type="file"
        accept=".zip,.rar,.7z,.tar.gz"
        :disabled="uploading"
        @change="chooseArchive"
      >
    </label>
    <p>支持 ZIP、RAR、7z、tar.gz。解析结果先隔离审核，不直接覆盖正式稿件。</p>
    <label>所有者作者
      <select v-model="selectedOwner" data-test="archive-owner" :disabled="uploading || Boolean(fixedOwnerId)">
        <option value="">请选择所有者</option>
        <option v-for="item in owners" :key="item.id" :value="item.id">{{ item.display_name }}</option>
      </select>
    </label>
    <progress v-if="uploading" data-test="archive-upload-progress" max="100" :value="percent" />
    <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    <button class="action-button action-button--create" data-test="start-archive-import" type="submit" :disabled="uploading">
      {{ uploading ? '正在上传…' : '开始解析' }}
    </button>
  </form>
</template>

<style scoped>
.archive-form { display: grid; gap: 16px; }
.archive-form label { display: grid; gap: 7px; font-weight: 600; }
.archive-form p { margin: 0; color: var(--ink-secondary); line-height: 1.6; }
.archive-form input, .archive-form select { min-height: 42px; padding: 8px; background: #fff; border: 1px solid #bdc8d8; border-radius: 7px; }
.form-error { color: #9a2f2f; }
</style>
