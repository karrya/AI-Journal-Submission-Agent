<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { RouterLink } from 'vue-router'
import { listAuthors, type AuthorResponse } from '../../api/authors'
import { getSafeRequestId } from '../../api/client'
import { downloadFile, listFiles, type ManuscriptFile } from '../../api/files'
import type { JournalOption } from '../../api/identification'
import { listJournals, type JournalResponse } from '../../api/journals'
import {
  createManuscriptVersion,
  archiveManuscript,
  getManuscript,
  getManuscriptVersion,
  listManuscriptVersions,
  replaceManuscriptAuthors,
  updateManuscript,
  type Manuscript,
  type ManuscriptAuthorsUpdate,
  type ManuscriptVersion,
} from '../../api/manuscripts'
import { fetchAllPages } from '../../api/pagination'
import {
  createSubmission,
  getSubmission,
  getSubmissionConfirmationContext,
  listSubmissions,
  prepareSubmission,
  startUniversalSubmission as startUniversalSubmissionRequest,
  transitionSubmission,
  type Submission,
  type SubmissionConfirmationContext,
  type SubmissionCreate,
  type SubmissionPreparePayload,
  type SubmissionStartPayload,
  type SubmissionTransition,
} from '../../api/submissions'
import {
  createJournalAccount,
  listJournalAccounts,
  revokeJournalAccountSession,
  type JournalAccount,
  type JournalAccountCreate,
} from '../../api/submissionAccounts'
import AuthorshipEditor from '../../components/AuthorshipEditor.vue'
import FileFamilyUpload from '../../components/FileFamilyUpload.vue'
import FilePreviewModal from '../../components/FilePreviewModal.vue'
import SubmissionCreateForm from '../../components/SubmissionCreateForm.vue'
import SubmissionStartForm from '../../components/SubmissionStartForm.vue'
import SubmissionList from '../../components/SubmissionList.vue'
import SubmissionStatusForm from '../../components/SubmissionStatusForm.vue'
import SubmissionPrepareForm from '../../components/SubmissionPrepareForm.vue'
import SubmissionTaskDetail from '../../components/SubmissionTaskDetail.vue'
import SubmissionConfirmDialog from '../../components/SubmissionConfirmDialog.vue'
import SubmissionReconcileForm from '../../components/SubmissionReconcileForm.vue'
import AppModal from '../../components/AppModal.vue'
import ArchiveUploadStep from '../../components/manuscripts/ArchiveUploadStep.vue'
import { useDirtyGuard } from '../../composables/useDirtyGuard'
import { useAuthStore } from '../../stores/auth'
import {
  displayText,
  FILE_INTEGRITY_LABELS,
  FILE_SCAN_LABELS,
  FILE_TYPE_LABELS,
  MANUSCRIPT_LANGUAGE_LABELS,
  MANUSCRIPT_STATUS_LABELS,
} from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const props = defineProps<{ manuscriptId: string }>()
const auth = useAuthStore()
const canManage = computed(() => auth.user?.roles.some(
  (role) => role === 'system_admin' || role === 'submission_operator',
) ?? false)

const manuscript = ref<Manuscript | null>(null)
const canManageSubmissions = computed(() => canManage.value && manuscript.value?.status !== 'archived')
const versions = ref<ManuscriptVersion[]>([])
const currentVersion = ref<ManuscriptVersion | null>(null)
const currentFiles = ref<ManuscriptFile[]>([])
const authorOptions = ref<AuthorResponse[]>([])
const loading = ref(false)
const errorMessage = ref('')
const metadataBusy = ref(false)
const metadataError = ref('')
const authorshipBusy = ref(false)
const authorshipError = ref('')
const authorshipFormKey = ref(0)
const versionBusy = ref(false)
const versionError = ref('')
const versionLabel = ref('')
const versionNote = ref('')
const showMetadata = ref(false)
const metadataModal = ref<InstanceType<typeof AppModal> | null>(null)
const showAuthorship = ref(false)
const showVersion = ref(false)
const versionModal = ref<InstanceType<typeof AppModal> | null>(null)
const showUpload = ref(false)
const showArchive = ref(false)
const archiveJobId = ref('')
const continueArchive = ref<HTMLButtonElement | null>(null)
const archiveOwners = computed(() => {
  if (!manuscript.value) return []
  const owner = manuscript.value.authors.find(
    (author) => author.author_id === manuscript.value?.owner_author_id,
  )
  return [{
    id: manuscript.value.owner_author_id,
    display_name: owner?.display_name ?? '所有者作者',
  }]
})
const authorshipDirty = ref(false)
const uploadDirty = ref(false)
const uploadBusy = ref(false)
const downloadingId = ref<string | null>(null)
const previewFile = ref<ManuscriptFile | null>(null)
const showPreview = ref(false)
const fileError = ref('')
const submissions = ref<Submission[]>([])
const journalOptions = ref<JournalOption[]>([])
const journalsLoading = ref(false)
let journalRefreshSequence = 0
const submissionBusy = ref(false)
const submissionError = ref('')
const showSubmissionCreate = ref(false)
const showUniversalStart = ref(false)
const showSubmissionStatus = ref(false)
const showSubmissionPrepare = ref(false)
const showSubmissionTask = ref(false)
const showSubmissionConfirm = ref(false)
const showSubmissionReconcile = ref(false)
const submissionAccounts = ref<JournalAccount[]>([])
const confirmationContext = ref<SubmissionConfirmationContext | null>(null)
const selectedSubmission = ref<Submission | null>(null)
const submissionFormKey = ref(0)
let loadSequence = 0

async function archiveUploaded(jobId: string): Promise<void> {
  archiveJobId.value = jobId
  await nextTick()
  continueArchive.value?.click()
}

