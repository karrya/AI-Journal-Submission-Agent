<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import {
  getAuthor,
  getAuthorProfile,
  rolePermissions,
  updateAuthorProfile,
  type AuthorProfileCreate,
  type AuthorProfileResponse,
  type AuthorProfileUpdate,
  type AuthorResponse,
  type PermissionCode,
} from '../../api/authors'
import AuthorForm from '../../components/AuthorForm.vue'
import { authorProfileFormFromResponse, emptyAuthorProfileForm } from '../../components/authorFormState'
import AppModal from '../../components/AppModal.vue'
import { getSafeRequestId } from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import { AUTHOR_GENDER_LABELS, AUTHOR_STATUS_LABELS, displayText } from '../../utils/display'
import { showSaveSuccess } from '../../utils/feedback'

const props = defineProps<{
  authorId: string
  permissions?: PermissionCode[]
}>()

const auth = useAuthStore()
const author = ref<AuthorResponse | AuthorProfileResponse | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const showAuthorForm = ref(false)
const formState = reactive(emptyAuthorProfileForm())
const authorModal = ref<InstanceType<typeof AppModal> | null>(null)
const authorDirty = ref(false)
const authorBusy = ref(false)
const authorMutationError = ref('')
let loadSequence = 0

const effectivePermissions = computed(() => props.permissions ?? rolePermissions(auth.user?.roles ?? []))
const canReadEmails = computed(() => effectivePermissions.value.includes('author:email:read'))
const canManage = computed(() => (
  effectivePermissions.value.includes('author:profile:read')
  && effectivePermissions.value.includes('author:profile:update')
  && canReadEmails.value
))
const isAggregate = computed(() => (
  author.value !== null && 'registration_password_set' in author.value
))
const editableAuthor = computed(() => (
  isAggregate.value ? author.value as AuthorProfileResponse : null
))

