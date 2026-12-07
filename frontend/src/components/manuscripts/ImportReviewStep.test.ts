import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from '../../api/client'
import type { ImportItem, ImportReview, MetadataCandidate } from '../../api/manuscriptPipeline'
import ImportReviewStep from './ImportReviewStep.vue'

const now = '2026-12-07T00:00:00Z'
const job = {
  id: 'job-1', manuscript_id: null, owner_author_id: 'a1', status: 'AWAITING_REVIEW',
  current_step: 'REVIEW_REQUIRED', progress: 100, attempt_count: 1, retryable: false,
  created_at: now, updated_at: now,
}
const main = {
  id: 'item-main', member_name: 'random-folder/body.docx', display_name: 'body.docx', sha256: 'a'.repeat(64),
  mime_type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', size_bytes: 100,
  kind: 'MAIN_MANUSCRIPT', confidence: 0.98, review_status: 'ACCEPTED', sensitive: false,
  duplicate_group: null, parsed_summary: { table_count: 2 }, review_note: null,
}
const metadata = {
  id: 'item-metadata', member_name: 'other/author-info.docx', display_name: 'author-info.docx', sha256: 'b'.repeat(64),
  mime_type: main.mime_type, size_bytes: 100, kind: 'AUTHOR_METADATA', confidence: 0.9,
  review_status: 'ACCEPTED', sensitive: false, duplicate_group: null, parsed_summary: {}, review_note: null,
}
const sensitive = {
  id: 'item-sensitive', member_name: 'credentials.txt', display_name: 'credentials.txt', sha256: 'c'.repeat(64),
  mime_type: 'text/plain', size_bytes: 20, kind: 'SENSITIVE_CREDENTIAL', confidence: 1,
  review_status: 'PENDING', sensitive: true, duplicate_group: null, parsed_summary: {}, review_note: null,
}
const title = {
  id: 'candidate-title', item_id: main.id, entity_type: 'manuscript', field_path: 'title',
  value_json: 'Extracted title', original_value_json: 'Extracted title', source_anchor: { paragraph_start: 3 },
  confidence: 0.95, matched_author_id: null, review_status: 'PENDING',
}

function reviewFixture(overrides: Partial<ImportReview> = {}): ImportReview {
  return {
    job, items: [main, metadata, sensitive], candidates: [title],
    requires_main_selection: false, blocking_issues: [], sensitive_message: '敏感内容已隔离',
    ...overrides,
  } as ImportReview
}

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

