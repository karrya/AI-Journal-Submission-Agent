<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ManuscriptDocument } from '../../api/manuscriptPipeline'

interface AuthorOption { author_id: string; display_name: string }
interface AssignmentView { author_id: string; author_name: string; roles: string[] }
interface TitlePageAuthorView { name: string; affiliation: string; email: string; is_corresponding: boolean }

const props = withDefaults(defineProps<{
  document: ManuscriptDocument
  busy?: boolean
  authors?: AuthorOption[]
}>(), { busy: false, authors: () => [] })
const emit = defineEmits<{
  save: [content: Record<string, unknown>]
  'replace-source': [file: File]
}>()

const content = ref<Record<string, any>>({})
function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}
watch(() => [props.document.id, props.document.content_hash], () => {
  content.value = cloneJson(props.document.content)
}, { immediate: true })

const type = computed(() => props.document.document_type)
const roles = [
  'Conceptualization', 'Data curation', 'Formal analysis', 'Funding acquisition',
  'Investigation', 'Methodology', 'Project administration', 'Resources', 'Software',
  'Supervision', 'Validation', 'Visualization', 'Writing – original draft', 'Writing – review & editing',
]
const assignments = computed<AssignmentView[]>(() => content.value.assignments ?? [])
const highlights = computed<string[]>(() => content.value.items ?? [])
const highlightAnchors = computed<string[]>(() => content.value.source_anchors ?? [])
const graphicalBlocks = computed<Array<{ text: string }>>(() => content.value.blocks ?? [])
const titleAuthors = computed<TitlePageAuthorView[]>(() => content.value.authors ?? [])
const redactedTerms = computed<string[]>(() => content.value.redacted_terms ?? [])

function addTitleAuthor(): void {
  content.value.authors ??= []
  content.value.authors.push({ name: '', affiliation: '', email: '', is_corresponding: content.value.authors.length === 0 })
}

function removeTitleAuthor(index: number): void {
  content.value.authors.splice(index, 1)
}

function hasRole(authorId: string, role: string): boolean {
  return assignments.value.some((item) => item.author_id === authorId && item.roles.includes(role))
}

function toggleRole(author: AuthorOption, role: string, checked: boolean): void {
  const current = cloneJson(assignments.value) as AssignmentView[]
  let assignment = current.find((item) => item.author_id === author.author_id)
  if (checked && !assignment) {
    assignment = { author_id: author.author_id, author_name: author.display_name, roles: [] }
    current.push(assignment)
  }
  if (!assignment) return
  assignment.roles = checked
    ? [...new Set([...assignment.roles, role])]
    : assignment.roles.filter((item) => item !== role)
  content.value.assignments = current.filter((item) => item.roles.length > 0)
}

function addHighlight(): void {
  content.value.items ??= []
  content.value.source_anchors ??= []
  if (content.value.items.length >= 5) return
  content.value.items.push('')
  content.value.source_anchors.push(content.value.source_anchors.at(-1) ?? 'document')
}

function removeHighlight(index: number): void {
  content.value.items.splice(index, 1)
  content.value.source_anchors.splice(index, 1)
}

function replaceSource(event: Event): void {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (file) emit('replace-source', file)
}

function save(): void {
  if (!props.busy) emit('save', cloneJson(content.value))
}
</script>

