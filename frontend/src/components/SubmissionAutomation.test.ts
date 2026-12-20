import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from '../api/client'
import type {
  Submission,
  SubmissionConfirmationContext,
  SubmissionTask,
} from '../api/submissions'
import type { ManuscriptVersion } from '../api/manuscripts'
import type { ManuscriptFile } from '../api/files'
import type { JournalAccount } from '../api/submissionAccounts'
import SubmissionPrepareForm from './SubmissionPrepareForm.vue'
import SubmissionConfirmDialog from './SubmissionConfirmDialog.vue'
import SubmissionTaskDetail from './SubmissionTaskDetail.vue'
import SubmissionReconcileForm from './SubmissionReconcileForm.vue'

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

const submission: Submission = {
  id: 'submission-1', manuscript_id: 'm1', author_id: 'author-1', journal_id: 'journal-1',
  journal_name: 'Journal A', publisher_name: 'Publisher A', portal_id: 'portal-1',
  platform_code: 'EDITORIAL_MANAGER', automation_enabled: true, required_declarations: ['original_work'], round_number: 1, status: 'planned',
  external_manuscript_id: null, external_status: null, notes: null, submitted_at: null,
  last_checked_at: null, allowed_transitions: [], created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z', created_by: 'user-1',
}

const version: ManuscriptVersion = {
  id: 'version-1', manuscript_id: 'm1', version_number: 1, label: 'Version one',
  metadata_snapshot: {
    owner_author_id: 'author-1', title: 'Frozen title', abstract: 'Abstract', keywords: [],
    article_type: 'research', language: 'en',
    authors: [{ author_id: 'author-1', display_name: 'Author One', position: 1, is_corresponding: true }],
  },
  created_at: '2026-11-01T00:00:00Z', created_by: 'user-1',
}

const manuscriptFile: ManuscriptFile = {
  id: 'file-1', file_family_id: 'family-1', manuscript_id: 'm1', manuscript_version_id: 'version-1',
  file_type: 'main_manuscript', display_name: 'Main document', file_version: 1,
  original_filename: 'paper.pdf', mime_type: 'application/pdf', extension: '.pdf', size_bytes: 8,
  sha256: 'a'.repeat(64), scan_status: 'not_scanned', integrity_status: 'normal', status: 'active',
  created_at: '2026-11-01T00:00:00Z', uploaded_by: 'user-1',
}

const account: JournalAccount = {
  id: 'account-1', author_id: 'author-1', portal_id: 'portal-1', login_name: 'a***@example.test',
  status: 'active', has_session: false, last_login_at: null, last_verified_at: null,
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z', created_by: 'user-1',
}

function task(overrides: Partial<SubmissionTask> = {}): SubmissionTask {
  return {
    id: 'task-1', submission_id: submission.id, manuscript_version_id: version.id,
    journal_account_id: account.id, portal_id: submission.portal_id, registration_task_id: null,
    task_type: 'SUBMISSION', task_status: 'PENDING', current_step: 'CLAIMED',
    adapter_code: 'EDITORIAL_MANAGER', adapter_version: '1.0.0',
    metadata_snapshot: version.metadata_snapshot, authors_snapshot: version.metadata_snapshot.authors,
    declarations: { original_work: true }, checkpoint: {}, confirmation_summary: null,
    payload_hash: 'b'.repeat(64), retry_count: 1, retryable: false,
    available_at: '2026-11-01T00:00:00Z', cancel_requested: false,
    error_code: null, error_message: null, created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z', ...overrides,
  }
}

const confirmationContext: SubmissionConfirmationContext = {
  submission_id: submission.id, task_id: 'task-1', task_status: 'NEEDS_SUBMISSION_CONFIRMATION',
  summary: {
    title: 'Frozen title', account: 'a***@example.test', manuscript_version_id: version.id,
    journal_id: submission.journal_id, journal_name: submission.journal_name, portal_id: submission.portal_id,
    authors: version.metadata_snapshot.authors,
    files: [{ purpose: 'main_document', sha256: 'a'.repeat(64) }],
    declarations: { original_work: true },
  },
  summary_hash: 'c'.repeat(64), evidence_ids: ['evidence-1'], allowed_actions: ['confirm'],
}

