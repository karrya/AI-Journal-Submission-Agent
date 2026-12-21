import {
  displayText,
  SUBMISSION_STATUS_LABELS,
  SUBMISSION_TASK_STATUS_LABELS,
  SUBMISSION_TASK_STEP_LABELS,
} from './display'

export interface SubmissionProgressTask {
  task_status: string | null
  current_step: string | null
  adapter_code?: string | null
}

export interface SubmissionProgress {
  mode: 'automation' | 'business' | 'inconsistent'
  activeIndex: number | null
  completed: boolean
  attention: boolean
  summary: string
  workerStatusText: string
  currentStepText: string
}

const MANUAL_BUSINESS = new Set([
  'submitted', 'under_review', 'revision_requested',
  'accepted', 'rejected', 'withdrawn', 'cancelled',
])
const KNOWN_TASKS = new Set([
  'PENDING', 'PROCESSING', 'NEEDS_MANUAL_ACTION',
  'NEEDS_SUBMISSION_CONFIRMATION', 'SUCCEEDED', 'FAILED', 'CANCELLED',
])
const KNOWN_STEPS = new Set(Object.keys(SUBMISSION_TASK_STEP_LABELS))
const SUCCESS_STEPS = new Set(['SUBMITTED', 'RECONCILED_SUBMITTED'])
const MANUAL_ACTION_STEPS = new Set([
  'ACCOUNT_LOGIN_FAILED',
  'WAITING_FOR_ACCOUNT_REGISTRATION',
  'ACCOUNT_REGISTRATION_RECHECK_REQUIRED',
  'HANDOFF_DATA_INCOMPLETE',
  'HANDOFF_FORM_CHANGED',
  'HANDOFF_CAPTCHA',
  'HANDOFF_MFA',
  'HANDOFF_TERMS_NOT_AUTHORIZED',
  'HANDOFF_TRUST_EXPANSION_REQUIRED',
  'HANDOFF_AMBIGUOUS_MAPPING',
])
const PREPARATION_STEPS = new Set([
  'CLAIMED', 'RETRY_REQUESTED', 'MANUAL_ACTION_RESUMED', 'RETRY_WAIT',
  'AUTHENTICATE', 'START_OR_RESTORE_DRAFT', 'EDIT_METADATA', 'EDIT_AUTHORS',
  'UPLOAD_FILES', 'ADDITIONAL_REQUIREMENTS', 'REVIEW',
])
type Overrides = Partial<Pick<
  SubmissionProgress,
  'completed' | 'attention' | 'summary' | 'currentStepText'
>>

function mappedIndex(index: number | null, task: SubmissionProgressTask | null): number | null {
  if (index === null || task?.adapter_code !== 'UNIVERSAL_AI') return index
  return [0, 1, 1, 2, 3, 4][index] ?? null
}

function progressFor(
  mode: SubmissionProgress['mode'],
  activeIndex: number | null,
  businessStatus: string,
  task: SubmissionProgressTask | null,
  overrides: Overrides = {},
): SubmissionProgress {
  const workerStatusText = task
    ? displayText(SUBMISSION_TASK_STATUS_LABELS, task.task_status ?? '')
    : '尚未创建自动化任务'
  const currentStepText = task?.current_step
    ? displayText(SUBMISSION_TASK_STEP_LABELS, task.current_step)
    : '—'
  const summary = !task
    ? displayText(SUBMISSION_STATUS_LABELS, businessStatus)
    : currentStepText !== '—' && currentStepText !== workerStatusText
      ? `${workerStatusText} · ${currentStepText}`
      : workerStatusText
  return {
    mode,
    activeIndex: mappedIndex(activeIndex, task),
    completed: false,
    attention: false,
    summary,
    workerStatusText,
    currentStepText,
    ...overrides,
  }
}