function safeError(error: unknown, fallback: string): string {
  const requestId = getSafeRequestId(error)
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

function isCurrent(sequence: number, authorId: string): boolean {
  return sequence === loadSequence && authorId === props.authorId
}

async function load(): Promise<void> {
  const sequence = ++loadSequence
  const authorId = props.authorId
  loading.value = true
  authorBusy.value = false
  author.value = null
  showAuthorForm.value = false
  errorMessage.value = ''
  authorMutationError.value = ''
  try {
    const result = canReadEmails.value
      ? await getAuthorProfile(authorId)
      : await getAuthor(authorId)
    if (isCurrent(sequence, authorId)) author.value = result
  } catch (error) {
    if (isCurrent(sequence, authorId)) {
      errorMessage.value = safeError(error, '无法加载该作者。')
    }
  } finally {
    if (isCurrent(sequence, authorId)) loading.value = false
  }
}

function openAuthorForm(): void {
  if (!editableAuthor.value) return
  Object.assign(formState, authorProfileFormFromResponse(editableAuthor.value))
  authorDirty.value = false
  authorMutationError.value = ''
  showAuthorForm.value = true
}

async function saveAuthor(payload: AuthorProfileCreate | AuthorProfileUpdate): Promise<void> {
  if (authorBusy.value || !canManage.value || !isAggregate.value) return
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

function verificationLabel(): string {
  if (!isAggregate.value) return ''
  const status = (author.value as AuthorProfileResponse).email_verification_status
  return status === 'verified' ? '已验证' : '未验证'
}

function authorizationLabel(): string {
  if (!isAggregate.value) return ''
  const status = (author.value as AuthorProfileResponse).email_authorization_status
  return status === 'authorized' ? '已授权' : status === 'revoked' ? '已撤销' : '未确认'
}

watch(() => props.authorId, () => void load(), { immediate: true })
</script>

<template>
  <section class="management-page" aria-labelledby="author-detail-title">
    <div class="toolbar">
      <RouterLink class="action-button action-button--neutral" to="/authors">返回作者列表</RouterLink>
      <RouterLink class="action-button action-button--permission" :to="`/authors/${authorId}/authorizations`">管理授权</RouterLink>
    </div>
    <h1 id="author-detail-title">作者信息</h1>
    <p v-if="loading">正在加载作者信息…</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <template v-if="author">
      <section aria-labelledby="identity-title">
        <div class="section-heading">
          <h2 id="identity-title">姓名信息</h2>
          <button v-if="canManage && isAggregate" class="action-button action-button--edit" type="button" data-test="edit-author" @click="openAuthorForm">编辑作者信息</button>
        </div>
        <dl class="detail-grid">
          <div><dt>中文姓名</dt><dd>{{ author.display_name }}</dd></div>
          <div v-if="author.english_display_name"><dt>英文署名</dt><dd>{{ author.english_display_name }}</dd></div>
          <div v-if="author.salutation"><dt>称谓（Prefix）</dt><dd data-test="detail-salutation">{{ author.salutation }}</dd></div>
          <div v-if="author.family_name"><dt>英文姓</dt><dd>{{ author.family_name }}</dd></div>
          <div v-if="author.given_name"><dt>英文名</dt><dd>{{ author.given_name }}</dd></div>
          <div v-if="author.orcid"><dt>ORCID</dt><dd>{{ author.orcid }}</dd></div>
          <div><dt>状态</dt><dd>{{ displayText(AUTHOR_STATUS_LABELS, author.status) }}</dd></div>
          <div v-if="author.phone_number"><dt>电话</dt><dd>{{ author.phone_country_code }} {{ author.phone_number }}</dd></div>
        </dl>
      </section>

      <section
        v-if="author.birth_date || author.gender || author.ethnicity_zh || author.ethnicity_en || author.native_place_zh || author.native_place_en"
        aria-labelledby="personal-background-title"
      >
        <h2 id="personal-background-title">个人背景</h2>
        <dl class="detail-grid">
          <div v-if="author.birth_date"><dt>出生年月/日期</dt><dd data-test="detail-birth-date">{{ author.birth_date }}</dd></div>
          <div v-if="author.gender"><dt>性别</dt><dd data-test="detail-gender">{{ displayText(AUTHOR_GENDER_LABELS, author.gender) }}</dd></div>
          <div v-if="author.ethnicity_zh"><dt>民族（中文）</dt><dd>{{ author.ethnicity_zh }}</dd></div>
          <div v-if="author.ethnicity_en"><dt>民族（英文）</dt><dd>{{ author.ethnicity_en }}</dd></div>
          <div v-if="author.native_place_zh"><dt>籍贯（中文）</dt><dd>{{ author.native_place_zh }}</dd></div>
          <div v-if="author.native_place_en"><dt>籍贯（英文）</dt><dd>{{ author.native_place_en }}</dd></div>
        </dl>
      </section>

      <section v-if="author.affiliation_zh || author.affiliation_en" aria-labelledby="affiliation-title">
        <h2 id="affiliation-title">单位信息</h2>
        <dl class="detail-grid">
          <div v-if="author.affiliation_zh"><dt>中文单位</dt><dd class="multiline-text">{{ author.affiliation_zh }}</dd></div>
          <div v-if="author.affiliation_en"><dt>英文单位</dt><dd class="multiline-text">{{ author.affiliation_en }}</dd></div>
          <div v-if="author.department_zh"><dt>院系/部门（中文）</dt><dd>{{ author.department_zh }}</dd></div>
          <div v-if="author.department_en"><dt>院系/部门（英文）</dt><dd>{{ author.department_en }}</dd></div>
        </dl>
      </section>

      <section aria-labelledby="contact-address-title" data-test="contact-address-section">
        <h2 id="contact-address-title">投稿联系地址</h2>
        <dl
          v-if="author.address_line1 || author.address_line2 || author.city || author.region || author.postal_code || author.country_code"
          class="detail-grid"
        >
          <div v-if="author.address_line1"><dt>地址第一行</dt><dd data-test="detail-address-line1">{{ author.address_line1 }}</dd></div>
          <div v-if="author.address_line2"><dt>地址第二行</dt><dd>{{ author.address_line2 }}</dd></div>
          <div v-if="author.city"><dt>城市</dt><dd>{{ author.city }}</dd></div>
          <div v-if="author.region"><dt>省/州</dt><dd>{{ author.region }}</dd></div>
          <div v-if="author.postal_code"><dt>邮政编码</dt><dd>{{ author.postal_code }}</dd></div>
          <div v-if="author.country_code"><dt>国家/地区代码</dt><dd>{{ author.country_code }}</dd></div>
        </dl>
        <p v-else class="form-hint" data-test="contact-address-empty">
          尚未填写投稿联系地址，请点击“编辑作者信息”补充。
        </p>
      </section>

      <section v-if="author.biography_zh || author.biography_en" aria-labelledby="biography-title">
        <h2 id="biography-title">作者简介</h2>
        <dl class="detail-grid">
          <div v-if="author.biography_zh"><dt>中文简介</dt><dd class="multiline-text">{{ author.biography_zh }}</dd></div>
          <div v-if="author.biography_en"><dt>英文简介</dt><dd class="multiline-text">{{ author.biography_en }}</dd></div>
        </dl>
      </section>

      <section
        v-if="author.degree_zh || author.degree_en || author.professional_title_zh || author.professional_title_en || author.research_areas_zh?.length || author.research_areas_en?.length"
        aria-labelledby="academic-profile-title"
      >
        <h2 id="academic-profile-title">学术信息</h2>
        <dl class="detail-grid">
          <div v-if="author.degree_zh"><dt>学位（中文）</dt><dd>{{ author.degree_zh }}</dd></div>
          <div v-if="author.degree_en"><dt>学位（英文）</dt><dd>{{ author.degree_en }}</dd></div>
          <div v-if="author.professional_title_zh"><dt>职称（中文）</dt><dd>{{ author.professional_title_zh }}</dd></div>
          <div v-if="author.professional_title_en"><dt>职称（英文）</dt><dd>{{ author.professional_title_en }}</dd></div>
          <div v-if="author.research_areas_zh?.length"><dt>研究方向（中文）</dt><dd data-test="detail-research-areas-zh">{{ author.research_areas_zh.join('；') }}</dd></div>
          <div v-if="author.research_areas_en?.length"><dt>研究方向（英文）</dt><dd data-test="detail-research-areas-en">{{ author.research_areas_en.join('；') }}</dd></div>
        </dl>
      </section>

      <section v-if="isAggregate" aria-labelledby="registration-title">
        <h2 id="registration-title">注册信息</h2>
        <dl class="detail-grid">
          <div><dt>主邮箱 / 注册邮箱</dt><dd>{{ (author as AuthorProfileResponse).primary_email ?? '—' }}</dd></div>
          <div><dt>邮箱验证状态</dt><dd>{{ verificationLabel() }}</dd></div>
          <div><dt>邮箱授权状态</dt><dd>{{ authorizationLabel() }}</dd></div>
          <div><dt>投稿平台注册密码</dt><dd>{{ (author as AuthorProfileResponse).registration_password_set ? '已设置' : '未设置' }}</dd></div>
        </dl>
      </section>

      <section v-if="author.notes" aria-labelledby="notes-title">
        <h2 id="notes-title">内部备注</h2>
        <p class="multiline-text">{{ author.notes }}</p>
      </section>

      <p v-if="!canReadEmails && effectivePermissions.includes('author:profile:update')" class="form-hint">
        缺少邮箱读取权限，不能编辑完整作者信息。
      </p>
    </template>

    <AppModal ref="authorModal" v-model="showAuthorForm" title="编辑作者信息" description="维护中英文资料、注册邮箱和密码。" width="860px" :busy="authorBusy" :dirty="() => authorDirty" :error="authorMutationError">
      <AuthorForm
        v-if="editableAuthor"
        :author="editableAuthor"
        :form-state="formState"
        :initial-dirty="authorDirty"
        data-test="author-edit-form"
        :submitting="authorBusy"
        @dirty-change="authorDirty = $event"
        @submit="saveAuthor"
        @cancel="authorModal?.requestClose()"
      />
    </AppModal>
  </section>
</template>
