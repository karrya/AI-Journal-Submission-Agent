<script setup lang="ts">
import type { Submission } from '../api/submissions'
import { displayText, SUBMISSION_STATUS_LABELS } from '../utils/display'

withDefaults(defineProps<{
  items: Submission[]
  busy?: boolean
  canManage?: boolean
}>(), {
  busy: false,
  canManage: true,
})

const emit = defineEmits<{
  create: []
  status: [submission: Submission]
}>()

function formatDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<template>
  <section data-test="submission-workspace" aria-labelledby="submission-list-title">
    <div class="toolbar">
      <h2 id="submission-list-title">投稿</h2>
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

    <p v-if="items.length === 0" class="empty-state">暂无投稿记录</p>
    <div v-else class="table-shell">
      <table>
        <thead>
          <tr>
            <th>期刊</th>
            <th>出版社</th>
            <th>投稿平台</th>
            <th>轮次</th>
            <th>业务状态</th>
            <th>外部稿件编号</th>
            <th>实际投稿时间</th>
            <th>更新时间</th>
            <th v-if="canManage">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in items" :key="item.id" :data-test="`submission-${item.id}`">
            <td>{{ item.journal_name }}</td>
            <td>{{ item.publisher_name }}</td>
            <td>{{ item.platform_code }}</td>
            <td>第 {{ item.round_number }} 轮</td>
            <td>{{ displayText(SUBMISSION_STATUS_LABELS, item.status) }}</td>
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
              <span v-else>—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
