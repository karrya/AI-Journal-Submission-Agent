<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { listAuthors, type AuthorResponse, type SortOrder } from '../../api/authors'
import { getSafeRequestId } from '../../api/client'
import {
  createManuscript,
  deleteManuscript,
  listManuscripts,
  type Manuscript,
  type ManuscriptAuthor,
  type ManuscriptAuthorsUpdate,
  type ManuscriptListQuery,
  type ManuscriptStatus,
} from '../../api/manuscripts'
import { fetchAllPages } from '../../api/pagination'
import { listManuscriptImports, type ImportJob } from '../../api/manuscriptPipeline'
import AuthorshipEditor from '../../components/AuthorshipEditor.vue'
import AppConfirmDialog from '../../components/AppConfirmDialog.vue'
import AppModal from '../../components/AppModal.vue'
import ArchiveUploadStep from '../../components/manuscripts/ArchiveUploadStep.vue'
import { useDirtyGuard } from '../../composables/useDirtyGuard'
import { useAuthStore } from '../../stores/auth'
import {
  displayText,
  IMPORT_JOB_STATUS_LABELS,
  IMPORT_JOB_STEP_LABELS,
  MANUSCRIPT_STATUS_LABELS,
} from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const auth = useAuthStore()
const canCreate = computed(() => auth.user?.roles.some(
  (role) => role === 'system_admin' || role === 'submission_operator',
) ?? false)

const manuscripts = ref<Manuscript[]>([])
const total = ref(0)
const loading = ref(false)
const errorMessage = ref('')
const query = reactive({
  page: 1,
  page_size: 20,
  status: '' as ManuscriptStatus | '',
  sort: 'created_at' as NonNullable<ManuscriptListQuery['sort']>,
  order: 'desc' as SortOrder,
})
let loadSequence = 0
const importJobs = ref<ImportJob[]>([])
const importJobsError = ref('')
let importLoadSequence = 0
let importTimer: ReturnType<typeof setInterval> | undefined

const showCreate = ref(false)
const showArchive = ref(false)
const archiveJobId = ref('')
const continueButton = ref<HTMLButtonElement | null>(null)
const createStep = ref<1 | 2 | 3>(1)
const createModal = ref<InstanceType<typeof AppModal> | null>(null)
const creating = ref(false)
const createError = ref('')
const authorOptions = ref<AuthorResponse[]>([])
const authorOptionsLoaded = ref(false)
const ownerAuthorId = ref('')
const createAuthors = ref<ManuscriptAuthor[]>([])
const metadata = reactive({
  title: '', abstract: '', keywords: '', article_type: '', subject_field: '', language: 'en',
  funding_statement: '', funding_number: '', funding_name: '', publication_statement: '',
  acknowledgements: '', author_contributions: '', clinical_trial_number: '',
  conflict_of_interest_statement: '', ethics_statement: '',
  data_availability_statement: '', notes: '',
})
const createGuard = useDirtyGuard(() => ({
  ...metadata,
  owner_id: ownerAuthorId.value,
  authors: createAuthors.value,
}))
const deleteTarget = ref<Manuscript | null>(null)
const deleteConfirmed = ref(false)
const deleting = ref(false)
const deleteError = ref('')
const deleteDialogOpen = computed({
  get: () => deleteTarget.value !== null,
  set: (open: boolean) => {
    if (!open) deleteTarget.value = null
  },
})
const deleteDescription = computed(() => {
  const target = deleteTarget.value
  return target
    ? `稿件“${target.title}”（${target.internal_number}）的数据库记录删除后不可恢复；磁盘文件保留，作者和审计日志保留。`
    : ''
})

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

