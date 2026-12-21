import { flushPromises, mount } from '@vue/test-utils'
import SubmissionConfirmDialog from './SubmissionConfirmDialog.vue'

vi.mock('../api/submissions', () => ({
  confirmSubmissionWithChallenge: vi.fn(),
  downloadSubmissionEvidence: vi.fn().mockResolvedValue(new Blob(['png'])),
}))

describe('SubmissionConfirmDialog', () => {
  it('shows actual review text and filenames for final confirmation', async () => {
    const createObjectURL = vi.fn().mockReturnValue('blob:review')
    const revokeObjectURL = vi.fn()
    Object.assign(URL, { createObjectURL, revokeObjectURL })
    const context = {
      submission_id: 'submission-1', task_id: 'task-1',
      task_status: 'NEEDS_SUBMISSION_CONFIRMATION', summary_hash: 'a'.repeat(64),
      evidence_ids: ['evidence-1'], allowed_actions: ['confirm_submission'],
      summary: {
        title: 'Synthetic title', authors: [], declarations: {},
        review_excerpt: 'ACTUAL REVIEW: title, abstract and author',
        files: [{ purpose: 'main_manuscript', filename: 'main.pdf', sha256: 'a'.repeat(64) }],
      },
    }
    const wrapper = mount(SubmissionConfirmDialog, { props: { context } })
    await flushPromises()

    expect(wrapper.get('[data-test="review-readback"]').text()).toContain(
      'ACTUAL REVIEW: title, abstract and author',
    )
    expect(wrapper.text()).toContain('main.pdf')
    wrapper.unmount()
  })
})
