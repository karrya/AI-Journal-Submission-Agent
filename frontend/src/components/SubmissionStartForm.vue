<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  getSubmissionPortals,
  type JournalOption,
  type SubmissionPortal,
} from '../api/identification'
import {
  listJournalAccounts,
  type JournalAccount,
} from '../api/submissionAccounts'
import type { SubmissionStartPayload } from '../api/submissions'
import { selectSubmissionPortals } from '../utils/submissionPortals'

const props = withDefaults(defineProps<{
  authorId: string
  journals: JournalOption[]
  busy?: boolean
  journalsLoading?: boolean
}>(), {
  busy: false,
  journalsLoading: false,
})

const emit = defineEmits<{
  start: [payload: SubmissionStartPayload]
  cancel: []
}>()

const form = reactive({ journal_id: '', portal_id: '', journal_account_id: '' })
const portals = ref<SubmissionPortal[]>([])
const accounts = ref<JournalAccount[]>([])
const loadingPortals = ref(false)
const loadingAccounts = ref(false)
const errorMessage = ref('')
const idempotencyKey = globalThis.crypto.randomUUID()
let portalSequence = 0
let accountSequence = 0

const selectablePortals = computed(() => selectSubmissionPortals(
  portals.value.filter((portal) => (
    portal.verification_status === 'VERIFIED'
    && portal.access_status === 'ACCESSIBLE'
    && ['SUPPORTED', 'TESTING'].includes(portal.support_status.toUpperCase())
  )),
))
const selectableAccounts = computed(() => accounts.value.filter(
  (account) => ['active', 'pending_verification'].includes(account.status)
    && account.portal_id === form.portal_id,
))
const canSubmit = computed(() => Boolean(
  form.journal_id
  && form.portal_id
  && !loadingPortals.value
  && !loadingAccounts.value
  && !props.busy
  && (selectableAccounts.value.length !== 1 || form.journal_account_id)
  && (selectableAccounts.value.length < 2 || form.journal_account_id)
))

async function loadPortals(journalId: string): Promise<void> {
  const sequence = ++portalSequence
  form.portal_id = ''
  form.journal_account_id = ''
  portals.value = []
  accounts.value = []
  errorMessage.value = ''
  if (!journalId) return
  loadingPortals.value = true
  try {
    const result = await getSubmissionPortals(journalId)
    if (sequence !== portalSequence || form.journal_id !== journalId) return
    portals.value = result
    if (selectablePortals.value.length === 1) {
      form.portal_id = selectablePortals.value[0].id
    } else if (selectablePortals.value.length === 0) {
      errorMessage.value = '该期刊暂无可用投稿入口。'
    }
  } catch {
    if (sequence === portalSequence) errorMessage.value = '无法加载投稿入口。'
  } finally {
    if (sequence === portalSequence) loadingPortals.value = false
  }
}

async function loadAccounts(portalId: string): Promise<void> {
  const sequence = ++accountSequence
  form.journal_account_id = ''
  accounts.value = []
  if (!portalId) return
  loadingAccounts.value = true
  try {
    const result = await listJournalAccounts(props.authorId, portalId)
    if (sequence !== accountSequence || form.portal_id !== portalId) return
    accounts.value = result.items
    if (selectableAccounts.value.length === 1) {
      form.journal_account_id = selectableAccounts.value[0].id
    }
  } catch {
    if (sequence === accountSequence) errorMessage.value = '无法加载投稿账号。'
  } finally {
    if (sequence === accountSequence) loadingAccounts.value = false
  }
}

watch(() => form.journal_id, (value) => { void loadPortals(value) })
watch(() => form.portal_id, (value) => { void loadAccounts(value) })

function submit(): void {
  if (props.busy || loadingPortals.value || loadingAccounts.value) return
  errorMessage.value = ''
  if (!form.journal_id) {
    errorMessage.value = '请选择目标期刊。'
    return
  }
  if (!form.portal_id) {
    errorMessage.value = '请选择投稿入口。'
    return
  }
  if (selectableAccounts.value.length > 1 && !form.journal_account_id) {
    errorMessage.value = '请选择本次投稿账号。'
    return
  }
  const payload: SubmissionStartPayload = {
    journal_id: form.journal_id,
    idempotency_key: idempotencyKey,
  }
  if (form.portal_id) payload.portal_id = form.portal_id
  if (form.journal_account_id) payload.journal_account_id = form.journal_account_id
  emit('start', payload)
}
</script>

<template>
  <form class="stacked-form" data-test="start-ai-form" novalidate @submit.prevent="submit">
    <p class="form-hint">选择目标期刊后，系统自动使用当前稿件、作者和文件，不需要另行添加目标或冻结材料。</p>
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <label>目标期刊
      <select v-model="form.journal_id" data-test="start-journal" required :disabled="busy || (journalsLoading && journals.length === 0)">
        <option value="" disabled>{{ journalsLoading && journals.length === 0 ? '正在加载目标期刊…' : '请选择目标期刊' }}</option>
        <option v-for="journal in journals" :key="journal.id" :value="journal.id">{{ journal.name }}</option>
      </select>
    </label>
    <label v-if="selectablePortals.length > 1">投稿入口
      <select v-model="form.portal_id" data-test="start-portal" required :disabled="busy || loadingPortals">
        <option value="" disabled>请选择投稿入口</option>
        <option v-for="portal in selectablePortals" :key="portal.id" :value="portal.id">
          {{ portal.platform_code }} · {{ portal.final_url }}
        </option>
      </select>
    </label>
    <label v-if="selectableAccounts.length > 1">投稿账号
      <select v-model="form.journal_account_id" data-test="start-account" required :disabled="busy || loadingAccounts">
        <option value="" disabled>请选择投稿账号</option>
        <option v-for="account in selectableAccounts" :key="account.id" :value="account.id">{{ account.login_name }}</option>
      </select>
    </label>
    <div class="form-actions">
      <button class="action-button action-button--create" type="submit" data-test="start-ai-submit" :disabled="!canSubmit">
        {{ busy ? '正在启动…' : 'AI 开始投递' }}
      </button>
      <button class="action-button action-button--neutral" type="button" :disabled="busy" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
