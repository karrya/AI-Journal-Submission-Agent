<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import type {
  AuthorProfileCreate,
  AuthorProfileImportDraft,
  AuthorProfileResponse,
  AuthorProfileUpdate,
} from '../api/authors'
import AuthorProfileImport from './AuthorProfileImport.vue'
import { emptyAuthorProfileForm, type AuthorProfileFormState } from './authorFormState'
import { useDirtyGuard } from '../composables/useDirtyGuard'

const props = withDefaults(defineProps<{
  author?: AuthorProfileResponse | null
  submitting?: boolean
  formState?: AuthorProfileFormState
  initialDirty?: boolean
}>(), {
  author: null,
  submitting: false,
  formState: undefined,
  initialDirty: false,
})

const emit = defineEmits<{
  submit: [payload: AuthorProfileCreate | AuthorProfileUpdate]
  cancel: []
  'dirty-change': [dirty: boolean]
}>()

const form = props.formState ?? reactive<AuthorProfileFormState>(emptyAuthorProfileForm())
const errorMessage = ref('')
const warningFields = ref<string[]>([])
const englishDisplayTouched = ref(Boolean(
  props.formState?.english_display_name || props.author?.english_display_name,
))
const guard = useDirtyGuard(() => form)
guard.setDirty(props.initialDirty)
watch(guard.dirty, (value) => emit('dirty-change', value), { immediate: true })

watch([() => form.given_name, () => form.family_name], () => {
  if (englishDisplayTouched.value) return
  form.english_display_name = [form.family_name.trim(), form.given_name.trim()]
    .filter(Boolean)
    .join(' ')
})

watch(() => props.author, (author) => {
  Object.assign(form, emptyAuthorProfileForm(), {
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
    birth_date: author?.birth_date ?? '',
    gender: author?.gender ?? '',
    ethnicity_zh: author?.ethnicity_zh ?? '',
    ethnicity_en: author?.ethnicity_en ?? '',
    native_place_zh: author?.native_place_zh ?? '',
    native_place_en: author?.native_place_en ?? '',
    degree_zh: author?.degree_zh ?? '',
    degree_en: author?.degree_en ?? '',
    professional_title_zh: author?.professional_title_zh ?? '',
    professional_title_en: author?.professional_title_en ?? '',
    salutation: author?.salutation ?? '',
    department_zh: author?.department_zh ?? '',
    department_en: author?.department_en ?? '',
    address_line1: author?.address_line1 ?? '',
    address_line2: author?.address_line2 ?? '',
    city: author?.city ?? '',
    region: author?.region ?? '',
    postal_code: author?.postal_code ?? '',
    country_code: author?.country_code ?? '',
    research_areas_zh: [...(author?.research_areas_zh ?? [])],
    research_areas_en: [...(author?.research_areas_en ?? [])],
    notes: author?.notes ?? '',
    status: author?.status ?? 'active',
    primary_email: author?.primary_email ?? '',
    email_authorized: author?.email_authorization_status === 'authorized',
  })
  englishDisplayTouched.value = Boolean(author?.english_display_name)
  warningFields.value = []
  guard.capture()
  errorMessage.value = ''
}, { immediate: !props.formState })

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
  'birth_date',
  'gender',
  'ethnicity_zh',
  'ethnicity_en',
  'native_place_zh',
  'native_place_en',
  'degree_zh',
  'degree_en',
  'professional_title_zh',
  'professional_title_en',
  'salutation',
  'department_zh',
  'department_en',
  'address_line1',
  'address_line2',
  'city',
  'region',
  'postal_code',
  'country_code',
  'research_areas_zh',
  'research_areas_en',
  'primary_email',
  'registration_password',
] as const

const existingFields = computed(() => {
  const fields = Object.entries(form)
    .filter(([, value]) => (
      (typeof value === 'string' && value.trim().length > 0)
      || (Array.isArray(value) && value.length > 0)
    ))
    .map(([key]) => key)
  if (props.author?.registration_password_set) fields.push('registration_password')
  return fields
})

function importWarnings(_messages: string[], fields: string[]): void {
  warningFields.value = fields
}

function warningAttrs(field: string): { class: string; 'aria-invalid': 'true' } | {} {
  return warningFields.value.includes(field)
    ? { class: 'field-error', 'aria-invalid': 'true' }
    : {}
}

