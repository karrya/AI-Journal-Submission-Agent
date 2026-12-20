import { mount } from '@vue/test-utils'
import type { Submission } from '../api/submissions'
import SubmissionList from './SubmissionList.vue'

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
  status: 'under_review',
  external_manuscript_id: 'EM-2026-1',
  external_status: 'Under review',
  notes: null,
  submitted_at: '2026-11-21T08:00:00Z',
  last_checked_at: null,
  allowed_transitions: ['revision_requested', 'accepted'],
  created_at: '2026-11-20T08:00:00Z',
  updated_at: '2026-11-21T09:00:00Z',
  created_by: 'user-1',
}

describe('SubmissionList', () => {
  it('shows publisher, journal, round and independent status', () => {
    const wrapper = mount(SubmissionList, { props: { items: [submission], busy: false } })

    expect(wrapper.text()).toContain('Elsevier')
    expect(wrapper.text()).toContain('Journal A')
    expect(wrapper.text()).toContain('第 1 轮')
    expect(wrapper.text()).toContain('审稿中')
    expect(wrapper.get('[data-test="progress-submission-1"]').text()).toBe('审稿中')
    expect(wrapper.text()).toContain('editorial_manager')
    expect(wrapper.text()).toContain('EM-2026-1')
  })

  it('emits create and status actions without deriving transition targets', async () => {
    const wrapper = mount(SubmissionList, { props: { items: [submission], busy: false } })

    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await wrapper.get('[data-test="status-submission-1"]').trigger('click')

    expect(wrapper.emitted('create')).toEqual([[]])
    expect(wrapper.emitted('status')).toEqual([[submission]])
  })

  it('disables actions while busy and hides management actions without permission', async () => {
    const wrapper = mount(SubmissionList, {
      props: { items: [{ ...submission, allowed_transitions: [] }], busy: true },
    })

    expect(wrapper.get('[data-test="add-submission"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="status-submission-1"]').exists()).toBe(false)

    await wrapper.setProps({ items: [submission], busy: false, canManage: false })
    expect(wrapper.find('[data-test="add-submission"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="status-submission-1"]').exists()).toBe(false)
  })

  it('offers automation only for Editorial Manager and emits task details', async () => {
    const wrapper = mount(SubmissionList, {
      props: { items: [{ ...submission, platform_code: 'EDITORIAL_MANAGER', automation_enabled: true, status: 'planned' }] },
    })

    await wrapper.get('[data-test="prepare-submission"]').trigger('click')
    await wrapper.get('[data-test="details-submission-1"]').trigger('click')
    expect(wrapper.emitted('prepare')).toHaveLength(1)
    expect(wrapper.emitted('details')).toHaveLength(1)

    await wrapper.setProps({ items: [{ ...submission, platform_code: 'MANUAL_PLATFORM' }] })
    expect(wrapper.find('[data-test="prepare-submission"]').exists()).toBe(false)
  })

  it('emits removal only for a planned target and hides cancelled or invalid states', async () => {
    const planned = {
      ...submission, id: 'planned', status: 'planned' as const, allowed_transitions: ['cancelled' as const],
    }
    const active = {
      ...submission, id: 'active', status: 'preparing' as const, allowed_transitions: ['cancelled' as const],
    }
    const cancelled = { ...submission, id: 'cancelled', status: 'cancelled' as const, allowed_transitions: [] }
    const blank = { ...submission, id: 'blank', status: '' as never, allowed_transitions: ['cancelled' as const] }
    const wrapper = mount(SubmissionList, { props: { items: [planned, active, cancelled, blank] } })

    await wrapper.get('[data-test="remove-submission-planned"]').trigger('click')

    expect(wrapper.emitted('remove')).toEqual([[planned]])
    expect(wrapper.find('[data-test="remove-submission-active"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="remove-submission-blank"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="submission-cancelled"]').exists()).toBe(false)
  })

  it('keeps cancelled history reachable and distinguishes delete buttons accessibly', async () => {
    const planned = {
      ...submission, id: 'planned', status: 'planned' as const, allowed_transitions: ['cancelled' as const],
    }
    const cancelled = { ...submission, id: 'cancelled', status: 'cancelled' as const, allowed_transitions: [] }
    const wrapper = mount(SubmissionList, { props: { items: [planned, cancelled] } })

    expect(wrapper.get('[data-test="remove-submission-planned"]').attributes('aria-label')).toBe('删除 Journal A 的第 1 轮投稿目标')
    await wrapper.get('[data-test="toggle-cancelled"]').trigger('click')

    expect(wrapper.find('[data-test="submission-cancelled"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('隐藏已取消记录')
  })

  it('renders an empty state when the manuscript has no journal rounds', () => {
    const wrapper = mount(SubmissionList, { props: { items: [], busy: false } })

    expect(wrapper.text()).toContain('暂无投稿记录')
  })

  it('shows the latest task progress in Chinese when available', () => {
    const wrapper = mount(SubmissionList, {
      props: {
        items: [{
          ...submission,
          status: 'preparing',
          latest_task_status: 'PROCESSING',
          latest_task_step: 'FINAL_SUBMIT_STARTED',
        }],
        busy: false,
      },
    })

    expect(wrapper.get('[data-test="progress-submission-1"]').text()).toBe('正在自动准备 · 正在执行最终提交')
  })

  it.each([
    ['submitted', 'SUCCEEDED', 'RECONCILED_SUBMITTED', '人工核查确认已提交'],
    ['preparing', 'FAILED', 'RECONCILED_NOT_SUBMITTED', '人工核查确认未提交'],
  ] as const)('shows the localized reconciliation outcome', (business, taskStatus, step, expected) => {
    const wrapper = mount(SubmissionList, {
      props: {
        items: [{
          ...submission,
          status: business,
          latest_task_status: taskStatus,
          latest_task_step: step,
        }],
        busy: false,
      },
    })

    expect(wrapper.get('[data-test="progress-submission-1"]').text()).toBe(expected)
    expect(wrapper.text()).not.toContain(step)
  })
})