<template>
  <section class="document-editor" aria-labelledby="document-editor-title">
    <div class="editor-heading">
      <div><h2 id="document-editor-title">{{ type.replaceAll('_', ' ') }}</h2><span>版本 {{ document.logical_version }} · {{ document.status }}</span></div>
      <span v-if="document.status === 'APPROVED'" class="approved-note">已批准内容不可直接覆盖；保存会创建新草稿版本。</span>
    </div>
    <ul v-if="document.validation_issues.length" class="editor-issues" data-test="document-issues">
      <li v-for="issue in document.validation_issues" :key="`${issue.code}-${issue.field_path}`">{{ issue.message }}</li>
    </ul>

    <div v-if="type === 'MANUSCRIPT'" class="editor-section">
      <p>主稿件保留源 DOCX 的图片、表格、公式和参考文献。需要深度修改时，请下载源 DOCX 编辑后替换。</p>
      <dl><div><dt>源文件</dt><dd>{{ content.source_file_id }}</dd></div><div><dt>源语言</dt><dd>{{ content.language }}</dd></div></dl>
      <label>上传修订后的 DOCX
        <input data-test="main-replacement-docx" type="file" accept=".docx" @change="replaceSource">
      </label>
    </div>

    <div v-else-if="type === 'TITLE_PAGE'" class="editor-section">
      <label>文章类型<input v-model="content.article_type" data-test="title-page-article-type"></label>
      <label>关键词（每行一个）<textarea
        :value="(content.keywords ?? []).join('\n')"
        data-test="title-page-keywords"
        rows="3"
        @change="content.keywords = ($event.target as HTMLTextAreaElement).value.split('\n').map((item) => item.trim()).filter(Boolean)"
      /></label>
      <div v-for="(author, index) in titleAuthors" :key="index" class="graphical-block">
        <label>作者姓名<input v-model="author.name" :data-test="`title-page-author-name-${index}`"></label>
        <label>单位<input v-model="author.affiliation" :data-test="`title-page-author-affiliation-${index}`"></label>
        <label>邮箱<input
          v-model="author.email"
          :data-test="author.is_corresponding ? 'title-page-corresponding-email' : `title-page-author-email-${index}`"
        ></label>
        <label class="checkbox-field"><input v-model="author.is_corresponding" type="checkbox">通讯作者</label>
        <button type="button" class="action-button action-button--neutral" :aria-label="`删除作者 ${index + 1}`" @click="removeTitleAuthor(index)">删除作者</button>
      </div>
      <button type="button" class="action-button action-button--neutral" data-test="add-title-page-author" @click="addTitleAuthor">添加作者</button>
    </div>

    <div v-else-if="type === 'ANONYMOUS'" class="editor-section">
      <p>匿名稿件由源 DOCX 生成：自动移除致谢、基金、作者贡献、利益冲突和伦理等身份相关章节，替换正文/表格/页眉页脚中的作者、单位、邮箱和基金识别词，并清空文档作者属性。</p>
      <dl><div><dt>源文件</dt><dd>{{ content.source_file_id }}</dd></div><div><dt>源语言</dt><dd>{{ content.language }}</dd></div></dl>
      <div>
        <p>自动替换的识别词：</p>
        <ul v-if="redactedTerms.length"><li v-for="term in redactedTerms" :key="term">{{ term }}</li></ul>
        <p v-else>暂无自动识别词。</p>
      </div>
      <label>上传匿名源 DOCX
        <input data-test="anonymous-replacement-docx" type="file" accept=".docx" @change="replaceSource">
      </label>
    </div>

    <div v-else-if="type === 'DECLARATION'" class="editor-section">
      <label>基金与资助<textarea v-model="content.funding" data-test="declaration-funding" rows="3" /></label>
      <label>利益冲突<textarea v-model="content.conflict_of_interest" data-test="declaration-conflict-of-interest" rows="3" /></label>
      <label>作者贡献<textarea v-model="content.author_contributions" data-test="declaration-author-contributions" rows="3" /></label>
      <label>伦理声明<textarea v-model="content.ethics" data-test="declaration-ethics" rows="3" /></label>
      <label>数据可用性<textarea v-model="content.data_availability" data-test="declaration-data-availability" rows="3" /></label>
      <label>致谢<textarea v-model="content.acknowledgements" data-test="declaration-acknowledgements" rows="3" /></label>
    </div>

    <div v-else-if="type === 'COVER_LETTER'" class="editor-section form-grid">
      <p>目标期刊将在实际投稿时选择，可按不同期刊分别定制。</p>
      <label>通讯作者<input v-model="content.corresponding_author"></label>
      <label class="checkbox-field"><input v-model="content.originality_confirmed" data-test="cover-originality-confirmed" type="checkbox">确认原创且未一稿多投</label>
      <label class="checkbox-field"><input v-model="content.omit_reviewers" data-test="cover-omit-reviewers" type="checkbox">明确不提供推荐审稿人</label>
      <label>利益冲突摘要<textarea v-model="content.conflict_summary" rows="3" /></label>
      <label>亮点（每行一条）<textarea :value="(content.highlights ?? []).join('\n')" rows="4" @change="content.highlights = ($event.target as HTMLTextAreaElement).value.split('\n').filter(Boolean)" /></label>
    </div>

    <div v-else-if="type === 'CONFLICT_OF_INTEREST'" class="editor-section">
      <label>利益冲突声明<textarea v-model="content.statement" data-test="coi-statement" rows="5" /></label>
      <label class="checkbox-field"><input v-model="content.confirmed_declaration" data-test="coi-confirmed" type="checkbox" :true-value="content.statement" :false-value="null">我确认上述声明代表全体作者的确认结果</label>
    </div>

    <div v-else-if="type === 'AUTHOR_CONTRIBUTION'" class="editor-section">
      <div class="credit-table-wrap">
        <table class="credit-table">
          <thead><tr><th>作者</th><th>CRediT 角色</th></tr></thead>
          <tbody><tr v-for="author in authors" :key="author.author_id">
            <th scope="row">{{ author.display_name }}</th>
            <td><label v-for="role in roles" :key="role" class="credit-role">
              <input
                type="checkbox"
                :data-test="`credit-role-${author.author_id}-${roles.indexOf(role) === 0 ? 'CONCEPTUALIZATION' : role}`"
                :checked="hasRole(author.author_id, role)"
                @change="toggleRole(author, role, ($event.target as HTMLInputElement).checked)"
              >{{ role }}
            </label></td>
          </tr></tbody>
        </table>
      </div>
      <p v-if="authors.length === 0">当前稿件没有可编辑的作者名单。</p>
      <label>贡献叙述<textarea v-model="content.narrative" rows="4" /></label>
      <label class="checkbox-field"><input v-model="content.credit_confirmed" data-test="credit-confirmed" type="checkbox">确认作者分工和顺序</label>
    </div>

    <div v-else-if="type === 'ETHICS'" class="editor-section">
      <label>伦理声明<textarea v-model="content.statement" rows="6" /></label>
      <label class="checkbox-field"><input v-model="content.not_applicable" type="checkbox">明确确认伦理审批不适用</label>
      <div class="form-grid">
        <label>伦理委员会<input v-model="content.committee"></label>
        <label>批准号<input v-model="content.approval_number"></label>
        <label>批准日期<input v-model="content.approval_date" type="date"></label>
      </div>
    </div>

    <div v-else-if="type === 'PERMISSION'" class="editor-section">
      <label>版权许可声明或授权申请内容<textarea v-model="content.statement" rows="6" /></label>
      <label class="checkbox-field"><input v-model="content.not_applicable" type="checkbox">明确确认版权许可不适用</label>
      <p>引用素材和真实授权证明继续作为原始文件保留，不在此处生成证明。</p>
    </div>

    <div v-else-if="type === 'HIGHLIGHTS'" class="editor-section">
      <div v-for="(highlight, index) in highlights" :key="index" class="highlight-row">
        <input v-model="highlights[index]" :data-test="`highlight-${index}`" :aria-label="`Highlight ${index + 1}: ${highlight}`">
        <input v-model="highlightAnchors[index]" :aria-label="`Highlight ${index + 1} 来源锚点`" placeholder="未定位到正文来源">
        <button type="button" class="action-button action-button--neutral" :aria-label="`删除 Highlight ${index + 1}`" @click="removeHighlight(index)">删除</button>
      </div>
      <button type="button" class="action-button action-button--neutral" data-test="add-highlight" :disabled="(content.items ?? []).length >= 5" @click="addHighlight">添加亮点</button>
    </div>

    <div v-else-if="type === 'GRAPHICAL_ABSTRACT'" class="editor-section">
      <label>图文摘要标题/说明<textarea v-model="content.caption" data-test="graphical-caption" rows="3" /></label>
      <div v-for="(block, index) in graphicalBlocks" :key="index" class="graphical-block">
        <label>内容块 {{ index + 1 }}<input v-model="block.text" :data-test="`graphical-block-${index}`"></label>
      </div>
      <p>可选择正文已有图片；流程框图保持可编辑，不生成新的科研数据。</p>
      <label class="checkbox-field"><input v-model="content.layout_confirmed" data-test="graphical-layout-confirmed" type="checkbox">确认图文摘要布局</label>
    </div>

    <div class="editor-actions">
      <button type="button" class="action-button action-button--create" data-test="save-document" :disabled="busy" @click="save">{{ busy ? '正在保存…' : '保存为新文档版本' }}</button>
    </div>
  </section>