const metadata = reactive({
  title: '', abstract: '', keywords: '', article_type: '', subject_field: '', language: '',
  funding_statement: '', funding_number: '', funding_name: '', publication_statement: '',
  acknowledgements: '', author_contributions: '', clinical_trial_number: '',
  conflict_of_interest_statement: '', ethics_statement: '',
  data_availability_statement: '', notes: '',
})
const metadataGuard = useDirtyGuard(() => metadata)
const versionGuard = useDirtyGuard(() => ({
  label: versionLabel.value,
  note: versionNote.value,
}))

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

function isCurrent(sequence: number): boolean {
  return sequence === loadSequence
}

function syncMetadata(value: Manuscript): void {
  Object.assign(metadata, {
    title: value.title,
    abstract: value.abstract,
    keywords: value.keywords.join(', '),
    article_type: value.article_type,
    subject_field: value.subject_field ?? '',
    language: value.language,
    funding_statement: value.funding_statement ?? '',
    funding_number: value.funding_number ?? '',
    funding_name: value.funding_name ?? '',
    publication_statement: value.publication_statement ?? '',
    acknowledgements: value.acknowledgements ?? '',
    author_contributions: value.author_contributions ?? '',
    clinical_trial_number: value.clinical_trial_number ?? '',
    conflict_of_interest_statement: value.conflict_of_interest_statement ?? '',
    ethics_statement: value.ethics_statement ?? '',
    data_availability_statement: value.data_availability_statement ?? '',
    notes: value.notes ?? '',
  })
  metadataGuard.capture()
}

async function loadCurrentVersion(sequence: number, manuscriptId: string, versionId: string | null): Promise<void> {
  currentVersion.value = null
  currentFiles.value = []
  if (!versionId) return
  const version = await getManuscriptVersion(manuscriptId, versionId)
  if (!isCurrent(sequence)) return
  currentVersion.value = version
  const files = await fetchAllPages((page, pageSize) => listFiles(
    manuscriptId, versionId, { page, page_size: pageSize },
  ))
  if (!isCurrent(sequence)) return
  currentFiles.value = files.items
}

function clearWorkspace(): void {
  manuscript.value = null
  versions.value = []
  currentVersion.value = null
  currentFiles.value = []
  authorOptions.value = []
  Object.assign(metadata, {
    title: '', abstract: '', keywords: '', article_type: '', subject_field: '', language: '',
    funding_statement: '', funding_number: '', funding_name: '', publication_statement: '',
    acknowledgements: '', author_contributions: '', clinical_trial_number: '',
    conflict_of_interest_statement: '', ethics_statement: '',
    data_availability_statement: '', notes: '',
  })
  metadataError.value = ''
  authorshipError.value = ''
  versionError.value = ''
  fileError.value = ''
  submissions.value = []
  journalOptions.value = []
  submissionError.value = ''
  submissionBusy.value = false
  selectedSubmission.value = null
  showMetadata.value = false
  showAuthorship.value = false
  showVersion.value = false
  showUpload.value = false
  showPreview.value = false
  previewFile.value = null
  showSubmissionCreate.value = false
  showUniversalStart.value = false
  showSubmissionStatus.value = false
  showSubmissionPrepare.value = false
  showSubmissionTask.value = false
  showSubmissionConfirm.value = false
  showSubmissionReconcile.value = false
  submissionAccounts.value = []
  confirmationContext.value = null
}

function toJournalOption(journal: JournalResponse): JournalOption {
  return {
    id: journal.id,
    publisher_id: journal.publisher_id,
    name: journal.name,
    issn: journal.issn ?? null,
    eissn: journal.eissn ?? null,
    website_url: journal.website_url ?? null,
  }
}

async function fetchJournalOptions(): Promise<JournalOption[]> {
  const journalPage = await fetchAllPages((page, pageSize) => listJournals({
    page, page_size: pageSize, sort: 'name', order: 'asc',
  }))
  return journalPage.items.map(toJournalOption)
}

async function refreshJournalOptions(): Promise<void> {
  const sequence = ++journalRefreshSequence
  journalsLoading.value = true
  try {
    const items = await fetchJournalOptions()
    if (sequence === journalRefreshSequence) {
      journalOptions.value = items
    }
  } catch (error) {
    if (sequence === journalRefreshSequence && showSubmissionCreate.value) {
      submissionError.value = safeError(error, '无法加载期刊列表。')
    }
  } finally {
    if (sequence === journalRefreshSequence) {
      journalsLoading.value = false
    }
  }
}

async function loadWorkspace(): Promise<void> {
  const manuscriptId = props.manuscriptId
  const sequence = ++loadSequence
  loading.value = true
  errorMessage.value = ''
  metadataBusy.value = false
  authorshipBusy.value = false
  try {
    const result = await getManuscript(manuscriptId)
    if (!isCurrent(sequence)) return
    manuscript.value = result
    syncMetadata(result)
    const journalSequence = journalRefreshSequence
    const [versionPage, authors, submissionPage, journalPage] = await Promise.all([
      fetchAllPages((page, pageSize) => listManuscriptVersions(
        manuscriptId, { page, page_size: pageSize },
      )),
      fetchAllPages((page, pageSize) => listAuthors({
        page, page_size: pageSize, sort: 'display_name', order: 'asc',
      })),
      fetchAllPages((page, pageSize) => listSubmissions(
        manuscriptId, { page, page_size: pageSize },
      )),
      fetchJournalOptions(),
    ])
    if (!isCurrent(sequence)) return
    versions.value = versionPage.items
    authorOptions.value = authors.items
    submissions.value = submissionPage.items
    if (journalSequence === journalRefreshSequence) {
      journalOptions.value = journalPage
    }
    await loadCurrentVersion(sequence, manuscriptId, result.current_version_id)
  } catch (error) {
    if (!isCurrent(sequence)) return
    errorMessage.value = safeError(error, '无法加载稿件工作区。')
    currentVersion.value = null
    currentFiles.value = []
  } finally {
    if (isCurrent(sequence)) loading.value = false
  }
}

