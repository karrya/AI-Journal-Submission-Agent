<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  createAuthorProfile,
  createInstitution,
  deleteAuthor,
  deleteInstitution,
  getInstitution,
  listAuthors,
  listInstitutions,
  updateInstitution,
  type AuthorProfileCreate,
  type AuthorListQuery,
  type AuthorResponse,
  type AuthorProfileUpdate,
  type InstitutionCreate,
  type InstitutionListQuery,
  type InstitutionResponse,
  type InstitutionSummaryResponse,
  type InstitutionUpdate,
  type SortOrder,
} from '../../api/authors'
import { getSafeRequestId } from '../../api/client'
import AuthorForm from '../../components/AuthorForm.vue'
import AppModal from '../../components/AppModal.vue'
import AppConfirmDialog from '../../components/AppConfirmDialog.vue'
import { useDirtyGuard } from '../../composables/useDirtyGuard'
import { useAuthStore } from '../../stores/auth'
import { safeResourceUrl } from '../../utils/url'
import { AUTHOR_STATUS_LABELS, displayText } from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const auth = useAuthStore()
const isAdmin = computed(() => auth.user?.roles.includes('system_admin') ?? false)
const activeTab = ref<'authors' | 'institutions'>('authors')

const authors = ref<AuthorResponse[]>([])
const authorTotal = ref(0)
const authorLoading = ref(false)
const authorError = ref('')
const authorQuery = reactive({
  page: 1,
  page_size: 20,
  name: '',
  sort: 'display_name' as NonNullable<AuthorListQuery['sort']>,
  order: 'asc' as SortOrder,
})
const showAuthorForm = ref(false)
const authorModal = ref<InstanceType<typeof AppModal> | null>(null)
const authorDirty = ref(false)
const authorBusy = ref(false)
const deletingAuthorId = ref<string | null>(null)
const authorDeleteConfirmed = ref(false)
const deletingAuthorOpen = computed({
  get: () => deletingAuthorId.value !== null,
  set: (open: boolean) => { if (!open) deletingAuthorId.value = null },
})
let authorSequence = 0

const institutions = ref<InstitutionSummaryResponse[]>([])
const institutionTotal = ref(0)
const institutionLoading = ref(false)
const institutionError = ref('')
const institutionQuery = reactive({
  page: 1,
  page_size: 20,
  name: '',
  sort: 'name' as NonNullable<InstitutionListQuery['sort']>,
  order: 'asc' as SortOrder,
})
const showInstitutionForm = ref(false)
const institutionModal = ref<InstanceType<typeof AppModal> | null>(null)
const editingInstitutionId = ref<string | null>(null)
const institutionBusy = ref(false)
const institutionForm = reactive({
  name: '',
  institution_type: '',
  website_url: '',
  country_code: '',
  city: '',
  region: '',
  postal_code: '',
})
const commonCountries = [
  { code: 'CN', name: '中国' },
  { code: 'US', name: '美国' },
  { code: 'GB', name: '英国' },
  { code: 'JP', name: '日本' },
  { code: 'KR', name: '韩国' },
  { code: 'SG', name: '新加坡' },
  { code: 'CA', name: '加拿大' },
  { code: 'AU', name: '澳大利亚' },
  { code: 'DE', name: '德国' },
  { code: 'FR', name: '法国' },
  { code: 'IT', name: '意大利' },
  { code: 'ES', name: '西班牙' },
  { code: 'NL', name: '荷兰' },
  { code: 'CH', name: '瑞士' },
  { code: 'SE', name: '瑞典' },
  { code: 'IN', name: '印度' },
]
const institutionCountryOptions = computed(() => {
  const options = [...commonCountries]
  const currentCode = institutionForm.country_code
  if (currentCode && !options.some((option) => option.code === currentCode)) {
    options.push({ code: currentCode, name: '其他' })
  }
  return options
})
const deletingInstitutionId = ref<string | null>(null)
const institutionDeleteConfirmed = ref(false)
const deletingInstitutionOpen = computed({
  get: () => deletingInstitutionId.value !== null,
  set: (open: boolean) => { if (!open) deletingInstitutionId.value = null },
})
const institutionGuard = useDirtyGuard(() => institutionForm)
let institutionSequence = 0

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

