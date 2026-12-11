<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import type {
  AuthorProfileCreate,
  AuthorProfileImportDraft,
  AuthorProfileResponse,
  AuthorProfileUpdate,
} from '../api/authors'
import AuthorProfileImport from './AuthorProfileImport.vue'
import { useDirtyGuard } from '../composables/useDirtyGuard'

const props = withDefaults(defineProps<{
  author?: AuthorProfileResponse | null
  submitting?: boolean
}>(), {
  author: null,
  submitting: false,
})

const emit = defineEmits<{
  submit: [payload: AuthorProfileCreate | AuthorProfileUpdate]
  cancel: []
  'dirty-change': [dirty: boolean]
}>()

interface FormState {
  display_name: string
  english_display_name: string
  given_name: string
  middle_name: string
  family_name: string
  orcid: string
  phone_country_code: string
  phone_number: string
  affiliation_zh: string
  affiliation_en: string
  biography_zh: string
  biography_en: string
  notes: string
  status: 'active' | 'inactive'
  primary_email: string
  email_authorized: boolean
  registration_password: string
  confirm_identity_change: boolean
  confirm_email_binding: boolean
}

const emptyForm = (): FormState => ({
  display_name: '',
  english_display_name: '',
  given_name: '',
  middle_name: '',
  family_name: '',
  orcid: '',
  phone_country_code: '',
  phone_number: '',
  affiliation_zh: '',
  affiliation_en: '',
  biography_zh: '',
  biography_en: '',
  notes: '',
  status: 'active',
  primary_email: '',
  email_authorized: false,
  registration_password: '',
  confirm_identity_change: false,
  confirm_email_binding: false,
})

const form = reactive<FormState>(emptyForm())
const errorMessage = ref('')
const englishDisplayTouched = ref(false)
const guard = useDirtyGuard(() => form)
watch(guard.dirty, (value) => emit('dirty-change', value), { immediate: true })

watch([() => form.given_name, () => form.family_name], () => {
  if (englishDisplayTouched.value) return
  form.english_display_name = [form.family_name.trim(), form.given_name.trim()]
    .filter(Boolean)
    .join(' ')
})

watch(() => props.author, (author) => {
  Object.assign(form, emptyForm(), {
    display_name: author?.display_name ?? '',
    english_display_name: author?.english_display_name ?? '',
    given_name: author?.given_name ?? '',
    middle_name: author?.middle_name ?? '',
    family_name: author?.family_name ?? '',
    orcid: author?.orcid ?? '',
    phone_country_code: author?.phone_country_code ?? '',
    phone_number: author?.phone_number ?? '',
    affiliation_zh: author?.affiliation_zh ?? '',
    affiliation_en: author?.affiliation_en ?? '',
    biography_zh: author?.biography_zh ?? '',
    biography_en: author?.biography_en ?? '',
    notes: author?.notes ?? '',
    status: author?.status ?? 'active',
    primary_email: author?.primary_email ?? '',
    email_authorized: author?.email_authorization_status === 'authorized',
  })
  englishDisplayTouched.value = Boolean(author?.english_display_name)
  guard.capture()
  errorMessage.value = ''
}, { immediate: true })

const verificationLabel = computed(() => (
  props.author?.email_verification_status === 'verified' ? '已验证' : '未验证'
))
const passwordStatusLabel = computed(() => {
  if (!props.author) return '新建时必填'
  return props.author.registration_password_set ? '已设置' : '未设置'
})

const IMPORT_FIELDS = [
  'display_name',
  'english_display_name',
  'given_name',
  'middle_name',
  'family_name',
  'orcid',
  'phone_country_code',
  'phone_number',
  'affiliation_zh',
  'affiliation_en',
  'biography_zh',
  'biography_en',
  'primary_email',
  'registration_password',
] as const

const existingFields = computed(() => {
  const fields = Object.entries(form)
    .filter(([, value]) => typeof value === 'string' && value.trim().length > 0)
    .map(([key]) => key)
  if (props.author?.registration_password_set) fields.push('registration_password')
  return fields
})

function applyImport(values: AuthorProfileImportDraft): void {
  for (const key of IMPORT_FIELDS) {
    const value = values[key]
    if (value !== null && value !== undefined && value !== '') form[key] = value
  }
  if (values.english_display_name) englishDisplayTouched.value = true
}

function canEditPhone(): boolean {
  if (!props.author) return true
  return ['phone_country_code', 'phone_number'].some((field) => (
    Object.prototype.hasOwnProperty.call(props.author, field)
  ))
}

function nullable(value: string): string | null {
  const trimmed = value.trim()
  return trimmed || null
}