async function refreshCurrentWorkspace(): Promise<void> {
  const manuscriptId = props.manuscriptId
  const sequence = ++loadSequence
  loading.value = true
  metadataBusy.value = false
  authorshipBusy.value = false
  fileError.value = ''
  try {
    const result = await getManuscript(manuscriptId)
    if (!isCurrent(sequence)) return
    manuscript.value = result
    syncMetadata(result)
    await loadCurrentVersion(sequence, manuscriptId, result.current_version_id)
  } catch (error) {
    if (!isCurrent(sequence)) return
    currentVersion.value = null
    currentFiles.value = []
    fileError.value = safeError(error, '无法刷新当前版本和文件。')
  } finally {
    if (isCurrent(sequence)) loading.value = false
  }
}

async function uploaded(): Promise<void> {
  if (!canManage.value) return
  showUpload.value = false
  await refreshCurrentWorkspace()
}

function nullable(value: string): string | null {
  return value.trim() || null
}

async function saveMetadata(): Promise<void> {
  const current = manuscript.value
  if (metadataBusy.value || !current || current.id !== props.manuscriptId || !canManage.value) return
  const manuscriptId = current.id
  metadataError.value = ''
  if (!metadata.title.trim() || !metadata.abstract.trim() || !metadata.article_type.trim() || !metadata.language.trim()) {
    metadataError.value = '请填写标题、摘要、文章类型和语言。'
    return
  }
  const sequence = loadSequence
  metadataBusy.value = true
  try {
    const result = await updateManuscript(manuscriptId, {
      title: metadata.title.trim(),
      abstract: metadata.abstract.trim(),
      keywords: metadata.keywords.split(',').map((keyword) => keyword.trim()).filter(Boolean),
      article_type: metadata.article_type.trim(),
      subject_field: nullable(metadata.subject_field),
      language: metadata.language.trim(),
      funding_statement: nullable(metadata.funding_statement),
      funding_number: nullable(metadata.funding_number),
      funding_name: nullable(metadata.funding_name),
      publication_statement: nullable(metadata.publication_statement),
      acknowledgements: nullable(metadata.acknowledgements),
      author_contributions: nullable(metadata.author_contributions),
      clinical_trial_number: nullable(metadata.clinical_trial_number),
      conflict_of_interest_statement: nullable(metadata.conflict_of_interest_statement),
      ethics_statement: nullable(metadata.ethics_statement),
      data_availability_statement: nullable(metadata.data_availability_statement),
      notes: nullable(metadata.notes),
    })
    if (!isCurrent(sequence) || !manuscript.value) return
    manuscript.value = {
      ...manuscript.value,
      title: result.title,
      abstract: result.abstract,
      keywords: result.keywords,
      article_type: result.article_type,
      subject_field: result.subject_field,
      language: result.language,
      funding_statement: result.funding_statement,
      funding_number: result.funding_number,
      funding_name: result.funding_name,
      publication_statement: result.publication_statement,
      acknowledgements: result.acknowledgements,
      author_contributions: result.author_contributions,
      clinical_trial_number: result.clinical_trial_number,
      conflict_of_interest_statement: result.conflict_of_interest_statement,
      ethics_statement: result.ethics_statement,
      data_availability_statement: result.data_availability_statement,
      notes: result.notes,
      updated_at: result.updated_at,
    }
    syncMetadata(result)
    showMetadata.value = false
    showSaveSuccess()
  } catch (error) {
    if (isCurrent(sequence)) metadataError.value = safeError(error, '无法更新稿件元数据。')
  } finally {
    if (isCurrent(sequence)) metadataBusy.value = false
  }
}

async function saveAuthorship(payload: ManuscriptAuthorsUpdate): Promise<void> {
  const current = manuscript.value
  if (authorshipBusy.value || !current || current.id !== props.manuscriptId || !canManage.value) return
  const manuscriptId = current.id
  const sequence = loadSequence
  authorshipBusy.value = true
  authorshipError.value = ''
  try {
    const authors = await replaceManuscriptAuthors(manuscriptId, payload)
    if (!isCurrent(sequence) || !manuscript.value) return
    manuscript.value = { ...manuscript.value, authors }
    authorshipFormKey.value += 1
    showAuthorship.value = false
    showSaveSuccess()
  } catch (error) {
    if (isCurrent(sequence)) authorshipError.value = safeError(error, '无法更新作者名单。')
  } finally {
    if (isCurrent(sequence)) authorshipBusy.value = false
  }
}

async function saveVersion(): Promise<void> {
  const current = manuscript.value
  if (versionBusy.value || !current || current.id !== props.manuscriptId || !canManage.value) return
  const manuscriptId = current.id
  const sequence = loadSequence
  versionBusy.value = true
  versionError.value = ''
  try {
    await createManuscriptVersion(manuscriptId, {
      label: nullable(versionLabel.value),
      change_note: nullable(versionNote.value),
    })
    if (!isCurrent(sequence)) {
      versionError.value = '稿件版本已创建，请刷新工作区后再创建其他版本。'
      return
    }
    versionLabel.value = ''
    versionNote.value = ''
    versionGuard.capture()
    showVersion.value = false
    await loadWorkspace()
  } catch (error) {
    versionError.value = safeError(error, '稿件版本可能已创建，请刷新后重试。')
  } finally {
    versionBusy.value = false
  }
}

function preview(file: ManuscriptFile): void {
  fileError.value = ''
  previewFile.value = file
  showPreview.value = true
}

