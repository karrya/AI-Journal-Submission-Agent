<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import axios from 'axios'
import { getSafeRequestId, type ApiErrorBody } from '../../api/client'
import {
  confirmManuscriptImport,
  updateImportItem,
  updateMetadataCandidate,
  type ImportItem,
  type ImportItemKind,
  type ImportReview,
  type MetadataCandidate,
} from '../../api/manuscriptPipeline'
import MetadataCandidateField from './MetadataCandidateField.vue'

const props = withDefaults(defineProps<{
  review: ImportReview
  authors?: Array<{ id: string; display_name: string }>
}>(), { authors: () => [] })
const emit = defineEmits<{
  confirmed: [result: { job_id: string; manuscript_id: string; manuscript_version_id: string; generation_job_id: string }]
  'dirty-change': [dirty: boolean]
  refresh: []
}>()

const ITEM_KINDS: ImportItemKind[] = [
  'MAIN_MANUSCRIPT', 'AUTHOR_METADATA', 'COVER_LETTER', 'CONFLICT_OF_INTEREST',
  'AUTHOR_CONTRIBUTION', 'ETHICS_STATEMENT', 'ETHICS_EVIDENCE', 'PERMISSION',
  'PERMISSION_EVIDENCE', 'HIGHLIGHTS', 'GRAPHICAL_ABSTRACT', 'FIGURE', 'TABLE',
  'SUPPLEMENT', 'SENSITIVE_CREDENTIAL', 'UNKNOWN',
]
const items = ref<ImportItem[]>([])
const candidates = ref<MetadataCandidate[]>([])
const selectedMain = ref('')
const pendingItems = ref(new Set<string>())
const pendingCandidates = ref(new Set<string>())
const confirming = ref(false)
const error = ref('')
let reviewVersion = 0

watch(() => props.review, (review) => {
  reviewVersion += 1
  items.value = review.items.map((item) => ({ ...item }))
  candidates.value = review.candidates.map((candidate) => ({ ...candidate }))
  selectedMain.value = review.items.find(
    (item) => item.kind === 'MAIN_MANUSCRIPT' && ['ACCEPTED', 'EDITED'].includes(item.review_status),
  )?.id ?? ''
  pendingItems.value = new Set()
  pendingCandidates.value = new Set()
  error.value = ''
  emit('dirty-change', false)
}, { immediate: true })

const REQUIRED_FIELDS = ['title', 'abstract'] as const

function isRequiredField(fieldPath: string): boolean {
  return fieldPath === 'title' || fieldPath === 'abstract'
}

function acceptedWithValue(candidate: MetadataCandidate): boolean {
  if (!['ACCEPTED', 'EDITED'].includes(candidate.review_status)) return false
  return typeof candidate.value_json === 'string'
    ? candidate.value_json.trim().length > 0
    : Boolean(candidate.value_json)
}

const missingRequiredFields = computed(() => REQUIRED_FIELDS.filter((field) => (
  !candidates.value.some((candidate) => (
    candidate.field_path === field && acceptedWithValue(candidate)
  ))
)))

function candidateInvalid(candidate: MetadataCandidate): boolean {
  return isRequiredField(candidate.field_path)
    && missingRequiredFields.value.includes(candidate.field_path as 'title' | 'abstract')
    && !acceptedWithValue(candidate)
}

const canConfirm = computed(() => (
  !confirming.value
  && pendingItems.value.size === 0
  && pendingCandidates.value.size === 0
  && props.review.blocking_issues.length === 0
  && Boolean(selectedMain.value)
))

function markDirty(): void {
  emit('dirty-change', true)
}

async function mutateCandidate(
  candidate: MetadataCandidate,
  payload: {
    review_status: 'ACCEPTED' | 'REJECTED' | 'EDITED'
    value?: unknown
    matched_author_id?: string | null
  },
): Promise<void> {
  if (pendingCandidates.value.has(candidate.id)) return
  const version = reviewVersion
  pendingCandidates.value.add(candidate.id)
  pendingCandidates.value = new Set(pendingCandidates.value)
  error.value = ''
  markDirty()
  try {
    const updated = await updateMetadataCandidate(props.review.job.id, candidate.id, payload)
    if (version !== reviewVersion) return
    candidates.value = candidates.value.map((item) => item.id === updated.id ? updated : item)
    emit('refresh')
  } catch {
    if (version === reviewVersion) error.value = '无法保存元数据审核修改。'
  } finally {
    if (version === reviewVersion) {
      pendingCandidates.value.delete(candidate.id)
      pendingCandidates.value = new Set(pendingCandidates.value)
    }
  }
}