describe('ImportReviewStep', () => {
  let wrappers: VueWrapper[]

  beforeEach(() => { wrappers = [] })
  afterEach(() => { wrappers.forEach((wrapper) => wrapper.unmount()); vi.restoreAllMocks() })

  function mountReview(review = reviewFixture(), authors: Array<{ id: string; display_name: string }> = []): VueWrapper {
    const wrapper = mount(ImportReviewStep, { props: { review, authors } })
    wrappers.push(wrapper)
    return wrapper
  }

  it('reviews classifications and confirms metadata without exposing secrets', async () => {
    const calls: InternalAxiosRequestConfig[] = []
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      if (config.url?.includes('/candidates/')) return success(config, { ...title, review_status: 'ACCEPTED' })
      if (config.url?.endsWith('/confirm')) return success(config, {
        job_id: job.id, manuscript_id: 'm1', manuscript_version_id: 'v1', generation_job_id: 'g1',
      })
      return success(config, main)
    })
    api.defaults.adapter = adapter
    const wrapper = mountReview()
    expect(wrapper.text()).toContain('敏感内容已隔离')
    expect(wrapper.text()).not.toContain('canary-password-981')
    await wrapper.get('[data-test="candidate-title-accepted"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-test="item-main-selection"]').setValue('item-main')
    await wrapper.get('[data-test="confirm-archive-import"]').trigger('click')
    await flushPromises()

    expect(calls.find((config) => config.url?.endsWith('/confirm'))?.url).toBe('/manuscript-imports/job-1/confirm')
    expect(wrapper.emitted('confirmed')?.[0]).toEqual([{
      job_id: job.id, manuscript_id: 'm1', manuscript_version_id: 'v1', generation_job_id: 'g1',
    }])
  })

  it('selects between multiple main candidates without filename hardcoding', async () => {
    const second: ImportItem = { ...main, id: 'item-second', member_name: 'another/unknown.docx', display_name: 'unknown.docx', kind: 'UNKNOWN', review_status: 'PENDING' }
    const calls: InternalAxiosRequestConfig[] = []
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      return success(config, { ...second, kind: 'MAIN_MANUSCRIPT', review_status: 'ACCEPTED' })
    })
    const wrapper = mountReview(reviewFixture({
      items: [{ ...main, kind: 'UNKNOWN', review_status: 'PENDING' }, second],
      requires_main_selection: true,
    }))
    await wrapper.get('[data-test="item-main-selection"]').setValue('item-second')
    await flushPromises()
    const request = calls.find((config) => config.url?.endsWith('/items/item-second'))
    expect(JSON.parse(String(request?.data))).toMatchObject({ kind: 'MAIN_MANUSCRIPT', review_status: 'ACCEPTED' })
  })

  it('edits and rejects candidates while retaining original source metadata', async () => {
    const calls: InternalAxiosRequestConfig[] = []
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      return success(config, { ...title, value_json: 'Edited title', review_status: 'EDITED' })
    })
    const wrapper = mountReview()
    await wrapper.get('[data-test="candidate-title-edit"]').trigger('click')
    await wrapper.get('[data-test="candidate-title-value"]').setValue('Edited title')
    await wrapper.get('[data-test="candidate-title-save"]').trigger('click')
    await flushPromises()
    const request = calls.find((config) => config.url?.includes('/candidates/candidate-title'))
    expect(JSON.parse(String(request?.data))).toMatchObject({ value: 'Edited title', review_status: 'EDITED' })
    expect(wrapper.text()).toContain('原值：Extracted title')
    expect(wrapper.text()).toContain('第 3 段')

    await wrapper.get('[data-test="candidate-title-reject"]').trigger('click')
    await flushPromises()
    expect(JSON.parse(String(calls.at(-1)?.data))).toMatchObject({ review_status: 'REJECTED' })
  })

  it('blocks confirmation with unresolved review issues', async () => {
    const adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
    const wrapper = mountReview(reviewFixture({ blocking_issues: ['请选择并确认唯一的主稿件'] }))
    expect(wrapper.get('[data-test="confirm-archive-import"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('请选择并确认唯一的主稿件')
    await wrapper.get('[data-test="confirm-archive-import"]').trigger('click')
    expect(adapter.mock.calls).toHaveLength(0)
  })

  it('refreshes server blockers after a successful review mutation', async () => {
    const calls: InternalAxiosRequestConfig[] = []
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      if (config.url?.endsWith('/confirm')) return success(config, {
        job_id: job.id, manuscript_id: 'm1', manuscript_version_id: 'v1', generation_job_id: 'g1',
      })
      return success(config, { ...title, review_status: 'ACCEPTED' })
    })
    const wrapper = mountReview(reviewFixture({ blocking_issues: ['缺少已确认的 title'] }))
    await wrapper.get('[data-test="candidate-title-accepted"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('refresh')).toBeTruthy()
    await wrapper.setProps({ review: reviewFixture({ blocking_issues: [] }) })
    await wrapper.get('[data-test="confirm-archive-import"]').trigger('click')
    await flushPromises()
    expect(calls.some((config) => config.url?.endsWith('/confirm'))).toBe(true)
  })

  it('does not apply a late candidate response after review props change', async () => {
    let resolvePatch!: (value: AxiosResponse) => void
    const pending = new Promise<AxiosResponse>((resolve) => { resolvePatch = resolve })
    api.defaults.adapter = vi.fn<AxiosAdapter>(() => pending)
    const wrapper = mountReview()
    await wrapper.get('[data-test="candidate-title-accepted"]').trigger('click')
    const changed = reviewFixture({
      candidates: [{ ...title, value_json: 'New server title', original_value_json: 'New server title', review_status: 'ACCEPTED' }],
    })
    await wrapper.setProps({ review: changed })
    resolvePatch(success({} as InternalAxiosRequestConfig, { ...title, value_json: 'Old response title', review_status: 'ACCEPTED' }))
    await flushPromises()
    expect(wrapper.text()).toContain('New server title')
    expect(wrapper.text()).not.toContain('Old response title')
  })

  it('selects an explicit author match for an extracted candidate', async () => {
    const authorCandidate: MetadataCandidate = {
      ...title,
      id: 'candidate-author', field_path: 'author.email', entity_type: 'author',
      value_json: 'author@example.org', original_value_json: 'author@example.org',
      matched_author_id: null, review_status: 'PENDING',
    }
    const calls: InternalAxiosRequestConfig[] = []
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      return success(config, { ...authorCandidate, matched_author_id: 'a1', review_status: 'ACCEPTED' })
    })
    const wrapper = mountReview(
      reviewFixture({ candidates: [authorCandidate] }),
      [{ id: 'a1', display_name: 'Owner One' }],
    )
    await wrapper.get('[data-test="candidate-author-email-match"]').setValue('a1')
    await flushPromises()
    expect(JSON.parse(String(calls.at(-1)?.data))).toMatchObject({
      matched_author_id: 'a1', review_status: 'ACCEPTED',
    })
    expect(wrapper.text()).toContain('Owner One')
  })

  it('emits dirty state while review changes are pending', async () => {
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => success(config, { ...title, review_status: 'ACCEPTED' }))
    const wrapper = mountReview()
    await wrapper.get('[data-test="candidate-title-accepted"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('dirty-change')?.at(-1)).toEqual([true])
  })
})
