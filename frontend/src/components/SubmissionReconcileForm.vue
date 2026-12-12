<script setup lang="ts">
import { ref, watch } from 'vue'
import {
  reconcileSubmission,
  uploadSubmissionEvidence,
  type Submission,
} from '../api/submissions'

const props = defineProps<{ submission: Submission }>()
const emit = defineEmits<{
  reconciled: [submission: Submission]
  cancel: []
}>()

const outcome = ref<'submitted' | 'not_submitted'>('submitted')
const externalId = ref('')
const note = ref('')
const evidenceFile = ref<File | null>(null)
const busy = ref(false)
const errorMessage = ref('')

watch(outcome, (value) => {
  if (value === 'not_submitted') externalId.value = ''
})

function selectFile(event: Event): void {
  const file = (event.target as HTMLInputElement).files?.[0] ?? null
  if (file && !['image/png', 'application/json', 'text/plain'].includes(file.type)) {
    evidenceFile.value = null
    errorMessage.value = '证据仅支持 PNG、JSON 或 UTF-8 文本。'
    return
  }
  errorMessage.value = ''
  evidenceFile.value = file
}

async function submit(): Promise<void> {
  if (busy.value) return
  errorMessage.value = ''
  if (!note.value.trim() || (outcome.value === 'submitted' && !externalId.value.trim())) {
    errorMessage.value = outcome.value === 'submitted'
      ? '确认已提交时必须填写外部稿件编号和核查说明。'
      : '请填写核查说明。'
    return
  }
  busy.value = true
  try {
    const evidenceIds: string[] = []
    if (evidenceFile.value) {
      const saved = await uploadSubmissionEvidence(props.submission.id, evidenceFile.value)
      evidenceIds.push(saved.id)
    }
    const result = await reconcileSubmission(props.submission.id, {
      outcome: outcome.value,
      note: note.value.trim(),
      ...(outcome.value === 'submitted' ? { external_manuscript_id: externalId.value.trim() } : {}),
      evidence_ids: evidenceIds,
    })
    emit('reconciled', result)
  } catch {
    errorMessage.value = '无法保存人工核查结果，请核对证据和任务状态后重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form data-test="reconcile-form" class="stacked-form" novalidate @submit.prevent="submit">
    <p>仅在期刊网站核实实际结果后登记。普通重试不能代替人工核查。</p>
    <label>核查结果
      <select v-model="outcome" data-test="reconcile-outcome" :disabled="busy">
        <option value="submitted">确认已提交</option>
        <option value="not_submitted">确认未提交</option>
      </select>
    </label>
    <label v-if="outcome === 'submitted'">外部稿件编号
      <input v-model="externalId" data-test="reconcile-external-id" maxlength="255" :disabled="busy">
    </label>
    <label>核查说明
      <textarea v-model="note" data-test="reconcile-note" rows="4" maxlength="2000" :disabled="busy" />
    </label>
    <label>可选证据（PNG／JSON／TXT）
      <input data-test="reconcile-evidence" type="file" accept=".png,.json,.txt,image/png,application/json,text/plain" :disabled="busy" @change="selectFile">
    </label>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" data-test="reconcile-submit" :disabled="busy">
        {{ busy ? '正在保存核查…' : '保存人工核查结果' }}
      </button>
      <button class="action-button action-button--neutral" type="button" :disabled="busy" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
