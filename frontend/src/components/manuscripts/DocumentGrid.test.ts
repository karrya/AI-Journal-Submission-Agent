import { mount } from '@vue/test-utils'
import DocumentGrid from './DocumentGrid.vue'
import { eightDocumentFixtures, makeDocument } from '../../test/manuscriptDocuments'

describe('DocumentGrid', () => {
  it('shows all eight document types with DOCX and PDF actions', () => {
    const wrapper = mount(DocumentGrid, { props: { documents: eightDocumentFixtures() } })
    expect(wrapper.findAll('[data-test^="document-card-"]')).toHaveLength(8)
    expect(wrapper.findAll('[data-test$="-download-docx"]')).toHaveLength(8)
    expect(wrapper.findAll('[data-test$="-download-pdf"]')).toHaveLength(8)
  })

  it('shows only returned documents and describes DOCX-only generation', () => {
    const documents = eightDocumentFixtures()
      .filter((document) => ['MANUSCRIPT', 'COVER_LETTER', 'HIGHLIGHTS', 'GRAPHICAL_ABSTRACT'].includes(document.document_type))
      .map((document) => ({ ...document, renditions: document.renditions.filter((rendition) => rendition.format === 'DOCX') }))
    const wrapper = mount(DocumentGrid, { props: { documents } })

    expect(wrapper.get('#document-grid-title').text()).toBe('投稿文档')
    expect(wrapper.text()).toContain('当前仅生成 DOCX')
    expect(wrapper.findAll('[data-test^="document-card-"]')).toHaveLength(4)
    expect(wrapper.findAll('[data-test$="-download-pdf"]').every((button) => button.attributes('disabled') !== undefined)).toBe(true)
  })

  it('emits selection, download, regeneration and approval actions', async () => {
    const documents = eightDocumentFixtures()
    const wrapper = mount(DocumentGrid, { props: { documents } })
    await wrapper.get('[data-test="document-card-manuscript"] [data-test="select-document"]').trigger('click')
    expect(wrapper.emitted('select')?.[0]).toEqual([documents[0]])

    await wrapper.get('[data-test="manuscript-download-docx"]').trigger('click')
    expect(wrapper.emitted('download')?.[0]).toEqual([documents[0], documents[0].renditions[0]])

    await wrapper.get('[data-test="cover-letter-regenerate"]').trigger('click')
    expect(wrapper.emitted('regenerate')?.[0]).toEqual([documents[1]])
    await wrapper.get('[data-test="cover-letter-approve"]').trigger('click')
    expect(wrapper.emitted('approve')?.[0]).toEqual([documents[1]])
  })

  it('shows DRAFT labels and readable validation issues', () => {
    const cover = makeDocument('COVER_LETTER')
    cover.status = 'DRAFT'
    cover.validation_issues = [{ code: 'PENDING_CONTENT', message: '仍需确认推荐审稿人', field_path: 'reviewers', blocking: true }]
    const documents = eightDocumentFixtures().map((document) => document.document_type === 'COVER_LETTER' ? cover : document)
    const wrapper = mount(DocumentGrid, { props: { documents } })
    expect(wrapper.get('[data-test="document-card-cover-letter"]').text()).toContain('DRAFT')
    expect(wrapper.get('[data-test="document-card-cover-letter"]').text()).toContain('仍需确认推荐审稿人')
  })
})
