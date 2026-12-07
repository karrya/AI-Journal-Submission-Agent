<script setup lang="ts">
import axios from 'axios'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { downloadFile, uploadFile } from '../../api/files'
import { listAuthors, type AuthorResponse } from '../../api/authors'
import { fetchAllPages } from '../../api/pagination'
import { getManuscript, type Manuscript } from '../../api/manuscripts'
import {
  approveDocument as approveDocumentRequest,
  cancelManuscriptImport,
  generateDocuments,
  getDocument,
  getGenerationJob,
  getImportReview,
  getManuscriptImport,
  listDocuments,
  regenerateDocument as regenerateDocumentRequest,
  retryGeneration,
  retryManuscriptImport,
  updateDocument,
  type DocumentRendition,
  type GenerationJob,
  type ImportJob,
  type ImportReview,
  type ManuscriptDocument,
} from '../../api/manuscriptPipeline'
import ImportReviewStep from '../../components/manuscripts/ImportReviewStep.vue'
import DocumentGrid from '../../components/manuscripts/DocumentGrid.vue'
import DocumentEditor from '../../components/manuscripts/DocumentEditor.vue'
import DocumentApprovalPanel from '../../components/manuscripts/DocumentApprovalPanel.vue'

const props = defineProps<{ jobId: string }>()
const job = ref<ImportJob | null>(null)
const review = ref<ImportReview | null>(null)
const reviewLoading = ref(false)
const reviewDirty = ref(false)
const manuscript = ref<Manuscript | null>(null)
const authorOptions = ref<AuthorResponse[]>([])
const documents = ref<ManuscriptDocument[]>([])
const generation = ref<GenerationJob | null>(null)
const selectedId = ref('')
const currentVersionId = ref('')
const busy = ref(false)
const documentBusy = ref(false)
const error = ref('')
let sequence = 0
let reviewSequence = 0
let documentSequence = 0
let generationSequence = 0
let timer: ReturnType<typeof setInterval> | undefined
let initializedKey = ''