describe('submission automation components', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    adapter = vi.fn<AxiosAdapter>(async (config) => success(config, {}))
    api.defaults.adapter = adapter
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('prepares the exact frozen payload and keeps a new password out of the rendered form', async () => {
    const loadFiles = vi.fn().mockResolvedValue([manuscriptFile])
    const wrapper = mount(SubmissionPrepareForm, {
      props: {
        submission, versions: [version], accounts: [account, { ...account, id: 'disabled', status: 'disabled' }],
        loadFiles,
      },
    })
    await flushPromises()
    expect(wrapper.get('option[value="disabled"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-test="prepare-account"]').setValue(account.id)
    await wrapper.get('[data-test="prepare-original_work"]').setValue(true)
    await wrapper.get('[data-test="file-purpose-file-1"]').setValue('cover_letter')
    await wrapper.get('[data-test="prepare-form"]').trigger('submit')

    const first = wrapper.emitted('submit')?.[0]
    expect(first?.[0]).toMatchObject({
      manuscript_version_id: version.id,
      journal_account_id: account.id,
      declarations: { original_work: true },
      files: [{ manuscript_file_id: manuscriptFile.id, purpose: 'cover_letter' }],
    })
    expect((first?.[0] as { idempotency_key: string }).idempotency_key).toHaveLength(36)
    expect(first?.[1]).toBeNull()

    await wrapper.get('[data-test="prepare-account"]').setValue('__new__')
    await wrapper.get('[data-test="new-login-name"]').setValue('new@example.test')
    await wrapper.get('[data-test="new-password"]').setValue('new-secret-password')
    await wrapper.get('[data-test="prepare-form"]').trigger('submit')
    const second = wrapper.emitted('submit')?.[1]
    expect(second?.[1]).toEqual({
      author_id: submission.author_id, portal_id: submission.portal_id,
      login_name: 'new@example.test', password: 'new-secret-password',
    })
    expect(wrapper.text()).not.toContain('new-secret-password')
    expect((wrapper.get('[data-test="new-password"]').element as HTMLInputElement).value).toBe('')
  })

  it('requires every configured declaration in the preparation payload', async () => {
    const wrapper = mount(SubmissionPrepareForm, {
      props: {
        submission: { ...submission, required_declarations: ['original_work', 'journal_policy'] },
        versions: [version], accounts: [account], loadFiles: vi.fn().mockResolvedValue([manuscriptFile]),
      },
    })
    await flushPromises()
    await wrapper.get('[data-test="prepare-account"]').setValue(account.id)
    await wrapper.get('[data-test="prepare-form"]').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()

    await wrapper.get('[data-test="prepare-original_work"]').setValue(true)
    await wrapper.get('[data-test="prepare-journal_policy"]').setValue(true)
    await wrapper.get('[data-test="prepare-form"]').trigger('submit')

    expect((wrapper.emitted('submit')?.[0][0] as { declarations: Record<string, boolean> }).declarations).toEqual({
      original_work: true, journal_policy: true,
    })
  })

  it('requires both confirmations and one challenge before final submission', async () => {
    const createObjectURL = vi.fn(() => 'blob:confirmation-evidence')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/evidence/evidence-1') {
        return success(config, new Blob(['png'], { type: 'image/png' }))
      }
      if (config.url === '/submissions/submission-1/confirmation-challenges') {
        return success(config, { id: 'challenge-1', token: 'raw-token', summary_hash: 'c'.repeat(64) })
      }
      if (config.url === '/submissions/submission-1/confirm-submission') {
        return success(config, task({ task_status: 'PENDING' }))
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionConfirmDialog, { props: { context: confirmationContext } })
    await flushPromises()
    expect(wrapper.get('[data-test="confirm-final-submission"]').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain('a'.repeat(64))
    expect(createObjectURL).toHaveBeenCalledOnce()

    await wrapper.get('[data-test="material-confirmed"]').setValue(true)
    await wrapper.get('[data-test="policy-confirmed"]').setValue(true)
    await wrapper.get('[data-test="confirm-final-submission"]').trigger('click')
    await wrapper.get('[data-test="confirm-final-submission"]').trigger('click')
    await flushPromises()

    const challenges = adapter.mock.calls.filter(([config]) => config.url?.endsWith('/confirmation-challenges'))
    expect(challenges).toHaveLength(1)
    const confirmation = adapter.mock.calls.find(([config]) => config.url?.endsWith('/confirm-submission'))
    expect(JSON.parse(String(confirmation?.[0].data))).toEqual({
      confirmation_id: 'challenge-1', token: 'raw-token', summary_hash: 'c'.repeat(64),
    })
    expect(wrapper.emitted('confirmed')).toHaveLength(1)
    wrapper.unmount()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:confirmation-evidence')
  })

  it('blocks final confirmation when required evidence cannot be viewed', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/evidence/evidence-1') throw new Error('denied')
      return success(config, {})
    })
    const wrapper = mount(SubmissionConfirmDialog, { props: { context: confirmationContext } })
    await flushPromises()
    await wrapper.get('[data-test="material-confirmed"]').setValue(true)
    await wrapper.get('[data-test="policy-confirmed"]').setValue(true)

    expect(wrapper.get('[data-test="confirm-final-submission"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[role="alert"]').text()).toContain('无法读取提交前证据')
    expect(adapter.mock.calls.some(([config]) => config.url?.endsWith('/confirmation-challenges'))).toBe(false)
    expect(wrapper.text()).toContain('Journal A')
    expect(wrapper.text()).toContain(version.id)
  })

  it('polls only active tasks and stops for local handoff and unmount', async () => {
    vi.useFakeTimers()
    let current = task()
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') return success(config, current)
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: 'preparing' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: 'preparing' }, pollInterval: 20 },
    })
    await flushPromises()
    expect(adapter.mock.calls.filter(([config]) => config.url?.endsWith('/tasks/latest'))).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(20)
    expect(adapter.mock.calls.filter(([config]) => config.url?.endsWith('/tasks/latest'))).toHaveLength(2)
    current = task({ task_status: 'NEEDS_MANUAL_ACTION', current_step: 'HANDOFF_CAPTCHA' })
    await vi.advanceTimersByTimeAsync(20)
    expect(wrapper.text()).toContain('Worker 主机')
    const stopped = adapter.mock.calls.filter(([config]) => config.url?.endsWith('/tasks/latest')).length
    await vi.advanceTimersByTimeAsync(100)
    expect(adapter.mock.calls.filter(([config]) => config.url?.endsWith('/tasks/latest'))).toHaveLength(stopped)

    current = task()
    await wrapper.unmount()
    await vi.advanceTimersByTimeAsync(100)
    expect(adapter.mock.calls.filter(([config]) => config.url?.endsWith('/tasks/latest'))).toHaveLength(stopped)
  })

  it('unknown results expose reconciliation but never retry and surface evidence errors', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') {
        return success(config, task({ task_status: 'FAILED', current_step: 'SUBMISSION_UNKNOWN' }))
      }
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') {
        return success(config, { items: [{
          id: 'evidence-1', submission_id: submission.id, submission_task_id: 'task-1',
          kind: 'error', content_type: 'image/png', sha256: 'd'.repeat(64),
          collected_at: '2026-11-01T00:00:00Z', created_at: '2026-11-01T00:00:00Z',
        }] })
      }
      if (config.url === '/submissions/submission-1/evidence/evidence-1') throw new Error('denied')
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: 'submission_unknown' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: 'submission_unknown' } },
    })
    await flushPromises()
    expect(wrapper.find('[data-test="retry-submission"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="reconcile-submission"]').exists()).toBe(true)

    await wrapper.get('[data-test="load-evidence-evidence-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('无法读取证据')
  })

  it('uploads controlled evidence before reconciling a submitted result', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/evidence') {
        return success(config, {
          id: 'evidence-1', submission_id: submission.id, submission_task_id: 'task-1',
          kind: 'manual_reconciliation', content_type: 'application/json', sha256: 'e'.repeat(64),
          collected_at: '2026-11-01T00:00:00Z', created_at: '2026-11-01T00:00:00Z',
        }, 201)
      }
      if (config.url === '/submissions/submission-1/reconcile') {
        return success(config, { ...submission, status: 'submitted' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionReconcileForm, { props: { submission } })
    await wrapper.get('[data-test="reconcile-form"]').trigger('submit')
    expect(adapter).not.toHaveBeenCalled()

    await wrapper.get('[data-test="reconcile-external-id"]').setValue('EM-2026-001')
    await wrapper.get('[data-test="reconcile-note"]').setValue('Verified on the journal site')
    const input = wrapper.get('[data-test="reconcile-evidence"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['{"result":"submitted"}'], 'receipt.json', { type: 'application/json' })],
    })
    await input.trigger('change')
    await wrapper.get('[data-test="reconcile-form"]').trigger('submit')
    await flushPromises()

    const reconcile = adapter.mock.calls.find(([config]) => config.url?.endsWith('/reconcile'))
    expect(JSON.parse(String(reconcile?.[0].data))).toEqual({
      outcome: 'submitted', note: 'Verified on the journal site',
      external_manuscript_id: 'EM-2026-001', evidence_ids: ['evidence-1'],
    })
    expect(wrapper.emitted('reconciled')).toHaveLength(1)
  })

  it('shows Chinese workflow progress and current step for a submission task', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') {
        return success(config, task({ task_status: 'NEEDS_SUBMISSION_CONFIRMATION', current_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION' }))
      }
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: 'awaiting_confirmation' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: 'awaiting_confirmation' } },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="submission-worker-status"]').text()).toBe('等待最终确认')
    expect(wrapper.get('[data-test="submission-current-step"]').text()).toBe('等待人工确认最终提交')
    expect(wrapper.get('[data-test="submission-step-3"]').classes()).toContain('current')
    expect(wrapper.get('[data-test="submission-step-0"]').classes()).toContain('complete')
    expect(wrapper.text()).toContain('最终提交')
  })

  it('does not render automation completion for a manually accepted submission', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') return success(config, null)
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: 'accepted' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: 'accepted' } },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="submission-workflow"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('人工登记')
  })

  it('keeps an unknown final outcome at final submit instead of completed', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') {
        return success(config, task({ task_status: 'FAILED', current_step: 'SUBMISSION_UNKNOWN' }))
      }
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: 'submission_unknown' })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: 'submission_unknown' } },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="submission-step-4"]').classes()).toContain('unknown')
    expect(wrapper.get('[data-test="submission-step-5"]').classes()).not.toContain('complete')
    expect(wrapper.text()).toContain('投稿结果待核查')
  })

  it.each([
    ['submitted', 'SUCCEEDED', 'RECONCILED_SUBMITTED', '人工核查确认已提交', true],
    ['preparing', 'FAILED', 'RECONCILED_NOT_SUBMITTED', '人工核查确认未提交', false],
  ] as const)('shows reconciliation as a localized resolved outcome', async (business, taskStatus, step, expected, completed) => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/submissions/submission-1/tasks/latest') {
        return success(config, task({ task_status: taskStatus, current_step: step }))
      }
      if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
      if (config.url === '/submissions/submission-1') {
        return success(config, { ...submission, status: business })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(SubmissionTaskDetail, {
      props: { submission: { ...submission, status: business } },
    })
    await flushPromises()

    expect(wrapper.text()).toContain(expected)
    expect(wrapper.text()).not.toContain(step)
    expect(wrapper.get('[data-test="submission-step-5"]').classes().includes('complete')).toBe(completed)
    if (!completed) {
      expect(wrapper.get('[data-test="submission-step-4"]').classes()).toContain('current')
      expect(wrapper.get('[data-test="submission-step-4"]').classes()).not.toContain('unknown')
    }
  })
})
