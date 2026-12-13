import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from '../../api/client'
import { makeDocument } from '../../test/manuscriptDocuments'
import ManuscriptPipelineView from './ManuscriptPipelineView.vue'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: 'OK', headers: {}, config }
}

describe('ManuscriptPipelineView cancellation boundary', () => {
  afterEach(() => vi.restoreAllMocks())

  it('does not cancel a task when originality is selected in the cover editor', async () => {
    const job = {
      id: 'job-1', manuscript_id: 'm1', owner_author_id: 'a1', original_filename: 'synthetic.zip',
      status: 'COMPLETED', current_step: 'COMPLETED', progress: 100, attempt_count: 1,
      retryable: false, created_at: '2026-12-07T00:00:00Z', updated_at: '2026-12-07T00:00:00Z',
    }
    const generation = {
      id: 'generation-1', manuscript_id: 'm1', manuscript_version_id: 'v1',
      status: 'COMPLETED', current_step: 'COMPLETED', progress: 100, attempt_count: 1,
      retryable: false, documents_url: '', created_at: '2026-12-07T00:00:00Z',
    }
    const manuscript = {
      id: 'm1', internal_number: 'M-1', owner_author_id: 'a1', title: 'Synthetic study',
      abstract: 'Abstract', keywords: [], article_type: 'research', language: 'en',
      status: 'active', current_version_id: 'v1', authors: [],
      created_at: '2026-12-07T00:00:00Z', updated_at: '2026-12-07T00:00:00Z',
    }
    const document = makeDocument('COVER_LETTER')
    document.content.originality_confirmed = false
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscript-imports/job-1') return success(config, job)
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions/v1/documents/generate') return success(config, generation)
      if (config.url === '/manuscripts/m1/versions/v1/documents') return success(config, { items: [document] })
      if (config.url === `/manuscript-documents/${document.id}`) return success(config, document)
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter

    const wrapper = mount(ManuscriptPipelineView, { props: { jobId: job.id } })
    await flushPromises()
    await wrapper.get('[data-test="cover-originality-confirmed"]').setValue(true)

    expect(adapter.mock.calls.every(
      ([config]) => !String(config.url).endsWith('/cancel'),
    )).toBe(true)
    wrapper.unmount()
  })
})