function applyImport(values: AuthorProfileImportDraft): void {
  for (const key of IMPORT_FIELDS) {
    const value = values[key]
    if (value === null || value === undefined || value === '') continue
    if (key === 'research_areas_zh' || key === 'research_areas_en') {
      if (Array.isArray(value)) Object.assign(form, { [key]: [...value] })
    } else if (typeof value === 'string') {
      Object.assign(form, { [key]: value })
    }
  }
  if (values.english_display_name) englishDisplayTouched.value = true
}

function canEditPhone(): boolean {
  if (!props.author) return true
  return ['phone_country_code', 'phone_number'].some((field) => (
    Object.prototype.hasOwnProperty.call(props.author, field)
  ))
}

function nullable(value: string | null | undefined): string | null {
  const trimmed = (value ?? '').trim()
  return trimmed || null
}

function setResearchAreas(
  field: 'research_areas_zh' | 'research_areas_en',
  event: Event,
): void {
  form[field] = (event.target as HTMLTextAreaElement).value
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean)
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
    ...(canEditPhone() ? {
      phone_country_code: nullable(form.phone_country_code),
      phone_number: nullable(form.phone_number),
    } : {}),
    affiliation_zh: nullable(form.affiliation_zh),
    affiliation_en: nullable(form.affiliation_en),
    biography_zh: nullable(form.biography_zh),
    biography_en: nullable(form.biography_en),
    birth_date: nullable(form.birth_date),
    gender: form.gender || null,
    ethnicity_zh: nullable(form.ethnicity_zh),
    ethnicity_en: nullable(form.ethnicity_en),
    native_place_zh: nullable(form.native_place_zh),
    native_place_en: nullable(form.native_place_en),
    degree_zh: nullable(form.degree_zh),
    degree_en: nullable(form.degree_en),
    professional_title_zh: nullable(form.professional_title_zh),
    professional_title_en: nullable(form.professional_title_en),
    salutation: form.salutation || null,
    department_zh: nullable(form.department_zh),
    department_en: nullable(form.department_en),
    address_line1: nullable(form.address_line1),
    address_line2: nullable(form.address_line2),
    city: nullable(form.city),
    region: nullable(form.region),
    postal_code: nullable(form.postal_code),
    country_code: nullable(form.country_code),
    research_areas_zh: [...(form.research_areas_zh ?? [])],
    research_areas_en: [...(form.research_areas_en ?? [])],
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
    <AuthorProfileImport
      :author-id="author?.id"
      :existing-fields="existingFields"
      :disabled="submitting"
      @apply="applyImport"
      @warnings="importWarnings"
    />
    <fieldset class="form-section">
      <legend>姓名信息</legend>
      <div class="form-grid">
        <label>中文姓名<input v-model="form.display_name" v-bind="warningAttrs('display_name')" data-test="display-name" required maxlength="255"></label>
        <label>英文署名<input v-model="form.english_display_name" v-bind="warningAttrs('english_display_name')" data-test="english-display-name" required maxlength="255" @input="englishDisplayTouched = true"></label>
        <label>称谓（Prefix）
          <select v-model="form.salutation" v-bind="warningAttrs('salutation')" data-test="salutation">
            <option value="">未选择</option>
            <option value="Prof.">Prof.</option>
            <option value="Dr.">Dr.</option>
            <option value="Mr.">Mr.</option>
            <option value="Ms.">Ms.</option>
            <option value="Mrs.">Mrs.</option>
            <option value="Miss">Miss</option>
            <option value="Mx.">Mx.</option>
          </select>
        </label>
        <label>英文姓<input v-model="form.family_name" v-bind="warningAttrs('family_name')" data-test="family-name" required maxlength="128"></label>
        <label>英文名<input v-model="form.given_name" v-bind="warningAttrs('given_name')" data-test="given-name" required maxlength="128"></label>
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
      <div class="form-grid">
        <label>院系/部门（中文）<input v-model="form.department_zh" v-bind="warningAttrs('department_zh')" data-test="department-zh" maxlength="255"></label>
        <label>院系/部门（英文）<input v-model="form.department_en" v-bind="warningAttrs('department_en')" data-test="department-en" maxlength="255"></label>
      </div>
      <label>中文单位<textarea v-model="form.affiliation_zh" data-test="affiliation-zh" rows="4" placeholder="单位、院系、地址、邮编和国家，每段一个单位"></textarea></label>
      <label>英文单位<textarea v-model="form.affiliation_en" data-test="affiliation-en" rows="4" placeholder="Full affiliation, department, address, postal code and country"></textarea></label>
    </fieldset>

    <fieldset class="form-section">
      <legend>投稿联系地址</legend>
      <div class="form-grid">
        <label>地址第一行<input v-model="form.address_line1" v-bind="warningAttrs('address_line1')" data-test="address-line1" maxlength="255"></label>
        <label>地址第二行<input v-model="form.address_line2" data-test="address-line2" maxlength="255"></label>
        <label>城市<input v-model="form.city" v-bind="warningAttrs('city')" data-test="city" maxlength="128"></label>
        <label>省/州<input v-model="form.region" v-bind="warningAttrs('region')" data-test="region" maxlength="128"></label>
        <label>邮政编码<input v-model="form.postal_code" v-bind="warningAttrs('postal_code')" data-test="postal-code" maxlength="32"></label>
        <label>国家/地区代码（两位字母）<input v-model="form.country_code" v-bind="warningAttrs('country_code')" data-test="country-code" maxlength="2" placeholder="CN"></label>
      </div>
    </fieldset>

    <fieldset class="form-section">
      <legend>作者简介</legend>
      <label>中文简介<textarea v-model="form.biography_zh" data-test="biography-zh" rows="5"></textarea></label>
      <label>英文简介<textarea v-model="form.biography_en" data-test="biography-en" rows="5"></textarea></label>
    </fieldset>

    <fieldset class="form-section">
      <legend>个人背景</legend>
      <div class="form-grid">
        <label>出生年月/日期<input v-model="form.birth_date" v-bind="warningAttrs('birth_date')" data-test="birth-date" maxlength="10" placeholder="YYYY、YYYY-MM 或 YYYY-MM-DD"></label>
        <label>性别<select v-model="form.gender" v-bind="warningAttrs('gender')" data-test="gender"><option value="">未说明</option><option value="male">男</option><option value="female">女</option><option value="other">其他</option></select></label>
        <label>民族（中文）<input v-model="form.ethnicity_zh" data-test="ethnicity-zh" maxlength="64"></label>
        <label>民族（英文）<input v-model="form.ethnicity_en" data-test="ethnicity-en" maxlength="64"></label>
        <label>籍贯（中文）<input v-model="form.native_place_zh" data-test="native-place-zh" maxlength="255"></label>
        <label>籍贯（英文）<input v-model="form.native_place_en" data-test="native-place-en" maxlength="255"></label>
      </div>
    </fieldset>

    <fieldset class="form-section">
      <legend>学术信息</legend>
      <div class="form-grid">
        <label>学位（中文）<input v-model="form.degree_zh" data-test="degree-zh" maxlength="128"></label>
        <label>学位（英文）<input v-model="form.degree_en" data-test="degree-en" maxlength="128"></label>
        <label>职称（中文）<input v-model="form.professional_title_zh" data-test="professional-title-zh" maxlength="128"></label>
        <label>职称（英文）<input v-model="form.professional_title_en" data-test="professional-title-en" maxlength="128"></label>
      </div>
      <label>研究方向（中文，每行一项）<textarea :value="form.research_areas_zh.join('\n')" v-bind="warningAttrs('research_areas_zh')" data-test="research-areas-zh" rows="4" @input="setResearchAreas('research_areas_zh', $event)"></textarea></label>
      <label>研究方向（英文，每行一项）<textarea :value="form.research_areas_en.join('\n')" v-bind="warningAttrs('research_areas_en')" data-test="research-areas-en" rows="4" @input="setResearchAreas('research_areas_en', $event)"></textarea></label>
    </fieldset>

    <fieldset class="form-section">
      <legend>注册信息</legend>
      <div class="form-grid">
        <label>主邮箱 / 注册邮箱<input v-model="form.primary_email" v-bind="warningAttrs('primary_email')" data-test="primary-email" type="email" required></label>
        <label>投稿平台注册密码<input v-model="form.registration_password" v-bind="warningAttrs('registration_password')" data-test="registration-password" type="password" autocomplete="new-password" minlength="8" maxlength="128"></label>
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
    <p v-if="errorMessage" class="form-error form-error--submit" role="alert">{{ errorMessage }}</p>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" :disabled="submitting">{{ submitting ? '保存中…' : '保存作者' }}</button>
      <button class="action-button action-button--neutral" type="button" :disabled="submitting" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>

<style scoped>
.field-error {
  border-color: var(--color-danger, #c9362b) !important;
  background-color: var(--color-danger-soft, #fff5f4);
}
</style>
