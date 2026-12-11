<script setup lang="ts">
import axios from 'axios'
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  createAuthorInstitution,
  createEmail,
  clearAuthorRegistrationPassword,
  deleteAuthorInstitution,
  deleteEmail,
  getAuthor,
  getAuthorRegistrationPasswordStatus,
  listAllInstitutions,
  listAuthorInstitutions,
  listEmails,
  revealAuthorRegistrationPassword,
  rolePermissions,
  setAuthorRegistrationPassword,
  updateAuthorProfile,
  updateAuthorInstitution,
  updateEmail,
  type AuthorInstitutionLinkCreate,
  type AuthorInstitutionLinkResponse,
  type AuthorInstitutionLinkUpdate,
  type AuthorProfileCreate,
  type AuthorResponse,
  type AuthorProfileUpdate,
  type EmailCreate,
  type EmailResponse,
  type EmailUpdate,
  type InstitutionSummaryResponse,
  type PermissionCode,
} from '../../api/authors'
import EmailTable from '../../components/EmailTable.vue'
import InstitutionLinkForm from '../../components/InstitutionLinkForm.vue'
import AuthorForm from '../../components/AuthorForm.vue'
import AppModal from '../../components/AppModal.vue'
import AppConfirmDialog from '../../components/AppConfirmDialog.vue'
import { getSafeRequestId } from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import { AUTHOR_STATUS_LABELS, displayText } from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const props = defineProps<{
  authorId: string
  permissions?: PermissionCode[]
}>()

const auth = useAuthStore()
const author = ref<AuthorResponse | null>(null)
const emails = ref<EmailResponse[]>([])
const institutions = ref<AuthorInstitutionLinkResponse[]>([])
const loading = ref(false)
const errorMessage = ref('')
const emailMessage = ref('')
const institutionMessage = ref('')
const emailBusy = ref(false)
const emailTableKey = ref(0)
const showAffiliationForm = ref(false)
const affiliationModal = ref<InstanceType<typeof AppModal> | null>(null)
const affiliationBusy = ref(false)
const affiliationError = ref('')
const institutionOptions = ref<InstitutionSummaryResponse[]>([])
const institutionOptionsLoaded = ref(false)
const showAuthorForm = ref(false)
const authorModal = ref<InstanceType<typeof AppModal> | null>(null)
const authorDirty = ref(false)
const authorBusy = ref(false)
const authorMutationError = ref('')
const showRegistrationPassword = ref(false)
const registrationPasswordStatusLoaded = ref(false)
const registrationPasswordSet = ref(false)
const registrationPassword = ref('')
const registrationPasswordBusy = ref(false)
const registrationPasswordMessage = ref('')
const registrationPasswordError = ref('')
const registrationPasswordRevealed = ref(false)
const revealedRegistrationPassword = ref('')
const editingLink = ref<AuthorInstitutionLinkResponse | null>(null)
const deletingLinkId = ref<string | null>(null)
const affiliationDeleteConfirmed = ref(false)
const affiliationDirty = ref(false)
const deletingLinkOpen = computed({
  get: () => deletingLinkId.value !== null,
  set: (open: boolean) => { if (!open) deletingLinkId.value = null },
})
let loadSequence = 0

const effectivePermissions = computed(() => props.permissions ?? rolePermissions(auth.user?.roles ?? []))
const canReadEmails = computed(() => effectivePermissions.value.includes('author:email:read'))
const canReadInstitutions = computed(() => effectivePermissions.value.includes('author:profile:read'))
const canManage = computed(() => canReadInstitutions.value && effectivePermissions.value.includes('author:profile:update'))

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

function isForbidden(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 403
}

function isCurrent(sequence: number, authorId: string): boolean {
  return sequence === loadSequence && authorId === props.authorId
}