async function loadAuthors(): Promise<void> {
  const sequence = ++authorSequence
  authorLoading.value = true
  authorError.value = ''
  try {
    const page = await listAuthors({
      ...authorQuery,
      name: authorQuery.name.trim() || undefined,
    })
    if (sequence !== authorSequence) return
    authors.value = page.items
    authorTotal.value = page.total
  } catch (error) {
    if (sequence !== authorSequence) return
    authors.value = []
    authorTotal.value = 0
    authorError.value = safeError(error, '无法加载作者。')
  } finally {
    if (sequence === authorSequence) authorLoading.value = false
  }
}

function authorPage(page: number): void {
  if (authorLoading.value || page < 1 || (page - 1) * authorQuery.page_size >= authorTotal.value) return
  authorQuery.page = page
  void loadAuthors()
}

function authorSortChanged(): void {
  authorQuery.page = 1
  void loadAuthors()
}

async function saveAuthor(payload: AuthorProfileCreate | AuthorProfileUpdate): Promise<void> {
  if (authorBusy.value) return
  authorBusy.value = true
  authorError.value = ''
  try {
    await createAuthorProfile(payload as AuthorProfileCreate)
    showAuthorForm.value = false
    await loadAuthors()
    showSaveSuccess()
  } catch (error) {
    authorError.value = safeError(error, '无法创建作者。')
  } finally {
    authorBusy.value = false
  }
}

function requestAuthorDelete(authorId: string): void {
  deletingAuthorId.value = authorId
  authorDeleteConfirmed.value = false
  authorError.value = ''
}

async function confirmAuthorDelete(): Promise<void> {
  if (!deletingAuthorId.value || authorBusy.value) return
  if (!authorDeleteConfirmed.value) {
    authorError.value = '继续前请确认软删除该作者。'
    return
  }
  authorBusy.value = true
  authorError.value = ''
  try {
    await deleteAuthor(deletingAuthorId.value)
    deletingAuthorId.value = null
    await loadAuthors()
  } catch (error) {
    authorError.value = safeError(error, '无法删除作者。')
  } finally {
    authorBusy.value = false
  }
}

async function loadInstitutions(): Promise<void> {
  const sequence = ++institutionSequence
  institutionLoading.value = true
  institutionError.value = ''
  try {
    const page = await listInstitutions({
      ...institutionQuery,
      name: institutionQuery.name.trim() || undefined,
    })
    if (sequence !== institutionSequence) return
    institutions.value = page.items
    institutionTotal.value = page.total
  } catch (error) {
    if (sequence !== institutionSequence) return
    institutions.value = []
    institutionTotal.value = 0
    institutionError.value = safeError(error, '无法加载单位。')
  } finally {
    if (sequence === institutionSequence) institutionLoading.value = false
  }
}

function institutionPage(page: number): void {
  if (institutionLoading.value || page < 1 || (page - 1) * institutionQuery.page_size >= institutionTotal.value) return
  institutionQuery.page = page
  void loadInstitutions()
}

function institutionSortChanged(): void {
  institutionQuery.page = 1
  void loadInstitutions()
}

function selectTab(tab: 'authors' | 'institutions'): void {
  activeTab.value = tab
  if (tab === 'institutions') void loadInstitutions()
}

