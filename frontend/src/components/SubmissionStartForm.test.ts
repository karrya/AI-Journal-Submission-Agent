import { flushPromises, mount } from '@vue/test-utils'
import SubmissionStartForm from './SubmissionStartForm.vue'
import type { SubmissionStartPayload } from '../api/submissions'
import { getSubmissionPortals, type SubmissionPortal } from '../api/identification'
import { listJournalAccounts, type JournalAccount } from '../api/submissionAccounts'

vi.mock('../api/identification', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/identification')>()),
  getSubmissionPortals: vi.fn(),
}))
vi.mock('../api/submissionAccounts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/submissionAccounts')>()),
  listJournalAccounts: vi.fn(),
}))

const journal = {
  id: 'journal-1', publisher_id: 'publisher-1', name: 'Journal A',
  issn: null, eissn: null, website_url: null,
}

function portal(id = 'portal-1'): SubmissionPortal {
  return {
    id, journal_id: 'journal-1', original_url: `https://journal.example/${id}`,
    final_url: `https://journal.example/${id}`, redirect_chain: [],
    verification_status: 'VERIFIED', access_status: 'ACCESSIBLE', platform_code: 'SCHOLARONE',
    adapter_code: null, adapter_name: null, adapter_version: null,
    adapter_support_status: null, adapter_allowed_domains: ['journal.example'],
    adapter_last_verified_at: null, support_status: 'SUPPORTED', confidence: 1,
    evidence_summary: [],
  }
}

function account(id = 'account-1'): JournalAccount {
  return {
    id, author_id: 'author-1', portal_id: 'portal-1', login_name: `${id}@example.test`,
    status: 'active', has_session: true, last_login_at: null, last_verified_at: null,
    created_at: '2026-12-21T00:00:00Z', updated_at: '2026-12-21T00:00:00Z', created_by: null,
  }
}

function mountForm() {
  return mount(SubmissionStartForm, {
    props: { authorId: 'author-1', journals: [journal], busy: false },
  })
}

beforeEach(() => {
  vi.mocked(getSubmissionPortals).mockResolvedValue([portal()])
  vi.mocked(listJournalAccounts).mockResolvedValue({
    items: [account()], page: 1, page_size: 100, total: 1,
  })
})

afterEach(() => vi.clearAllMocks())

describe('SubmissionStartForm', () => {
  it('starts AI submission with only the journal visible by default', async () => {
    const wrapper = mountForm()
    await wrapper.get('[data-test="start-journal"]').setValue('journal-1')
    await flushPromises()

    expect(wrapper.find('[data-test="start-portal"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="start-account"]').exists()).toBe(false)
    await wrapper.get('[data-test="start-ai-form"]').trigger('submit')

    const payload = wrapper.emitted('start')?.[0]?.[0] as SubmissionStartPayload
    expect(payload).toMatchObject({
      journal_id: 'journal-1', portal_id: 'portal-1', journal_account_id: 'account-1',
    })
    expect(payload).not.toHaveProperty('manuscript_version_id')
    expect(payload).not.toHaveProperty('declarations')
    expect(payload).not.toHaveProperty('files')
    expect(payload.idempotency_key.length).toBeGreaterThanOrEqual(16)
  })

  it('shows portal and account selectors only when multiple choices exist', async () => {
    vi.mocked(getSubmissionPortals).mockResolvedValue([portal(), portal('portal-2')])
    vi.mocked(listJournalAccounts).mockResolvedValue({
      items: [account(), account('account-2')], page: 1, page_size: 100, total: 2,
    })
    const wrapper = mountForm()
    await wrapper.get('[data-test="start-journal"]').setValue('journal-1')
    await flushPromises()

    expect(wrapper.find('[data-test="start-portal"]').exists()).toBe(true)
    await wrapper.get('[data-test="start-portal"]').setValue('portal-1')
    await flushPromises()
    expect(wrapper.find('[data-test="start-account"]').exists()).toBe(true)
  })

  it('does not emit twice while busy and uses a fresh key per form instance', async () => {
    const first = mountForm()
    await first.get('[data-test="start-journal"]').setValue('journal-1')
    await flushPromises()
    await first.get('[data-test="start-ai-form"]').trigger('submit')
    await first.setProps({ busy: true })
    await first.get('[data-test="start-ai-form"]').trigger('submit')
    expect(first.emitted('start')).toHaveLength(1)

    const second = mountForm()
    await second.get('[data-test="start-journal"]').setValue('journal-1')
    await flushPromises()
    await second.get('[data-test="start-ai-form"]').trigger('submit')
    const firstPayload = first.emitted('start')?.[0]?.[0] as SubmissionStartPayload
    const secondPayload = second.emitted('start')?.[0]?.[0] as SubmissionStartPayload
    expect(secondPayload.idempotency_key).not.toBe(firstPayload.idempotency_key)
  })
})
