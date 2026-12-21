import { deriveSubmissionProgress } from './submissionProgress'

describe('deriveSubmissionProgress', () => {
  it.each([
    { business: 'planned', task: { task_status: 'PENDING', current_step: 'CLAIMED' }, index: 2, mode: 'automation', attention: false },
    { business: 'preparing', task: { task_status: 'PROCESSING', current_step: 'CLAIMED' }, index: 2, mode: 'automation', attention: false },
    { business: 'preparing', task: { task_status: 'NEEDS_MANUAL_ACTION', current_step: 'ACCOUNT_LOGIN_FAILED' }, index: 2, mode: 'automation', attention: true },
    { business: 'awaiting_confirmation', task: { task_status: 'NEEDS_SUBMISSION_CONFIRMATION', current_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION' }, index: 3, mode: 'automation', attention: false },
    { business: 'awaiting_confirmation', task: { task_status: 'PENDING', current_step: 'FINAL_SUBMIT_AUTHORIZED' }, index: 4, mode: 'automation', attention: false },
    { business: 'preparing', task: { task_status: 'PROCESSING', current_step: 'FINAL_SUBMIT_STARTED' }, index: 4, mode: 'automation', attention: false },
    { business: 'submission_unknown', task: { task_status: 'FAILED', current_step: 'SUBMISSION_UNKNOWN' }, index: 4, mode: 'automation', attention: true },
    { business: 'preparing', task: { task_status: 'FAILED', current_step: 'FINAL_SUBMIT_STARTED' }, index: 4, mode: 'automation', attention: true },
    { business: 'cancelled', task: { task_status: 'CANCELLED', current_step: 'CANCELLED' }, index: 2, mode: 'automation', attention: true },
    { business: 'submitted', task: { task_status: 'SUCCEEDED', current_step: 'SUBMITTED' }, index: 5, mode: 'automation', completed: true, attention: false },
  ])('maps real task state without advancing past evidence', ({ business, task, index, mode, ...expected }) => {
    expect(deriveSubmissionProgress(business, task)).toMatchObject({
      activeIndex: index, mode, completed: false, ...expected,
    })
  })

  it.each(['submitted', 'under_review', 'revision_requested', 'accepted', 'rejected', 'withdrawn'])(
    'does not invent automation for manual business status %s', (business) => {
      expect(deriveSubmissionProgress(business, null)).toMatchObject({
        mode: 'business', activeIndex: null, completed: false,
      })
    },
  )

  it('prioritizes unknown outcome over a contradictory success status', () => {
    expect(deriveSubmissionProgress(
      'submission_unknown', { task_status: 'SUCCEEDED', current_step: 'SUBMITTED' },
    )).toMatchObject({ activeIndex: 4, completed: false, attention: true })
  })

  it('shows the planned stage when no task exists', () => {
    expect(deriveSubmissionProgress('planned', null)).toMatchObject({
      mode: 'automation', activeIndex: 0, completed: false,
      workerStatusText: '尚未创建自动化任务',
    })
  })

  it('shows cancellation without inventing automation', () => {
    expect(deriveSubmissionProgress('cancelled', null)).toMatchObject({
      mode: 'business', activeIndex: null, completed: false,
    })
  })

  it('flags preparing without a task as inconsistent', () => {
    expect(deriveSubmissionProgress('preparing', null)).toMatchObject({
      mode: 'inconsistent', activeIndex: null, completed: false,
      summary: '状态待核查（preparing）',
    })
  })

  it('flags an unknown task status instead of guessing', () => {
    expect(deriveSubmissionProgress(
      'preparing', { task_status: 'NEW_FUTURE_STATE', current_step: 'NEW_STEP' },
    )).toMatchObject({
      mode: 'inconsistent', activeIndex: null,
      summary: '状态待核查（NEW_FUTURE_STATE）', currentStepText: 'NEW_STEP',
    })
  })

  it('uses the authorized final-submission label', () => {
    expect(deriveSubmissionProgress(
      'awaiting_confirmation',
      { task_status: 'PENDING', current_step: 'FINAL_SUBMIT_AUTHORIZED' },
    ).currentStepText).toBe('最终提交已授权')
  })

  it('shows reconciled submission as a localized successful outcome', () => {
    expect(deriveSubmissionProgress(
      'submitted', { task_status: 'SUCCEEDED', current_step: 'RECONCILED_SUBMITTED' },
    )).toMatchObject({
      mode: 'automation', activeIndex: 5, completed: true,
      summary: '人工核查确认已提交', currentStepText: '人工核查确认已提交',
    })
  })

  it('keeps reconciled non-submission at final submit as a resolved outcome', () => {
    expect(deriveSubmissionProgress(
      'preparing', { task_status: 'FAILED', current_step: 'RECONCILED_NOT_SUBMITTED' },
    )).toMatchObject({
      mode: 'automation', activeIndex: 4, completed: false, attention: false,
      summary: '人工核查确认未提交', currentStepText: '人工核查确认未提交',
    })
  })

  it('flags an unknown step even when the task status is known', () => {
    expect(deriveSubmissionProgress(
      'preparing', { task_status: 'PENDING', current_step: 'FINAL_SUBMIT_RETRY' },
    )).toMatchObject({
      mode: 'inconsistent', activeIndex: null, completed: false,
      currentStepText: 'FINAL_SUBMIT_RETRY',
    })
  })

  it.each([
    ['SUCCEEDED', 'CLAIMED'],
    ['FAILED', 'CLAIMED'],
    ['NEEDS_SUBMISSION_CONFIRMATION', 'CLAIMED'],
    ['SUCCEEDED', 'RECONCILED_NOT_SUBMITTED'],
    ['FAILED', 'RECONCILED_SUBMITTED'],
  ])('flags contradictory status/step pair %s + %s', (status, step) => {
    expect(deriveSubmissionProgress(
      'preparing', { task_status: status, current_step: step },
    )).toMatchObject({
      mode: 'inconsistent', activeIndex: null, completed: false,
      currentStepText: step,
    })
  })

  it.each([
    ['preparing', 'PENDING', 'CLAIMED', 1, false],
    ['preparing', 'NEEDS_MANUAL_ACTION', 'HANDOFF_DATA_INCOMPLETE', 1, true],
    ['awaiting_confirmation', 'NEEDS_SUBMISSION_CONFIRMATION', 'AWAITING_FINAL_SUBMIT_CONFIRMATION', 2, false],
    ['awaiting_confirmation', 'PENDING', 'FINAL_SUBMIT_AUTHORIZED', 3, false],
    ['preparing', 'PROCESSING', 'FINAL_SUBMIT_STARTED', 3, false],
    ['submission_unknown', 'FAILED', 'SUBMISSION_UNKNOWN', 3, true],
    ['submitted', 'SUCCEEDED', 'SUBMITTED', 4, false],
  ])('maps universal AI state to five-step workflow', (business, status, step, index, attention) => {
    expect(deriveSubmissionProgress(business, {
      task_status: status, current_step: step, adapter_code: 'UNIVERSAL_AI',
    })).toMatchObject({ activeIndex: index, attention })
  })
})
