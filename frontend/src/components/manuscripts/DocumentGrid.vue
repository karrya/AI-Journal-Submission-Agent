<script setup lang="ts">
import { computed } from 'vue'
import type { DocumentRendition, DocumentType, ManuscriptDocument } from '../../api/manuscriptPipeline'

const props = defineProps<{ documents: ManuscriptDocument[] }>()
const emit = defineEmits<{
  select: [document: ManuscriptDocument]
  download: [document: ManuscriptDocument, rendition: DocumentRendition]
  regenerate: [document: ManuscriptDocument]
  approve: [document: ManuscriptDocument]
}>()

const order: DocumentType[] = [
  'MANUSCRIPT', 'TITLE_PAGE', 'ANONYMOUS', 'COVER_LETTER', 'DECLARATION',
  'CONFLICT_OF_INTEREST', 'AUTHOR_CONTRIBUTION',
  'ETHICS', 'PERMISSION', 'HIGHLIGHTS', 'GRAPHICAL_ABSTRACT',
]
const labels: Record<DocumentType, string> = {
  MANUSCRIPT: '主稿件正文',
  TITLE_PAGE: 'Title Page 标题页',
  ANONYMOUS: 'Anonymous 匿名稿件',
  COVER_LETTER: 'Cover Letter 投稿信',
  DECLARATION: 'Declaration 声明',
  CONFLICT_OF_INTEREST: '利益冲突声明',
  AUTHOR_CONTRIBUTION: '作者贡献声明',
  ETHICS: '伦理声明',
  PERMISSION: '版权许可',
  HIGHLIGHTS: 'Highlights',
  GRAPHICAL_ABSTRACT: 'Graphical Abstract 图文摘要',
}

const latest = computed(() => {
  const byType = new Map<DocumentType, ManuscriptDocument>()
  for (const document of props.documents) {
    const current = byType.get(document.document_type)
    if (!current || document.logical_version > current.logical_version) byType.set(document.document_type, document)
  }
  return order.map((type) => byType.get(type)).filter((item): item is ManuscriptDocument => Boolean(item))
})

function slug(document: ManuscriptDocument): string {
  return document.document_type.toLowerCase().replaceAll('_', '-')
}

function rendition(document: ManuscriptDocument, format: 'DOCX' | 'PDF'): DocumentRendition | undefined {
  return document.renditions.find((item) => item.format === format)
}
</script>

<template>
  <section aria-labelledby="document-grid-title">
    <div class="document-grid-heading">
      <h2 id="document-grid-title">投稿文档</h2>
      <span>按导入材料生成所需文档，当前仅生成 DOCX；历史版本不被覆盖。</span>
    </div>
    <div v-if="latest.length === 0" class="empty-documents">文档正在生成，请稍候。</div>
    <div v-else class="document-grid">
      <article v-for="document in latest" :key="document.id" class="document-card" :data-test="`document-card-${slug(document)}`">
        <div class="document-card-heading">
          <span class="document-icon" aria-hidden="true">{{ document.document_type === 'MANUSCRIPT' ? 'M' : document.document_type.slice(0, 1) }}</span>
          <div><h3>{{ labels[document.document_type] }}</h3><span>逻辑版本 {{ document.logical_version }}</span></div>
        </div>
        <div class="document-state" :class="`status-${document.status.toLowerCase()}`">
          {{ document.status }}<span v-if="document.status === 'DRAFT'"> · DRAFT 水印</span>
        </div>
        <ul v-if="document.validation_issues.length" class="document-issues">
          <li v-for="issue in document.validation_issues.slice(0, 3)" :key="`${issue.code}-${issue.field_path}`">{{ issue.message }}</li>
        </ul>
        <button type="button" class="document-select" data-test="select-document" @click="emit('select', document)">查看与编辑</button>
        <div class="rendition-actions">
          <button
            v-for="format in (['DOCX', 'PDF'] as const)"
            :key="format"
            type="button"
            :data-test="`${slug(document)}-download-${format.toLowerCase()}`"
            :disabled="!rendition(document, format)"
            @click="emit('download', document, rendition(document, format)!)"
          >下载 {{ format }}</button>
        </div>
        <div class="document-actions">
          <button type="button" class="text-action" :data-test="`${slug(document)}-regenerate`" :disabled="document.status === 'SUPERSEDED'" @click="emit('regenerate', document)">重新生成</button>
          <button type="button" class="text-action" :data-test="`${slug(document)}-approve`" :disabled="document.status !== 'READY'" @click="emit('approve', document)">批准</button>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.document-grid-heading { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.document-grid-heading h2 { margin: 0; }
.document-grid-heading > span { color: var(--ink-secondary); font-size: 12px; }
.document-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.document-card { display: flex; flex-direction: column; min-width: 0; padding: 15px; background: #fff; border: 1px solid var(--line); border-radius: 10px; }
.document-card-heading { display: flex; gap: 9px; align-items: center; }
.document-card-heading h3 { margin: 0; font-size: 14px; overflow-wrap: anywhere; }
.document-card-heading span { color: var(--ink-secondary); font-size: 11px; }
.document-icon { display: grid; place-items: center; width: 32px; height: 32px; flex: 0 0 32px; color: #285fbd; background: #edf3fc; border-radius: 7px; font-weight: 700; }
.document-state { width: fit-content; margin: 12px 0; padding: 4px 7px; border-radius: 5px; font-size: 11px; background: #eef2f7; }
.status-approved { color: #245c47; background: #eff8f3; }
.status-needs_input { color: #8b2b2b; background: #fff3f2; }
.document-issues { flex: 1; padding-left: 18px; color: #735015; font-size: 11px; }
.document-select { min-height: 34px; color: #285fbd; background: transparent; border: 0; text-align: left; padding: 0; }
.rendition-actions, .document-actions { display: flex; gap: 6px; margin-top: 10px; }
.rendition-actions button { flex: 1; min-height: 34px; padding: 4px; color: #28466f; background: #fff; border: 1px solid #b9c6d8; border-radius: 5px; font-size: 11px; }
.text-action { flex: 1; min-height: 32px; padding: 3px; color: #285fbd; background: transparent; border: 0; font-size: 11px; text-decoration: underline; }
.empty-documents { padding: 30px; text-align: center; color: var(--ink-secondary); border: 1px dashed #bdc8d8; border-radius: 8px; }
@media(max-width: 1200px) { .document-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media(max-width: 620px) { .document-grid { grid-template-columns: 1fr; } .document-grid-heading { flex-direction: column; } }
</style>