async function download(file: ManuscriptFile): Promise<void> {
  if (downloadingId.value) return
  downloadingId.value = file.id
  fileError.value = ''
  let objectUrl: string | null = null
  let anchor: HTMLAnchorElement | null = null
  try {
    const blob = await downloadFile(file.id)
    objectUrl = URL.createObjectURL(blob)
    anchor = document.createElement('a')
    anchor.href = objectUrl
    anchor.download = file.original_filename
    anchor.rel = 'noopener'
    document.body.appendChild(anchor)
    anchor.click()
  } catch (error) {
    fileError.value = safeError(error, '无法下载文件。')
  } finally {
    try {
      anchor?.remove()
    } catch {
      // 即使 DOM 移除失败，也必须继续释放对象 URL。
    }
    if (objectUrl) {
      const url = objectUrl
      setTimeout(() => URL.revokeObjectURL(url), 0)
    }
    downloadingId.value = null
  }
}

function openSubmissionCreate(): void {
  if (!canManageSubmissions.value || submissionBusy.value) return
  submissionError.value = ''
  submissionFormKey.value += 1
  showSubmissionCreate.value = true
  void refreshJournalOptions()
}

function openUniversalStart(): void {
  if (!canManageSubmissions.value || submissionBusy.value) return
  submissionError.value = ''
  submissionFormKey.value += 1
  showUniversalStart.value = true
  void refreshJournalOptions()
}

async function startUniversal(payload: SubmissionStartPayload): Promise<void> {
  const current = manuscript.value
  if (submissionBusy.value || !current || current.id !== props.manuscriptId || !canManageSubmissions.value) return
  const sequence = loadSequence
  submissionBusy.value = true
  submissionError.value = ''
  try {
    const task = await startUniversalSubmissionRequest(current.id, payload)
    const created = await getSubmission(task.submission_id)
    if (!isCurrent(sequence)) return
    selectedSubmission.value = created
    submissions.value = [created, ...submissions.value.filter((item) => item.id !== created.id)]
    showUniversalStart.value = false
    showSubmissionTask.value = true
    showSaveSuccess()
    submissionBusy.value = false
    await loadWorkspace()
  } catch (error) {
    if (!isCurrent(sequence)) return
    const code = axios.isAxiosError(error)
      ? (error.response?.data as { code?: string } | undefined)?.code
      : undefined
    submissionError.value = code === 'SUBMISSION_ACCOUNT_NOT_REGISTERED'
      ? '稿件所有者尚未在该期刊注册并完成验证，请先完成注册。'
      : code === 'SUBMISSION_AI_DISABLED'
        ? '通用 AI 投稿尚未启用，请检查 Worker 配置。'
        : safeError(error, '无法启动 AI 投稿，请核对目标期刊和账号。')
  } finally {
    if (isCurrent(sequence)) submissionBusy.value = false
  }
}

function openSubmissionStatus(submission: Submission): void {
  if (!canManageSubmissions.value || submissionBusy.value) return
  if (submission.manuscript_id !== props.manuscriptId) return
  submissionError.value = ''
  selectedSubmission.value = submission
  submissionFormKey.value += 1
  showSubmissionStatus.value = true
}

async function saveSubmission(payload: SubmissionCreate): Promise<void> {
  const current = manuscript.value
  if (submissionBusy.value || !current || current.id !== props.manuscriptId || !canManageSubmissions.value) return
  const manuscriptId = current.id
  const sequence = loadSequence
  submissionBusy.value = true
  submissionError.value = ''
  try {
    await createSubmission(manuscriptId, payload)
    if (!isCurrent(sequence)) return
    showSubmissionCreate.value = false
    showSaveSuccess()
    await loadWorkspace()
    submissionBusy.value = false
  } catch (error) {
    if (!isCurrent(sequence)) return
    const code = axios.isAxiosError(error)
      ? (error.response?.data as { code?: string } | undefined)?.code
      : undefined
    submissionError.value = code === 'SUBMISSION_ACCOUNT_NOT_REGISTERED'
      ? '稿件所有者尚未在该期刊注册并完成验证，请先在对应期刊注册。'
      : safeError(error, '无法创建投稿计划。')
  } finally {
    if (isCurrent(sequence)) submissionBusy.value = false
  }
}

async function saveSubmissionTransition(payload: SubmissionTransition): Promise<void> {
  const current = manuscript.value
  const submission = selectedSubmission.value
  if (submissionBusy.value || !current || current.id !== props.manuscriptId || !canManageSubmissions.value || !submission) return
  if (submission.manuscript_id !== current.id || !submission.allowed_transitions.includes(payload.target)) return
  const sequence = loadSequence
  submissionBusy.value = true
  submissionError.value = ''
  try {
    const updated = await transitionSubmission(submission.id, payload)
    if (!isCurrent(sequence)) return
    updateSubmission(updated)
    showSubmissionStatus.value = false
    selectedSubmission.value = null
    showSaveSuccess()
    await loadWorkspace()
    submissionBusy.value = false
  } catch (error) {
    if (isCurrent(sequence)) submissionError.value = safeError(error, '无法更新投稿状态。')
  } finally {
    if (isCurrent(sequence)) submissionBusy.value = false
  }
}

function updateSubmission(value: Submission): void {
  const index = submissions.value.findIndex((item) => item.id === value.id)
  if (index >= 0) submissions.value[index] = value
  if (selectedSubmission.value?.id === value.id) selectedSubmission.value = value
}

async function loadSubmissionAccounts(): Promise<void> {
  const submission = selectedSubmission.value
  if (!submission) return
  const response = await listJournalAccounts(submission.author_id, submission.portal_id)
  submissionAccounts.value = response.items
}

async function openSubmissionPrepare(submission: Submission): Promise<void> {
  if (!canManageSubmissions.value || submissionBusy.value) return
  selectedSubmission.value = submission
  submissionError.value = ''
  submissionBusy.value = true
  try {
    await loadSubmissionAccounts()
    showSubmissionPrepare.value = true
  } catch (error) {
    submissionError.value = safeError(error, '无法加载投稿账号。')
  } finally {
    submissionBusy.value = false
  }
}

