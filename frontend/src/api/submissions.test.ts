import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from './client'
import {
  createSubmission,
  getSubmission,
  listSubmissions,
  transitionSubmission,
  type Submission,
} from './submissions'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: 'OK', headers: {}, config }
}

const submission: Submission = {
  id: 'submission-1',
  manuscript_id: 'manuscript-1',
  author_id: 'author-1',
  journal_id: 'journal-1',
  journal_name: 'Journal A',
  publisher_name: 'Elsevier',
  portal_id: 'portal-1',
  platform_code: 'editorial_manager',
  round_number: 1,
  status: 'planned',
  external_manuscript_id: null,
  external_status: null,
  notes: '',
  submitted_at: null,
  last_checked_at: null,
  allowed_transitions: ['submitted', 'cancelled'],
  created_at: '2026-11-21T08:00:00Z',
  updated_at: '2026-11-21T08:00:00Z',
  created_by: 'user-1',
}

describe('submission API', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    adapter = vi.fn<AxiosAdapter>(async (config) => success(config, submission))
    api.defaults.adapter = adapter
  })

  it('lists manuscript rounds with pagination and status filters', async () => {
    await listSubmissions('manuscript-1', { page: 2, page_size: 10, status: 'planned' })

    expect(adapter.mock.calls[0][0]).toMatchObject({
      method: 'get',
      url: '/manuscripts/manuscript-1/submissions',
      params: { page: 2, page_size: 10, status: 'planned' },
    })
  })

  it('creates a journal round without sending publisher_id', async () => {
    const payload = {
      author_id: 'author-1', journal_id: 'journal-1', portal_id: 'portal-1', notes: '',
    }

    await expect(createSubmission('manuscript-1', payload)).resolves.toEqual(submission)

    expect(adapter.mock.calls[0][0]).toMatchObject({
      method: 'post',
      url: '/manuscripts/manuscript-1/submissions',
      data: JSON.stringify(payload),
    })
    expect(JSON.parse(adapter.mock.calls[0][0].data)).not.toHaveProperty('publisher_id')
  })

  it('gets a submission and posts a manual transition to its action endpoint', async () => {
    const payload = {
      target: 'submitted' as const,
      note: 'Submitted on the journal site',
      submitted_at: '2026-11-21T08:00:00Z',
      external_manuscript_id: 'EM-1',
      external_status: null,
    }

    await getSubmission('submission-1')
    await transitionSubmission('submission-1', payload)

    expect(adapter.mock.calls.map(([config]) => [config.method, config.url, config.data])).toEqual([
      ['get', '/submissions/submission-1', undefined],
      ['post', '/submissions/submission-1/transitions', JSON.stringify(payload)],
    ])
  })
})
