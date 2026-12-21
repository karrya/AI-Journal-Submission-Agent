import { flushPromises, mount } from '@vue/test-utils'
import * as submissionApi from '../api/submissions'
import type { Submission, SubmissionTask } from '../api/submissions'
import SubmissionTaskDetail from './SubmissionTaskDetail.vue'

const business = {
  id: 'submission-1', manuscript_id: 'm1', author_id: 'a1', journal_id: 'j1',
  journal_name: 'Journal A', publisher_name: 'Publisher A', portal_id: 'p1',
  platform_code: 'SCHOLARONE', automation_enabled: true, required_declarations: [],
  latest_task_status: 'NEEDS_SUBMISSION_CONFIRMATION', latest_task_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION',
  round_number: 1, status: 'awaiting_confirmation', external_manuscript_id: null,
  external_status: null, notes: null, submitted_at: null, last_checked_at: null,
  allowed_transitions: [], created_at: '2026-12-21T00:00:00Z',
  updated_at: '2026-12-21T00:00:00Z', created_by: 'u1',
} as Submission

const universalTask = {
  id: 'task-1', submission_id: 'submission-1', manuscript_version_id: 'v1',
  journal_account_id: 'account-1', portal_id: 'p1', registration_task_id: null,
  task_type: 'SUBMISSION', task_status: 'NEEDS_SUBMISSION_CONFIRMATION',
  current_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION', adapter_code: 'UNIVERSAL_AI',
  adapter_version: '1.0.0',
  metadata_snapshot: {
    owner_author_id: 'a1', title: 'Synthetic title', abstract: 'Abstract',
    keywords: [], article_type: 'research', language: 'en', authors: [],
  },
  authors_snapshot: [{ author_id: 'a1', display_name: 'Synthetic Author', position: 1, is_corresponding: true }],
  declarations: {}, checkpoint: {}, confirmation_summary: null, payload_hash: 'a'.repeat(64),
  retry_count: 1, retryable: false, available_at: '2026-12-21T00:00:00Z',
  cancel_requested: false, error_code: null, error_message: null, files: [],
  created_at: '2026-12-21T00:00:00Z', updated_at: '2026-12-21T00:00:00Z',
} as SubmissionTask

vi.mock('../api/submissions', () => ({
  getLatestSubmissionTask: vi.fn(),
  getSubmission: vi.fn(),
  listSubmissionHistory: vi.fn(),
  listSubmissionEvidence: vi.fn(),
  downloadSubmissionEvidence: vi.fn(),
  cancelSubmission: vi.fn(),
  retrySubmission: vi.fn(),
  resumeSubmission: vi.fn(),
}))

describe('SubmissionTaskDetail universal workflow', () => {
  it('uses five AI submission steps without manual target or freeze stages', async () => {
    vi.mocked(submissionApi.getLatestSubmissionTask).mockResolvedValue(universalTask)
    vi.mocked(submissionApi.getSubmission).mockResolvedValue(business)
    vi.mocked(submissionApi.listSubmissionHistory).mockResolvedValue([])
    vi.mocked(submissionApi.listSubmissionEvidence).mockResolvedValue([])
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: business, pollInterval: 60_000 },
    })
    await flushPromises()

    const workflow = wrapper.get('[data-test="submission-workflow"]').text()
    expect(workflow).toContain('选择期刊')
    expect(workflow).toContain('AI 投递')
    expect(workflow).toContain('最终确认')
    expect(workflow).toContain('最终提交')
    expect(workflow).toContain('投稿完成')
    expect(workflow).not.toContain('添加目标')
    expect(workflow).not.toContain('冻结材料')
    expect(wrapper.text()).toContain('本次投递版本')
    wrapper.unmount()
  })
})