</template>

<style scoped>
.document-editor { min-width: 0; }
.editor-heading { display: flex; justify-content: space-between; gap: 14px; margin-bottom: 14px; }
.editor-heading h2 { margin: 0 0 5px; }
.editor-heading span { color: var(--ink-secondary); }
.approved-note { padding: 8px; color: #245c47; background: #eff8f3; border-radius: 6px; }
.editor-section { display: grid; gap: 13px; }
.editor-section label { display: grid; gap: 6px; font-weight: 600; }
.editor-section input:not([type="checkbox"]), .editor-section textarea { width: 100%; min-height: 40px; padding: 8px; border: 1px solid #bdc8d8; border-radius: 6px; background: #fff; }
.checkbox-field { display: flex !important; grid-template-columns: auto 1fr; align-items: center; gap: 8px !important; }
.checkbox-field input { width: 18px; min-height: 18px; }
.form-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.editor-issues { padding: 12px 12px 12px 30px; color: #735015; background: #fff8e9; border-radius: 7px; }
.highlight-row { display: grid; grid-template-columns: 1fr 120px auto; gap: 7px; }
.credit-table-wrap { overflow-x: auto; }
.credit-table { width: 100%; border-collapse: collapse; }
.credit-table th, .credit-table td { padding: 8px; border: 1px solid var(--line); text-align: left; vertical-align: top; }
.credit-role { display: flex !important; align-items: center; gap: 6px; margin: 4px 0; font-weight: 400 !important; }
.graphical-block { padding: 8px; background: var(--surface-soft); border-radius: 6px; }
.editor-actions { display: flex; justify-content: flex-end; margin-top: 18px; }
@media(max-width: 700px) { .form-grid { grid-template-columns: 1fr; } .highlight-row { grid-template-columns: 1fr; } .editor-heading { flex-direction: column; } }
</style>
