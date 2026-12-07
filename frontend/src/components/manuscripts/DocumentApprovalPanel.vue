<script setup lang="ts">
import type { ManuscriptDocument } from '../../api/manuscriptPipeline'

const props = defineProps<{ document: ManuscriptDocument; busy: boolean }>()
const emit = defineEmits<{
  approve: []
  regenerate: []
}>()
</script>

<template>
  <aside class="approval-panel" aria-labelledby="approval-title">
    <h3 id="approval-title">审核与导出</h3>
    <p v-if="document.status === 'APPROVED'">该逻辑版本已批准，内容和文件不可直接覆盖。</p>
    <p v-else-if="document.status === 'NEEDS_INPUT' || document.validation_issues.length">请先处理校验问题。当前只能下载带 DRAFT 标识的草稿。</p>
    <p v-else>确认内容、来源和声明后，批准将生成无 DRAFT 标识的正式 DOCX/PDF。</p>
    <div class="approval-actions">
      <button type="button" class="action-button action-button--create" :disabled="busy || document.status !== 'READY'" @click="emit('approve')">批准当前版本</button>
      <button type="button" class="action-button action-button--neutral" :disabled="busy || document.status === 'SUPERSEDED'" @click="emit('regenerate')">重新生成新版本</button>
    </div>
  </aside>
</template>

<style scoped>
.approval-panel { padding: 16px; background: var(--surface-soft); border: 1px solid var(--line); border-radius: 8px; }
.approval-panel h3, .approval-panel p { margin-top: 0; }
.approval-panel p { color: var(--ink-secondary); line-height: 1.6; }
.approval-actions { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
