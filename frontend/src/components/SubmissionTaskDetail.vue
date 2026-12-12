<script setup lang="ts">
import axios from 'axios'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  cancelSubmission,
  getLatestSubmissionTask,
  getSubmission,
  listSubmissionEvidence,
  listSubmissionHistory,
  downloadSubmissionEvidence,
  resumeSubmission,
  retrySubmission,
  type Submission,
  type SubmissionEvidence,
  type SubmissionHistory,
  type SubmissionTask,
} from '../api/submissions'
import { displayText, SUBMISSION_STATUS_LABELS } from '../utils/display'

const props = withDefaults(defineProps<{
  submission: Submission
  pollInterval?: number
}>(), {
  pollInterval: 2000,
})

const emit = defineEmits<{
  confirm: [submission: Submission]
  reconcile: [submission: Submission]
  refresh: []
  refreshed: [submission: Submission]
}>()

const business = ref(props.submission)
const task = ref<SubmissionTask | null>(null)
const history = ref<SubmissionHistory[]>([])
const evidence = ref<SubmissionEvidence[]>([])
const errorMessage = ref('')
const actionBusy = ref(false)
const objectUrls = ref<Record<string, string>>({})
let timer: ReturnType<typeof setTimeout> | null = null
let loadSequence = 0
let unmounted = false

const active = computed(() => task.value?.task_status === 'PENDING' || task.value?.task_status === 'PROCESSING')
const snapshotTitle = computed(() => {
  const title = task.value?.metadata_snapshot.title
  return typeof title === 'string' ? title : '—'
})

function clearTimer(): void {
  if (timer !== null) clearTimeout(timer)
  timer = null
}

function schedule(): void {
  clearTimer()
  if (unmounted || !active.value) return
  timer = setTimeout(() => void load(), props.pollInterval)
}

async function latestTaskOrNull(): Promise<SubmissionTask | null> {
  try {
    return await getLatestSubmissionTask(props.submission.id)
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.status === 404) return null
    throw error
  }
}

async function load(): Promise<void> {
  const sequence = ++loadSequence
  clearTimer()
  errorMessage.value = ''
  try {
    const [nextTask, nextHistory, nextEvidence, nextSubmission] = await Promise.all([
      latestTaskOrNull(),
      listSubmissionHistory(props.submission.id),
      listSubmissionEvidence(props.submission.id),
      getSubmission(props.submission.id),
    ])
    if (sequence !== loadSequence || unmounted) return
    task.value = nextTask
    history.value = nextHistory
    evidence.value = nextEvidence
    business.value = nextSubmission
    emit('refreshed', nextSubmission)
  } catch {
    if (sequence === loadSequence) errorMessage.value = '无法刷新投稿任务、历史或证据。'
  } finally {
    if (sequence === loadSequence) schedule()
  }
}

async function loadEvidence(item: SubmissionEvidence): Promise<void> {
  errorMessage.value = ''
  try {
    const blob = await downloadSubmissionEvidence(props.submission.id, item.id)
    const previous = objectUrls.value[item.id]
    if (previous) URL.revokeObjectURL(previous)
    objectUrls.value[item.id] = URL.createObjectURL(blob)
  } catch {
    errorMessage.value = '无法读取证据，请检查授权或证据完整性。'
  }
}

async function action(kind: 'cancel' | 'retry' | 'resume'): Promise<void> {
  if (actionBusy.value || business.value.status === 'submission_unknown') return
  actionBusy.value = true
  errorMessage.value = ''
  try {
    if (kind === 'cancel') task.value = await cancelSubmission(props.submission.id)
    if (kind === 'retry') task.value = await retrySubmission(props.submission.id)
    if (kind === 'resume') task.value = await resumeSubmission(props.submission.id)
    emit('refresh')
    await load()
  } catch {
    errorMessage.value = '无法执行投稿任务操作，请刷新后核对状态。'
  } finally {
    actionBusy.value = false
  }
}

watch(() => props.submission, (value) => { business.value = value })
watch(() => props.submission.id, () => {
  task.value = null
  history.value = []
  evidence.value = []
  void load()
})