async function load(): Promise<void> {
  const sequence = ++loadSequence
  const authorId = props.authorId
  loading.value = true
  authorBusy.value = false
  emailBusy.value = false
  affiliationBusy.value = false
  author.value = null
  emails.value = []
  institutions.value = []
  showAuthorForm.value = false
  showAffiliationForm.value = false
  editingLink.value = null
  deletingLinkId.value = null
  showRegistrationPassword.value = false
  registrationPasswordStatusLoaded.value = false
  registrationPasswordSet.value = false
  registrationPassword.value = ''
  registrationPasswordMessage.value = ''
  registrationPasswordError.value = ''
  registrationPasswordRevealed.value = false
  revealedRegistrationPassword.value = ''
  errorMessage.value = ''
  emailMessage.value = canReadEmails.value ? '' : '当前没有查看邮箱的权限。'
  institutionMessage.value = canReadInstitutions.value ? '' : '当前没有查看单位的权限。'
  try {
    const result = await getAuthor(authorId)
    if (!isCurrent(sequence, authorId)) return
    author.value = result
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      errorMessage.value = safeError(error, '无法加载该作者。')
      loading.value = false
    }
    return
  }

  const requests: Promise<void>[] = []
  if (canReadEmails.value) {
    requests.push(listEmails(authorId).then((page) => {
      if (isCurrent(sequence, authorId)) emails.value = page.items
    }).catch((error: unknown) => {
      if (!isCurrent(sequence, authorId)) return
      emails.value = []
      emailMessage.value = isForbidden(error)
        ? '无法查看该作者的邮箱。'
        : safeError(error, '无法加载邮箱。')
    }))
  }
  if (canReadInstitutions.value) {
    requests.push(listAuthorInstitutions(authorId).then((page) => {
      if (isCurrent(sequence, authorId)) institutions.value = page.items
    }).catch((error: unknown) => {
      if (!isCurrent(sequence, authorId)) return
      institutions.value = []
      institutionMessage.value = isForbidden(error)
        ? '无法查看该作者的单位。'
        : safeError(error, '无法加载单位。')
    }))
  }
  await Promise.all(requests)
  if (sequence === loadSequence) loading.value = false
}

