<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Submission } from '../api/submissions'
import { displayText, SUBMISSION_STATUS_LABELS } from '../utils/display'
import { deriveSubmissionProgress } from '../utils/submissionProgress'

const props = withDefaults(defineProps<{
  items: Submission[]
  busy?: boolean
  canManage?: boolean
  hideCancelled?: boolean
}>(), {
  busy: false,
  canManage: true,
  hideCancelled: true,
})

const showCancelled = ref(false)
const hasCancelled = computed(() => props.items.some((item) => item.status === 'cancelled'))
const visibleItems = computed(() => props.items.filter(
  (item) => item.status !== 'cancelled' || !props.hideCancelled || showCancelled.value,
))

const emit = defineEmits<{
  start: []
  create: []
  status: [submission: Submission]
  prepare: [submission: Submission]
  details: [submission: Submission]
  remove: [submission: Submission]
}>()

function isEditorialManager(item: Submission): boolean {
  return item.platform_code.toUpperCase() === 'EDITORIAL_MANAGER'
}

function canPrepare(item: Submission): boolean {
  return isEditorialManager(item) && item.automation_enabled === true && ['planned', 'revision_requested'].includes(item.status)
}

function canRemove(item: Submission): boolean {
  return item.status === 'planned' && item.allowed_transitions.includes('cancelled')
}

function formatDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

function progressText(item: Submission): string {
  const hasTask = item.latest_task_status != null || item.latest_task_step != null
  return deriveSubmissionProgress(
    item.status,
    hasTask
      ? {
          task_status: item.latest_task_status ?? null,
          current_step: item.latest_task_step ?? null,
        }
      : null,
  ).summary
}
</script>

<template>
  <section data-test="submission-workspace" aria-labelledby="submission-list-title">
    <div class="toolbar">
      <h2 id="submission-list-title">投稿</h2>
      <button
        v-if="hasCancelled"
        class="action-button action-button--neutral"
        type="button"
        data-test="toggle-cancelled"
        @click="showCancelled = !showCancelled"
      >{{ showCancelled ? '隐藏已取消记录' : '查看已取消记录' }}</button>
      <button
        v-if="canManage"
        class="action-button action-button--create"
        type="button"
        data-test="start-submission"
        :disabled="busy"
        @click="emit('start')"
      >
        AI 开始投递
      </button>
      <button
        v-if="canManage"
        class="action-button action-button--create"
        type="button"
        data-test="add-submission"
        :disabled="busy"
        @click="emit('create')"
      >
        添加目标期刊
      </button>
    </div>

    <p v-if="visibleItems.length === 0" class="empty-state">{{ hasCancelled ? '暂无进行中的投稿目标，可查看已取消记录。' : '暂无投稿记录' }}</p>
    <div v-else class="table-shell">
      <table>
        <thead>
          <tr>
            <th>期刊</th>
            <th>出版社</th>
            <th>投稿平台</th>
            <th>轮次</th>
            <th>业务状态</th>
            <th>投递进度</th>
            <th>外部稿件编号</th>
            <th>实际投稿时间</th>
            <th>更新时间</th>
            <th v-if="canManage">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in visibleItems" :key="item.id" :data-test="`submission-${item.id}`">
            <td>{{ item.journal_name }}</td>
            <td>{{ item.publisher_name }}</td>
            <td>{{ item.platform_code }}</td>
            <td>第 {{ item.round_number }} 轮</td>
            <td>{{ displayText(SUBMISSION_STATUS_LABELS, item.status) }}</td>
            <td :data-test="`progress-${item.id}`">{{ progressText(item) }}</td>
            <td>{{ item.external_manuscript_id || '—' }}</td>
            <td>{{ formatDateTime(item.submitted_at) }}</td>
            <td>{{ formatDateTime(item.updated_at) }}</td>
            <td v-if="canManage">
              <button
                v-if="item.allowed_transitions.length > 0"
                class="action-button action-button--compact action-button--neutral"
                type="button"
                :data-test="`status-${item.id}`"
                :disabled="busy"
                @click="emit('status', item)"
              >
                更新状态
              </button>
              <button
                v-if="canPrepare(item)"
                class="action-button action-button--compact action-button--create"
                type="button"
                data-test="prepare-submission"
                :disabled="busy"
                @click="emit('prepare', item)"
              >自动化准备</button>
              <button
                v-if="isEditorialManager(item) || item.latest_task_status"
                class="action-button action-button--compact action-button--neutral"
                type="button"
                :data-test="`details-${item.id}`"
                :disabled="busy"
                @click="emit('details', item)"
              >任务详情</button>
              <button
                v-if="canRemove(item)"
                class="action-button action-button--compact action-button--danger"
                type="button"
                :data-test="`remove-submission-${item.id}`"
                :disabled="busy"
                :aria-label="`删除 ${item.journal_name} 的第 ${item.round_number} 轮投稿目标`"
                @click="emit('remove', item)"
              >删除</button>
              <span v-if="item.allowed_transitions.length === 0 && !isEditorialManager(item)">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