onMounted(() => { void load() })
onBeforeUnmount(() => {
  unmounted = true
  loadSequence += 1
  clearTimer()
  for (const url of Object.values(objectUrls.value)) URL.revokeObjectURL(url)
})
</script>

<template>
  <section data-test="submission-task-detail" class="stacked-form" aria-label="投稿自动化任务">
    <dl class="detail-grid">
      <div><dt>投稿业务状态</dt><dd>{{ displayText(SUBMISSION_STATUS_LABELS, business.status) }}</dd></div>
      <div><dt>Worker 状态</dt><dd>{{ task?.task_status || '尚未创建自动化任务' }}</dd></div>
      <div><dt>当前步骤</dt><dd>{{ task?.current_step || '—' }}</dd></div>
      <div><dt>冻结版本</dt><dd>{{ task?.manuscript_version_id || '—' }}</dd></div>
      <div><dt>冻结标题</dt><dd>{{ snapshotTitle }}</dd></div>
      <div><dt>材料摘要</dt><dd><code>{{ task?.payload_hash || '—' }}</code></dd></div>
    </dl>
    <p v-if="task?.current_step?.includes('HANDOFF') || task?.task_status === 'NEEDS_MANUAL_ACTION'">
      请在 Worker 主机完成浏览器人工接管；远程网页不会打开或保存本地浏览器会话。
    </p>
    <div class="form-actions">
      <button v-if="task?.task_status === 'NEEDS_SUBMISSION_CONFIRMATION' || business.status === 'awaiting_confirmation'" class="action-button action-button--create" type="button" data-test="confirm-submission" @click="emit('confirm', business)">核对并最终确认</button>
      <button v-if="business.status === 'submission_unknown'" class="action-button action-button--create" type="button" data-test="reconcile-submission" @click="emit('reconcile', business)">人工核查结果</button>
      <button v-if="task?.task_status === 'FAILED' && task.retryable && business.status !== 'submission_unknown'" class="action-button action-button--edit" type="button" data-test="retry-submission" :disabled="actionBusy" @click="action('retry')">重试原快照</button>
      <button v-if="task?.task_status === 'NEEDS_MANUAL_ACTION'" class="action-button action-button--edit" type="button" data-test="resume-submission" :disabled="actionBusy" @click="action('resume')">本地处理后恢复</button>
      <button v-if="task && !['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(task.task_status)" class="action-button action-button--neutral" type="button" data-test="cancel-submission" :disabled="actionBusy" @click="action('cancel')">取消任务</button>
    </div>

    <template v-if="task">
      <h3>冻结作者</h3>
      <ol><li v-for="(author, index) in task.authors_snapshot" :key="index">{{ author.display_name }}</li></ol>
      <h3>冻结文件与哈希</h3>
      <ul><li v-for="file in task.files || []" :key="file.purpose">
        {{ file.purpose }} · {{ file.original_filename }} · <code>{{ file.sha256 }}</code>
      </li></ul>
      <h3>声明</h3>
      <p>{{ Object.entries(task.declarations).map(([name, accepted]) => `${name}: ${accepted ? '已同意' : '未同意'}`).join('；') }}</p>
    </template>

    <h3>状态历史</h3>
    <p v-if="history.length === 0">暂无状态历史。</p>
    <ol v-else><li v-for="item in history" :key="item.id">
      {{ item.from_status || '—' }} → {{ item.to_status }} · {{ item.source }} · {{ item.note }}
    </li></ol>
    <h3>受控证据</h3>
    <p v-if="evidence.length === 0">暂无证据。</p>
    <ul v-else><li v-for="item in evidence" :key="item.id">
      {{ item.kind }} · {{ item.content_type }} · <code>{{ item.sha256 }}</code>
      <button class="action-button action-button--compact action-button--download" type="button" :data-test="`load-evidence-${item.id}`" @click="loadEvidence(item)">读取证据</button>
      <img v-if="objectUrls[item.id] && item.content_type === 'image/png'" :src="objectUrls[item.id]" alt="投稿受控证据">
      <a v-else-if="objectUrls[item.id]" :href="objectUrls[item.id]" :download="`${item.kind}`">下载证据</a>
    </li></ul>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
  </section>
</template>
