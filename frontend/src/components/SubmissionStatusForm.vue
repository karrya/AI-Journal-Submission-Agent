<script setup lang="ts">
import { reactive, ref } from 'vue'
import type { Submission, SubmissionStatus, SubmissionTransition } from '../api/submissions'
import { displayText, SUBMISSION_STATUS_LABELS } from '../utils/display'

const props = withDefaults(defineProps<{
  submission: Submission
  submitting?: boolean
}>(), {
  submitting: false,
})

const emit = defineEmits<{
  submit: [payload: SubmissionTransition]
  cancel: []
}>()

const form = reactive({
  target: '' as '' | SubmissionStatus,
  note: '',
  submitted_at: '',
  external_manuscript_id: '',
  external_status: '',
})
const errorMessage = ref('')

function nullable(value: string): string | null {
  return value.trim() || null
}

function isoDate(value: string): string | null {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date.toISOString()
}

function submit(): void {
  if (props.submitting) return
  errorMessage.value = ''
  if (!form.target || !props.submission.allowed_transitions.includes(form.target)) {
    errorMessage.value = '请选择可执行的目标状态。'
    return
  }
  if (!form.note.trim()) {
    errorMessage.value = '请填写状态流转备注。'
    return
  }
  const submittedAt = form.target === 'submitted' ? isoDate(form.submitted_at) : null
  if (form.target === 'submitted' && !form.submitted_at) {
    errorMessage.value = '人工登记已投稿时必须提供实际投稿时间。'
    return
  }
  if (form.target === 'submitted' && !submittedAt) {
    errorMessage.value = '实际投稿时间必须是有效日期。'
    return
  }

  emit('submit', {
    target: form.target,
    note: form.note.trim(),
    submitted_at: submittedAt,
    external_manuscript_id: nullable(form.external_manuscript_id),
    external_status: nullable(form.external_status),
  })
}
</script>

<template>
  <form class="stacked-form" data-test="submission-status-form" novalidate @submit.prevent="submit">
    <p>当前状态：{{ displayText(SUBMISSION_STATUS_LABELS, submission.status) }}</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <label>目标状态
      <select v-model="form.target" data-test="transition-target" required :disabled="submitting">
        <option value="" disabled>请选择目标状态</option>
        <option v-for="target in submission.allowed_transitions" :key="target" :value="target">
          {{ displayText(SUBMISSION_STATUS_LABELS, target) }}
        </option>
      </select>
    </label>
    <label v-if="form.target === 'submitted'">实际投稿时间
      <input v-model="form.submitted_at" data-test="transition-submitted-at" type="datetime-local" required :disabled="submitting">
    </label>
    <label>外部稿件编号
      <input v-model="form.external_manuscript_id" data-test="transition-external-id" maxlength="255" :disabled="submitting">
    </label>
    <label>外部状态
      <input v-model="form.external_status" data-test="transition-external-status" maxlength="255" :disabled="submitting">
    </label>
    <label>状态流转备注
      <textarea v-model="form.note" data-test="transition-note" rows="3" required :disabled="submitting" />
    </label>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" data-test="transition-submit" :disabled="submitting">
        保存状态流转
      </button>
      <button class="action-button action-button--neutral" type="button" :disabled="submitting" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