const selectedDocument = computed(() => documents.value.find((item) => item.id === selectedId.value) ?? null)
const selectedHistory = computed(() => {
  if (!selectedDocument.value) return []
  return documents.value
    .filter((item) => item.document_type === selectedDocument.value?.document_type)
    .sort((left, right) => left.logical_version - right.logical_version)
})
const latestDocuments = computed(() => {
  const latest = new Map<string, ManuscriptDocument>()
  for (const item of documents.value) {
    const current = latest.get(item.document_type)
    if (!current || item.logical_version > current.logical_version) latest.set(item.document_type, item)
  }
  return [...latest.values()]
})
const stage = computed<number>(() => {
  if (job.value?.status === 'AWAITING_REVIEW') return 2
  if (job.value?.status !== 'COMPLETED') return 1
  if (latestDocuments.value.length === 8 && latestDocuments.value.every((item) => item.status === 'APPROVED')) return 4
  return 3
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

async function loadAuthorOptions(): Promise<void> {
  try {
    const result = await fetchAllPages((page, pageSize) => listAuthors({
      page, page_size: pageSize, sort: 'display_name', order: 'asc',
    }))
    authorOptions.value = result.items
  } catch {
    error.value = '无法加载作者匹配选项。'
  }
}

async function initializeDocuments(): Promise<void> {
  if (!job.value?.manuscript_id) return
  const key = `${job.value.id}:${job.value.manuscript_id}`
  if (initializedKey === key) return
  initializedKey = key
  try {
    manuscript.value = await getManuscript(job.value.manuscript_id)
    currentVersionId.value = manuscript.value.current_version_id ?? ''
    if (!currentVersionId.value) throw new Error('missing current version')
    generationSequence += 1
    generation.value = await generateDocuments(
      job.value.manuscript_id,
      currentVersionId.value,
      `open:${job.value.id}`,
    )
    await loadDocuments()
  } catch {
    initializedKey = ''
    error.value = '无法加载文档工作区。'
  }
}

async function loadDocuments(): Promise<void> {
  if (!currentVersionId.value || !job.value?.manuscript_id) return
  const current = documentSequence
  try {
    const result = await listDocuments(job.value.manuscript_id, currentVersionId.value, true)
    if (current !== documentSequence) return
    documents.value = result
    if (selectedId.value && result.some((item) => item.id === selectedId.value)) return
    const first = latestDocuments.value[0]
    if (!first) {
      selectedId.value = ''
      return
    }
    selectedId.value = first.id
    const detailSequence = ++documentSequence
    try {
      const detail = await getDocument(first.id)
      if (detailSequence !== documentSequence) return
      documents.value = documents.value.map((item) => item.id === detail.id ? detail : item)
    } catch {
      if (detailSequence === documentSequence) error.value = '无法加载文档详情。'
    }
  } catch {
    if (current === documentSequence) error.value = '无法加载文档列表。'
  }
}

function selectDocument(documentId: string): void {
  if (documentId === selectedId.value) return
  documentSequence += 1
  selectedId.value = documentId
  error.value = ''
}

async function importConfirmed(result: {
  manuscript_id: string
  manuscript_version_id: string
  generation_job_id: string
}): Promise<void> {
  if (job.value) job.value = { ...job.value, status: 'COMPLETED', manuscript_id: result.manuscript_id }
  review.value = null
  reviewDirty.value = false
  currentVersionId.value = result.manuscript_version_id
  initializedKey = ''
  await initializeDocuments()
}

async function refresh(): Promise<void> {
  const current = ++sequence
  busy.value = true
  error.value = ''
  try {
    const result = await getManuscriptImport(props.jobId)
    if (current !== sequence) return
    job.value = result
    if (result.status === 'AWAITING_REVIEW') await Promise.all([loadReview(), loadAuthorOptions()])
    else if (result.status === 'COMPLETED') await initializeDocuments()
    else review.value = null
  } catch {
    if (current === sequence) error.value = '无法加载导入任务。'
  } finally {
    if (current === sequence) busy.value = false
  }
}

async function refreshGeneration(): Promise<void> {
  if (!generation.value) return
  const jobId = generation.value.id
  const current = ++generationSequence
  try {
    const result = await getGenerationJob(jobId)
    if (current !== generationSequence || generation.value?.id !== jobId) return
    generation.value = result
    await loadDocuments()
  } catch {
    if (current === generationSequence) error.value = '无法刷新文档生成状态。'
  }
}

async function applyGeneration(result: GenerationJob): Promise<void> {
  generationSequence += 1
  generation.value = result
  if (result.target_document_id) {
    documentSequence += 1
    selectedId.value = result.target_document_id
  }
  await loadDocuments()
}

async function saveDocument(content: Record<string, unknown>): Promise<void> {
  if (!selectedDocument.value || documentBusy.value) return
  documentBusy.value = true
  error.value = ''
  try {
    const result = await updateDocument(selectedDocument.value.id, {
      content,
      expected_version: selectedDocument.value.logical_version,
      expected_content_hash: selectedDocument.value.content_hash,
    })
    documentSequence += 1
    selectedId.value = result.id
    if (result.generation_job_id) generation.value = await getGenerationJob(result.generation_job_id)
    await loadDocuments()
  } catch (requestError) {
    error.value = axios.isAxiosError(requestError) && requestError.response?.status === 409
      ? '文档版本已变化，请刷新后重新编辑。'
      : '无法保存文档修改。'
  } finally {
    documentBusy.value = false
  }
}

async function approveCurrent(): Promise<void> {
  if (!selectedDocument.value || documentBusy.value) return
  documentBusy.value = true
  try {
    const result = await approveDocumentRequest(selectedDocument.value.id, {
      expected_version: selectedDocument.value.logical_version,
      expected_content_hash: selectedDocument.value.content_hash,
    })
    await applyGeneration(result)
  } catch (requestError) {
    error.value = axios.isAxiosError(requestError) && requestError.response?.status === 409
      ? '文档版本或审核条件已变化，请刷新。'
      : '无法批准文档。'
  } finally {
    documentBusy.value = false
  }
}

async function regenerateCurrent(): Promise<void> {
  if (!selectedDocument.value || documentBusy.value) return
  if (!window.confirm('重新生成会创建新逻辑版本，历史版本仍保留。是否继续？')) return
  documentBusy.value = true
  try {
    const result = await regenerateDocumentRequest(selectedDocument.value.id, {
      expected_version: selectedDocument.value.logical_version,
      expected_content_hash: selectedDocument.value.content_hash,
    })
    await applyGeneration(result)
  } catch {
    error.value = '无法重新生成文档。'
  } finally {
    documentBusy.value = false
  }
}

async function replaceMainSource(file: File): Promise<void> {
  if (!job.value?.manuscript_id || !currentVersionId.value || !selectedDocument.value) return
  const uploaded = await uploadFile(job.value.manuscript_id, currentVersionId.value, {
    file,
    fileType: 'main_manuscript',
    displayName: 'Main manuscript revised source',
  })
  await saveDocument({ ...selectedDocument.value.content, source_file_id: uploaded.id })
}

async function download(document: ManuscriptDocument, rendition: DocumentRendition): Promise<void> {
  const blob = await downloadFile(rendition.file_id)
  const url = URL.createObjectURL(blob)
  const anchor = window.document.createElement('a')
  anchor.href = url
  anchor.download = `${document.document_type.toLowerCase()}-v${document.logical_version}.${rendition.format.toLowerCase()}`
  anchor.click()
  URL.revokeObjectURL(url)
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
  if (generation.value?.status === 'FAILED' && generation.value.retryable) {
    generation.value = await retryGeneration(generation.value.id)
    return
  }
  if (!job.value || busy.value) return
  busy.value = true
  try {
    job.value = await retryManuscriptImport(job.value.id)
  } finally {
    busy.value = false
  }
}

watch(() => props.jobId, async (nextId, previousId) => {
  if (nextId === previousId) return
  sequence += 1
  reviewSequence += 1
  documentSequence += 1
  generationSequence += 1
  initializedKey = ''
  job.value = null
  review.value = null
  manuscript.value = null
  documents.value = []
  generation.value = null
  selectedId.value = ''
  currentVersionId.value = ''
  error.value = ''
  reviewDirty.value = false
  await refresh()
})

onMounted(() => {
  void refresh()
  timer = setInterval(() => {
    if (job.value && ['PENDING', 'PROCESSING'].includes(job.value.status)) void refresh()
    if (generation.value && ['PENDING', 'PROCESSING'].includes(generation.value.status)) void refreshGeneration()
  }, 1000)
})

onUnmounted(() => {
  sequence += 1
  reviewSequence += 1
  documentSequence += 1
  generationSequence += 1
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
        <button v-if="job.status === 'FAILED' || generation?.status === 'FAILED'" type="button" class="action-button action-button--create" :disabled="!job.retryable && !generation?.retryable" @click="retry">重试</button>
        <button v-if="!['COMPLETED', 'CANCELLED'].includes(job.status)" type="button" class="action-button action-button--neutral" @click="cancel">取消任务</button>
      </div>
      <section v-if="job.status === 'AWAITING_REVIEW'" data-test="review-ready" class="stage-panel" :data-review-dirty="reviewDirty">
        <ImportReviewStep
          v-if="review"
          :review="review"
          :authors="authorOptions"
          @confirmed="importConfirmed"
          @refresh="loadReview"
          @dirty-change="reviewDirty = $event"
        />
        <p v-else>{{ reviewLoading ? '正在加载拆分审核内容…' : '拆分完成，等待加载审核内容。' }}</p>
      </section>
      <section v-else-if="job.status === 'COMPLETED'" data-test="generation-ready" class="stage-panel">
        <div v-if="generation" class="generation-status">
          <strong>文档生成：{{ generation.status }} · {{ generation.current_step }}</strong>
          <span>{{ generation.progress }}%</span>
          <progress max="100" :value="generation.progress" aria-label="文档生成进度" />
        </div>
        <DocumentGrid
          :documents="documents"
          @select="selectDocument($event.id)"
          @download="download"
          @approve="selectDocument($event.id); approveCurrent()"
          @regenerate="selectDocument($event.id); regenerateCurrent()"
        />
        <section v-if="selectedDocument" class="document-workspace">
          <div class="document-version-bar">
            <label>逻辑版本
              <select data-test="document-version-select" :value="selectedId" @change="selectDocument(($event.target as HTMLSelectElement).value)">
                <option v-for="item in selectedHistory" :key="item.id" :value="item.id">
                  v{{ item.logical_version }} · {{ item.status }}
                </option>
              </select>
            </label>
            <strong data-test="document-version">当前逻辑版本 {{ selectedDocument.logical_version }}</strong>
          </div>
          <div class="document-detail-grid">
            <DocumentEditor
              :key="selectedDocument.id"
              :document="selectedDocument"
              :authors="manuscript?.authors ?? []"
              :busy="documentBusy"
              @save="saveDocument"
              @replace-source="replaceMainSource"
            />
            <DocumentApprovalPanel
              :document="selectedDocument"
              :busy="documentBusy"
              @approve="approveCurrent"
              @regenerate="regenerateCurrent"
            />
          </div>
        </section>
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
.generation-status { display: grid; grid-template-columns: 1fr auto; gap: 8px; margin-bottom: 20px; }
.generation-status progress { grid-column: 1 / -1; }
.document-workspace { margin-top: 24px; padding: 20px; background: #fff; border: 1px solid var(--line); border-radius: 10px; }
.document-version-bar { display: flex; justify-content: space-between; align-items: end; gap: 14px; margin-bottom: 18px; }
.document-version-bar label { display: grid; gap: 6px; font-size: 12px; }
.document-version-bar select { min-height: 38px; padding: 6px; border: 1px solid #bdc8d8; border-radius: 6px; }
.document-detail-grid { display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: 18px; align-items: start; }
.form-error { color: #9a2f2f; }
@media(max-width: 1000px) { .document-detail-grid { grid-template-columns: 1fr; } }
@media(max-width: 760px) { .pipeline-page { padding: 22px 14px; } .pipeline-header, .document-version-bar { flex-direction: column; } .pipeline-steps { grid-template-columns: 1fr; } }
</style>