function inconsistentProgress(
  businessStatus: string,
  task: SubmissionProgressTask | null,
): SubmissionProgress {
  const code = task ? task.task_status || '未知' : businessStatus || '未知'
  return progressFor('inconsistent', null, businessStatus, task, {
    summary: `状态待核查（${code}）`,
    currentStepText: task?.current_step || '—',
  })
}

export function deriveSubmissionProgress(
  businessStatus: string,
  task: SubmissionProgressTask | null,
): SubmissionProgress {
  if (!task) {
    if (businessStatus === 'planned') {
      return progressFor('automation', 0, businessStatus, task)
    }
    if (MANUAL_BUSINESS.has(businessStatus)) {
      return progressFor('business', null, businessStatus, task)
    }
    return inconsistentProgress(businessStatus, task)
  }
  const status = task.task_status ?? ''
  const step = task.current_step ?? ''
  if (
    businessStatus === 'submission_unknown'
    || step === 'SUBMISSION_UNKNOWN'
    || (step === 'FINAL_SUBMIT_STARTED' && !['PENDING', 'PROCESSING'].includes(status))
  ) {
    return progressFor('automation', 4, businessStatus, task, {
      attention: true,
      summary: '投稿结果待核查',
    })
  }
  if (!KNOWN_TASKS.has(status)) return inconsistentProgress(businessStatus, task)
  if (step && !KNOWN_STEPS.has(step)) return inconsistentProgress(businessStatus, task)
  if (status === 'SUCCEEDED') {
    if (!SUCCESS_STEPS.has(step)) return inconsistentProgress(businessStatus, task)
    return progressFor('automation', 5, businessStatus, task, {
      completed: true,
      ...(step === 'RECONCILED_SUBMITTED'
        ? { summary: displayText(SUBMISSION_TASK_STEP_LABELS, step) }
        : {}),
    })
  }
  if (step === 'SUBMITTED' || step === 'RECONCILED_SUBMITTED') {
    return inconsistentProgress(businessStatus, task)
  }
  if (step === 'RECONCILED_NOT_SUBMITTED') {
    if (status !== 'FAILED') return inconsistentProgress(businessStatus, task)
    return progressFor('automation', 4, businessStatus, task, {
      summary: displayText(SUBMISSION_TASK_STEP_LABELS, step),
    })
  }
  if (step === 'FINAL_SUBMIT_AUTHORIZED') {
    if (['PENDING', 'PROCESSING'].includes(status)) {
      return progressFor('automation', 4, businessStatus, task)
    }
    if (['FAILED', 'CANCELLED', 'NEEDS_MANUAL_ACTION'].includes(status)) {
      return progressFor('automation', 4, businessStatus, task, { attention: true })
    }
    return inconsistentProgress(businessStatus, task)
  }
  if (status === 'NEEDS_MANUAL_ACTION') {
    if (step && !MANUAL_ACTION_STEPS.has(step)) {
      return inconsistentProgress(businessStatus, task)
    }
    return progressFor('automation', 2, businessStatus, task, { attention: true })
  }
  if (status === 'NEEDS_SUBMISSION_CONFIRMATION') {
    if (step !== 'AWAITING_FINAL_SUBMIT_CONFIRMATION') {
      return inconsistentProgress(businessStatus, task)
    }
    return progressFor('automation', 3, businessStatus, task)
  }
  if (status === 'FAILED') {
    if (step && step !== 'FAILED') return inconsistentProgress(businessStatus, task)
    return progressFor('automation', 2, businessStatus, task, { attention: true })
  }
  if (status === 'CANCELLED') {
    if (step && step !== 'CANCELLED') return inconsistentProgress(businessStatus, task)
    return progressFor('automation', 2, businessStatus, task, { attention: true })
  }
  if (step === 'FINAL_SUBMIT_STARTED') {
    return progressFor('automation', 4, businessStatus, task)
  }
  if (step && !PREPARATION_STEPS.has(step)) {
    return inconsistentProgress(businessStatus, task)
  }
  return progressFor('automation', 2, businessStatus, task)
}
