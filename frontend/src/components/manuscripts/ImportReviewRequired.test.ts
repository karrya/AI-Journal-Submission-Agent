import { flushPromises, mount } from '@vue/test-utils'
import { AxiosError, type AxiosAdapter, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { api } from '../../api/client'
import type { ImportItem, ImportReview, MetadataCandidate } from '../../api/manuscriptPipeline'
import ImportReviewStep from './ImportReviewStep.vue'

const now = '2026-12-07T00:00:00Z'
const job = {
  id: 'job-required', manuscript_id: null, owner_author_id: 'a1', original_filename: 'archive.zip',
  status: 'AWAITING_REVIEW', current_step: 'REVIEW_REQUIRED', progress: 100,
  attempt_count: 1, retryable: false, created_at: now, updated_at: now, completed_at: null,
}
const main: ImportItem = {
  id: 'item-main', member_name: 'body.docx', display_name: 'body.docx', sha256: 'a'.repeat(64),
  mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  size_bytes: 100, kind: 'MAIN_MANUSCRIPT', confidence: 0.98, review_status: 'ACCEPTED',
  sensitive: false, parsed_summary: {},
}

function candidate(fieldPath: 'title' | 'abstract'): MetadataCandidate {
  return {
    id: `candidate-${fieldPath}`, item_id: main.id, entity_type: 'manuscript', field_path: fieldPath,
    value_json: fieldPath === 'title' ? 'Study title' : 'Study abstract', original_value_json: null,
    source_anchor: { key: 'document' }, confidence: 0.95, review_status: 'ACCEPTED',
  }
}

function reviewFixture(overrides: Partial<ImportReview> = {}): ImportReview {
  return {
    job, items: [main], candidates: [candidate('title'), candidate('abstract')],
    requires_main_selection: false, blocking_issues: [], ...overrides,
  }
}

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

describe('ImportReviewStep required fields and errors', () => {
  it('marks required controls and highlights the whole invalid field until resolved', async () => {
    const wrapper = mount(ImportReviewStep, {
      props: {
        review: reviewFixture({
          items: [{ ...main, kind: 'UNKNOWN', review_status: 'PENDING' }],
          candidates: [
            { ...candidate('title'), value_json: '', review_status: 'PENDING' },
            candidate('abstract'),
          ],
          blocking_issues: ['请选择并确认唯一的主稿件'],
        }),
      },
    })

    expect(wrapper.get('[data-test="main-manuscript-field"]').classes()).toContain('required-field--invalid')
    expect(wrapper.get('[data-test="candidate-title"]').classes()).toContain('metadata-candidate--invalid')
    expect(wrapper.get('[data-test="candidate-title"]').text()).toContain('标题')
    expect(wrapper.get('[data-test="candidate-title"]').text()).toContain('请填写并接受标题')
    expect(wrapper.get('[data-test="candidate-abstract"]').classes()).not.toContain('metadata-candidate--invalid')
    expect(wrapper.findAll('.required-marker')).toHaveLength(3)

    await wrapper.setProps({ review: reviewFixture() })

    expect(wrapper.get('[data-test="main-manuscript-field"]').classes()).not.toContain('required-field--invalid')
    expect(wrapper.get('[data-test="candidate-title"]').classes()).not.toContain('metadata-candidate--invalid')
  })

  it('shows the real backend error and request id when confirmation fails', async () => {
    const requestId = '123e4567-e89b-42d3-a456-426614174000'
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url?.endsWith('/confirm')) {
        const response = {
          data: {
            code: 'UNSUPPORTED_FILE_TYPE',
            message: '文件 body.pdf 未通过安全校验，请改选或拒绝该文件',
            request_id: requestId,
          },
          status: 415,
          statusText: 'Unsupported Media Type',
          headers: {},
          config,
        }
        throw new AxiosError('Request failed', 'ERR_BAD_REQUEST', config, undefined, response)
      }
      return success(config, main)
    })
    api.defaults.adapter = adapter
    const wrapper = mount(ImportReviewStep, { props: { review: reviewFixture() } })

    await wrapper.get('[data-test="confirm-archive-import"]').trigger('click')
    await flushPromises()

    const alert = wrapper.get('[role="alert"]')
    expect(alert.text()).toContain('文件 body.pdf 未通过安全校验，请改选或拒绝该文件')
    expect(alert.text()).toContain(requestId)
    expect(alert.text()).not.toContain('请检查主稿件和必填元数据')
  })
})
