import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../../api/client'
import { expectSaveSuccessToast } from '../../test/toast'
import { useAuthStore, type User } from '../../stores/auth'
import FileFamilyUpload from '../../components/FileFamilyUpload.vue'
import AuthorshipEditor from '../../components/AuthorshipEditor.vue'
import SubmissionCreateForm from '../../components/SubmissionCreateForm.vue'
import type { Submission } from '../../api/submissions'
import ManuscriptDetailView from './ManuscriptDetailView.vue'

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

const operator: User = {
  id: 'u1', username: 'operator', display_name: 'Operator', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const owner = { author_id: 'a1', display_name: 'Owner One', position: 1, is_corresponding: true }
const coauthor = { author_id: 'b1', display_name: 'Coauthor B', position: 2, is_corresponding: false }
const extendedMetadata = {
  funding_number: 'FUND-2026-001',
  funding_name: 'National Research Foundation',
  publication_statement: 'Publication statement',
  acknowledgements: 'Acknowledgements',
  author_contributions: 'Author contributions',
  clinical_trial_number: 'NCT20260001',
}
const snapshot = {
  owner_author_id: 'a1', title: 'Snapshot two title', abstract: 'Snapshot abstract', keywords: ['ai'],
  article_type: 'research', language: 'zh', ...extendedMetadata, authors: [owner, coauthor],
}
const versions = [
  {
    id: 'v2', manuscript_id: 'm1', version_number: 2, label: 'Current label',
    metadata_snapshot: snapshot, created_at: '2026-11-02T00:00:00Z', created_by: 'u1',
  },
  {
    id: 'v1', manuscript_id: 'm1', version_number: 1, label: 'Original',
    metadata_snapshot: { ...snapshot, title: 'Immutable original title' },
    created_at: '2026-11-01T00:00:00Z', created_by: 'u1',
  },
]
const manuscript = {
  id: 'm1', internal_number: 'MS-1', owner_author_id: 'a1', title: 'Working title',
  abstract: 'Working abstract', keywords: ['ai'], article_type: 'research', language: 'en',
  status: 'draft', current_version_id: 'v2', authors: [owner, coauthor],
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-02T00:00:00Z',
}
const file = {
  id: 'f1', file_family_id: 'family1', manuscript_id: 'm1', manuscript_version_id: 'v2',
  file_type: 'main_manuscript', display_name: 'Main manuscript', file_version: 2,
  original_filename: 'paper.pdf', mime_type: 'application/pdf', extension: '.pdf', size_bytes: 8,
  sha256: 'a'.repeat(64), scan_status: 'not_scanned', integrity_status: 'normal', status: 'active',
  created_at: '2026-11-02T00:00:00Z', uploaded_by: 'u1', storage_path: '/private/do-not-render.pdf',
}
const authorOptions = [
  { id: 'a1', display_name: 'Owner One', alternate_names: [], status: 'active', created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
  {
    id: 'b1', display_name: 'Coauthor B', alternate_names: [], status: 'active',
    email: 'private@example.invalid', phone_number: 'private-phone', address_line1: 'private-address',
    orcid: 'private-orcid', notes: 'private-coauthor-notes',
    created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  },
]

const journals = [
  {
    id: 'journal-1', publisher_id: 'publisher-1', name: 'Journal A', platform_code: 'EDITORIAL_MANAGER',
    issn: null, eissn: null, website_url: null, subject_categories: [], article_types: [], requirements: [],
    status: 'active', created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  },
  {
    id: 'journal-2', publisher_id: 'publisher-2', name: 'Journal B', platform_code: 'MANUAL_PLATFORM',
    issn: null, eissn: null, website_url: null, subject_categories: [], article_types: [], requirements: [],
    status: 'active', created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  },
]

function submissionRecord(overrides: Partial<Submission> = {}): Submission {
  return {
    id: 'submission-1', manuscript_id: 'm1', author_id: 'a1', journal_id: 'journal-1',
    journal_name: 'Journal A', publisher_name: 'Publisher A', portal_id: 'portal-1',
    platform_code: 'EDITORIAL_MANAGER', automation_enabled: true, required_declarations: ['original_work'], round_number: 1, status: 'planned',
    external_manuscript_id: null, external_status: null, notes: null, submitted_at: null,
    last_checked_at: null, allowed_transitions: ['submitted', 'cancelled'],
    created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z', created_by: 'u1',
    ...overrides,
  }
}

function submissionReadResponse(config: InternalAxiosRequestConfig): AxiosResponse | null {
  if (config.method === 'get' && config.url === '/journals') {
    return success(config, { items: journals, page: 1, page_size: 100, total: journals.length })
  }
  if (config.method === 'get' && /^\/manuscripts\/[^/]+\/submissions$/.test(config.url ?? '')) {
    return success(config, { items: [], page: 1, page_size: 100, total: 0 })
  }
  return null
}

describe('ManuscriptDetailView', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    adapter = vi.fn<AxiosAdapter>(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: versions, page: 1, page_size: 20, total: 2 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
  })

  afterEach(() => vi.restoreAllMocks())

  function mountDetail() {
    return mount(ManuscriptDetailView, {
      props: { manuscriptId: 'm1' },
      global: { stubs: { RouterLink: { template: '<a><slot /></a>' }, teleport: true, transition: false } },
    })
  }

  it('loads and creates multiple journal rounds in the manuscript workspace', async () => {
    const created: Submission[] = []
    let manuscriptStatus = 'draft'
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        return success(config, { items: [...created], page: 1, page_size: 100, total: created.length })
      }
      if (config.method === 'get' && config.url === '/manuscripts/m1') {
        return success(config, { ...manuscript, status: manuscriptStatus })
      }
      if (config.method === 'get' && /^\/journals\/journal-[12]\/submission-portals$/.test(config.url ?? '')) {
        const journalId = config.url!.includes('journal-1') ? 'journal-1' : 'journal-2'
        const number = journalId === 'journal-1' ? 1 : 2
        return success(config, { items: [{
          id: `portal-${number}`, journal_id: journalId,
          platform_code: number === 1 ? 'EDITORIAL_MANAGER' : 'MANUAL_PLATFORM',
          final_url: `https://journal-${number}.example/submit`,
        }] })
      }
      if (config.method === 'post' && config.url === '/manuscripts/m1/submissions') {
        const payload = JSON.parse(String(config.data))
        const number = payload.journal_id === 'journal-1' ? 1 : 2
        const record = submissionRecord({
          id: `submission-${number}`, journal_id: payload.journal_id, journal_name: `Journal ${number === 1 ? 'A' : 'B'}`,
          publisher_name: `Publisher ${number === 1 ? 'A' : 'B'}`, portal_id: payload.portal_id,
          platform_code: number === 1 ? 'EDITORIAL_MANAGER' : 'MANUAL_PLATFORM', notes: payload.notes,
        })
        created.push(record)
        manuscriptStatus = 'active'
        return success(config, record, 201)
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.find('[data-test="submission-workspace"]').exists()).toBe(true)
    for (const number of [1, 2]) {
      await wrapper.find('[data-test="add-submission"]').trigger('click')
      expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(true)
      await wrapper.get('[data-test="submission-journal"]').setValue(`journal-${number}`)
      await flushPromises()
      await wrapper.get('[data-test="submission-portal"]').setValue(`portal-${number}`)
      await wrapper.get('[data-test="submission-notes"]').setValue(`Target ${number}`)
      await wrapper.get('[data-test="submission-create-form"]').trigger('submit')
      await flushPromises()
      expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(false)
    }

    const workspace = wrapper.get('[data-test="submission-workspace"]').text()
    expect(workspace).toContain('Journal A')
    expect(workspace).toContain('Journal B')
    expect(workspace).toContain('MANUAL_PLATFORM')
    expect(wrapper.text()).toContain('进行中')
    expect(adapter.mock.calls.filter(([config]) => config.method === 'post' && config.url === '/manuscripts/m1/submissions')).toHaveLength(2)
    expect(adapter.mock.calls.filter(([config]) => config.method === 'get' && config.url === '/manuscripts/m1')).toHaveLength(3)
  })

  it('does not request automation for an unsupported platform', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        const item = submissionRecord({ platform_code: 'MANUAL_PLATFORM' })
        return success(config, { items: [item], page: 1, page_size: 100, total: 1 })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.get('[data-test="submission-workspace"]').text()).toContain('MANUAL_PLATFORM')
    expect(wrapper.find('[data-test="prepare-submission"]').exists()).toBe(false)
    expect(adapter.mock.calls.some(([config]) => config.url?.includes('prepare'))).toBe(false)
  })

  it('locks the status dialog while submitting and refreshes submissions and manuscript state', async () => {
    let current = submissionRecord()
    let finishTransition!: () => void
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        return success(config, { items: [current], page: 1, page_size: 100, total: 1 })
      }
      if (config.method === 'post' && config.url === '/submissions/submission-1/transitions') {
        return new Promise<AxiosResponse>((resolve) => {
          finishTransition = () => {
            const payload = JSON.parse(String(config.data))
            current = submissionRecord({
              status: 'submitted', submitted_at: payload.submitted_at,
              external_manuscript_id: payload.external_manuscript_id,
              external_status: payload.external_status, allowed_transitions: ['under_review'],
            })
            resolve(success(config, current))
          }
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="status-submission-1"]').trigger('click')
    await wrapper.get('[data-test="transition-target"]').setValue('submitted')
    await wrapper.get('[data-test="transition-submitted-at"]').setValue('2026-11-21T08:00')
    await wrapper.get('[data-test="transition-external-id"]').setValue('EM-2026-1')
    await wrapper.get('[data-test="transition-external-status"]').setValue('Submitted')
    await wrapper.get('[data-test="transition-note"]').setValue('Submitted directly')
    await wrapper.get('[data-test="submission-status-form"]').trigger('submit')
    await vi.waitFor(() => expect(adapter.mock.calls.some(([config]) => config.url === '/submissions/submission-1/transitions')).toBe(true))

    expect(wrapper.get('[data-test="transition-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-test="add-submission"]').attributes('disabled')).toBeDefined()
    finishTransition()
    await flushPromises()

    const transition = adapter.mock.calls.find(([config]) => config.url === '/submissions/submission-1/transitions')
    expect(JSON.parse(String(transition?.[0].data))).toEqual({
      target: 'submitted', note: 'Submitted directly',
      submitted_at: new Date('2026-11-21T08:00').toISOString(),
      external_manuscript_id: 'EM-2026-1', external_status: 'Submitted',
    })
    expect(wrapper.find('[data-test="submission-status-form"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="submission-workspace"]').text()).toContain('EM-2026-1')
    expect(adapter.mock.calls.filter(([config]) => config.method === 'get' && config.url === '/manuscripts/m1/submissions')).toHaveLength(2)
    expect(adapter.mock.calls.filter(([config]) => config.method === 'get' && config.url === '/manuscripts/m1')).toHaveLength(2)
    expectSaveSuccessToast()
  })

  it('keeps a create conflict in the modal and restores actions after failure', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/journals/journal-1/submission-portals') {
        return success(config, { items: [{ id: 'portal-1', journal_id: 'journal-1', platform_code: 'EDITORIAL_MANAGER', final_url: 'https://journal-1.example/submit' }] })
      }
      if (config.method === 'post' && config.url === '/manuscripts/m1/submissions') {
        throw new Error('SUBMISSION_ROUND_ACTIVE')
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()
    await wrapper.get('[data-test="submission-portal"]').setValue('portal-1')
    await wrapper.get('[data-test="submission-create-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('无法创建投稿计划')
    expect(wrapper.findComponent(SubmissionCreateForm).props('submitting')).toBe(false)
    expect(wrapper.get('[data-test="add-submission"]').attributes('disabled')).toBeUndefined()
  })

  it('closes submission dialogs and hides management actions when permission is revoked', async () => {
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="add-submission"]').trigger('click')
    expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(true)

    useAuthStore().setSession({ ...operator, roles: [] }, 'csrf')
    await flushPromises()

    expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="add-submission"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="submission-workspace"]').exists()).toBe(true)
  })

  it('renders stored snapshot positions without a second ordered-list marker', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const authorship = wrapper.get('[data-test="snapshot-authorship"]')
    expect(authorship.findAll('li').map((item) => item.text())).toEqual([
      '1. Owner One · 通讯作者',
      '2. Coauthor B',
    ])
    expect(authorship.classes()).toContain('authorship-position-list')
    const stylesheet = readFileSync('src/style.css', 'utf8')
    expect(stylesheet).toMatch(/\.authorship-position-list\s*\{[^}]*list-style:\s*none;/s)
  })

  it('defensively hides cached coauthor secrets and unexpected storage paths', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.text()).toContain('Working title')
    expect(wrapper.text()).toContain('当前版本：2')
    expect(wrapper.text()).toContain('Snapshot two title')
    expect(wrapper.text()).toContain('Immutable original title')
    expect(wrapper.get('[data-test="current-files"]').text()).toContain('paper.pdf')
    expect(wrapper.findAll('a').find((link) => link.text() === '返回稿件列表')?.classes()).toContain('action-button--neutral')
    expect(wrapper.get('[data-test="download-f1"]').classes()).toContain('action-button--download')
    expect(wrapper.get('[data-test="snapshot-history"]').find('input').exists()).toBe(false)
    for (const secret of ['private@example.invalid', 'private-phone', 'private-address', 'private-orcid', 'private-coauthor-notes', '/private/do-not-render.pdf', 'storage_path']) {
      expect(wrapper.text()).not.toContain(secret)
    }
  })

  it('WEB-01 keeps coauthor secrets out of the UI and manuscript Network payloads', async () => {
    const safeFile: Record<string, unknown> = { ...file }
    delete safeFile.storage_path
    const responses: unknown[] = []
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      let data: unknown
      if (config.url === '/manuscripts/m1') data = manuscript
      else if (config.url === '/manuscripts/m1/versions') data = { items: versions, page: 1, page_size: 20, total: 2 }
      else if (config.url === '/manuscripts/m1/versions/v2') data = versions[0]
      else if (config.url === '/manuscripts/m1/versions/v2/files') data = { items: [safeFile], page: 1, page_size: 100, total: 1 }
      else if (config.url === '/authors') data = { items: authorOptions, page: 1, page_size: 100, total: 2 }
      else throw new Error(`Unexpected request: ${config.method} ${config.url}`)
      if (config.url !== '/authors') responses.push(data)
      return success(config, data)
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.text()).toContain('Working title')
    expect(responses).toHaveLength(4)
    for (const payload of responses) {
      const serialized = JSON.stringify(payload)
      for (const forbidden of ['email', 'phone_number', 'address_line1', 'orcid', 'notes', 'storage_path', 'stored_filename']) {
        expect(serialized).not.toContain(forbidden)
      }
      expect(wrapper.text()).not.toContain('private-coauthor-notes')
    }
  })

  it('renders localized language and extended metadata in immutable snapshots', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const history = wrapper.get('[data-test="snapshot-history"]').text()
    expect(history).toContain('中文')
    for (const value of Object.values(extendedMetadata)) expect(history).toContain(value)
  })

  it('updates language and extended metadata through the working form', async () => {
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'patch') {
        return success(config, { ...manuscript, language: 'zh', ...extendedMetadata })
      }
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: versions, page: 1, page_size: 20, total: 2 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-metadata"]').trigger('click')
    const languageSelect = wrapper.get('[data-test="metadata-language"]')
    expect(languageSelect.element.tagName).toBe('SELECT')
    expect(languageSelect.findAll('option').map((option) => [option.attributes('value'), option.text()])).toEqual([
      ['en', '英语'],
      ['zh', '中文'],
    ])
    await languageSelect.setValue('zh')
    for (const [field, value] of Object.entries(extendedMetadata)) {
      await wrapper.get(`[data-test="metadata-${field.replace(/_/g, '-')}"]`).setValue(value)
    }
    await wrapper.get('[data-test="metadata-form"]').trigger('submit')
    await flushPromises()

    const patch = adapter.mock.calls.find(([config]) => config.method === 'patch')
    expect(JSON.parse(String(patch?.[0].data))).toMatchObject({
      language: 'zh', ...extendedMetadata,
    })
    expectSaveSuccessToast()
  })

  it('updates working metadata without rewriting an immutable snapshot', async () => {
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'patch') return success(config, { ...manuscript, title: 'Updated working title' })
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: versions, page: 1, page_size: 20, total: 2 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-metadata"]').trigger('click')
    await wrapper.get('[data-test="metadata-title"]').setValue('Updated working title')
    await wrapper.get('[data-test="metadata-form"]').trigger('submit')
    await flushPromises()

    const patch = adapter.mock.calls.find(([config]) => config.method === 'patch')
    expect(JSON.parse(String(patch?.[0].data)).title).toBe('Updated working title')
    expect(wrapper.get('[data-test="snapshot-history"]').text()).toContain('Snapshot two title')
    expect(wrapper.get('[data-test="snapshot-history"]').text()).toContain('Immutable original title')
  })

  it('reloads on m1 to m2 route reuse without submitting stale authorship to m2', async () => {
    const secondOwner = { author_id: 'a2', display_name: 'Owner Two', position: 1, is_corresponding: true }
    const secondManuscript = {
      ...manuscript,
      id: 'm2', internal_number: 'MS-2', owner_author_id: 'a2', title: 'Second working title',
      abstract: 'Second abstract', current_version_id: null, authors: [secondOwner],
    }
    const secondAuthorOption = {
      ...authorOptions[0], id: 'a2', display_name: 'Owner Two',
    }
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: versions, page: 1, page_size: 100, total: 2 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/manuscripts/m2') return success(config, secondManuscript)
      if (config.url === '/manuscripts/m2/versions') return success(config, { items: [], page: 1, page_size: 100, total: 0 })
      if (config.url === '/authors') return success(config, { items: [...authorOptions, secondAuthorOption], page: 1, page_size: 100, total: 3 })
      if (config.method === 'put') return success(config, [secondOwner])
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-authorship"]').trigger('click')
    const staleEditor = wrapper.findComponent(AuthorshipEditor)

    await wrapper.setProps({ manuscriptId: 'm2' })
    staleEditor.vm.$emit('submit', {
      authors: [owner, coauthor].map(({ author_id, position, is_corresponding }) => ({ author_id, position, is_corresponding })),
      confirm_authorship_change: true,
    })
    await flushPromises()

    expect(adapter.mock.calls.filter(([config]) => config.method === 'put')).toHaveLength(0)
    expect(adapter.mock.calls.some(([config]) => config.method === 'get' && config.url === '/manuscripts/m2')).toBe(true)
    expect(wrapper.get('h1').text()).toBe('Second working title')
    expect(wrapper.text()).not.toContain('Working abstract')
    expect(wrapper.get('[data-test="snapshot-history"]').text()).not.toContain('Snapshot two title')
    expect(wrapper.get('[data-test="current-files"]').text()).not.toContain('paper.pdf')
  })

  it('replaces authorship with ids, positions, flags, and confirmation only', async () => {
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'put') return success(config, [coauthor, owner])
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: versions, page: 1, page_size: 20, total: 2 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-authorship"]').trigger('click')
    await wrapper.get('[data-test="authorship-confirm"]').setValue(true)
    await wrapper.get('[data-test="authorship-form"]').trigger('submit')
    await flushPromises()

    const put = adapter.mock.calls.find(([config]) => config.method === 'put')
    expect(put?.[0].url).toBe('/manuscripts/m1/authors')
    expect(JSON.parse(String(put?.[0].data))).toEqual({
      authors: [owner, coauthor].map(({ author_id, position, is_corresponding }) => ({ author_id, position, is_corresponding })),
      confirm_authorship_change: true,
    })
    expectSaveSuccessToast()
  })

  it('refreshes both the current version and file families after upload', async () => {
    const wrapper = mountDetail()
    await flushPromises()
    adapter.mockClear()

    await wrapper.get('[data-test="upload-file"]').trigger('click')
    wrapper.findComponent(FileFamilyUpload).vm.$emit('uploaded', file)
    await flushPromises()

    expect(adapter.mock.calls.some(([config]) => config.method === 'get' && config.url === '/manuscripts/m1')).toBe(true)
    expect(adapter.mock.calls.some(([config]) => config.url === '/manuscripts/m1/versions/v2')).toBe(true)
    expect(adapter.mock.calls.some(([config]) => config.url === '/manuscripts/m1/versions/v2/files')).toBe(true)
  })

  it('creates a new immutable version and refreshes its current files', async () => {
    const third = { ...versions[0], id: 'v3', version_number: 3, label: 'Revision three' }
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'post') return success(config, third, 201)
      if (config.url === '/manuscripts/m1') return success(config, { ...manuscript, current_version_id: 'v3' })
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: [third, ...versions], page: 1, page_size: 20, total: 3 })
      if (config.url === '/manuscripts/m1/versions/v3') return success(config, third)
      if (config.url === '/manuscripts/m1/versions/v3/files') return success(config, { items: [], page: 1, page_size: 100, total: 0 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="create-version"]').trigger('click')
    await wrapper.get('[data-test="version-label"]').setValue('Revision three')
    await wrapper.get('[data-test="create-version"]').trigger('click')
    await wrapper.get('[data-test="version-form"]').trigger('submit')
    await flushPromises()

    expect(JSON.parse(String(adapter.mock.calls.find(([config]) => config.method === 'post')?.[0].data))).toMatchObject({ label: 'Revision three' })
    expect(wrapper.text()).toContain('当前版本：3')
    expect(adapter.mock.calls.some(([config]) => config.url === '/manuscripts/m1/versions/v3/files')).toBe(true)
  })

  it('invalidates a pending metadata edit when an upload refreshes the workspace', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    let finishPatch!: (config: InternalAxiosRequestConfig) => void
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'patch') {
        return new Promise<AxiosResponse>((resolve) => {
          finishPatch = () => resolve(success(config, { ...manuscript, title: 'Stale response title' }))
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-metadata"]').trigger('click')
    await wrapper.get('[data-test="metadata-title"]').setValue('Pending title')
    await wrapper.get('[data-test="metadata-form"]').trigger('submit')

    await wrapper.get('[data-test="upload-file"]').trigger('click')
    wrapper.findComponent(FileFamilyUpload).vm.$emit('uploaded', file)
    await flushPromises()
    expect(wrapper.get('[data-test="metadata-form"] button[type="submit"]').attributes('disabled')).toBeUndefined()

    finishPatch(adapter.mock.calls.find(([config]) => config.method === 'patch')![0])
    await flushPromises()
    expect((wrapper.get('[data-test="metadata-title"]').element as HTMLInputElement).value).toBe('Working title')
  })

  it('fetches every immutable snapshot page', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    const firstPage = Array.from({ length: 100 }, (_, index) => index === 0 ? versions[0] : {
      ...versions[1], id: `old-${index}`, version_number: index + 1,
      metadata_snapshot: { ...snapshot, title: `Old snapshot ${index}` },
    })
    const last = {
      ...versions[1], id: 'old-101', version_number: 101,
      metadata_snapshot: { ...snapshot, title: 'Version 101 immutable title' },
    }
    adapter.mockImplementation(async (config) => {
      if (config.url === '/manuscripts/m1/versions') {
        const page = Number(config.params?.page ?? 1)
        return success(config, {
          items: page === 1 ? firstPage : [last], page, page_size: 100, total: 101,
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    const pages = adapter.mock.calls.filter(([config]) => config.url === '/manuscripts/m1/versions').map(([config]) => config.params.page)
    expect(pages).toEqual([1, 2])
    expect(wrapper.get('[data-test="snapshot-history"]').text()).toContain('Version 101 immutable title')
  })

  it('does not restore stale authorship when metadata finishes after authorship', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    let finishPatch!: () => void
    let finishAuthorship!: () => void
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'patch') {
        return new Promise<AxiosResponse>((resolve) => {
          finishPatch = () => resolve(success(config, { ...manuscript, title: 'Updated working title' }))
        })
      }
      if (config.method === 'put') {
        return new Promise<AxiosResponse>((resolve) => {
          finishAuthorship = () => resolve(success(config, [owner]))
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="edit-metadata"]').trigger('click')
    await wrapper.get('[data-test="metadata-title"]').setValue('Updated working title')
    await wrapper.get('[data-test="metadata-form"]').trigger('submit')
    await wrapper.get('[data-test="edit-authorship"]').trigger('click')
    await wrapper.get('[data-test="authorship-confirm"]').setValue(true)
    await wrapper.get('[data-test="authorship-form"]').trigger('submit')

    finishAuthorship()
    await flushPromises()
    expect(wrapper.get('.authorship-list').text()).not.toContain('Coauthor B')
    finishPatch()
    await flushPromises()

    expect(wrapper.get('.authorship-list').text()).not.toContain('Coauthor B')
    expect(wrapper.get('h1').text()).toBe('Updated working title')
  })

  it('keeps version creation locked when a refresh supersedes it', async () => {
    const third = { ...versions[0], id: 'v3', version_number: 3, label: 'Revision three' }
    let refreshed = false
    let created = false
    let finishCreate!: () => void
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'post') {
        if (!finishCreate) {
          return new Promise<AxiosResponse>((resolve) => {
            finishCreate = () => {
              created = true
              resolve(success(config, third, 201))
            }
          })
        }
        return success(config, third, 201)
      }
      if (config.url === '/manuscripts/m1') {
        return success(config, { ...manuscript, current_version_id: refreshed || created ? 'v3' : 'v2' })
      }
      if (config.url === '/manuscripts/m1/versions') {
        return success(config, {
          items: refreshed || created ? [third, ...versions] : versions,
          page: 1, page_size: 100, total: refreshed || created ? 3 : 2,
        })
      }
      if (config.url === '/manuscripts/m1/versions/v3') return success(config, third)
      if (config.url === '/manuscripts/m1/versions/v3/files') return success(config, { items: [], page: 1, page_size: 100, total: 0 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="create-version"]').trigger('click')
    await wrapper.get('[data-test="version-form"]').trigger('submit')

    refreshed = true
    await wrapper.get('[data-test="upload-file"]').trigger('click')
    wrapper.findComponent(FileFamilyUpload).vm.$emit('uploaded', file)
    await flushPromises()
    await wrapper.get('[data-test="create-version"]').trigger('click')
    await wrapper.get('[data-test="version-form"]').trigger('submit')
    finishCreate()
    await flushPromises()

    expect(adapter.mock.calls.filter(([config]) => config.method === 'post')).toHaveLength(1)
    expect(wrapper.text()).toContain('当前版本：3')
    expect(wrapper.get('[data-test="version-form"] button[type="submit"]').attributes('disabled')).toBeUndefined()
  })

  it('clears loading when a refresh supersedes a full workspace load', async () => {
    const third = { ...versions[0], id: 'v3', version_number: 3, label: 'Revision three' }
    let created = false
    let holdNextLoad = false
    let finishStaleLoad!: () => void
    adapter.mockImplementation(async (config) => {
      const submissionRead = submissionReadResponse(config)
      if (submissionRead) return submissionRead
      if (config.method === 'post') {
        created = true
        holdNextLoad = true
        return success(config, third, 201)
      }
      if (config.url === '/manuscripts/m1') {
        if (holdNextLoad) {
          holdNextLoad = false
          return new Promise<AxiosResponse>((resolve) => {
            finishStaleLoad = () => resolve(success(config, { ...manuscript, current_version_id: 'v3' }))
          })
        }
        return success(config, { ...manuscript, current_version_id: created ? 'v3' : 'v2' })
      }
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: created ? [third, ...versions] : versions, page: 1, page_size: 100, total: created ? 3 : 2 })
      if (config.url === '/manuscripts/m1/versions/v3') return success(config, third)
      if (config.url === '/manuscripts/m1/versions/v3/files') return success(config, { items: [], page: 1, page_size: 100, total: 0 })
      if (config.url === '/manuscripts/m1/versions/v2') return success(config, versions[0])
      if (config.url === '/manuscripts/m1/versions/v2/files') return success(config, { items: [file], page: 1, page_size: 100, total: 1 })
      if (config.url === '/authors') return success(config, { items: authorOptions, page: 1, page_size: 100, total: 2 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="create-version"]').trigger('click')
    await wrapper.get('[data-test="version-form"]').trigger('submit')
    await flushPromises()

    await wrapper.get('[data-test="upload-file"]').trigger('click')
    wrapper.findComponent(FileFamilyUpload).vm.$emit('uploaded', file)
    finishStaleLoad()
    await flushPromises()

    expect(wrapper.text()).not.toContain('正在加载稿件工作区…')
  })

  it('keeps the upload dialog open with its error after an upload failure', async () => {
    const wrapper = mountDetail()
    await flushPromises()
    adapter.mockImplementationOnce(async () => { throw new Error('upload failed') })
    await wrapper.get('[data-test="upload-file"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Failed upload')
    const input = wrapper.get('[data-test="file-input"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['%PDF-1.4'], 'paper.pdf', { type: 'application/pdf' })],
    })
    await input.trigger('change')
    await wrapper.get('[data-test="file-upload-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('无法上传')
  })

  it('closes an in-flight upload when manage permission is revoked', async () => {
    let finishUpload!: () => void
    const wrapper = mountDetail()
    await flushPromises()
    adapter.mockImplementationOnce(async (config) => new Promise<AxiosResponse>((resolve) => {
      finishUpload = () => resolve(success(config, file))
    }))
    await wrapper.get('[data-test="upload-file"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Permission upload')
    const input = wrapper.get('[data-test="file-input"]')
    Object.defineProperty(input.element, 'files', {
      configurable: true,
      value: [new File(['%PDF-1.4'], 'paper.pdf', { type: 'application/pdf' })],
    })
    await input.trigger('change')
    await wrapper.get('[data-test="file-upload-form"]').trigger('submit')
    await vi.waitFor(() => expect(adapter.mock.calls.some(([config]) => config.method === 'post')).toBe(true))

    useAuthStore().setSession({ ...operator, roles: [] }, 'csrf')
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    finishUpload()
    await flushPromises()
  })

  it('revokes Blob URLs and removes anchors after a DOM click exception', async () => {
    const createObjectURL = vi.fn(() => 'blob:failed-click')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('DOM click blocked')
    })
    const wrapper = mountDetail()
    await flushPromises()
    adapter.mockImplementationOnce(async (config) => success(config, new Blob(['authorized content'])))
    await wrapper.get('[data-test="download-f1"]').trigger('click')
    await flushPromises()
    await new Promise<void>((resolve) => setTimeout(resolve, 0))

    expect(wrapper.text()).toContain('无法下载文件')
    expect(document.querySelectorAll('a[download="paper.pdf"]')).toHaveLength(0)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:failed-click')
  })

  it('opens an original-format preview from the uploaded file row', async () => {
    const createObjectURL = vi.fn(() => 'blob:detail-preview')
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    const wrapper = mountDetail()
    await flushPromises()
    adapter.mockImplementationOnce(async (config) => success(config, new Blob(['%PDF-1.4'], { type: 'application/pdf' })))

    await wrapper.get('[data-test="preview-f1"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-test="file-preview-pdf"]').attributes('src')).toBe('blob:detail-preview')
    expect(adapter.mock.calls.some(([config]) => config.url === '/files/f1/download')).toBe(true)
  })

  it('opens the Editorial Manager preparation form with authorized account choices', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        return success(config, { items: [submissionRecord()], page: 1, page_size: 100, total: 1 })
      }
      if (config.method === 'get' && config.url === '/journal-accounts') {
        return success(config, { items: [], page: 1, page_size: 100, total: 0 })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="prepare-submission"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="prepare-form"]').exists()).toBe(true)
    expect(adapter.mock.calls.find(([config]) => config.url === '/journal-accounts')?.[0].params).toMatchObject({
      author_id: 'a1', portal_id: 'portal-1',
    })
  })

  it('keeps the workspace open and does not retry archive during active automation', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'post' && config.url === '/manuscripts/m1/archive') {
        return Promise.reject({
          isAxiosError: true,
          response: { data: { code: 'MANUSCRIPT_AUTOMATION_ACTIVE' } },
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="archive-manuscript"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('h1').text()).toBe('Working title')
    expect(wrapper.get('[role="alert"]').text()).toContain('请先完成或核查投稿自动化任务')
    expect(adapter.mock.calls.filter(([config]) => config.url === '/manuscripts/m1/archive')).toHaveLength(1)
  })

  it('cancels and hides a planned target through the existing audited transition', async () => {
    let current = submissionRecord()
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        return success(config, { items: [current], page: 1, page_size: 100, total: 1 })
      }
      if (config.method === 'post' && config.url === '/submissions/submission-1/transitions') {
        current = { ...current, status: 'cancelled', allowed_transitions: [] }
        return success(config, current)
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="remove-submission-submission-1"]').trigger('click')
    await flushPromises()

    const request = adapter.mock.calls.find(([config]) => config.url === '/submissions/submission-1/transitions')
    expect(JSON.parse(String(request?.[0].data))).toMatchObject({
      target: 'cancelled', note: '移除尚未开始的投稿目标',
    })
    expect(wrapper.find('[data-test="submission-submission-1"]').exists()).toBe(false)
  })

  it('applies the committed transition before a failed workspace refresh', async () => {
    let current = submissionRecord()
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'post' && config.url === '/submissions/submission-1/transitions') {
        current = { ...current, status: 'cancelled', allowed_transitions: [] }
        return success(config, current)
      }
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions' && current.status === 'cancelled') {
        throw new Error('refresh failed')
      }
      if (config.method === 'get' && config.url === '/manuscripts/m1/submissions') {
        return success(config, { items: [current], page: 1, page_size: 100, total: 1 })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="remove-submission-submission-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="submission-submission-1"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('无法加载稿件工作区')
  })

  it('explains the owner registration prerequisite when target creation is rejected', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/journals/journal-1/submission-portals') {
        return success(config, { items: [{ id: 'portal-1', journal_id: 'journal-1', platform_code: 'EDITORIAL_MANAGER', final_url: 'https://journal-1.example/submit' }] })
      }
      if (config.method === 'post' && config.url === '/manuscripts/m1/submissions') {
        return Promise.reject({
          isAxiosError: true,
          response: { data: { code: 'SUBMISSION_ACCOUNT_NOT_REGISTERED', message: '稿件所有者尚未在该期刊注册并完成验证，请先注册' } },
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()
    await wrapper.get('[data-test="submission-portal"]').setValue('portal-1')
    await wrapper.get('[data-test="submission-create-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('尚未在该期刊注册并完成验证')
    expect(wrapper.find('[data-test="submission-submission-1"]').exists()).toBe(false)
  })

  it('refreshes journal options when opening the add-target-journal dialog', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    let journalCalls = 0
    const newJournal = {
      ...journals[0],
      id: 'journal-new',
      name: 'Journal Newly Added',
    }
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/journals') {
        journalCalls += 1
        const items = journalCalls === 1 ? [journals[0]] : [journals[0], newJournal]
        return success(config, { items, page: 1, page_size: 100, total: items.length })
      }
      if (config.method === 'get' && config.url === '/journals/journal-new/submission-portals') {
        return success(config, {
          items: [{
            id: 'portal-new',
            journal_id: 'journal-new',
            platform_code: 'EDITORIAL_MANAGER',
            final_url: 'https://journal-new.example/submit',
          }],
        })
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()
    expect(wrapper.find('option[value="journal-new"]').exists()).toBe(false)

    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await flushPromises()

    expect(journalCalls).toBe(2)
    expect(wrapper.find('option[value="journal-new"]').exists()).toBe(true)
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-new')
    await flushPromises()
    await wrapper.get('[data-test="submission-portal"]').setValue('portal-new')
    expect(wrapper.get('[data-test="create-submission-submit"]').attributes('disabled')).toBeUndefined()
  })

  it('ignores a stale journal refresh and keeps the newest options', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    const fresh = { ...journals[0], id: 'journal-fresh', name: 'Fresh Journal' }
    const stale = { ...journals[0], id: 'journal-stale', name: 'Stale Journal' }
    let calls = 0
    let staleConfig: InternalAxiosRequestConfig | undefined
    let resolveStale: ((response: AxiosResponse) => void) | undefined
    adapter.mockImplementation((config) => {
      if (config.method === 'get' && config.url === '/journals') {
        calls += 1
        if (calls === 2) {
          staleConfig = config
          return new Promise<AxiosResponse>((resolve) => { resolveStale = resolve })
        }
        if (calls === 3) {
          return Promise.resolve(success(config, {
            items: [...journals, fresh],
            page: 1,
            page_size: 100,
            total: journals.length + 1,
          }))
        }
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await wrapper.get('[data-test="submission-create-form"] button[type="button"]').trigger('click')
    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await flushPromises()
    resolveStale?.(success(staleConfig!, {
      items: [stale], page: 1, page_size: 100, total: 1,
    }))
    await flushPromises()

    expect(wrapper.find('option[value="journal-fresh"]').exists()).toBe(true)
    expect(wrapper.find('option[value="journal-stale"]').exists()).toBe(false)
  })

  it('keeps previous journal options when a dialog refresh fails', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    let calls = 0
    adapter.mockImplementation(async (config) => {
      if (config.method === 'get' && config.url === '/journals') {
        calls += 1
        if (calls === 2) throw new Error('synthetic offline')
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await flushPromises()

    expect(wrapper.find(`option[value="${journals[0].id}"]`).exists()).toBe(true)
    expect(wrapper.text()).toContain('无法加载期刊列表')
  })

  it('does not let the initial journal load overwrite a newer dialog refresh', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    const fresh = { ...journals[0], id: 'journal-initial-race', name: 'Initial Race Fresh Journal' }
    let calls = 0
    let initialConfig: InternalAxiosRequestConfig | undefined
    let resolveInitial: ((response: AxiosResponse) => void) | undefined
    adapter.mockImplementation((config) => {
      if (config.method === 'get' && config.url === '/journals') {
        calls += 1
        if (calls === 1) {
          initialConfig = config
          return new Promise<AxiosResponse>((resolve) => { resolveInitial = resolve })
        }
        return Promise.resolve(success(config, {
          items: [...journals, fresh],
          page: 1,
          page_size: 100,
          total: journals.length + 1,
        }))
      }
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="add-submission"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('option[value="journal-initial-race"]').exists()).toBe(true)

    resolveInitial?.(success(initialConfig!, {
      items: journals, page: 1, page_size: 100, total: journals.length,
    }))
    await flushPromises()

    expect(wrapper.find('option[value="journal-initial-race"]').exists()).toBe(true)
  })

  it('starts universal AI without calling legacy target creation or preparation', async () => {
    const baseAdapter = adapter.getMockImplementation()!
    const target = submissionRecord({
      id: 'submission-ai', platform_code: 'SCHOLARONE', status: 'awaiting_confirmation',
      automation_enabled: true, required_declarations: [], latest_task_status: 'NEEDS_SUBMISSION_CONFIRMATION',
      latest_task_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION',
    })
    const task = {
      id: 'task-ai', submission_id: target.id, manuscript_version_id: 'v2',
      journal_account_id: 'account-1', portal_id: 'portal-1', registration_task_id: null,
      task_type: 'SUBMISSION', task_status: 'NEEDS_SUBMISSION_CONFIRMATION',
      current_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION', adapter_code: 'UNIVERSAL_AI',
      adapter_version: '1.0.0', metadata_snapshot: snapshot, authors_snapshot: [owner],
      declarations: {}, checkpoint: {}, confirmation_summary: null, payload_hash: 'a'.repeat(64),
      retry_count: 1, retryable: false, available_at: '2026-12-21T00:00:00Z',
      cancel_requested: false, error_code: null, error_message: null, files: [],
      created_at: '2026-12-21T00:00:00Z', updated_at: '2026-12-21T00:00:00Z',
    }
    adapter.mockImplementation(async (config) => {
      if (config.url === '/journals/journal-1/submission-portals') {
        return success(config, { items: [{
          id: 'portal-1', journal_id: 'journal-1', original_url: 'https://journal.example/submit',
          final_url: 'https://journal.example/submit', redirect_chain: [], verification_status: 'VERIFIED',
          access_status: 'ACCESSIBLE', platform_code: 'SCHOLARONE', adapter_code: null,
          adapter_name: null, adapter_version: null, adapter_support_status: null,
          adapter_allowed_domains: ['journal.example'], adapter_last_verified_at: null,
          support_status: 'SUPPORTED', confidence: 1, evidence_summary: [],
        }] })
      }
      if (config.url === '/journal-accounts') {
        return success(config, { items: [{
          id: 'account-1', author_id: 'a1', portal_id: 'portal-1', login_name: 'author@example.test',
          status: 'active', has_session: true, last_login_at: null, last_verified_at: null,
          created_at: '2026-12-21T00:00:00Z', updated_at: '2026-12-21T00:00:00Z', created_by: null,
        }], page: 1, page_size: 100, total: 1 })
      }
      if (config.method === 'post' && config.url === '/manuscripts/m1/ai-submissions') return success(config, task)
      if (config.url === `/submissions/${target.id}`) return success(config, target)
      if (config.url === `/submissions/${target.id}/tasks/latest`) return success(config, task)
      if (config.url === `/submissions/${target.id}/history`) return success(config, { items: [] })
      if (config.url === `/submissions/${target.id}/evidence`) return success(config, { items: [] })
      return baseAdapter(config)
    })
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.get('[data-test="start-submission"]').trigger('click')
    await wrapper.get('[data-test="start-journal"]').setValue('journal-1')
    await flushPromises()
    await wrapper.get('[data-test="start-ai-form"]').trigger('submit')
    await flushPromises()

    const startCall = adapter.mock.calls.find(([config]) => config.url === '/manuscripts/m1/ai-submissions')
    const payload = JSON.parse(String(startCall?.[0].data))
    expect(payload).toMatchObject({ journal_id: 'journal-1', portal_id: 'portal-1', journal_account_id: 'account-1' })
    expect(payload).not.toHaveProperty('manuscript_version_id')
    expect(payload).not.toHaveProperty('files')
    expect(payload).not.toHaveProperty('declarations')
    expect(adapter.mock.calls.some(([config]) => config.method === 'post' && config.url === '/manuscripts/m1/submissions')).toBe(false)
    expect(adapter.mock.calls.some(([config]) => config.method === 'post' && config.url === '/submissions/submission-ai/prepare')).toBe(false)
    expect(wrapper.find('[data-test="submission-task-detail"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