async function openInstitutionForm(institution?: InstitutionSummaryResponse): Promise<void> {
  if (institutionBusy.value) return
  institutionError.value = ''
  showInstitutionForm.value = false
  editingInstitutionId.value = null
  let detailedInstitution: InstitutionResponse | undefined
  if (institution) {
    institutionBusy.value = true
    try {
      detailedInstitution = await getInstitution(institution.id)
    } catch (error) {
      institutionError.value = safeError(error, '无法加载单位详情。')
      return
    } finally {
      institutionBusy.value = false
    }
  }
  const values = detailedInstitution ?? institution
  editingInstitutionId.value = institution?.id ?? null
  Object.assign(institutionForm, {
    name: values?.name ?? '',
    institution_type: values?.institution_type ?? '',
    website_url: values?.website_url ?? '',
    country_code: values?.country_code ?? '',
    city: values?.city ?? '',
    region: detailedInstitution?.region ?? '',
    postal_code: detailedInstitution?.postal_code ?? '',
  })
  institutionGuard.capture()
  showInstitutionForm.value = true
}

function nullable(value: string): string | null {
  const trimmed = value.trim()
  return trimmed || null
}

async function saveInstitution(): Promise<void> {
  if (institutionBusy.value) return
  institutionError.value = ''
  if (!institutionForm.name.trim()) {
    institutionError.value = '请填写单位名称。'
    return
  }
  const websiteUrl = nullable(institutionForm.website_url)
  if (websiteUrl && !safeResourceUrl(websiteUrl)) {
    institutionError.value = '网站地址必须使用 HTTPS，或经允许的本地 HTTP，且不得包含用户信息。'
    return
  }
  const fields = {
    institution_type: nullable(institutionForm.institution_type),
    website_url: websiteUrl,
    country_code: nullable(institutionForm.country_code)?.toUpperCase() ?? null,
    city: nullable(institutionForm.city),
    region: nullable(institutionForm.region),
    postal_code: nullable(institutionForm.postal_code),
  }
  institutionBusy.value = true
  try {
    if (editingInstitutionId.value) {
      const payload: InstitutionUpdate = { name: institutionForm.name.trim(), ...fields }
      await updateInstitution(editingInstitutionId.value, payload)
    } else {
      const payload: InstitutionCreate = { name: institutionForm.name.trim(), ...fields }
      await createInstitution(payload)
    }
    showInstitutionForm.value = false
    editingInstitutionId.value = null
    await loadInstitutions()
    showSaveSuccess()
  } catch (error) {
    institutionError.value = safeError(error, '无法保存单位。')
  } finally {
    institutionBusy.value = false
  }
}

function requestInstitutionDelete(institutionId: string): void {
  deletingInstitutionId.value = institutionId
  institutionDeleteConfirmed.value = false
  institutionError.value = ''
}

async function confirmInstitutionDelete(): Promise<void> {
  if (!deletingInstitutionId.value || institutionBusy.value) return
  if (!institutionDeleteConfirmed.value) {
    institutionError.value = '继续前请确认软删除该单位。'
    return
  }
  institutionBusy.value = true
  institutionError.value = ''
  try {
    await deleteInstitution(deletingInstitutionId.value)
    deletingInstitutionId.value = null
    await loadInstitutions()
  } catch (error) {
    institutionError.value = safeError(error, '无法删除单位。')
  } finally {
    institutionBusy.value = false
  }
}

onMounted(() => void loadAuthors())
</script>

