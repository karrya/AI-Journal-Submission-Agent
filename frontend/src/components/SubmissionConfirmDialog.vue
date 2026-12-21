<script setup lang="ts">
import axios from 'axios'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  confirmSubmissionWithChallenge,
  downloadSubmissionEvidence,
  type SubmissionConfirmationContext,
  type SubmissionTask,
} from '../api/submissions'

const props = defineProps<{ context: SubmissionConfirmationContext }>()
const emit = defineEmits<{
  confirmed: [task: SubmissionTask]
  cancel: []
}>()

const materialConfirmed = ref(false)
const policyConfirmed = ref(false)
const busy = ref(false)
const errorMessage = ref('')
const evidenceUrl = ref('')
const canConfirm = computed(() => Boolean(
  evidenceUrl.value && materialConfirmed.value && policyConfirmed.value && !busy.value,
))

onMounted(async () => {
  const evidenceId = props.context.evidence_ids[0]
  if (!evidenceId) {
    errorMessage.value = '缺少提交前证据，不能执行最终确认。'
    return
  }
  try {
    const blob = await downloadSubmissionEvidence(props.context.submission_id, evidenceId)
    evidenceUrl.value = URL.createObjectURL(blob)
  } catch {
    errorMessage.value = '无法读取提交前证据，请重新获取确认上下文。'
  }
})

onBeforeUnmount(() => {
  if (evidenceUrl.value) URL.revokeObjectURL(evidenceUrl.value)
})

async function confirm(): Promise<void> {
  if (busy.value || !canConfirm.value) return
  busy.value = true
  errorMessage.value = ''
  try {
    const result = await confirmSubmissionWithChallenge(props.context.submission_id)
    emit('confirmed', result)
  } catch (error) {
    const code = axios.isAxiosError(error)
      ? (error.response?.data as { code?: string } | undefined)?.code
      : undefined
    errorMessage.value = code === 'CONFIRMATION_EXPIRED'
      ? '确认已过期，请重新获取一次性挑战后再次确认。'
      : '无法完成最终投稿确认，请核对当前任务状态后重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section data-test="submission-confirmation" class="stacked-form" aria-label="最终投稿确认">
    <p><strong>只能确认本次投递材料。</strong>确认后 Worker 才会执行一次最终 Submit；结果不明时必须人工核查。</p>
    <dl class="detail-grid">
      <div><dt>稿件标题</dt><dd>{{ context.summary.title || '—' }}</dd></div>
      <div><dt>目标期刊</dt><dd>{{ context.summary.journal_name || context.summary.journal_id || '—' }}</dd></div>
      <div><dt>投稿账号</dt><dd>{{ context.summary.account || '—' }}</dd></div>
      <div><dt>冻结版本</dt><dd>{{ context.summary.manuscript_version_id || '—' }}</dd></div>
      <div><dt>摘要哈希</dt><dd><code>{{ context.summary_hash }}</code></dd></div>
    </dl>
    <h3>冻结作者</h3>
    <ol><li v-for="(author, index) in context.summary.authors || []" :key="index">
      {{ author.display_name }}<span v-if="author.is_corresponding"> · 通讯作者</span>
    </li></ol>
    <h3>冻结文件</h3>
    <ul><li v-for="(file, index) in context.summary.files || []" :key="`${file.purpose}-${index}`">
      {{ file.filename || file.purpose }} · {{ file.purpose }} · <code>{{ file.sha256 }}</code>
    </li></ul>
    <details v-if="context.summary.review_excerpt" data-test="review-readback">
      <summary>查看实际 Review 回读</summary>
      <pre>{{ context.summary.review_excerpt }}</pre>
    </details>
    <h3>声明</h3>
    <p>{{ Object.entries(context.summary.declarations || {}).map(([name, accepted]) => `${name}: ${accepted ? '已同意' : '未同意'}`).join('；') || '—' }}</p>
    <img v-if="evidenceUrl" :src="evidenceUrl" data-test="confirmation-evidence" alt="最终提交前受控页面证据">
    <label class="checkbox-label"><input v-model="materialConfirmed" data-test="material-confirmed" type="checkbox" :disabled="busy">
      我已逐项核对期刊、账号、版本、作者、文件哈希和声明，确认完全一致
    </label>
    <label class="checkbox-label"><input v-model="policyConfirmed" data-test="policy-confirmed" type="checkbox" :disabled="busy">
      我已确认目标期刊政策，并授权本次最终提交
    </label>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <div class="form-actions">
      <button
        class="action-button action-button--create"
        type="button"
        data-test="confirm-final-submission"
        :disabled="!canConfirm"
        @click="confirm"
      >{{ busy ? '正在确认…' : '确认最终投稿' }}</button>
      <button class="action-button action-button--neutral" type="button" :disabled="busy" @click="emit('cancel')">取消</button>
    </div>
  </section>
</template>