function submit(): void {
  if (props.submitting) return
  errorMessage.value = ''
  const required = [
    [form.display_name.valueOf(), '请填写中文姓名。'],
    [form.english_display_name.valueOf(), '请填写英文署名。'],
    [form.family_name.valueOf(), '请填写英文姓。'],
    [form.given_name.valueOf(), '请填写英文名。'],
    [form.primary_email.valueOf(), '请填写主邮箱。'],
  ] as const
  for (const [value, message] of required) {
    if (!value.trim()) {
      errorMessage.value = message
      return
    }
  }
  const password = form.registration_password
  const passwordRequired = !props.author || !props.author.registration_password_set
  if ((passwordRequired && !password) || (password && (password.length < 8 || password.length > 128))) {
    errorMessage.value = '请设置投稿平台注册密码，长度须为 8–128 个字符。'
    return
  }
  if (!form.confirm_identity_change) {
    errorMessage.value = '保存前请确认作者身份。'
    return
  }
  if (!form.confirm_email_binding) {
    errorMessage.value = '保存前请确认邮箱绑定关系。'
    return
  }
  const values = {
    display_name: form.display_name.trim(),
    english_display_name: form.english_display_name.trim(),
    given_name: form.given_name.trim(),
    middle_name: nullable(form.middle_name),
    family_name: form.family_name.trim(),
    orcid: nullable(form.orcid),
    phone_country_code: nullable(form.phone_country_code),
    phone_number: nullable(form.phone_number),
    affiliation_zh: nullable(form.affiliation_zh),
    affiliation_en: nullable(form.affiliation_en),
    biography_zh: nullable(form.biography_zh),
    biography_en: nullable(form.biography_en),
    notes: nullable(form.notes),
    status: form.status,
    primary_email: form.primary_email.trim(),
    email_authorized: form.email_authorized,
    confirm_identity_change: true as const,
    confirm_email_binding: true as const,
  }
  if (props.author) {
    const payload: AuthorProfileUpdate = { ...values }
    if (password) payload.registration_password = password
    emit('submit', payload)
  } else {
    emit('submit', { ...values, registration_password: password })
  }
}
</script>

<template>
  <form class="stacked-form" novalidate @submit.prevent="submit">
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <AuthorProfileImport
      :author-id="author?.id"
      :existing-fields="existingFields"
      :disabled="submitting"
      @apply="applyImport"
    />
    <fieldset class="form-section">
      <legend>姓名信息</legend>
      <div class="form-grid">
        <label>中文姓名<input v-model="form.display_name" data-test="display-name" required maxlength="255"></label>
        <label>英文署名<input v-model="form.english_display_name" data-test="english-display-name" required maxlength="255" @input="englishDisplayTouched = true"></label>
        <label>英文姓<input v-model="form.family_name" data-test="family-name" required maxlength="128"></label>
        <label>英文名<input v-model="form.given_name" data-test="given-name" required maxlength="128"></label>
        <label>英文中间名<input v-model="form.middle_name" data-test="middle-name" maxlength="128"></label>
        <label>ORCID<input v-model="form.orcid" data-test="orcid" placeholder="0000-0002-1825-0097"></label>
        <template v-if="canEditPhone()">
          <label>电话国家代码<input v-model="form.phone_country_code" data-test="phone-country-code" maxlength="16"></label>
          <label>电话号码<input v-model="form.phone_number" data-test="phone-number" maxlength="32"></label>
        </template>
      </div>
    </fieldset>

    <fieldset class="form-section">
      <legend>单位信息</legend>
      <label>中文单位<textarea v-model="form.affiliation_zh" data-test="affiliation-zh" rows="4" placeholder="单位、院系、地址、邮编和国家，每段一个单位"></textarea></label>
      <label>英文单位<textarea v-model="form.affiliation_en" data-test="affiliation-en" rows="4" placeholder="Full affiliation, department, address, postal code and country"></textarea></label>
    </fieldset>

    <fieldset class="form-section">
      <legend>作者简介</legend>
      <label>中文简介<textarea v-model="form.biography_zh" data-test="biography-zh" rows="5"></textarea></label>
      <label>英文简介<textarea v-model="form.biography_en" data-test="biography-en" rows="5"></textarea></label>
    </fieldset>

    <fieldset class="form-section">
      <legend>注册信息</legend>
      <div class="form-grid">
        <label>主邮箱 / 注册邮箱<input v-model="form.primary_email" data-test="primary-email" type="email" required></label>
        <label>投稿平台注册密码<input v-model="form.registration_password" data-test="registration-password" type="password" autocomplete="new-password" minlength="8" maxlength="128"></label>
        <label>账号状态<select v-model="form.status" data-test="status"><option value="active">启用</option><option value="inactive">停用</option></select></label>
      </div>
      <p class="form-hint">密码状态：{{ passwordStatusLabel }}；编辑时留空表示不修改。</p>
      <p class="form-hint">邮箱验证状态：{{ verificationLabel }}</p>
      <label class="confirmation-control"><input v-model="form.email_authorized" data-test="email-authorized" type="checkbox"> 允许该邮箱用于投稿平台注册。</label>
    </fieldset>

    <fieldset class="form-section">
      <legend>其他</legend>
      <label>内部备注<textarea v-model="form.notes" data-test="notes" rows="3"></textarea></label>
    </fieldset>

    <label class="confirmation-control">
      <input v-model="form.confirm_email_binding" data-test="email-binding-confirm" type="checkbox">
      我确认主邮箱与作者的绑定关系无误。
    </label>
    <label class="confirmation-control">
      <input v-model="form.confirm_identity_change" data-test="identity-confirm" type="checkbox">
      我确认该作者身份及以上变更准确无误。
    </label>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" :disabled="submitting">{{ submitting ? '保存中…' : '保存作者' }}</button>
      <button class="action-button action-button--neutral" type="button" :disabled="submitting" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
