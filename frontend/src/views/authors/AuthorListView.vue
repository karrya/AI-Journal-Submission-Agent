<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  createAuthorProfile,
  deleteAuthor,
  listAuthors,
  type AuthorListQuery,
  type AuthorProfileCreate,
  type AuthorProfileUpdate,
  type AuthorResponse,
  type SortOrder,
} from '../../api/authors'
import { getSafeRequestId } from '../../api/client'
import AuthorForm from '../../components/AuthorForm.vue'
import { emptyAuthorProfileForm } from '../../components/authorFormState'
import AppModal from '../../components/AppModal.vue'
import AppConfirmDialog from '../../components/AppConfirmDialog.vue'
import { useAuthStore } from '../../stores/auth'
import { AUTHOR_STATUS_LABELS, displayText } from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const auth = useAuthStore()
const isAdmin = computed(() => auth.user?.roles.includes('system_admin') ?? false)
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
const formState = reactive(emptyAuthorProfileForm())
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

function openAuthorForm(): void {
  authorError.value = ''
  Object.assign(formState, emptyAuthorProfileForm())
  authorDirty.value = false
  showAuthorForm.value = true
}

async function saveAuthor(payload: AuthorProfileCreate | AuthorProfileUpdate): Promise<void> {
  if (authorBusy.value) return
  authorBusy.value = true
  authorError.value = ''
  try {
    const result = await createAuthorProfile(payload as AuthorProfileCreate)
    authors.value = [result, ...authors.value.filter((item) => item.id !== result.id)]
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

onMounted(() => void loadAuthors())
</script>

<template>
  <section class="management-page" aria-labelledby="author-list-title">
    <h1 id="author-list-title">作者信息</h1>
    <div class="toolbar">
      <label>搜索姓名<input v-model="authorQuery.name" data-test="author-name-filter" @change="authorQuery.page = 1; loadAuthors()"></label>
      <label>排序<select v-model="authorQuery.sort" data-test="author-sort" @change="authorSortChanged"><option value="display_name">显示姓名</option><option value="created_at">创建时间</option><option value="updated_at">更新时间</option></select></label>
      <label>顺序<select v-model="authorQuery.order" @change="authorSortChanged"><option value="asc">升序</option><option value="desc">降序</option></select></label>
      <button v-if="isAdmin" class="action-button action-button--create" type="button" data-test="add-author" @click="openAuthorForm">添加作者</button>
    </div>
    <p v-if="authorError && !showAuthorForm" class="form-error" role="alert">{{ authorError }}</p>
    <AppModal ref="authorModal" v-model="showAuthorForm" title="添加作者" description="填写完整作者信息，保存前请逐项核对。" width="860px" :busy="authorBusy" :dirty="() => authorDirty" :error="authorError">
        <AuthorForm :form-state="formState" :initial-dirty="authorDirty" data-test="author-create-form" :submitting="authorBusy" @dirty-change="authorDirty = $event" @submit="saveAuthor" @cancel="authorModal?.requestClose()" />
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
</template>
