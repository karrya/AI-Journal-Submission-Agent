import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from '../api/client'
import type { ManuscriptFile } from '../api/files'
import FilePreviewModal from './FilePreviewModal.vue'

vi.mock('docx-preview', () => ({
  renderAsync: vi.fn(async (_data: ArrayBuffer, container: HTMLElement) => {
    const paragraph = document.createElement('p')
    paragraph.textContent = 'Formatted manuscript'
    paragraph.style.fontFamily = 'SimSun'
    paragraph.style.textAlign = 'center'
    container.appendChild(paragraph)
  }),
}))

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

const file: ManuscriptFile = {
  id: 'f1', file_family_id: 'family1', manuscript_id: 'm1', manuscript_version_id: 'v1',
  file_type: 'main_manuscript', display_name: 'Main manuscript', file_version: 1,
  original_filename: 'paper.pdf', mime_type: 'application/pdf', extension: '.pdf', size_bytes: 8,
  sha256: 'a'.repeat(64), scan_status: 'not_scanned', integrity_status: 'normal', status: 'active',
  created_at: '2026-11-02T00:00:00Z', uploaded_by: 'u1',
}

function mountPreview(overrides: Partial<ManuscriptFile> = {}) {
  return mount(FilePreviewModal, {
    props: { modelValue: true, file: { ...file, ...overrides } },
    global: { stubs: { teleport: true, transition: false } },
  })
}

describe('FilePreviewModal', () => {
  afterEach(() => vi.restoreAllMocks())

  it('previews the authorized PDF response without exposing a storage path', async () => {
    const createObjectURL = vi.fn(() => 'blob:authorized-preview')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    const adapter = vi.fn<AxiosAdapter>(async (config) => success(
      config, new Blob(['%PDF-1.4'], { type: 'application/pdf' }),
    ))
    api.defaults.adapter = adapter
    const wrapper = mountPreview()
    await flushPromises()

    expect(adapter.mock.calls[0]?.[0]).toMatchObject({
      method: 'get', url: '/files/f1/download', responseType: 'blob',
    })
    expect(wrapper.get('[data-test="file-preview-pdf"]').attributes('src')).toBe('blob:authorized-preview')
    expect(wrapper.get('[data-test="file-preview-pdf"]').attributes('title')).toContain('paper.pdf')

    await wrapper.setProps({ modelValue: false })
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:authorized-preview')
  })

  it('renders DOCX content with the document renderer instead of flattening it to plain text', async () => {
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => success(
      config, new Blob(['docx package'], { type: file.mime_type }),
    ))
    const wrapper = mountPreview({
      original_filename: 'paper.docx',
      mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      extension: '.docx',
    })
    await vi.waitFor(() => expect(wrapper.find('[data-test="file-preview-docx"]').exists()).toBe(true))
    const preview = wrapper.get('[data-test="file-preview-docx"]')
    expect(preview.text()).toContain('Formatted manuscript')
    const paragraph = preview.get('p')
    expect(paragraph.attributes('style')).toContain('font-family: SimSun')
    expect(paragraph.attributes('style')).toContain('text-align: center')
  })

  it('preserves whitespace and line breaks in text previews', async () => {
    const content = '  First line\n\n\tSecond line  '
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => success(
      config, new Blob([content], { type: 'text/plain' }),
    ))
    const wrapper = mountPreview({ original_filename: 'notes.txt', mime_type: 'text/plain', extension: '.txt' })
    await vi.waitFor(() => expect(wrapper.find('[data-test="file-preview-text"]').exists()).toBe(true))
    expect(wrapper.get('[data-test="file-preview-text"]').element.textContent).toBe(content)
  })

  it('offers download when the browser cannot faithfully preview the format', async () => {
    const adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
    const wrapper = mountPreview({
      original_filename: 'results.xlsx',
      mime_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      extension: '.xlsx',
    })
    await flushPromises()

    expect(wrapper.text()).toContain('暂不支持在线预览')
    expect(adapter).not.toHaveBeenCalled()
    await wrapper.get('[data-test="preview-download"]').trigger('click')
    expect(wrapper.emitted('download')?.[0]?.[0]).toMatchObject({ id: 'f1', original_filename: 'results.xlsx' })
  })

  it('shows an error when the authorized preview request fails', async () => {
    api.defaults.adapter = vi.fn<AxiosAdapter>(async () => { throw new Error('network failed') })
    const wrapper = mountPreview()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('无法预览文件')
    expect(wrapper.find('[data-test="file-preview-pdf"]').exists()).toBe(false)
  })

  it('ignores a response that arrives after the preview is closed', async () => {
    let requestConfig: InternalAxiosRequestConfig | undefined
    let resolveDownload: ((response: AxiosResponse) => void) | undefined
    api.defaults.adapter = vi.fn<AxiosAdapter>((config) => new Promise((resolve) => {
      requestConfig = config
      resolveDownload = resolve
    }))
    const createObjectURL = vi.fn(() => 'blob:late-preview')
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    const wrapper = mountPreview()
    await wrapper.setProps({ modelValue: false })
    resolveDownload?.(success(requestConfig!, new Blob(['late pdf'], { type: 'application/pdf' })))
    await flushPromises()

    expect(createObjectURL).not.toHaveBeenCalled()
  })
})