async function loadPreparationFiles(versionId: string): Promise<ManuscriptFile[]> {
  const result = await fetchAllPages((page, pageSize) => listFiles(
    props.manuscriptId, versionId, { page, page_size: pageSize },
  ))
  return result.items
}

async function saveSubmissionPreparation(
  payload: SubmissionPreparePayload,
  newAccount: JournalAccountCreate | null,
): Promise<void> {
  const submission = selectedSubmission.value
  if (submissionBusy.value || !submission || !canManageSubmissions.value) return
  submissionBusy.value = true
  submissionError.value = ''
  try {
    const request = { ...payload }
    if (newAccount) {
      const created = await createJournalAccount(newAccount)
      request.journal_account_id = created.id
    }
    await prepareSubmission(submission.id, request)
    showSubmissionPrepare.value = false
    showSubmissionTask.value = true
    showSaveSuccess()
    await loadWorkspace()
    submissionBusy.value = false
  } catch (error) {
    submissionError.value = safeError(error, '无法冻结投稿材料，请核对后重试。')
  } finally {
    submissionBusy.value = false
  }
}

function openSubmissionDetails(submission: Submission): void {
  if (submissionBusy.value) return
  selectedSubmission.value = submission
  submissionError.value = ''
  showSubmissionTask.value = true
}

async function openSubmissionConfirmation(submission: Submission): Promise<void> {
  if (submissionBusy.value) return
  selectedSubmission.value = submission
  submissionBusy.value = true
  submissionError.value = ''
  try {
    confirmationContext.value = await getSubmissionConfirmationContext(submission.id)
    showSubmissionTask.value = false
    showSubmissionConfirm.value = true
  } catch (error) {
    submissionError.value = safeError(error, '无法获取最终确认上下文。')
  } finally {
    submissionBusy.value = false
  }
}

function openSubmissionReconciliation(submission: Submission): void {
  if (submissionBusy.value) return
  selectedSubmission.value = submission
  showSubmissionTask.value = false
  showSubmissionReconcile.value = true
}

async function refreshAutomation(): Promise<void> {
  if (selectedSubmission.value) {
    updateSubmission(await getSubmission(selectedSubmission.value.id))
  }
  await loadWorkspace()
}

async function finishAutomation(): Promise<void> {
  showSubmissionConfirm.value = false
  showSubmissionReconcile.value = false
  showSubmissionTask.value = false
  confirmationContext.value = null
  showSaveSuccess()
  await refreshAutomation()
}

async function revokeAccountSession(account: JournalAccount): Promise<void> {
  if (submissionBusy.value) return
  submissionBusy.value = true
  try {
    await revokeJournalAccountSession(account.id)
    await loadSubmissionAccounts()
  } catch (error) {
    submissionError.value = safeError(error, '无法撤销账号会话。')
  } finally {
    submissionBusy.value = false
  }
}

async function removeSubmissionTarget(submission: Submission): Promise<void> {
  if (
    submissionBusy.value
    || !canManageSubmissions.value
    || submission.status !== 'planned'
    || !submission.allowed_transitions.includes('cancelled')
  ) return
  selectedSubmission.value = submission
  await saveSubmissionTransition({
    target: 'cancelled',
    note: '移除尚未开始的投稿目标',
  })
}

async function archiveCurrentManuscript(): Promise<void> {
  const current = manuscript.value
  if (submissionBusy.value || !current || !canManageSubmissions.value) return
  submissionBusy.value = true
  submissionError.value = ''
  try {
    manuscript.value = await archiveManuscript(current.id)
    showSaveSuccess()
  } catch (error) {
    const code = axios.isAxiosError(error)
      ? (error.response?.data as { code?: string } | undefined)?.code
      : undefined
    submissionError.value = code === 'MANUSCRIPT_AUTOMATION_ACTIVE'
      ? '请先完成或核查投稿自动化任务，再归档稿件。'
      : safeError(error, '无法归档稿件。')
  } finally {
    submissionBusy.value = false
  }
}

watch(canManage, (allowed) => {
  if (allowed) return
  showMetadata.value = false
  showAuthorship.value = false
  showVersion.value = false
  showUpload.value = false
  showSubmissionCreate.value = false
  showUniversalStart.value = false
  showSubmissionStatus.value = false
  showSubmissionPrepare.value = false
  showSubmissionTask.value = false
  showSubmissionConfirm.value = false
  showSubmissionReconcile.value = false
  submissionAccounts.value = []
  confirmationContext.value = null
  selectedSubmission.value = null
  submissionBusy.value = false
  uploadBusy.value = false
  uploadDirty.value = false
})

watch(() => props.manuscriptId, () => {
  clearWorkspace()
  void loadWorkspace()
}, { immediate: true, flush: 'sync' })
</script>