async function saveAuthor(payload: AuthorProfileCreate | AuthorProfileUpdate): Promise<void> {
  if (authorBusy.value || !canManage.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  authorBusy.value = true
  authorMutationError.value = ''
  try {
    const result = await updateAuthorProfile(authorId, payload as AuthorProfileUpdate)
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    author.value = result
    showAuthorForm.value = false
    showSaveSuccess()
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      authorMutationError.value = safeError(error, '无法更新作者。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) authorBusy.value = false
  }
}

async function openRegistrationPassword(): Promise<void> {
  showRegistrationPassword.value = true
  if (registrationPasswordStatusLoaded.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  registrationPasswordBusy.value = true
  registrationPasswordError.value = ''
  try {
    const status = await getAuthorRegistrationPasswordStatus(authorId)
    if (!isCurrent(sequence, authorId)) return
    registrationPasswordSet.value = status.set
    registrationPasswordStatusLoaded.value = true
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      registrationPasswordError.value = safeError(
        error,
        '无法读取注册密码状态。',
      )
    }
  } finally {
    if (isCurrent(sequence, authorId)) registrationPasswordBusy.value = false
  }
}

async function saveRegistrationPassword(): Promise<void> {
  if (
    registrationPasswordBusy.value
    || !canManage.value
    || registrationPassword.value.length < 8
  ) return
  const sequence = loadSequence
  const authorId = props.authorId
  registrationPasswordBusy.value = true
  registrationPasswordError.value = ''
  registrationPasswordMessage.value = ''
  const submittedPassword = registrationPassword.value
  try {
    const status = await setAuthorRegistrationPassword(
      authorId,
      submittedPassword,
    )
    if (!isCurrent(sequence, authorId)) return
    registrationPasswordSet.value = status.set
    registrationPasswordStatusLoaded.value = true
    registrationPassword.value = ''
    revealedRegistrationPassword.value = submittedPassword
    registrationPasswordRevealed.value = true
    registrationPasswordMessage.value = '注册密码已加密保存到数据库；创建注册任务时会优先使用它。'
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      registrationPasswordError.value = safeError(
        error,
        '无法保存注册密码。',
      )
    }
  } finally {
    if (isCurrent(sequence, authorId)) registrationPasswordBusy.value = false
  }
}

async function revealRegistrationPassword(): Promise<void> {
  if (registrationPasswordBusy.value || !canManage.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  registrationPasswordBusy.value = true
  registrationPasswordError.value = ''
  try {
    const result = await revealAuthorRegistrationPassword(authorId)
    if (!isCurrent(sequence, authorId)) return
    revealedRegistrationPassword.value = result.password
    registrationPasswordRevealed.value = true
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      registrationPasswordError.value = safeError(
        error,
        '无法查看注册密码。',
      )
    }
  } finally {
    if (isCurrent(sequence, authorId)) registrationPasswordBusy.value = false
  }
}

function hideRevealedRegistrationPassword(): void {
  registrationPasswordRevealed.value = false
  revealedRegistrationPassword.value = ''
}

async function clearRegistrationPassword(): Promise<void> {
  if (registrationPasswordBusy.value || !canManage.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  registrationPasswordBusy.value = true
  registrationPasswordError.value = ''
  registrationPasswordMessage.value = ''
  try {
    const status = await clearAuthorRegistrationPassword(authorId)
    if (!isCurrent(sequence, authorId)) return
    registrationPasswordSet.value = status.set
    registrationPasswordStatusLoaded.value = true
    registrationPasswordRevealed.value = false
    revealedRegistrationPassword.value = ''
    registrationPasswordMessage.value = '已清除保存的注册密码。'
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      registrationPasswordError.value = safeError(
        error,
        '无法清除注册密码。',
      )
    }
  } finally {
    if (isCurrent(sequence, authorId)) registrationPasswordBusy.value = false
  }
}

async function refreshEmails(sequence: number, authorId: string): Promise<void> {
  try {
    const page = await listEmails(authorId)
    if (!isCurrent(sequence, authorId) || !canReadEmails.value) return
    emails.value = page.items
    emailMessage.value = ''
  } catch (error) {
    if (!isCurrent(sequence, authorId)) return
    emails.value = []
    emailMessage.value = isForbidden(error)
      ? '无法查看该作者的邮箱。'
      : safeError(error, '无法加载邮箱。')
  }
}

async function createEmailBinding(payload: EmailCreate): Promise<void> {
  if (emailBusy.value || !canManage.value || !canReadEmails.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  emailBusy.value = true
  emailMessage.value = ''
  try {
    await createEmail(authorId, payload)
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    await refreshEmails(sequence, authorId)
    if (isCurrent(sequence, authorId)) {
      emailTableKey.value += 1
      showSaveSuccess()
    }
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      emailMessage.value = safeError(error, '无法创建邮箱绑定。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) emailBusy.value = false
  }
}

async function updateEmailBinding(change: { emailId: string; payload: EmailUpdate }): Promise<void> {
  if (emailBusy.value || !canManage.value || !canReadEmails.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  emailBusy.value = true
  emailMessage.value = ''
  try {
    await updateEmail(authorId, change.emailId, change.payload)
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    await refreshEmails(sequence, authorId)
    if (isCurrent(sequence, authorId)) {
      emailTableKey.value += 1
      showSaveSuccess()
    }
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      emailMessage.value = safeError(error, '无法更新邮箱绑定。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) emailBusy.value = false
  }
}

async function deleteEmailBinding(change: { emailId: string; confirm_email_binding: true }): Promise<void> {
  if (emailBusy.value || !canManage.value || !canReadEmails.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  emailBusy.value = true
  emailMessage.value = ''
  try {
    await deleteEmail(authorId, change.emailId)
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    await refreshEmails(sequence, authorId)
    if (isCurrent(sequence, authorId)) emailTableKey.value += 1
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      emailMessage.value = safeError(error, '无法解绑邮箱。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) emailBusy.value = false
  }
}

function preserveCurrentInstitution(link?: AuthorInstitutionLinkResponse): void {
  if (!link || institutionOptions.value.some((option) => option.id === link.institution_id)) return
  institutionOptions.value = [...institutionOptions.value, {
    id: link.institution_id,
    name: link.institution_name,
    city: link.city,
    country_code: link.country_code,
  }]
}

async function openAffiliationForm(link?: AuthorInstitutionLinkResponse): Promise<void> {
  if (!canManage.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  showAffiliationForm.value = true
  editingLink.value = link ?? null
  deletingLinkId.value = null
  affiliationError.value = ''
  if (institutionOptionsLoaded.value) {
    preserveCurrentInstitution(link)
    return
  }
  try {
    const options = await listAllInstitutions()
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    institutionOptions.value = options
    institutionOptionsLoaded.value = true
    preserveCurrentInstitution(link)
  } catch (error) {
    if (!isCurrent(sequence, authorId)) return
    institutionOptions.value = []
    institutionOptionsLoaded.value = false
    preserveCurrentInstitution(link)
    affiliationError.value = safeError(error, '无法加载单位选项。')
  }
}

async function refreshInstitutions(sequence: number, authorId: string): Promise<void> {
  try {
    const page = await listAuthorInstitutions(authorId)
    if (!isCurrent(sequence, authorId) || !canReadInstitutions.value) return
    institutions.value = page.items
    institutionMessage.value = ''
  } catch (error) {
    if (!isCurrent(sequence, authorId)) return
    institutions.value = []
    institutionMessage.value = isForbidden(error)
      ? '无法查看该作者的单位。'
      : safeError(error, '无法加载单位。')
  }
}

async function saveAffiliation(
  payload: AuthorInstitutionLinkCreate | AuthorInstitutionLinkUpdate,
): Promise<void> {
  if (affiliationBusy.value || !canManage.value) return
  const sequence = loadSequence
  const authorId = props.authorId
  const linkId = editingLink.value?.id ?? null
  affiliationBusy.value = true
  affiliationError.value = ''
  try {
    if (linkId) {
      await updateAuthorInstitution(
        authorId,
        linkId,
        payload as AuthorInstitutionLinkUpdate,
      )
    } else {
      await createAuthorInstitution(authorId, payload as AuthorInstitutionLinkCreate)
    }
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    await refreshInstitutions(sequence, authorId)
    if (!isCurrent(sequence, authorId)) return
    showAffiliationForm.value = false
    editingLink.value = null
    showSaveSuccess()
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      affiliationError.value = safeError(error, '无法保存单位关联。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) affiliationBusy.value = false
  }
}

function startAffiliationDelete(linkId: string): void {
  if (!canManage.value) return
  deletingLinkId.value = linkId
  affiliationDeleteConfirmed.value = false
  showAffiliationForm.value = false
  affiliationError.value = ''
}

async function confirmAffiliationDelete(): Promise<void> {
  if (!deletingLinkId.value || affiliationBusy.value || !canManage.value) return
  if (!affiliationDeleteConfirmed.value) {
    affiliationError.value = '删除前请单独确认移除单位关联。'
    return
  }
  const sequence = loadSequence
  const authorId = props.authorId
  const linkId = deletingLinkId.value
  affiliationBusy.value = true
  affiliationError.value = ''
  try {
    await deleteAuthorInstitution(authorId, linkId)
    if (!isCurrent(sequence, authorId) || !canManage.value) return
    await refreshInstitutions(sequence, authorId)
    if (isCurrent(sequence, authorId)) deletingLinkId.value = null
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      affiliationError.value = safeError(error, '无法移除单位关联。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) affiliationBusy.value = false
  }
}

watch([() => props.authorId, effectivePermissions], () => void load(), { immediate: true, deep: true })
</script>

<template>
  <section class="management-page" aria-labelledby="author-detail-title">
    <RouterLink class="action-button action-button--neutral" to="/authors">返回作者列表</RouterLink>
    <h1 id="author-detail-title">作者详情</h1>
    <p v-if="loading">正在加载作者…</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <template v-if="author">
      <dl class="detail-grid">
        <div><dt>显示姓名</dt><dd>{{ author.display_name }}</dd></div>
        <div v-if="author.given_name != null"><dt>名</dt><dd>{{ author.given_name }}</dd></div>
        <div v-if="author.middle_name != null"><dt>中间名</dt><dd>{{ author.middle_name }}</dd></div>
        <div v-if="author.family_name != null"><dt>姓</dt><dd>{{ author.family_name }}</dd></div>
        <div v-if="author.orcid != null"><dt>ORCID</dt><dd>{{ author.orcid }}</dd></div>
        <div><dt>状态</dt><dd>{{ displayText(AUTHOR_STATUS_LABELS, author.status) }}</dd></div>
        <div v-if="author.phone_country_code != null"><dt>电话国家代码</dt><dd>{{ author.phone_country_code }}</dd></div>
        <div v-if="author.phone_number != null"><dt>电话号码</dt><dd>{{ author.phone_number }}</dd></div>
        <div v-if="author.notes != null"><dt>备注</dt><dd>{{ author.notes }}</dd></div>
      </dl>
      <button v-if="canManage && !showAuthorForm" class="action-button action-button--edit" type="button" data-test="edit-author" @click="showAuthorForm = true">编辑作者</button>
      <p v-if="authorMutationError" class="form-error" role="alert">{{ authorMutationError }}</p>
      <AppModal ref="authorModal" v-model="showAuthorForm" title="编辑作者" description="更新作者身份资料，保存前请核对变更。" width="720px" :busy="authorBusy" :dirty="() => authorDirty" :error="authorMutationError">
        <AuthorForm
          data-test="author-edit-form"
          :author="author"
          :submitting="authorBusy"
          @dirty-change="authorDirty = $event"
          @submit="saveAuthor"
          @cancel="authorModal?.requestClose()"
        />
      </AppModal>
    </template>

    <section v-if="canManage" aria-labelledby="registration-password-title">
      <h2 id="registration-password-title">期刊注册密码</h2>
      <p>创建注册任务时优先使用这里保存的密码；密码加密后写入数据库，不会明文存储，可随时查看或清除。</p>
      <button
        v-if="!showRegistrationPassword"
        class="action-button action-button--edit"
        type="button"
        data-test="open-registration-password"
        @click="openRegistrationPassword"
      >
        设置注册密码
      </button>
      <div v-else class="stacked-form">
        <p v-if="registrationPasswordMessage" role="status">{{ registrationPasswordMessage }}</p>
        <p v-if="registrationPasswordError" class="form-error" role="alert">{{ registrationPasswordError }}</p>
        <p v-if="registrationPasswordStatusLoaded">
          当前状态：{{ registrationPasswordSet ? '已加密保存到数据库' : '尚未设置' }}
        </p>
        <label>
          新密码
          <input
            v-model="registrationPassword"
            data-test="author-registration-password"
            type="password"
            autocomplete="new-password"
            minlength="8"
            maxlength="128"
          >
        </label>
        <button
          class="action-button action-button--edit"
          type="button"
          data-test="save-author-registration-password"
          :disabled="registrationPasswordBusy || registrationPassword.length < 8"
          @click="saveRegistrationPassword"
        >
          保存密码
        </button>
        <button
          v-if="registrationPasswordSet"
          class="action-button action-button--danger"
          type="button"
          data-test="clear-author-registration-password"
          :disabled="registrationPasswordBusy"
          @click="clearRegistrationPassword"
        >
          清除已保存密码
        </button>
        <div v-if="registrationPasswordRevealed" data-test="revealed-registration-password">
          <p>
            已保存密码：<code>{{ revealedRegistrationPassword }}</code>
          </p>
          <button
            class="text-button"
            type="button"
            data-test="hide-author-registration-password"
            @click="hideRevealedRegistrationPassword"
          >
            隐藏密码
          </button>
        </div>
        <button
          v-else-if="registrationPasswordSet"
          class="text-button"
          type="button"
          data-test="reveal-author-registration-password"
          :disabled="registrationPasswordBusy"
          @click="revealRegistrationPassword"
        >
          查看已保存密码
        </button>
      </div>
    </section>

    <section aria-labelledby="email-title">
      <h2 id="email-title">邮箱</h2>
      <p v-if="emailMessage" role="status">{{ emailMessage }}</p>
      <EmailTable
        v-if="canReadEmails"
        :key="`${authorId}-${emailTableKey}`"
        :emails="emails"
        :can-manage="canManage"
        :busy="emailBusy"
        :request-error="emailMessage"
        :suppress-empty-state="Boolean(emailMessage)"
        @create="createEmailBinding"
        @update="updateEmailBinding"
        @delete="deleteEmailBinding"
      />
      <p v-else-if="!emailMessage">当前没有查看邮箱的权限。</p>
    </section>

    <section aria-labelledby="institution-title">
      <h2 id="institution-title">单位</h2>
      <p v-if="institutionMessage" role="status">{{ institutionMessage }}</p>
      <p v-else-if="!loading && institutions.length === 0">暂无单位关联。</p>
      <table v-else>
        <thead><tr><th>单位</th><th>院系</th><th>职务</th><th>当前单位</th><th v-if="canManage">操作</th></tr></thead>
        <tbody><tr v-for="link in institutions" :key="link.id">
          <td>{{ link.institution_name }}</td><td>{{ link.department ?? '—' }}</td><td>{{ link.position_title ?? '—' }}</td><td>{{ link.is_current ? '是' : '否' }}</td>
          <td v-if="canManage">
            <button class="action-button action-button--compact action-button--edit" type="button" :data-test="`edit-affiliation-${link.id}`" @click="openAffiliationForm(link)">编辑</button>
            <button class="action-button action-button--compact action-button--danger" type="button" :data-test="`delete-affiliation-${link.id}`" @click="startAffiliationDelete(link.id)">移除</button>
          </td>
        </tr></tbody>
      </table>
      <button v-if="canManage && !showAffiliationForm" class="action-button action-button--create" type="button" data-test="add-affiliation" @click="openAffiliationForm()">添加单位关联</button>
      <p v-if="affiliationError" class="form-error" role="alert">{{ affiliationError }}</p>
      <AppConfirmDialog
        v-model="deletingLinkOpen"
        title="移除单位关联"
        description="该单位将从当前作者的关联资料中移除，历史记录仍会保留。"
        confirmation-text="我确认移除该单位关联。"
        confirm-label="确认移除"
        :confirmed="affiliationDeleteConfirmed"
        :confirm-test="`confirm-delete-affiliation-${deletingLinkId}`"
        confirmation-test="affiliation-delete-confirm"
        :busy="affiliationBusy"
        :error="affiliationError"
        @update:confirmed="affiliationDeleteConfirmed = $event"
        @confirm="confirmAffiliationDelete"
      />
      <AppModal ref="affiliationModal" v-model="showAffiliationForm" :title="editingLink ? '编辑单位关联' : '添加单位关联'" description="维护作者单位、职务与有效期信息。" width="760px" :busy="affiliationBusy" :dirty="() => affiliationDirty" :error="affiliationError">
        <InstitutionLinkForm
          data-test="affiliation-form"
          :institutions="institutionOptions"
          :link="editingLink"
          :submitting="affiliationBusy"
          @dirty-change="affiliationDirty = $event"
          @submit="saveAffiliation"
          @cancel="affiliationModal?.requestClose()"
        />
      </AppModal>
    </section>
  </section>
</template>