<template>
  <section class="management-page" aria-labelledby="author-list-title">
    <h1 id="author-list-title">作者和单位</h1>
    <div class="tabs" role="tablist" aria-label="作者资源">
      <button type="button" role="tab" :aria-selected="activeTab === 'authors'" @click="selectTab('authors')">作者</button>
      <button type="button" role="tab" data-test="institutions-tab" :aria-selected="activeTab === 'institutions'" @click="selectTab('institutions')">单位</button>
    </div>

    <section v-if="activeTab === 'authors'" aria-label="作者管理">
      <div class="toolbar">
        <label>搜索姓名<input v-model="authorQuery.name" data-test="author-name-filter" @change="authorQuery.page = 1; loadAuthors()"></label>
        <label>排序<select v-model="authorQuery.sort" data-test="author-sort" @change="authorSortChanged"><option value="display_name">显示姓名</option><option value="created_at">创建时间</option><option value="updated_at">更新时间</option></select></label>
        <label>顺序<select v-model="authorQuery.order" @change="authorSortChanged"><option value="asc">升序</option><option value="desc">降序</option></select></label>
        <button v-if="isAdmin" class="action-button action-button--create" type="button" data-test="add-author" @click="showAuthorForm = true">添加作者</button>
      </div>
      <p v-if="authorError" class="form-error" role="alert">{{ authorError }}</p>
      <AppModal ref="authorModal" v-model="showAuthorForm" title="添加作者" description="填写作者身份资料，保存前请逐项核对。" width="720px" :busy="authorBusy" :dirty="() => authorDirty" :error="authorError">
        <AuthorForm data-test="author-create-form" :submitting="authorBusy" @dirty-change="authorDirty = $event" @submit="saveAuthor" @cancel="authorModal?.requestClose()" />
      </AppModal>
      <p v-if="authorLoading">正在加载作者…</p>
      <p v-else-if="!authorError && authors.length === 0">未找到作者。</p>
      <table v-else>
        <thead><tr><th>显示姓名</th><th>ORCID</th><th>状态</th><th>操作</th></tr></thead>
        <tbody><tr v-for="author in authors" :key="author.id">
          <td>{{ author.display_name }}</td><td>{{ author.orcid ?? '—' }}</td><td>{{ displayText(AUTHOR_STATUS_LABELS, author.status) }}</td>
          <td class="table-actions">
            <RouterLink class="action-button action-button--compact action-button--view" :to="`/authors/${author.id}`">查看</RouterLink>
            <RouterLink class="action-button action-button--compact action-button--permission" :to="`/authors/${author.id}/authorizations`">授权</RouterLink>
            <button v-if="isAdmin" class="action-button action-button--compact action-button--danger" type="button" :data-test="`delete-author-${author.id}`" @click="requestAuthorDelete(author.id)">删除</button>
          </td>
        </tr></tbody>
      </table>
      <AppConfirmDialog
        v-model="deletingAuthorOpen"
        title="删除作者"
        description="历史记录将保留，但该资料会从在用列表中移除。"
        confirmation-text="我确认软删除该作者。"
        :confirmed="authorDeleteConfirmed"
        :confirm-test="`confirm-delete-author-${deletingAuthorId}`"
        confirmation-test="author-delete-confirm"
        :busy="authorBusy"
        :error="authorError"
        @update:confirmed="authorDeleteConfirmed = $event"
        @confirm="confirmAuthorDelete"
      />
      <nav class="pagination" aria-label="作者分页">
        <button class="action-button action-button--compact action-button--neutral" type="button" :disabled="authorQuery.page === 1 || authorLoading" @click="authorPage(authorQuery.page - 1)">上一页</button>
        <span>第 {{ authorQuery.page }} 页 · 共 {{ authorTotal }} 条</span>
        <button class="action-button action-button--compact action-button--neutral" type="button" data-test="next-authors" :disabled="authorQuery.page * authorQuery.page_size >= authorTotal || authorLoading" @click="authorPage(authorQuery.page + 1)">下一页</button>
      </nav>
    </section>

    <section v-else aria-label="单位管理">
      <div class="toolbar">
        <label>搜索名称<input v-model="institutionQuery.name" @change="institutionQuery.page = 1; loadInstitutions()"></label>
        <label>排序<select v-model="institutionQuery.sort" @change="institutionSortChanged"><option value="name">名称</option><option value="created_at">创建时间</option><option value="updated_at">更新时间</option></select></label>
        <label>顺序<select v-model="institutionQuery.order" @change="institutionSortChanged"><option value="asc">升序</option><option value="desc">降序</option></select></label>
        <button v-if="isAdmin" class="action-button action-button--create" type="button" data-test="add-institution" @click="openInstitutionForm()">添加单位</button>
      </div>
      <p v-if="institutionError" class="form-error" role="alert">{{ institutionError }}</p>
      <AppModal ref="institutionModal" v-model="showInstitutionForm" :title="editingInstitutionId ? '编辑单位' : '添加单位'" description="维护单位基础信息与地区资料。" width="760px" :busy="institutionBusy" :dirty="() => institutionGuard.dirty.value" :error="institutionError">
        <form data-test="institution-form" class="stacked-form" novalidate @submit.prevent="saveInstitution">
          <div class="form-grid">
            <label>名称<input v-model="institutionForm.name" data-test="institution-name" required maxlength="255"></label>
            <label>类型<input v-model="institutionForm.institution_type" maxlength="32"></label>
            <label>网站<input v-model="institutionForm.website_url" data-test="institution-website" type="url"></label>
            <label>国家代码<select v-model="institutionForm.country_code" data-test="institution-country"><option value="">未设置</option><option v-for="option in institutionCountryOptions" :key="option.code" :value="option.code">{{ option.name }}（{{ option.code }}）</option></select></label>
            <label>省<input v-model="institutionForm.region" data-test="institution-region" maxlength="128"></label>
            <label>城市<input v-model="institutionForm.city" maxlength="128"></label>
            <label>邮编<input v-model="institutionForm.postal_code" data-test="institution-postal-code" maxlength="32"></label>
          </div>
          <div class="form-actions">
            <button class="action-button action-button--create" type="submit" :disabled="institutionBusy">保存单位</button>
            <button class="action-button action-button--neutral" type="button" @click="institutionModal?.requestClose()">取消</button>
          </div>
        </form>
      </AppModal>
      <p v-if="institutionLoading">正在加载单位…</p>
      <p v-else-if="!institutionError && institutions.length === 0">未找到单位。</p>
      <table v-else>
        <thead><tr><th>名称</th><th>类型</th><th>城市</th><th>国家</th><th>网站</th><th v-if="isAdmin">操作</th></tr></thead>
        <tbody><tr v-for="institution in institutions" :key="institution.id">
          <td>{{ institution.name }}</td><td>{{ institution.institution_type ?? '—' }}</td><td>{{ institution.city ?? '—' }}</td><td>{{ institution.country_code ?? '—' }}</td>
          <td><template v-if="institution.website_url"><a v-if="safeResourceUrl(institution.website_url)" class="action-button action-button--compact action-button--view" :href="safeResourceUrl(institution.website_url) ?? undefined" rel="noopener noreferrer" target="_blank">网站</a><span v-else>{{ institution.website_url }}</span></template><span v-else>—</span></td>
          <td v-if="isAdmin"><button class="action-button action-button--compact action-button--edit" type="button" :data-test="`edit-institution-${institution.id}`" @click="openInstitutionForm(institution)">编辑</button><button class="action-button action-button--compact action-button--danger" type="button" :data-test="`delete-institution-${institution.id}`" @click="requestInstitutionDelete(institution.id)">删除</button></td>
        </tr></tbody>
      </table>
      <AppConfirmDialog
        v-model="deletingInstitutionOpen"
        title="删除单位"
        description="单位将从在用列表中移除，现有作者关联需另行管理。"
        confirmation-text="我确认软删除该单位。"
        :confirmed="institutionDeleteConfirmed"
        :confirm-test="`confirm-delete-institution-${deletingInstitutionId}`"
        confirmation-test="institution-delete-confirm"
        :busy="institutionBusy"
        :error="institutionError"
        @update:confirmed="institutionDeleteConfirmed = $event"
        @confirm="confirmInstitutionDelete"
      />
      <nav class="pagination" aria-label="单位分页">
        <button class="action-button action-button--compact action-button--neutral" type="button" :disabled="institutionQuery.page === 1 || institutionLoading" @click="institutionPage(institutionQuery.page - 1)">上一页</button>
        <span>第 {{ institutionQuery.page }} 页 · 共 {{ institutionTotal }} 条</span>
        <button class="action-button action-button--compact action-button--neutral" type="button" :disabled="institutionQuery.page * institutionQuery.page_size >= institutionTotal || institutionLoading" @click="institutionPage(institutionQuery.page + 1)">下一页</button>
      </nav>
    </section>
  </section>
</template>
