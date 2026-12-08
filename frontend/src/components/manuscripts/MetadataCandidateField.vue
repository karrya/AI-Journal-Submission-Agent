<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { MetadataCandidate } from '../../api/manuscriptPipeline'

const props = withDefaults(defineProps<{
  candidate: MetadataCandidate
  busy: boolean
  authors?: Array<{ id: string; display_name: string }>
  required?: boolean
  invalid?: boolean
}>(), { authors: () => [], required: false, invalid: false })
const emit = defineEmits<{
  update: [payload: {
    review_status: 'ACCEPTED' | 'REJECTED' | 'EDITED'
    value?: unknown
    matched_author_id?: string | null
  }]
}>()
const editing = ref(false)
const editedValue = ref('')
const slug = computed(() => props.candidate.field_path.replace(/[^a-zA-Z0-9_-]/g, '-'))
const fieldLabel = computed(() => {
  const labels: Record<string, string> = { title: '标题', abstract: '摘要' }
  return labels[props.candidate.field_path] ?? props.candidate.field_path
})

watch(() => props.candidate.id, () => { editing.value = false })

function display(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value)
}

function startEdit(): void {
  editedValue.value = display(props.candidate.value_json)
  editing.value = true
}

function save(): void {
  emit('update', { review_status: 'EDITED', value: editedValue.value })
  editing.value = false
}

const source = computed(() => {
  const anchor = props.candidate.source_anchor
  if (typeof anchor.page === 'number') return `第 ${anchor.page} 页`
  if (typeof anchor.paragraph_start === 'number') return `第 ${anchor.paragraph_start} 段`
  return typeof anchor.key === 'string' ? `来源 ${anchor.key}` : '来源已记录'
})

const originalDiffers = computed(() => (
  JSON.stringify(props.candidate.original_value_json) !== JSON.stringify(props.candidate.value_json)
))
</script>

<template>
  <article
    class="metadata-candidate"
    :class="{ 'metadata-candidate--invalid': invalid }"
    :data-test="`candidate-${slug}`"
  >
    <div class="candidate-heading">
      <strong>{{ fieldLabel }}<span v-if="required" class="required-marker" aria-label="必填">*</span></strong>
      <span>{{ source }} · 置信度 {{ Math.round(candidate.confidence * 100) }}%</span>
    </div>
    <textarea
      v-if="editing"
      v-model="editedValue"
      :data-test="`candidate-${slug}-value`"
      :aria-label="`${fieldLabel}候选值`"
      :aria-invalid="invalid || undefined"
      rows="3"
    />
    <p v-else class="candidate-value">{{ display(candidate.value_json) || '—' }}</p>
    <p v-if="invalid" class="field-error">请填写并接受{{ fieldLabel }}</p>
    <p v-if="originalDiffers" class="candidate-original">原值：{{ display(candidate.original_value_json) }}</p>
    <p v-if="candidate.matched_author_id" class="candidate-match">匹配作者：{{ candidate.matched_author_id }}</p>
    <label v-if="candidate.entity_type === 'author' || candidate.field_path.startsWith('author')" class="author-match">
      匹配作者
      <select
        :data-test="`candidate-${slug}-match`"
        :value="candidate.matched_author_id ?? ''"
        :disabled="busy"
        @change="emit('update', { review_status: 'ACCEPTED', matched_author_id: ($event.target as HTMLSelectElement).value || null })"
      >
        <option value="">不匹配，仅保留候选</option>
        <option v-for="author in authors" :key="author.id" :value="author.id">{{ author.display_name }}</option>
      </select>
    </label>
    <div class="candidate-actions">
      <template v-if="editing">
        <button type="button" class="action-button action-button--create" :data-test="`candidate-${slug}-save`" :disabled="busy" @click="save">保存修改</button>
        <button type="button" class="action-button action-button--neutral" :disabled="busy" @click="editing = false">取消</button>
      </template>
      <template v-else>
        <button type="button" class="action-button action-button--create" :data-test="`candidate-${slug}-accepted`" :disabled="busy" @click="emit('update', { review_status: 'ACCEPTED' })">接受</button>
        <button type="button" class="action-button action-button--neutral" :data-test="`candidate-${slug}-edit`" :disabled="busy" @click="startEdit">编辑</button>
        <button type="button" class="action-button action-button--neutral" :data-test="`candidate-${slug}-reject`" :disabled="busy" @click="emit('update', { review_status: 'REJECTED' })">拒绝</button>
      </template>
    </div>
    <span class="review-status">状态：{{ candidate.review_status }}</span>
  </article>
</template>

<style scoped>
.metadata-candidate { padding: 13px 0; border-bottom: 1px solid var(--line); }
.metadata-candidate--invalid { padding: 13px; background: #fff3f2; border: 2px solid #c9333f; border-radius: 8px; }
.required-marker { margin-left: 4px; color: #c92332; font-weight: 700; }
.field-error { margin: 8px 0; color: #a71925; font-size: 13px; font-weight: 600; }
.candidate-heading { display: flex; justify-content: space-between; gap: 10px; }
.candidate-heading span, .candidate-original, .candidate-match, .review-status { color: var(--ink-secondary); font-size: 12px; }
.candidate-value { white-space: pre-wrap; overflow-wrap: anywhere; }
textarea { width: 100%; padding: 8px; border: 1px solid #bdc8d8; border-radius: 6px; }
.candidate-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.candidate-actions button { min-height: 32px; padding: 4px 9px; font-size: 12px; }
</style>
