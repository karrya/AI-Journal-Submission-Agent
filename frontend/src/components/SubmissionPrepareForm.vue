<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import type { ManuscriptFile } from '../api/files'
import type { ManuscriptVersion } from '../api/manuscripts'
import type { Submission, SubmissionPreparePayload } from '../api/submissions'
import type { JournalAccount, JournalAccountCreate } from '../api/submissionAccounts'

const props = withDefaults(defineProps<{
  submission: Submission
  versions: ManuscriptVersion[]
  accounts: JournalAccount[]
  loadFiles: (versionId: string) => Promise<ManuscriptFile[]>
  submitting?: boolean
}>(), {
  submitting: false,
})

const emit = defineEmits<{
  submit: [payload: SubmissionPreparePayload, newAccount: JournalAccountCreate | null]
  cancel: []
  'revoke-session': [account: JournalAccount]
}>()

const selectedVersionId = ref(props.versions[0]?.id ?? '')
const selectedAccountId = ref('')
const newLoginName = ref('')
const newPassword = ref('')
const declarations = reactive<Record<string, boolean>>({})
const files = ref<ManuscriptFile[]>([])
const included = reactive<Record<string, boolean>>({})
const purposes = reactive<Record<string, string>>({})
const loadingFiles = ref(false)
const errorMessage = ref('')
let loadSequence = 0

const creatingAccount = computed(() => selectedAccountId.value === '__new__')
const selectedFiles = computed(() => files.value.filter((file) => included[file.id]))
const requiredDeclarations = computed(() => props.submission.required_declarations?.length
  ? props.submission.required_declarations
  : ['original_work'])
const declarationsComplete = computed(() => requiredDeclarations.value.every(
  (name) => declarations[name] === true,
))

watch(requiredDeclarations, (names) => {
  for (const key of Object.keys(declarations)) delete declarations[key]
  for (const name of names) declarations[name] = false
}, { immediate: true })

watch(selectedVersionId, async (versionId) => {
  const sequence = ++loadSequence
  files.value = []
  errorMessage.value = ''
  if (!versionId) return
  loadingFiles.value = true
  try {
    const result = await props.loadFiles(versionId)
    if (sequence !== loadSequence) return
    files.value = result
    for (const file of result) {
      included[file.id] = true
      purposes[file.id] = file.file_type === 'cover_letter' ? 'cover_letter' : 'main_document'
    }
  } catch {
    if (sequence === loadSequence) errorMessage.value = '无法加载所选版本的文件。'
  } finally {
    if (sequence === loadSequence) loadingFiles.value = false
  }
}, { immediate: true })

function submit(): void {
  errorMessage.value = ''
  if (props.submitting || loadingFiles.value) return
  if (!selectedVersionId.value || !selectedAccountId.value || !declarationsComplete.value) {
    errorMessage.value = '请选择稿件版本和账号，并逐项确认全部声明。'
    return
  }
  if (creatingAccount.value && (!newLoginName.value.trim() || !newPassword.value)) {
    errorMessage.value = '新账号需要登录名和仅本次提交的密码。'
    return
  }
  if (selectedFiles.value.length === 0) {
    errorMessage.value = '请至少选择一个冻结文件。'
    return
  }
  const newAccount = creatingAccount.value
    ? {
        author_id: props.submission.author_id,
        portal_id: props.submission.portal_id,
        login_name: newLoginName.value.trim(),
        password: newPassword.value,
      }
    : null
  const payload: SubmissionPreparePayload = {
    manuscript_version_id: selectedVersionId.value,
    journal_account_id: creatingAccount.value ? '' : selectedAccountId.value,
    idempotency_key: globalThis.crypto.randomUUID(),
    declarations: { ...declarations },
    files: selectedFiles.value.map((file) => ({
      manuscript_file_id: file.id,
      purpose: purposes[file.id] || 'main_document',
    })),
  }
  newPassword.value = ''
  emit('submit', payload, newAccount)
}
</script>

<template>
  <form data-test="prepare-form" class="stacked-form" novalidate @submit.prevent="submit">
    <p>准备会冻结版本、作者、文件和账号。待验证账号将先进入注册，不能绕过注册直接投稿。</p>
    <label>不可变稿件版本
      <select v-model="selectedVersionId" data-test="prepare-version" :disabled="submitting" required>
        <option value="">请选择版本</option>
        <option v-for="version in versions" :key="version.id" :value="version.id">
          版本 {{ version.version_number }}<span v-if="version.label"> · {{ version.label }}</span>
        </option>
      </select>
    </label>
    <label>期刊账号
      <select v-model="selectedAccountId" data-test="prepare-account" :disabled="submitting" required>
        <option value="">请选择账号</option>
        <option
          v-for="item in accounts"
          :key="item.id"
          :value="item.id"
          :disabled="item.status === 'locked' || item.status === 'disabled'"
        >
          {{ item.login_name }} · {{ item.status === 'active' ? '已验证' : item.status === 'pending_verification' ? '待注册/验证' : '不可用' }}
        </option>
        <option value="__new__">新建待验证账号</option>
      </select>
    </label>
    <template v-if="creatingAccount">
      <label>新账号登录名
        <input v-model="newLoginName" data-test="new-login-name" autocomplete="off" maxlength="255">
      </label>
      <label>新账号密码（仅本次提交，不回显）
        <input v-model="newPassword" data-test="new-password" type="password" autocomplete="new-password" maxlength="1024">
      </label>
    </template>
    <div v-if="!creatingAccount && selectedAccountId">
      <button
        v-for="item in accounts.filter((candidate) => candidate.id === selectedAccountId && candidate.has_session)"
        :key="item.id"
        class="action-button action-button--neutral"
        type="button"
        data-test="revoke-account-session"
        :disabled="submitting"
        @click="emit('revoke-session', item)"
      >撤销已保存会话</button>
    </div>
    <label v-for="name in requiredDeclarations" :key="name" class="checkbox-label">
      <input v-model="declarations[name]" :data-test="`prepare-${name}`" type="checkbox" :disabled="submitting">
      我明确同意 {{ name }} 声明，并确认其与目标期刊政策一致
    </label>
    <p v-if="loadingFiles">正在加载版本文件…</p>
    <table v-else-if="files.length">
      <thead><tr><th>使用</th><th>文件</th><th>用途</th><th>SHA-256</th></tr></thead>
      <tbody><tr v-for="file in files" :key="file.id">
        <td><input v-model="included[file.id]" :data-test="`file-include-${file.id}`" type="checkbox" :disabled="submitting"></td>
        <td>{{ file.original_filename }}</td>
        <td><select v-model="purposes[file.id]" :data-test="`file-purpose-${file.id}`" :disabled="submitting">
          <option value="main_document">稿件正文</option>
          <option value="cover_letter">投稿信</option>
          <option value="supplementary">补充材料</option>
        </select></td>
        <td><code>{{ file.sha256 }}</code></td>
      </tr></tbody>
    </table>
    <p v-else>所选版本没有可用于投稿的文件。</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" data-test="prepare-submit" :disabled="submitting || loadingFiles">
        {{ submitting ? '正在冻结材料…' : '冻结材料并开始准备' }}
      </button>
      <button class="action-button action-button--neutral" type="button" :disabled="submitting" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
