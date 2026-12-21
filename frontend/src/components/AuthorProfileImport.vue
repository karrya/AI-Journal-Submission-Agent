<script setup lang="ts">
import { ref } from 'vue'
import {
  parseAuthorProfileImport,
  type AuthorProfileImportDraft,
} from '../api/authors'
import { getSafeRequestId } from '../api/client'

const props = withDefaults(defineProps<{
  authorId?: string
  disabled?: boolean
  existingFields?: string[]
}>(), {
  authorId: undefined,
  disabled: false,
  existingFields: () => [],
})

const emit = defineEmits<{
  apply: [values: AuthorProfileImportDraft]
  warnings: [messages: string[], fields: string[]]
}>()

const FIELD_KEYS = [
  'display_name',
  'english_display_name',
  'family_name',
  'given_name',
  'middle_name',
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
  'orcid',
  'phone_country_code',
  'phone_number',
  'affiliation_zh',
  'affiliation_en',
  'biography_zh',
  'biography_en',
  'primary_email',
  'registration_password',
] as const satisfies readonly (keyof AuthorProfileImportDraft)[]

const warnings = ref<string[]>([])
const hasResult = ref(false)
const busy = ref(false)
const errorMessage = ref('')

function hasValue(value: unknown): boolean {
  if (Array.isArray(value)) return value.length > 0
  return value !== null && value !== undefined && String(value).length > 0
}

function safeError(error: unknown): string {
  const requestId = getSafeRequestId(error)
  const fallback = '无法解析作者 Word 文档，请检查文件后重试。'
  return requestId ? `${fallback} 请求 ID：${requestId}` : fallback
}

async function upload(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || props.disabled || busy.value) return
  warnings.value = []
  hasResult.value = false
  emit('warnings', [], [])
  errorMessage.value = ''
  busy.value = true
  try {
    const result = await parseAuthorProfileImport(file, props.authorId)
    const values: AuthorProfileImportDraft = {}
    for (const field of FIELD_KEYS) {
      const value = result.draft[field]
      if (hasValue(value) && !props.existingFields.includes(field)) {
        Object.assign(values, { [field]: value })
      }
    }
    emit('apply', values)
    warnings.value = result.warnings
    hasResult.value = true
    emit('warnings', result.warnings, result.warning_fields ?? [])
  } catch (error) {
    errorMessage.value = safeError(error)
  } finally {
    busy.value = false
    input.value = ''
  }
}
</script>

<template>
  <section class="author-import" aria-label="导入作者 Word 文档">
    <label class="action-button action-button--neutral author-import__picker">
      {{ busy ? '解析中…' : '导入 Word' }}
      <input
        data-test="author-import-file"
        type="file"
        accept=".doc,.docx,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        :disabled="disabled || busy"
        @change="upload"
      >
    </label>
    <span class="form-hint">识别结果直接填入空白字段，已有内容不覆盖；请检查标红项后保存。</span>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <div v-if="hasResult" class="author-import__summary" aria-live="polite">
      <strong>已填入表单，请逐项查验。</strong>
      <ul v-if="warnings.length" class="author-import__warnings" aria-label="解析警告">
        <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.author-import__picker input[type='file'] {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
}
.author-import__summary {
  display: grid;
  gap: 0.5rem;
  padding: 0.75rem 1rem;
  border: 1px solid var(--color-border, #d8dee8);
  border-radius: 0.5rem;
}
.author-import__warnings {
  color: var(--color-warning, #9a6700);
  margin-bottom: 0;
}
</style>