async function load(): Promise<void> {
  const sequence = ++loadSequence
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await listManuscripts({
      ...query,
      status: query.status || undefined,
    })
    if (sequence !== loadSequence) return
    manuscripts.value = result.items
    total.value = result.total
  } catch (error) {
    if (sequence !== loadSequence) return
    manuscripts.value = []
    total.value = 0
    errorMessage.value = safeError(error, '无法加载稿件。')
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

async function loadImportJobs(): Promise<void> {
  const sequence = ++importLoadSequence
  try {
    const result = await listManuscriptImports({
      page: 1, page_size: 100, active_only: true,
    })
    if (sequence !== importLoadSequence) return
    importJobs.value = result.items
    importJobsError.value = ''
  } catch {
    if (sequence === importLoadSequence) importJobsError.value = '无法加载导入任务。'
  }
}

function applyFilters(): void {
  query.page = 1
  void load()
}

function changePage(page: number): void {
  if (loading.value || page < 1 || (page - 1) * query.page_size >= total.value) return
  query.page = page
  void load()
}

async function ensureAuthorOptions(): Promise<void> {
  if (authorOptionsLoaded.value) return
  try {
    const result = await fetchAllPages((page, pageSize) => listAuthors({
      page, page_size: pageSize, sort: 'display_name', order: 'asc',
    }))
    authorOptions.value = result.items
    authorOptionsLoaded.value = true
  } catch (error) {
    createError.value = safeError(error, '无法加载已授权的所有者选项。')
  }
}

async function openCreate(): Promise<void> {
  if (!canCreate.value) return
  showCreate.value = true
  createStep.value = 1
  createError.value = ''
  await ensureAuthorOptions()
}

async function openArchive(): Promise<void> {
  if (!canCreate.value) return
  archiveJobId.value = ''
  showArchive.value = true
  createError.value = ''
  await ensureAuthorOptions()
}

async function archiveUploaded(jobId: string): Promise<void> {
  archiveJobId.value = jobId
  await nextTick()
  continueButton.value?.click()
}

function ownerChanged(): void {
  const owner = authorOptions.value.find((author) => author.id === ownerAuthorId.value)
  createAuthors.value = owner ? [{
    author_id: owner.id,
    display_name: owner.display_name,
    position: 1,
    is_corresponding: true,
  }] : []
}

function nullable(value: string): string | null {
  return value.trim() || null
}

async function saveCreate(authorship: ManuscriptAuthorsUpdate): Promise<void> {
  if (creating.value || !canCreate.value) return
  createError.value = ''
  if (!ownerAuthorId.value || !metadata.title.trim() || !metadata.abstract.trim()
    || !metadata.article_type.trim() || !metadata.language.trim()) {
    createError.value = '请选择所有者，并填写标题、摘要、文章类型和语言。'
    return
  }
  creating.value = true
  try {
    await createManuscript({
      owner_author_id: ownerAuthorId.value,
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
      authors: authorship.authors,
    })
    showCreate.value = false
    createStep.value = 1
    ownerAuthorId.value = ''
    createAuthors.value = []
    Object.assign(metadata, {
      title: '', abstract: '', keywords: '', article_type: '', subject_field: '', language: 'en',
      funding_statement: '', funding_number: '', funding_name: '', publication_statement: '',
      acknowledgements: '', author_contributions: '', clinical_trial_number: '',
      conflict_of_interest_statement: '', ethics_statement: '',
      data_availability_statement: '', notes: '',
    })
    createGuard.capture()
    await load()
    showSaveSuccess()
  } catch (error) {
    createError.value = safeError(error, '无法创建稿件。')
  } finally {
    creating.value = false
  }
}

function requestDelete(manuscript: Manuscript): void {
  deleteTarget.value = manuscript
  deleteConfirmed.value = false
  deleteError.value = ''
}

async function confirmDelete(): Promise<void> {
  const target = deleteTarget.value
  if (!target || deleting.value || !deleteConfirmed.value) return
  deleting.value = true
  deleteError.value = ''
  try {
    await deleteManuscript(target.id)
    deleteTarget.value = null
    if (manuscripts.value.length === 1 && query.page > 1) query.page -= 1
    await load()
  } catch (error) {
    deleteError.value = safeError(error, '无法删除稿件。')
  } finally {
    deleting.value = false
  }
}

function ownerName(manuscript: Manuscript): string {
  return manuscript.authors.find((author) => author.author_id === manuscript.owner_author_id)?.display_name ?? '—'
}

onMounted(() => {
  void load()
  void loadImportJobs()
  importTimer = setInterval(() => {
    if (importJobs.value.some((job) => ['PENDING', 'PROCESSING'].includes(job.status))) {
      void loadImportJobs()
    }
  }, 5000)
})

onUnmounted(() => {
  importLoadSequence += 1
  if (importTimer) clearInterval(importTimer)
})
</script>

<template>
  <section class="management-page" aria-labelledby="manuscript-list-title">
    <h1 id="manuscript-list-title">稿件</h1>
    <div class="toolbar">
      <label>状态
        <select v-model="query.status" data-test="status-filter">
          <option value="">全部状态</option>
          <option value="draft">草稿</option>
          <option value="active">进行中</option>
          <option value="archived">已归档</option>
        </select>
      </label>
      <label>排序
        <select v-model="query.sort" data-test="manuscript-sort" @change="applyFilters">
          <option value="created_at">创建时间</option>
          <option value="updated_at">更新时间</option>
          <option value="title">标题</option>
        </select>
      </label>
      <label>顺序
        <select v-model="query.order" @change="applyFilters">
          <option value="desc">降序</option>
          <option value="asc">升序</option>
        </select>
      </label>
      <button class="action-button action-button--neutral" type="button" data-test="apply-filters" @click="applyFilters">应用筛选</button>
      <button v-if="canCreate" class="action-button action-button--create" type="button" data-test="add-manuscript" @click="openCreate">手工新建</button>
      <button v-if="canCreate" class="action-button action-button--create" type="button" data-test="open-archive-import" @click="openArchive">上传压缩包新建稿件</button>
    </div>

    <AppModal v-model="showArchive" title="上传压缩包新建稿件" description="自动拆分内容并生成元数据候选；确认前不会写入正式稿件。" width="720px">
      <ArchiveUploadStep v-if="!archiveJobId" :owners="authorOptions" @uploaded="archiveUploaded($event.id)" />
      <RouterLink v-else custom :to="`/manuscripts/imports/${archiveJobId}`" v-slot="{ navigate }">
        <button ref="continueButton" class="action-button action-button--create" type="button" data-test="continue-archive-import" @click="showArchive = false; navigate()">
          解析任务已创建，进入工作台
        </button>
      </RouterLink>
      <p v-if="createError" class="form-error" role="alert">{{ createError }}</p>
    </AppModal>

    <section v-if="importJobs.length || importJobsError" class="import-jobs" data-test="import-jobs" aria-labelledby="import-jobs-title">
      <h2 id="import-jobs-title">待处理导入任务</h2>
      <p v-if="importJobsError" class="form-error" role="alert">{{ importJobsError }}</p>
      <table v-if="importJobs.length">
        <thead><tr><th>压缩包</th><th>状态</th><th>进度</th><th>更新时间</th><th>操作</th></tr></thead>
        <tbody><tr v-for="job in importJobs" :key="job.id">
          <td>{{ job.original_filename }}</td>
          <td>{{ displayText(IMPORT_JOB_STATUS_LABELS, job.status) }} · {{ displayText(IMPORT_JOB_STEP_LABELS, job.current_step) }}</td>
          <td>
            <progress data-test="import-job-progress" max="100" :value="job.progress" :aria-label="`导入进度 ${job.progress}%`" />
            {{ job.progress }}%
          </td>
          <td><time :datetime="job.updated_at">{{ job.updated_at }}</time></td>
          <td><RouterLink class="action-button action-button--compact action-button--view" data-test="resume-import-job" :to="`/manuscripts/imports/${job.id}`">继续处理</RouterLink></td>
        </tr></tbody>
      </table>
    </section>

    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <AppModal ref="createModal" v-model="showCreate" title="创建稿件" description="填写工作元数据并确认作者名单，保存后生成稿件工作区。" width="960px" wide :busy="creating" :dirty="() => createGuard.dirty.value" :error="createError">
      <ol class="create-stepper" aria-label="创建稿件步骤">
        <li :class="{ active: createStep === 1 }">1 · 基本信息</li>
        <li :class="{ active: createStep === 2 }">2 · 声明与备注</li>
        <li :class="{ active: createStep === 3 }">3 · 作者名单</li>
      </ol>

      <section v-if="createStep === 1" class="create-step" data-test="create-step-basic">
        <div class="stacked-form">
          <label>所有者作者
            <select v-model="ownerAuthorId" data-test="owner-author" required @change="ownerChanged">
              <option value="">请选择已授权的所有者</option>
              <option v-for="author in authorOptions" :key="author.id" :value="author.id">{{ author.display_name }}</option>
            </select>
          </label>
          <div class="form-grid">
            <label>标题<input v-model="metadata.title" data-test="title" maxlength="1000" required></label>
            <label>文章类型<input v-model="metadata.article_type" data-test="article-type" maxlength="100" required></label>
            <label>语言<select v-model="metadata.language" data-test="language" required><option value="en">英语</option><option value="zh">中文</option></select></label>
            <label>学科领域<input v-model="metadata.subject_field" maxlength="255"></label>
            <label>关键词（以逗号分隔）<input v-model="metadata.keywords" data-test="keywords"></label>
            <label>基金编号<input v-model="metadata.funding_number" data-test="funding-number" maxlength="255"></label>
            <label>基金名称<input v-model="metadata.funding_name" data-test="funding-name" maxlength="255"></label>
            <label>临床实验编号（医学）<input v-model="metadata.clinical_trial_number" data-test="clinical-trial-number" maxlength="255"></label>
          </div>
          <label>摘要<textarea v-model="metadata.abstract" data-test="abstract" rows="6" required></textarea></label>
        </div>
      </section>

      <section v-else-if="createStep === 2" class="create-step declarations-grid" data-test="create-step-declarations">
        <label>基金声明<textarea v-model="metadata.funding_statement" rows="3"></textarea></label>
        <label>出版声明<textarea v-model="metadata.publication_statement" data-test="publication-statement" rows="3"></textarea></label>
        <label>致谢<textarea v-model="metadata.acknowledgements" data-test="acknowledgements" rows="3"></textarea></label>
        <label>作者贡献<textarea v-model="metadata.author_contributions" data-test="author-contributions" rows="3"></textarea></label>
        <label>利益冲突声明<textarea v-model="metadata.conflict_of_interest_statement" data-test="conflict-of-interest-statement" rows="3"></textarea></label>
        <label>伦理声明<textarea v-model="metadata.ethics_statement" data-test="ethics-statement" rows="3"></textarea></label>
        <label>数据可用性声明<textarea v-model="metadata.data_availability_statement" data-test="data-availability-statement" rows="3"></textarea></label>
        <label>备注<textarea v-model="metadata.notes" data-test="notes" rows="3"></textarea></label>
      </section>

      <section v-else class="create-step" data-test="create-step-authors">
        <AuthorshipEditor
          v-if="ownerAuthorId"
          data-test="create-authorship-form"
          :model-value="createAuthors"
          :owner-author-id="ownerAuthorId"
          :available-authors="authorOptions"
          :submitting="creating"
          @submit="saveCreate"
        />
        <p v-else>请先返回基本信息并选择所有者作者。</p>
      </section>
      <p v-if="createError" class="form-error" role="alert">{{ createError }}</p>
      <div class="create-step-actions">
        <button class="action-button action-button--neutral" type="button" :disabled="creating" @click="createModal?.requestClose()">取消</button>
        <button v-if="createStep > 1" class="action-button action-button--neutral" data-test="create-step-prev" type="button" :disabled="creating" @click="createStep -= 1">上一步</button>
        <button v-if="createStep < 3" class="action-button action-button--create" data-test="create-step-next" type="button" :disabled="creating" @click="createStep += 1">下一步</button>
      </div>
    </AppModal>

    <p v-if="loading">正在加载稿件…</p>
    <p v-else-if="!errorMessage && manuscripts.length === 0">未找到稿件。</p>
    <table v-else>
      <thead><tr><th>内部编号</th><th>标题</th><th>所有者</th><th>状态</th><th>更新时间</th><th>操作</th></tr></thead>
      <tbody><tr v-for="manuscript in manuscripts" :key="manuscript.id">
        <td>{{ manuscript.internal_number }}</td>
        <td>{{ manuscript.title }}</td>
        <td>{{ ownerName(manuscript) }}</td>
        <td>{{ displayText(MANUSCRIPT_STATUS_LABELS, manuscript.status) }}</td>
        <td><time :datetime="manuscript.updated_at">{{ manuscript.updated_at }}</time></td>
        <td class="table-actions">
          <RouterLink class="action-button action-button--compact action-button--view" :to="`/manuscripts/${manuscript.id}`">打开工作区</RouterLink>
          <button v-if="canCreate" class="action-button action-button--compact action-button--danger" type="button" :data-test="`delete-${manuscript.id}`" :disabled="deleting" @click="requestDelete(manuscript)">删除</button>
        </td>
      </tr></tbody>
    </table>
    <AppConfirmDialog
      v-model="deleteDialogOpen"
      title="永久删除稿件"
      :description="deleteDescription"
      confirmation-text="我确认永久删除该稿件的数据库记录。"
      confirm-label="永久删除"
      :confirmed="deleteConfirmed"
      :confirm-test="deleteTarget ? `confirm-delete-${deleteTarget.id}` : 'confirm-delete'"
      confirmation-test="manuscript-delete-confirm"
      :busy="deleting"
      :error="deleteError"
      @update:confirmed="deleteConfirmed = $event"
      @confirm="confirmDelete"
    />
    <nav class="pagination" aria-label="稿件分页">
      <button class="action-button action-button--compact action-button--neutral" type="button" :disabled="query.page === 1 || loading" @click="changePage(query.page - 1)">上一页</button>
      <span>第 {{ query.page }} 页 · 共 {{ total }} 条</span>
      <button class="action-button action-button--compact action-button--neutral" type="button" data-test="next-manuscripts" :disabled="query.page * query.page_size >= total || loading" @click="changePage(query.page + 1)">下一页</button>
    </nav>
  </section>
</template>
