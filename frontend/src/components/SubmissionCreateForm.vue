<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import {
  getSubmissionPortals,
  type JournalOption,
  type SubmissionPortal,
} from '../api/identification'
import type { SubmissionCreate } from '../api/submissions'
import { selectSubmissionPortals } from '../utils/submissionPortals'

const props = withDefaults(defineProps<{
  authorId: string
  journals: JournalOption[]
  journalsLoading?: boolean
  submitting?: boolean
}>(), {
  journalsLoading: false,
  submitting: false,
})

const emit = defineEmits<{
  submit: [payload: SubmissionCreate]
  cancel: []
}>()

const form = reactive({
  journal_id: '',
  portal_id: '',
  notes: '',
})
const portals = ref<SubmissionPortal[]>([])
const loadingPortals = ref(false)
const errorMessage = ref('')
let portalSequence = 0

const selectablePortals = computed(() => selectSubmissionPortals(portals.value))

const canSubmit = computed(() => Boolean(
  form.journal_id
  && form.portal_id
  && !loadingPortals.value
  && !props.submitting
))

async function loadPortals(journalId: string): Promise<void> {
  const sequence = ++portalSequence
  form.portal_id = ''
  portals.value = []
  errorMessage.value = ''
  if (!journalId) {
    loadingPortals.value = false
    return
  }

  loadingPortals.value = true
  try {
    const result = await getSubmissionPortals(journalId)
    if (sequence !== portalSequence || form.journal_id !== journalId) return
    portals.value = result
    if (result.length === 0) errorMessage.value = '该期刊暂无可用投稿入口。'
  } catch {
    if (sequence === portalSequence && form.journal_id === journalId) {
      errorMessage.value = '无法加载投稿入口。'
    }
  } finally {
    if (sequence === portalSequence) loadingPortals.value = false
  }
}

watch(() => form.journal_id, (journalId) => {
  void loadPortals(journalId)
})

function submit(): void {
  if (props.submitting || loadingPortals.value) return
  errorMessage.value = ''
  if (!form.journal_id) {
    errorMessage.value = '请选择目标期刊。'
    return
  }
  if (!form.portal_id) {
    errorMessage.value = portals.value.length === 0
      ? '该期刊暂无可用投稿入口。'
      : '请选择投稿入口。'
    return
  }
  emit('submit', {
    author_id: props.authorId,
    journal_id: form.journal_id,
    portal_id: form.portal_id,
    notes: form.notes.trim(),
  })
}
</script>

<template>
  <form class="stacked-form" data-test="submission-create-form" novalidate @submit.prevent="submit">
    <p v-if="errorMessage" class="form-error" role="alert">{{ errorMessage }}</p>
    <label>目标期刊
      <select v-model="form.journal_id" data-test="submission-journal" required :disabled="submitting || (journalsLoading && journals.length === 0)">
        <option value="" disabled>{{ journalsLoading && journals.length === 0 ? '正在加载目标期刊…' : '请选择目标期刊' }}</option>
        <option v-for="journal in journals" :key="journal.id" :value="journal.id">{{ journal.name }}</option>
      </select>
    </label>
    <label>投稿入口
      <select
        v-model="form.portal_id"
        data-test="submission-portal"
        required
        :disabled="submitting || loadingPortals || portals.length === 0"
      >
        <option value="" disabled>{{ loadingPortals ? '正在加载投稿入口…' : '请选择投稿入口' }}</option>
        <option v-for="portal in selectablePortals" :key="portal.id" :value="portal.id">
          {{ portal.platform_code }} · {{ portal.final_url }}
        </option>
      </select>
    </label>
    <label>备注<textarea v-model="form.notes" data-test="submission-notes" rows="3" :disabled="submitting" /></label>
    <div class="form-actions">
      <button
        class="action-button action-button--create"
        type="submit"
        data-test="create-submission-submit"
        :disabled="!canSubmit"
      >
        创建投稿计划
      </button>
      <button class="action-button action-button--neutral" type="button" :disabled="submitting" @click="emit('cancel')">取消</button>
    </div>
  </form>
</template>
