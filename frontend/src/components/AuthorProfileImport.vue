<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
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
}>()

interface ImportField {
  key: keyof AuthorProfileImportDraft
  label: string
  multiline?: boolean
  secret?: boolean
}

const FIELDS: ImportField[] = [
  { key: 'display_name', label: '中文姓名' },
  { key: 'english_display_name', label: '英文署名' },
  { key: 'family_name', label: '英文姓' },
  { key: 'given_name', label: '英文名' },
  { key: 'middle_name', label: '英文中间名' },
  { key: 'orcid', label: 'ORCID' },
  { key: 'phone_country_code', label: '电话国家代码' },
  { key: 'phone_number', label: '电话号码' },
  { key: 'affiliation_zh', label: '中文单位', multiline: true },
  { key: 'affiliation_en', label: '英文单位', multiline: true },
  { key: 'biography_zh', label: '中文简介', multiline: true },
  { key: 'biography_en', label: '英文简介', multiline: true },
  { key: 'primary_email', label: '主邮箱' },
  { key: 'registration_password', label: '投稿平台注册密码', secret: true },
]

const draft = reactive<AuthorProfileImportDraft>({})
const selected = reactive<Partial<Record<keyof AuthorProfileImportDraft, boolean>>>({})
const warnings = ref<string[]>([])
const hasResult = ref(false)
const busy = ref(false)
const errorMessage = ref('')

const visibleFields = computed(() => FIELDS.filter((field) => {
  const value = draft[field.key]
  return value !== null && value !== undefined && String(value).length > 0
}))
const hasSelection = computed(() => visibleFields.value.some((field) => selected[field.key]))

function fieldTestId(field: ImportField): string {
  return field.key.replaceAll('_', '-')
}

function clearPreview(): void {
  for (const field of FIELDS) {
    delete draft[field.key]
    delete selected[field.key]
  }
  warnings.value = []
  hasResult.value = false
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
  clearPreview()
  errorMessage.value = ''
  busy.value = true
  try {
    const result = await parseAuthorProfileImport(file, props.authorId)
    Object.assign(draft, result.draft)
    warnings.value = result.warnings
    for (const field of FIELDS) {
      const value = draft[field.key]
      if (value !== null && value !== undefined && String(value).length > 0) {
        selected[field.key] = !props.existingFields.includes(field.key)
      }
    }
    hasResult.value = true
  } catch (error) {
    errorMessage.value = safeError(error)
  } finally {
    busy.value = false
    input.value = ''
  }
}

function apply(): void {
  if (!hasSelection.value || props.disabled) return
  const values: AuthorProfileImportDraft = {}
  for (const field of visibleFields.value) {
    if (selected[field.key]) values[field.key] = draft[field.key]
  }
  emit('apply', values)
  clearPreview()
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
    <span class="form-hint">支持一份文档一位作者，本地解析后再选择应用。</span>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>

    <div v-if="hasResult" class="author-import__preview">
      <div class="author-import__heading">
        <strong>解析预览</strong>
        <button class="action-button action-button--compact action-button--neutral" type="button" data-test="close-import" @click="clearPreview">关闭</button>
      </div>
      <p class="form-hint">已有内容的字段默认不覆盖，请勾选要应用的值。</p>
      <ul v-if="warnings.length" class="author-import__warnings" aria-label="解析警告">
        <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
      </ul>
      <div v-for="field in visibleFields" :key="field.key" class="author-import__field">
        <label class="confirmation-control">
          <input v-model="selected[field.key]" :data-test="`select-${fieldTestId(field)}`" type="checkbox">
          应用{{ field.label }}
        </label>
        <label>
          {{ field.label }}
          <textarea v-if="field.multiline" v-model="draft[field.key]" rows="3" readonly></textarea>
          <input v-else v-model="draft[field.key]" :data-test="`import-${fieldTestId(field)}`" :type="field.secret ? 'password' : 'text'">
        </label>
      </div>
      <div class="form-actions">
        <button class="action-button action-button--create" type="button" data-test="apply-import" :disabled="!hasSelection || disabled" @click="apply">应用到表单</button>
      </div>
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
.author-import__preview {
  display: grid;
  gap: 0.85rem;
  padding: 1rem;
  border: 1px solid var(--color-border, #d8dee8);
  border-radius: 0.5rem;
}
.author-import__heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.author-import__field {
  display: grid;
  gap: 0.35rem;
}
.author-import__warnings {
  color: var(--color-warning, #9a6700);
}
</style>
