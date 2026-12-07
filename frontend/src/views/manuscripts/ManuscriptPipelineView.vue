<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import {
  cancelManuscriptImport,
  getManuscriptImport,
  getImportReview,
  retryManuscriptImport,
  type ImportJob,
  type ImportReview,
} from '../../api/manuscriptPipeline'
import ImportReviewStep from '../../components/manuscripts/ImportReviewStep.vue'

const props = defineProps<{ jobId: string }>()
const job = ref<ImportJob | null>(null)
const busy = ref(false)
const error = ref('')
const review = ref<ImportReview | null>(null)
const reviewLoading = ref(false)
const reviewDirty = ref(false)
let reviewSequence = 0
let sequence = 0
let timer: ReturnType<typeof setInterval> | undefined

const stage = computed<number>(() => {
  if (job.value?.status === 'AWAITING_REVIEW') return 2
  if (job.value?.status === 'COMPLETED') return 3
  return 1
})

async function loadReview(): Promise<void> {
  const current = ++reviewSequence
  reviewLoading.value = true
  try {
    const result = await getImportReview(props.jobId)
    if (current === reviewSequence) review.value = result
  } catch {
    if (current === reviewSequence) error.value = '无法加载拆分审核内容。'
  } finally {
    if (current === reviewSequence) reviewLoading.value = false
  }
}

function importConfirmed(result: { manuscript_id: string }): void {
  if (job.value) job.value = { ...job.value, status: 'COMPLETED', manuscript_id: result.manuscript_id }
  review.value = null
  reviewDirty.value = false
}

async function refresh(): Promise<void> {
  const current = ++sequence
  busy.value = true
  error.value = ''
  try {
    const result = await getManuscriptImport(props.jobId)
    if (current === sequence) {
      job.value = result
      if (result.status === 'AWAITING_REVIEW') await loadReview()
      else review.value = null
    }
  } catch {
    if (current === sequence) error.value = '无法加载导入任务。'
  } finally {
    if (current === sequence) busy.value = false
  }
}

async function cancel(): Promise<void> {
  if (!job.value || busy.value) return
  busy.value = true
  try {
    job.value = await cancelManuscriptImport(job.value.id)
  } finally {
    busy.value = false
  }
}

async function retry(): Promise<void> {
  if (!job.value || busy.value) return
  busy.value = true
  try {
    job.value = await retryManuscriptImport(job.value.id)
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void refresh()
  timer = setInterval(() => {
    if (job.value && ['PENDING', 'PROCESSING'].includes(job.value.status)) void refresh()
  }, 1000)
})

onUnmounted(() => {
  sequence += 1
  if (timer) clearInterval(timer)
})
</script>

<template>
  <section class="pipeline-page" aria-labelledby="pipeline-title">
    <header class="pipeline-header">
      <div>
        <p class="eyebrow">MANUSCRIPT DOCUMENT PIPELINE</p>
        <h1 id="pipeline-title">稿件文档工作台</h1>
        <p>上传压缩包，审核拆分与元数据，再生成、批准并导出投稿材料。</p>
      </div>
      <button type="button" class="action-button action-button--neutral" :disabled="busy" @click="refresh">刷新状态</button>
    </header>
    <ol class="pipeline-steps" aria-label="稿件处理阶段">
      <li :class="{ active: stage === 1 }">1 · 上传解析</li>
      <li :class="{ active: stage === 2 }">2 · 拆分与元数据</li>
      <li :class="{ active: stage === 3 }">3 · 文档生成</li>
      <li :class="{ active: stage === 4 }">4 · 审核导出</li>
    </ol>
    <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    <section v-if="job" class="pipeline-status" :aria-busy="busy">
      <div class="status-heading">
        <div><strong>{{ job.id }}</strong><span>{{ job.status }} · {{ job.current_step }}</span></div>
        <span>{{ job.progress }}%</span>
      </div>
      <progress max="100" :value="job.progress" :aria-label="`导入进度 ${job.progress}%`" />
      <div class="task-actions">
        <button v-if="job.status === 'FAILED'" type="button" class="action-button action-button--create" :disabled="!job.retryable" @click="retry">重试解析</button>
        <button v-if="!['COMPLETED', 'CANCELLED'].includes(job.status)" type="button" class="action-button action-button--neutral" @click="cancel">取消任务</button>
      </div>
      <section v-if="job.status === 'AWAITING_REVIEW'" data-test="review-ready" class="stage-panel" :data-review-dirty="reviewDirty">
        <ImportReviewStep
          v-if="review"
          :review="review"
          @confirmed="importConfirmed"
          @dirty-change="reviewDirty = $event"
        />
        <p v-else>{{ reviewLoading ? '正在加载拆分审核内容…' : '拆分完成，等待加载审核内容。' }}</p>
      </section>
      <section v-else-if="job.status === 'COMPLETED'" data-test="generation-ready" class="stage-panel">
        <h2>正式稿件已创建</h2>
        <p>稿件 {{ job.manuscript_id }} 的八类文档生成任务已进入处理队列。</p>
      </section>
      <section v-else class="stage-panel" data-test="archive-processing">
        <h2>正在后台安全解析</h2>
        <p>可以离开此页面后返回，任务状态保存在服务端。</p>
      </section>
    </section>
  </section>
</template>

<style scoped>
.pipeline-page { width: min(100%, 1440px); margin: 0 auto; padding: 32px 36px 54px; color: var(--ink); }
.pipeline-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 18px; margin-bottom: 24px; }
.pipeline-header h1 { margin: 0 0 8px; }
.pipeline-header p { margin: 0; color: var(--ink-secondary); }
.eyebrow { color: #526c96 !important; font-size: 11px; font-weight: 700; letter-spacing: .12em; }
.pipeline-steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; padding: 0; list-style: none; }
.pipeline-steps li { padding: 13px; text-align: center; background: var(--surface-soft); border-bottom: 3px solid #d7dee8; border-radius: 7px 7px 0 0; }
.pipeline-steps li.active { color: #285fbd; background: #edf3fc; border-color: #285fbd; font-weight: 700; }
.pipeline-status { padding: 24px; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; }
.status-heading { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.status-heading div { display: grid; gap: 5px; overflow-wrap: anywhere; }
.status-heading span { color: var(--ink-secondary); }
progress { width: 100%; height: 12px; }
.task-actions { display: flex; gap: 10px; margin-top: 16px; }
.stage-panel { margin-top: 22px; padding: 20px; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 9px; }
.form-error { color: #9a2f2f; }
@media(max-width: 760px) { .pipeline-page { padding: 22px 14px; } .pipeline-header { flex-direction: column; } .pipeline-steps { grid-template-columns: 1fr; } }
</style>