<template>
  <section class="management-page" aria-labelledby="manuscript-detail-title">
    <RouterLink class="action-button action-button--neutral" to="/manuscripts">返回稿件列表</RouterLink>
    <p v-if="loading">正在加载稿件工作区…</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <template v-if="manuscript">
      <header>
        <h1 id="manuscript-detail-title">{{ manuscript.title }}</h1>
        <p>{{ manuscript.internal_number }} · {{ displayText(MANUSCRIPT_STATUS_LABELS, manuscript.status) }}</p>
        <button v-if="canManageSubmissions" class="action-button action-button--neutral" type="button" data-test="archive-manuscript" :disabled="submissionBusy" @click="archiveCurrentManuscript">归档稿件</button>
        <p v-if="currentVersion">当前版本：{{ currentVersion.version_number }}<span v-if="currentVersion.label"> · {{ currentVersion.label }}</span></p>
        <p v-else>暂无当前版本。</p>
        <button v-if="canManage && manuscript.status !== 'archived'" class="action-button action-button--create" data-test="import-archive" type="button" @click="archiveJobId = ''; showArchive = true">导入压缩包</button>
        <AppModal v-model="showArchive" title="导入压缩包" description="审核拆分结果后创建新稿件版本，不覆盖历史文件。" width="720px">
          <ArchiveUploadStep
            v-if="!archiveJobId"
            :owners="archiveOwners"
            :manuscript-id="manuscript.id"
            :fixed-owner-id="manuscript.owner_author_id"
            @uploaded="archiveUploaded($event.id)"
          />
          <RouterLink v-else custom :to="`/manuscripts/imports/${archiveJobId}`" v-slot="{ navigate }">
            <button ref="continueArchive" class="action-button action-button--create" type="button" @click="showArchive = false; navigate()">进入导入工作台</button>
          </RouterLink>
        </AppModal>
      </header>

      <section aria-labelledby="working-metadata-title">
        <h2 id="working-metadata-title">工作元数据</h2>
        <AppModal ref="metadataModal" v-model="showMetadata" title="编辑工作元数据" description="修改当前工作元数据，不会改变已有不可变快照。" width="960px" wide :busy="metadataBusy" :dirty="() => metadataGuard.dirty.value" :error="metadataError">
          <form data-test="metadata-form" class="stacked-form" novalidate @submit.prevent="saveMetadata">
          <div class="form-grid">
            <label>标题<input v-model="metadata.title" data-test="metadata-title" maxlength="1000" required></label>
            <label>文章类型<input v-model="metadata.article_type" maxlength="100" required></label>
            <label>语言<select v-model="metadata.language" data-test="metadata-language" required><option value="en">英语</option><option value="zh">中文</option></select></label>
            <label>学科领域<input v-model="metadata.subject_field" maxlength="255"></label>
            <label>关键词（以逗号分隔）<input v-model="metadata.keywords"></label>
            <label>基金编号<input v-model="metadata.funding_number" data-test="metadata-funding-number" maxlength="255"></label>
            <label>基金名称<input v-model="metadata.funding_name" data-test="metadata-funding-name" maxlength="255"></label>
            <label>临床实验编号（医学）<input v-model="metadata.clinical_trial_number" data-test="metadata-clinical-trial-number" maxlength="255"></label>
          </div>
          <label>摘要<textarea v-model="metadata.abstract" rows="6" required></textarea></label>
          <label>基金声明<textarea v-model="metadata.funding_statement" rows="3"></textarea></label>
          <label>出版声明<textarea v-model="metadata.publication_statement" data-test="metadata-publication-statement" rows="3"></textarea></label>
          <label>致谢<textarea v-model="metadata.acknowledgements" data-test="metadata-acknowledgements" rows="3"></textarea></label>
          <label>作者贡献<textarea v-model="metadata.author_contributions" data-test="metadata-author-contributions" rows="3"></textarea></label>
          <label>利益冲突声明<textarea v-model="metadata.conflict_of_interest_statement" rows="3"></textarea></label>
          <label>伦理声明<textarea v-model="metadata.ethics_statement" rows="3"></textarea></label>
          <label>数据可用性声明<textarea v-model="metadata.data_availability_statement" rows="3"></textarea></label>
          <label>备注<textarea v-model="metadata.notes" rows="3"></textarea></label>
          <p v-if="metadataError" class="form-error" role="alert">{{ metadataError }}</p>
          <div class="form-actions">
            <button class="action-button action-button--create" type="submit" :disabled="metadataBusy">保存工作元数据</button>
            <button class="action-button action-button--neutral" type="button" @click="metadataModal?.requestClose()">取消</button>
          </div>
        </form>
        </AppModal>
        <button v-if="canManage && manuscript.status !== 'archived'" class="action-button action-button--edit" data-test="edit-metadata" type="button" @click="showMetadata = true">编辑元数据</button>
        <dl v-if="!showMetadata" class="detail-grid">
          <div><dt>标题</dt><dd>{{ manuscript.title }}</dd></div>
          <div><dt>摘要</dt><dd>{{ manuscript.abstract }}</dd></div>
          <div><dt>关键词</dt><dd>{{ manuscript.keywords.join(', ') || '—' }}</dd></div>
          <div><dt>文章类型</dt><dd>{{ manuscript.article_type }}</dd></div>
          <div><dt>语言</dt><dd>{{ displayText(MANUSCRIPT_LANGUAGE_LABELS, manuscript.language) }}</dd></div>
          <div><dt>基金编号</dt><dd>{{ manuscript.funding_number ?? '—' }}</dd></div>
          <div><dt>基金名称</dt><dd>{{ manuscript.funding_name ?? '—' }}</dd></div>
          <div><dt>出版声明</dt><dd>{{ manuscript.publication_statement ?? '—' }}</dd></div>
          <div><dt>致谢</dt><dd>{{ manuscript.acknowledgements ?? '—' }}</dd></div>
          <div><dt>作者贡献</dt><dd>{{ manuscript.author_contributions ?? '—' }}</dd></div>
          <div><dt>临床实验编号（医学）</dt><dd>{{ manuscript.clinical_trial_number ?? '—' }}</dd></div>
        </dl>
      </section>

      <section aria-labelledby="authorship-title">
        <h2 id="authorship-title">作者名单及顺序</h2>
        <p>仅提交作者 ID、位置和通讯作者标记，显示姓名为只读。</p>
        <button v-if="canManage && manuscript.status !== 'archived'" class="action-button action-button--edit" data-test="edit-authorship" type="button" @click="showAuthorship = true">编辑作者名单</button>
        <ol v-if="!showAuthorship" class="authorship-list">
          <li v-for="author in manuscript.authors" :key="author.author_id">
            {{ author.position }}. {{ author.display_name }}<span v-if="author.is_corresponding"> · 通讯作者</span>
          </li>
        </ol>
        <AppModal v-model="showAuthorship" title="编辑作者名单" description="调整共同作者、排列顺序和通讯作者，所有者必须保留。" width="860px" :busy="authorshipBusy" :dirty="() => authorshipDirty" :error="authorshipError">
          <AuthorshipEditor
            :key="authorshipFormKey"
            data-test="authorship-form"
            :model-value="manuscript.authors"
            :owner-author-id="manuscript.owner_author_id"
            :available-authors="authorOptions"
            :submitting="authorshipBusy"
            @dirty-change="authorshipDirty = $event"
            @submit="saveAuthorship"
          />
        </AppModal>
        <p v-if="authorshipError" class="form-error" role="alert">{{ authorshipError }}</p>
      </section>

      <section aria-labelledby="new-version-title">
        <h2 id="new-version-title">创建不可变稿件版本</h2>
        <p>创建版本会为当前工作元数据和作者名单生成快照，现有快照永不更改。</p>
        <button v-if="canManage && manuscript.status !== 'archived'" class="action-button action-button--create" data-test="create-version" type="button" @click="showVersion = true">创建新稿件版本</button>
        <AppModal ref="versionModal" v-model="showVersion" title="创建不可变稿件版本" description="为当前工作元数据和作者名单生成新的不可变快照。" width="620px" :busy="versionBusy" :dirty="() => versionGuard.dirty.value" :error="versionError">
          <form data-test="version-form" class="stacked-form" @submit.prevent="saveVersion">
            <label>版本标签<input v-model="versionLabel" data-test="version-label" maxlength="100"></label>
            <label>变更说明<textarea v-model="versionNote" rows="3"></textarea></label>
            <div class="form-actions">
              <button class="action-button action-button--create" type="submit" :disabled="versionBusy">创建新稿件版本</button>
              <button class="action-button action-button--neutral" type="button" @click="versionModal?.requestClose()">取消</button>
            </div>
          </form>
        </AppModal>
      </section>

      <section data-test="snapshot-history" aria-labelledby="snapshot-history-title">
        <h2 id="snapshot-history-title">不可变快照历史</h2>
        <details v-for="version in versions" :key="version.id" :open="version.id === manuscript.current_version_id">
          <summary>版本 {{ version.version_number }}<span v-if="version.label"> · {{ version.label }}</span><span v-if="version.id === manuscript.current_version_id"> · 当前版本</span></summary>
          <p><time :datetime="version.created_at">{{ version.created_at }}</time></p>
          <p v-if="version.change_note">{{ version.change_note }}</p>
          <dl class="detail-grid">
            <div><dt>标题</dt><dd>{{ version.metadata_snapshot.title }}</dd></div>
            <div><dt>摘要</dt><dd>{{ version.metadata_snapshot.abstract }}</dd></div>
            <div><dt>关键词</dt><dd>{{ version.metadata_snapshot.keywords.join(', ') || '—' }}</dd></div>
            <div><dt>文章类型</dt><dd>{{ version.metadata_snapshot.article_type }}</dd></div>
            <div><dt>学科领域</dt><dd>{{ version.metadata_snapshot.subject_field ?? '—' }}</dd></div>
            <div><dt>语言</dt><dd>{{ displayText(MANUSCRIPT_LANGUAGE_LABELS, version.metadata_snapshot.language) }}</dd></div>
            <div><dt>基金编号</dt><dd>{{ version.metadata_snapshot.funding_number ?? '—' }}</dd></div>
            <div><dt>基金名称</dt><dd>{{ version.metadata_snapshot.funding_name ?? '—' }}</dd></div>
            <div><dt>出版声明</dt><dd>{{ version.metadata_snapshot.publication_statement ?? '—' }}</dd></div>
            <div><dt>致谢</dt><dd>{{ version.metadata_snapshot.acknowledgements ?? '—' }}</dd></div>
            <div><dt>作者贡献</dt><dd>{{ version.metadata_snapshot.author_contributions ?? '—' }}</dd></div>
            <div><dt>临床实验编号（医学）</dt><dd>{{ version.metadata_snapshot.clinical_trial_number ?? '—' }}</dd></div>
            <div><dt>基金声明</dt><dd>{{ version.metadata_snapshot.funding_statement ?? '—' }}</dd></div>
            <div><dt>利益冲突</dt><dd>{{ version.metadata_snapshot.conflict_of_interest_statement ?? '—' }}</dd></div>
            <div><dt>伦理声明</dt><dd>{{ version.metadata_snapshot.ethics_statement ?? '—' }}</dd></div>
            <div><dt>数据可用性</dt><dd>{{ version.metadata_snapshot.data_availability_statement ?? '—' }}</dd></div>
            <div><dt>备注</dt><dd>{{ version.metadata_snapshot.notes ?? '—' }}</dd></div>
          </dl>
          <ol class="authorship-position-list" data-test="snapshot-authorship">
            <li v-for="author in version.metadata_snapshot.authors" :key="author.author_id">
              {{ author.position }}. {{ author.display_name }}<span v-if="author.is_corresponding"> · 通讯作者</span>
            </li>
          </ol>
        </details>
      </section>

      <section data-test="current-files" aria-labelledby="current-files-title">
        <h2 id="current-files-title">当前版本文件</h2>
        <p v-if="fileError" class="form-error" role="alert">{{ fileError }}</p>
        <button v-if="currentVersion && currentVersion.id === manuscript.current_version_id && canManage && manuscript.status !== 'archived'" class="action-button action-button--create" data-test="upload-file" type="button" @click="showUpload = true">上传文件</button>
        <AppModal v-model="showUpload" title="上传稿件文件" description="创建新文件族或向现有文件族上传新版本。" width="720px" :busy="() => uploadBusy" :dirty="() => uploadDirty" :error="fileError">
          <FileFamilyUpload
            v-if="currentVersion && currentVersion.id === manuscript.current_version_id && canManage && manuscript.status !== 'archived'"
            :manuscript-id="manuscript.id"
            :version-id="currentVersion.id"
            :current-files="currentFiles"
            @dirty-change="uploadDirty = $event"
            @busy-change="uploadBusy = $event"
            @uploaded="uploaded"
            @refresh="refreshCurrentWorkspace"
          />
        </AppModal>
        <p v-if="!currentVersion">请先刷新稿件，再管理文件。</p>
        <p v-else-if="currentFiles.length === 0">当前版本暂无文件。</p>
        <table v-else>
          <thead><tr><th>文件族</th><th>类型</th><th>文件版本</th><th>原始文件名</th><th>大小</th><th>完整性</th><th>扫描状态</th><th>操作</th></tr></thead>
          <tbody><tr v-for="file in currentFiles" :key="file.id">
            <td>{{ file.display_name }}</td><td>{{ displayText(FILE_TYPE_LABELS, file.file_type) }}</td><td>{{ file.file_version }}</td>
            <td>{{ file.original_filename }}</td><td>{{ file.size_bytes }} 字节</td>
            <td>{{ displayText(FILE_INTEGRITY_LABELS, file.integrity_status) }}</td><td>{{ displayText(FILE_SCAN_LABELS, file.scan_status) }}</td>
            <td>
              <div class="form-actions">
                <button class="action-button action-button--compact action-button--view" type="button" :data-test="`preview-${file.id}`" @click="preview(file)">预览</button>
                <button class="action-button action-button--compact action-button--download" type="button" :data-test="`download-${file.id}`" :disabled="downloadingId !== null" @click="download(file)">下载</button>
              </div>
            </td>
          </tr></tbody>
        </table>
        <FilePreviewModal
          v-if="previewFile"
          v-model="showPreview"
          :file="previewFile"
          @download="download"
        />
      </section>

      <p
        v-if="submissionError && !showUniversalStart && !showSubmissionCreate && !showSubmissionStatus && !showSubmissionPrepare && !showSubmissionTask && !showSubmissionConfirm && !showSubmissionReconcile"
        class="form-error"
        role="alert"
      >{{ submissionError }}</p>
      <SubmissionList
        :items="submissions"
        :busy="submissionBusy"
        :can-manage="canManageSubmissions"
        @start="openUniversalStart"
        @create="openSubmissionCreate"
        @status="openSubmissionStatus"
        @prepare="openSubmissionPrepare"
        @details="openSubmissionDetails"
        @remove="removeSubmissionTarget"
      />
      <AppModal
        v-model="showUniversalStart"
        title="AI 开始投递"
        description="选择目标期刊，系统自动固定当前稿件、作者和文件并开始投稿。"
        width="720px"
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionStartForm
          :key="submissionFormKey"
          :author-id="manuscript.owner_author_id"
          :journals="journalOptions"
          :journals-loading="journalsLoading"
          :busy="submissionBusy"
          @start="startUniversal"
          @cancel="showUniversalStart = false"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionCreate"
        title="添加目标期刊"
        description="选择期刊和投稿入口，创建独立的人工投稿轮次。"
        width="720px"
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionCreateForm
          :key="submissionFormKey"
          :author-id="manuscript.owner_author_id"
          :journals="journalOptions"
          :journals-loading="journalsLoading"
          :submitting="submissionBusy"
          @submit="saveSubmission"
          @cancel="showSubmissionCreate = false"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionStatus"
        title="更新投稿状态"
        description="人工登记实际投稿时间、外部编号和后续审稿状态。"
        width="720px"
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionStatusForm
          v-if="selectedSubmission"
          :key="submissionFormKey"
          :submission="selectedSubmission"
          :submitting="submissionBusy"
          @submit="saveSubmissionTransition"
          @cancel="showSubmissionStatus = false"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionPrepare"
        title="投稿自动化准备"
        description="冻结不可变材料；待验证账号必须先完成注册。"
        width="960px"
        wide
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionPrepareForm
          v-if="showSubmissionPrepare && selectedSubmission"
          :submission="selectedSubmission"
          :versions="versions"
          :accounts="submissionAccounts"
          :load-files="loadPreparationFiles"
          :submitting="submissionBusy"
          @submit="saveSubmissionPreparation"
          @cancel="showSubmissionPrepare = false"
          @revoke-session="revokeAccountSession"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionTask"
        title="投稿自动化任务"
        description="业务状态与 Worker 状态分离；只有活动任务会每 2 秒轮询。"
        width="960px"
        wide
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionTaskDetail
          v-if="showSubmissionTask && selectedSubmission"
          :submission="selectedSubmission"
          @confirm="openSubmissionConfirmation"
          @reconcile="openSubmissionReconciliation"
          @refresh="refreshAutomation"
          @refreshed="updateSubmission"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionConfirm"
        title="最终投稿确认"
        description="一次性挑战绑定当前冻结摘要，不能替换材料。"
        width="960px"
        wide
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionConfirmDialog
          v-if="showSubmissionConfirm && confirmationContext"
          :context="confirmationContext"
          @confirmed="finishAutomation"
          @cancel="showSubmissionConfirm = false"
        />
      </AppModal>
      <AppModal
        v-model="showSubmissionReconcile"
        title="人工核查投稿结果"
        description="先到期刊网站核实，再登记结果和受控证据。"
        width="720px"
        :busy="submissionBusy"
        :error="submissionError"
      >
        <SubmissionReconcileForm
          v-if="showSubmissionReconcile && selectedSubmission"
          :submission="selectedSubmission"
          @reconciled="finishAutomation"
          @cancel="showSubmissionReconcile = false"
        />
      </AppModal>
    </template>
  </section>
</template>