async function selectMain(itemId: string): Promise<void> {
  if (!itemId || itemId === selectedMain.value || pendingItems.value.size > 0) return
  const version = reviewVersion
  const previousId = selectedMain.value
  selectedMain.value = itemId
  markDirty()
  pendingItems.value = new Set([itemId, ...(previousId ? [previousId] : [])])
  error.value = ''
  try {
    if (previousId) {
      await updateImportItem(props.review.job.id, previousId, {
        kind: 'UNKNOWN', review_status: 'REJECTED',
      })
    }
    const updated = await updateImportItem(props.review.job.id, itemId, {
      kind: 'MAIN_MANUSCRIPT', review_status: 'ACCEPTED',
    })
    if (version !== reviewVersion) return
    items.value = items.value.map((item) => {
      if (item.id === itemId) return updated
      if (item.id === previousId) return { ...item, kind: 'UNKNOWN', review_status: 'REJECTED' }
      return item
    })
    emit('refresh')
  } catch {
    if (version === reviewVersion) {
      selectedMain.value = previousId
      error.value = '无法保存主稿件选择。'
    }
  } finally {
    if (version === reviewVersion) pendingItems.value = new Set()
  }
}

async function changeKind(item: ImportItem, event: Event): Promise<void> {
  if (item.sensitive || pendingItems.value.has(item.id)) return
  const kind = (event.target as HTMLSelectElement).value as ImportItemKind
  const version = reviewVersion
  pendingItems.value.add(item.id)
  pendingItems.value = new Set(pendingItems.value)
  markDirty()
  try {
    const updated = await updateImportItem(props.review.job.id, item.id, {
      kind, review_status: 'ACCEPTED',
    })
    if (version === reviewVersion) {
      items.value = items.value.map((candidate) => candidate.id === item.id ? updated : candidate)
      emit('refresh')
    }
  } catch {
    if (version === reviewVersion) error.value = '无法保存成员分类。'
  } finally {
    if (version === reviewVersion) {
      pendingItems.value.delete(item.id)
      pendingItems.value = new Set(pendingItems.value)
    }
  }
}

async function confirm(): Promise<void> {
  if (!canConfirm.value) return
  confirming.value = true
  error.value = ''
  try {
    const result = await confirmManuscriptImport(props.review.job.id)
    emit('confirmed', result)
    emit('dirty-change', false)
  } catch (caught) {
    const body = axios.isAxiosError(caught)
      ? caught.response?.data as ApiErrorBody | undefined
      : undefined
    const message = body?.message || '确认导入失败，请稍后重试。'
    const requestId = getSafeRequestId(caught)
    error.value = requestId ? `${message} 请求 ID：${requestId}` : message
  } finally {
    confirming.value = false
  }
}
</script>

