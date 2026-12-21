import { mount } from '@vue/test-utils'
import DocumentEditor from './DocumentEditor.vue'
import { makeDocument } from '../../test/manuscriptDocuments'

describe('DocumentEditor', () => {
  it('edits and explicitly confirms a conflict declaration', async () => {
    const document = makeDocument('CONFLICT_OF_INTEREST')
    document.status = 'DRAFT'
    document.content.confirmed_declaration = null
    const wrapper = mount(DocumentEditor, { props: { document } })
    await wrapper.get('[data-test="coi-statement"]').setValue('No competing interests.')
    await wrapper.get('[data-test="coi-confirmed"]').setValue(true)
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.statement).toBe('No competing interests.')
    expect(content.confirmed_declaration).toBe('No competing interests.')
  })

  it('edits the CRediT author-role matrix with explicit confirmation', async () => {
    const document = makeDocument('AUTHOR_CONTRIBUTION')
    document.content.assignments = []
    document.content.credit_confirmed = false
    const wrapper = mount(DocumentEditor, {
      props: {
        document,
        authors: [{ author_id: 'a1', display_name: 'Author One' }],
      },
    })
    await wrapper.get('[data-test="credit-role-a1-CONCEPTUALIZATION"]').setValue(true)
    await wrapper.get('[data-test="credit-confirmed"]').setValue(true)
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.credit_confirmed).toBe(true)
    expect(content.assignments).toEqual([{ author_id: 'a1', author_name: 'Author One', roles: ['Conceptualization'] }])
  })

  it('edits ordered highlights and adds a fourth item', async () => {
    const document = makeDocument('HIGHLIGHTS')
    document.content.source_anchors = ['p1', '', 'p2']
    const wrapper = mount(DocumentEditor, { props: { document } })
    expect(wrapper.get('input[aria-label="Highlight 2 来源锚点"]').attributes('placeholder')).toBe('未定位到正文来源')
    await wrapper.get('[data-test="highlight-0"]').setValue('Updated finding')
    await wrapper.get('[data-test="add-highlight"]').trigger('click')
    await wrapper.get('[data-test="highlight-3"]').setValue('Fourth finding')
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.items).toEqual(['Updated finding', 'Finding two', 'Finding three', 'Fourth finding'])
    expect(content.source_anchors).toHaveLength(4)
  })

  it('keeps the cover letter generic and confirms reviewer omission and originality', async () => {
    const document = makeDocument('COVER_LETTER')
    document.content.target_journal = ''
    document.content.editor = ''
    document.content.omit_reviewers = false
    document.content.originality_confirmed = false
    const wrapper = mount(DocumentEditor, { props: { document } })
    expect(wrapper.find('[data-test="cover-target-journal"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="cover-editor"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('目标期刊将在实际投稿时选择，可按不同期刊分别定制')
    await wrapper.get('[data-test="cover-originality-confirmed"]').setValue(true)
    await wrapper.get('[data-test="cover-omit-reviewers"]').setValue(true)
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.target_journal).toBe('')
    expect(content.editor).toBe('')
    expect(content.originality_confirmed).toBe(true)
    expect(content.omit_reviewers).toBe(true)
  })

  it('edits graphical abstract text and confirms its layout', async () => {
    const document = makeDocument('GRAPHICAL_ABSTRACT')
    document.content.layout_confirmed = false
    const wrapper = mount(DocumentEditor, { props: { document } })
    await wrapper.get('[data-test="graphical-caption"]').setValue('Updated caption')
    await wrapper.get('[data-test="graphical-block-0"]').setValue('Collect data')
    await wrapper.get('[data-test="graphical-layout-confirmed"]').setValue(true)
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.caption).toBe('Updated caption')
    expect(content.layout_confirmed).toBe(true)
    expect((content.blocks as Array<{ text: string }>)[0].text).toBe('Collect data')
  })

  it('edits title page article type, keywords and corresponding author', async () => {
    const document = makeDocument('TITLE_PAGE')
    const wrapper = mount(DocumentEditor, { props: { document } })
    await wrapper.get('[data-test="title-page-article-type"]').setValue('review')
    await wrapper.get('[data-test="title-page-keywords"]').setValue('ai\nsensors')
    await wrapper.get('[data-test="title-page-corresponding-email"]').setValue('corresponding@example.test')
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.article_type).toBe('review')
    expect(content.keywords).toEqual(['ai', 'sensors'])
    expect((content.authors as Array<{ email: string }>)[0].email).toBe('corresponding@example.test')
  })

  it('edits declaration sections', async () => {
    const document = makeDocument('DECLARATION')
    const wrapper = mount(DocumentEditor, { props: { document } })
    await wrapper.get('[data-test="declaration-funding"]').setValue('Funded by Synthetic Grant.')
    await wrapper.get('[data-test="declaration-data-availability"]').setValue('Data at repository.')
    await wrapper.get('[data-test="save-document"]').trigger('click')
    const content = wrapper.emitted('save')?.[0][0] as Record<string, unknown>
    expect(content.funding).toBe('Funded by Synthetic Grant.')
    expect(content.data_availability).toBe('Data at repository.')
  })

  it('shows anonymous redaction terms and supports source replacement', async () => {
    const document = makeDocument('ANONYMOUS')
    const wrapper = mount(DocumentEditor, { props: { document } })
    expect(wrapper.text()).toContain('Author One')
    expect(wrapper.text()).toContain('Synthetic University')
    const input = wrapper.get('[data-test="anonymous-replacement-docx"]')
    const file = new File(['docx'], 'blinded.docx')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    expect(wrapper.emitted('replace-source')?.[0]).toEqual([file])
  })

  it('explains immutable approval and supports source DOCX replacement', async () => {
    const document = makeDocument('MANUSCRIPT')
    document.status = 'APPROVED'
    const wrapper = mount(DocumentEditor, { props: { document } })
    expect(wrapper.text()).toContain('已批准内容不可直接覆盖')
    const input = wrapper.get('[data-test="main-replacement-docx"]')
    const file = new File(['docx'], 'revised.docx')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    expect(wrapper.emitted('replace-source')?.[0]).toEqual([file])
  })
})
