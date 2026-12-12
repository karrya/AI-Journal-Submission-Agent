import { mount } from '@vue/test-utils'
import type { Submission } from '../api/submissions'
import SubmissionStatusForm from './SubmissionStatusForm.vue'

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
  notes: null,
  submitted_at: null,
  last_checked_at: null,
  allowed_transitions: ['submitted', 'cancelled'],
  created_at: '2026-11-20T08:00:00Z',
  updated_at: '2026-11-20T08:00:00Z',
  created_by: 'user-1',
}

function mountForm(submitting = false) {
  return mount(SubmissionStatusForm, { props: { submission, submitting } })
}

describe('SubmissionStatusForm', () => {
  it('shows only backend allowed transitions and requires a note', async () => {
    const wrapper = mountForm()
    const options = wrapper.get('[data-test="transition-target"]').findAll('option')

    expect(options.map((option) => option.text())).toEqual(['请选择目标状态', '已投稿', '已取消'])
    expect(wrapper.text()).not.toContain('审稿中')
    expect(wrapper.text()).not.toContain('已拒稿')

    await wrapper.get('[data-test="transition-target"]').setValue('cancelled')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.text()).toContain('请填写状态流转备注')
  })

  it('requires actual submission time for submitted and emits the complete manual record', async () => {
    const wrapper = mountForm()
    await wrapper.get('[data-test="transition-target"]').setValue('submitted')
    await wrapper.get('[data-test="transition-note"]').setValue('Submitted directly')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.text()).toContain('人工登记已投稿时必须提供实际投稿时间')

    await wrapper.get('[data-test="transition-submitted-at"]').setValue('2026-11-21T08:00')
    await wrapper.get('[data-test="transition-external-id"]').setValue('EM-2026-1')
    await wrapper.get('[data-test="transition-external-status"]').setValue('Submitted')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submit')?.[0]?.[0]).toEqual({
      target: 'submitted',
      note: 'Submitted directly',
      submitted_at: new Date('2026-11-21T08:00').toISOString(),
      external_manuscript_id: 'EM-2026-1',
      external_status: 'Submitted',
    })
  })

  it('prevents duplicate actions while the parent is submitting', async () => {
    const wrapper = mountForm()
    await wrapper.get('[data-test="transition-target"]').setValue('cancelled')
    await wrapper.get('[data-test="transition-note"]').setValue('No longer a target')
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toHaveLength(1)

    await wrapper.setProps({ submitting: true })
    await wrapper.get('form').trigger('submit')
    await wrapper.get('[data-test="transition-submit"]').trigger('click')

    expect(wrapper.get('[data-test="transition-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.emitted('submit')).toHaveLength(1)
  })
})