<template>
  <section class="import-review" aria-labelledby="import-review-title">
    <div class="review-heading">
      <div><h2 id="import-review-title">拆分与工作元数据审核</h2><p>接受、修改或拒绝自动候选，确认后才写入正式稿件。</p></div>
      <span>{{ items.length }} 个成员 · {{ candidates.length }} 条候选</span>
    </div>
    <p v-if="error" class="review-error" role="alert">{{ error }}</p>

    <div class="review-columns">
      <section class="review-pane" aria-labelledby="archive-members-title">
        <h3 id="archive-members-title">压缩包文件</h3>
        <div
          v-if="review.requires_main_selection || items.length"
          class="required-field"
          :class="{ 'required-field--invalid': !selectedMain }"
          data-test="main-manuscript-field"
        >
          <label for="main-manuscript-select">主稿件<span class="required-marker" aria-label="必填">*</span></label>
          <select
            id="main-manuscript-select"
            data-test="item-main-selection"
            :value="selectedMain"
            :disabled="pendingItems.size > 0"
            :aria-invalid="!selectedMain || undefined"
            @change="selectMain(($event.target as HTMLSelectElement).value)"
          >
            <option value="">请选择唯一主稿件</option>
            <option v-for="item in items.filter((item) => !item.sensitive)" :key="item.id" :value="item.id">
              {{ item.member_name }}
            </option>
          </select>
          <p v-if="!selectedMain" class="field-error">请选择唯一主稿件</p>
        </div>
        <ul class="member-list">
          <li v-for="item in items" :key="item.id" :data-test="`review-item-${item.id}`">
            <div class="member-name">{{ item.member_name }}</div>
            <small>{{ item.size_bytes }} 字节 · {{ Math.round(item.confidence * 100) }}%</small>
            <select
              :aria-label="`${item.member_name} 分类`"
              :data-test="`item-kind-${item.id}`"
              :value="item.kind"
              :disabled="item.sensitive || pendingItems.has(item.id)"
              @change="changeKind(item, $event)"
            >
              <option v-for="kind in ITEM_KINDS" :key="kind" :value="kind">{{ kind }}</option>
            </select>
            <span v-if="item.duplicate_group" class="duplicate-label">重复 rendition 组</span>
          </li>
        </ul>
      </section>

      <section class="review-pane" aria-labelledby="metadata-candidates-title">
        <h3 id="metadata-candidates-title">工作元数据候选</h3>
        <p v-if="candidates.length === 0" class="muted">没有可审核的元数据候选。</p>
        <MetadataCandidateField
          v-for="candidate in candidates"
          :key="candidate.id"
          :candidate="candidate"
          :busy="pendingCandidates.has(candidate.id)"
          :authors="authors"
          :required="isRequiredField(candidate.field_path)"
          :invalid="candidateInvalid(candidate)"
          @update="mutateCandidate(candidate, $event)"
        />
      </section>

      <aside class="review-pane review-summary" aria-labelledby="import-check-title">
        <h3 id="import-check-title">导入检查</h3>
        <p v-if="review.sensitive_message" class="sensitive-note" data-test="sensitive-isolation">{{ review.sensitive_message }}</p>
        <p>主稿件：{{ selectedMain || '尚未选择' }}</p>
        <ul v-if="review.blocking_issues.length" class="blocking-list">
          <li v-for="issue in review.blocking_issues" :key="issue">{{ issue }}</li>
        </ul>
        <p v-else class="ready-note">当前没有服务端阻塞问题。</p>
        <button
          type="button"
          class="action-button action-button--create confirm-import-button"
          data-test="confirm-archive-import"
          :disabled="!canConfirm"
          @click="confirm"
        >{{ confirming ? '正在确认…' : '确认导入并生成文档' }}</button>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.import-review { margin-top: 22px; }
.review-heading { display: flex; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.review-heading h2, .review-heading p { margin: 0 0 6px; }
.review-heading p, .review-heading > span, .muted { color: var(--ink-secondary); }
.review-columns { display: grid; grid-template-columns: minmax(220px, .9fr) minmax(300px, 1.4fr) minmax(220px, .8fr); gap: 14px; }
.review-pane { min-width: 0; padding: 16px; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 9px; }
.review-pane h3 { margin-top: 0; }
.member-list { margin: 14px 0 0; padding: 0; list-style: none; }
.member-list li { padding: 10px 0; border-top: 1px solid var(--line); }
.member-name { overflow-wrap: anywhere; font-weight: 600; }
.member-list select, #main-manuscript-select { width: 100%; min-height: 38px; margin-top: 7px; padding: 6px; background: #fff; border: 1px solid #bdc8d8; border-radius: 6px; }
.member-list small, .duplicate-label { color: var(--ink-secondary); }
.duplicate-label { display: block; margin-top: 5px; }
.review-summary { align-self: start; position: sticky; top: 16px; }
.required-marker { margin-left: 4px; color: #c92332; font-weight: 700; }
.required-field--invalid #main-manuscript-select { background: #fff3f2; border: 2px solid #c9333f; }
.field-error { margin: 7px 0; color: #a71925; font-size: 13px; font-weight: 600; }
.sensitive-note { padding: 10px; color: #735015; background: #fff8e9; border: 1px solid #e6d19f; border-radius: 7px; }
.ready-note { color: #245c47; }
.blocking-list { color: #8b2b2b; padding-left: 20px; }
.review-error { padding: 10px; color: #8b2b2b; background: #fff3f2; border-radius: 7px; }
.review-summary button { width: 100%; }
.review-summary .confirm-import-button { min-height: 50px; font-size: 16px; font-weight: 700; box-shadow: 0 6px 16px rgb(18 116 104 / 22%); }
@media(max-width: 1050px) { .review-columns { grid-template-columns: 1fr; } .review-heading { flex-direction: column; } .review-summary { position: static; } }
</style>
