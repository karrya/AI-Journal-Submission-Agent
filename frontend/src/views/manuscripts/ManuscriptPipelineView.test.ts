import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { api } from '../../api/client'
import { createAppRouter } from '../../router'
import { useAuthStore, type User } from '../../stores/auth'
import ManuscriptDetailView from './ManuscriptDetailView.vue'
import ManuscriptListView from './ManuscriptListView.vue'
import ManuscriptPipelineView from './ManuscriptPipelineView.vue'
import { makeDocument } from '../../test/manuscriptDocuments'

const operator: User = {
  id: 'u1', username: 'operator', display_name: 'Operator', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const owner = {
  id: 'a1', display_name: 'Owner One', alternate_names: [], status: 'active',
  orcid: null, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
}
const now = '2026-12-07T00:00:00Z'
const job = {
  id: 'job-1', manuscript_id: null, owner_author_id: 'a1', status: 'PENDING', current_step: 'UPLOADED',
  progress: 0, attempt_count: 0, retryable: false, created_at: now, updated_at: now,
}
const manuscript = {
  id: 'm1', internal_number: 'MS-1', owner_author_id: 'a1', title: 'Working title',
  abstract: 'Abstract', keywords: [], article_type: 'research', language: 'en', status: 'draft',
  current_version_id: 'v1',
  authors: [{ author_id: 'a1', display_name: 'Owner One', position: 1, is_corresponding: true }],
  created_at: now, updated_at: now,
}
const snapshot = {
  owner_author_id: 'a1', title: 'Working title', abstract: 'Abstract', keywords: [],
  article_type: 'research', language: 'en', authors: manuscript.authors,
}
const version = { id: 'v1', manuscript_id: 'm1', version_number: 1, label: null, metadata_snapshot: snapshot, created_at: now, created_by: 'u1' }
const emptyPage = { items: [], page: 1, page_size: 20, total: 0 }

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

async function setArchive(wrapper: VueWrapper, name = 'varying-name.zip'): Promise<void> {
  const input = wrapper.get('[data-test="archive-file"]')
  Object.defineProperty(input.element, 'files', {
    value: [new File(['zip'], name, { type: 'application/zip' })], configurable: true,
  })
  await input.trigger('change')
}

describe('Manuscript archive upload workflow', () => {
  let wrappers: VueWrapper[]

  beforeEach(() => {
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    wrappers = []
  })

  afterEach(() => {
    wrappers.forEach((wrapper) => wrapper.unmount())
    vi.restoreAllMocks()
  })

  function track(wrapper: VueWrapper): VueWrapper {
    wrappers.push(wrapper)
    return wrapper
  }

  it('uploads an archive with progress and enters the review workflow', async () => {
    const calls: InternalAxiosRequestConfig[] = []
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      calls.push(config)
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      if (config.method === 'post' && config.url === '/manuscript-imports') {
        config.onUploadProgress?.({ loaded: 1, total: 2, bytes: 1, lengthComputable: true })
        return success(config, job, 202)
      }
      if (config.url === '/manuscript-imports/job-1') return success(config, job)
      return success(config, emptyPage)
    })
    api.defaults.adapter = adapter
    const router = createAppRouter(createMemoryHistory())
    await router.push('/manuscripts')
    await router.isReady()
    const wrapper = track(mount(ManuscriptListView, {
      global: { plugins: [router], stubs: { teleport: true, transition: false } },
    }))
    await flushPromises()

    expect(wrapper.find('[data-test="add-manuscript"]').exists()).toBe(true)
    await wrapper.get('[data-test="open-archive-import"]').trigger('click')
    await flushPromises()
    await setArchive(wrapper)
    await wrapper.get('[data-test="archive-owner"]').setValue('a1')
    await wrapper.get('form.archive-form').trigger('submit')
    await flushPromises()

    await vi.waitFor(() => { expect(router.currentRoute.value.fullPath).toBe('/manuscripts/imports/job-1') })
    const request = calls.find((config) => config.method === 'post' && config.url === '/manuscript-imports')
    expect(request?.data.get('owner_author_id')).toBe('a1')
    expect(request?.data.get('archive').name).toBe('varying-name.zip')
  })

  it('prevents duplicate submissions and exposes upload progress', async () => {
    let resolveImport!: (value: AxiosResponse) => void
    const pending = new Promise<AxiosResponse>((resolve) => { resolveImport = resolve })
    let importCalls = 0
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      if (config.method === 'post' && config.url === '/manuscript-imports') {
        importCalls += 1
        config.onUploadProgress?.({ loaded: 1, total: 2, bytes: 1, lengthComputable: true })
        return pending
      }
      if (config.url === '/manuscript-imports/job-1') return success(config, job)
      return success(config, emptyPage)
    })
    api.defaults.adapter = adapter
    const router = createAppRouter(createMemoryHistory())
    await router.push('/manuscripts')
    await router.isReady()
    const wrapper = track(mount(ManuscriptListView, {
      global: { plugins: [router], stubs: { teleport: true, transition: false } },
    }))
    await flushPromises()
    await wrapper.get('[data-test="open-archive-import"]').trigger('click')
    await flushPromises()
    await setArchive(wrapper, 'different.rar')
    await wrapper.get('[data-test="archive-owner"]').setValue('a1')
    await wrapper.get('form.archive-form').trigger('submit')
    await wrapper.get('form.archive-form').trigger('submit')

    expect(importCalls).toBe(1)
    expect(wrapper.get('[data-test="archive-upload-progress"]').attributes('value')).toBe('50')
    resolveImport(success({} as InternalAxiosRequestConfig, job, 202))
    await flushPromises()
    await vi.waitFor(() => { expect(router.currentRoute.value.fullPath).toBe('/manuscripts/imports/job-1') })
  })

  it('imports an archive from an existing manuscript detail', async () => {
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url === '/manuscripts/m1/versions') return success(config, { items: [version], page: 1, page_size: 20, total: 1 })
      if (config.url === '/manuscripts/m1/versions/v1') return success(config, version)
      if (config.url === '/manuscripts/m1/versions/v1/files') return success(config, emptyPage)
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      if (config.method === 'post' && config.url === '/manuscript-imports') return success(config, job, 202)
      if (config.url === '/manuscript-imports/job-1') return success(config, job)
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const router = createAppRouter(createMemoryHistory())
    await router.push('/manuscripts/m1')
    await router.isReady()
    const wrapper = track(mount(ManuscriptDetailView, {
      props: { manuscriptId: 'm1' },
      global: { plugins: [router], stubs: { teleport: true, transition: false } },
    }))
    await flushPromises()
    await wrapper.get('[data-test="import-archive"]').trigger('click')
    await setArchive(wrapper, 'source.7z')
    await wrapper.get('form.archive-form').trigger('submit')
    await flushPromises()

    await vi.waitFor(() => { expect(router.currentRoute.value.fullPath).toBe('/manuscripts/imports/job-1') })
    const request = adapter.mock.calls.find(([config]) => config.method === 'post' && config.url === '/manuscript-imports')?.[0]
    expect(request?.data.get('manuscript_id')).toBe('m1')
  })

  it('ignores a late document response after selecting a newer version', async () => {
    const completed = { ...job, status: 'COMPLETED', manuscript_id: 'm1', current_step: 'COMPLETED' }
    const first = makeDocument('MANUSCRIPT', 1)
    const second = makeDocument('MANUSCRIPT', 2)
    const generation = {
      id: 'g1', manuscript_id: 'm1', manuscript_version_id: 'v1', status: 'COMPLETED',
      current_step: 'AWAITING_APPROVAL', progress: 100, attempt_count: 1, retryable: false,
      documents_url: '/manuscripts/m1/versions/v1/documents', target_document_id: null,
      created_at: now, completed_at: now,
    }
    let resolveDocument!: (value: AxiosResponse) => void
    const pending = new Promise<AxiosResponse>((resolve) => { resolveDocument = resolve })
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscript-imports/job-1') return success(config, completed)
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url?.endsWith('/documents/generate')) return success(config, generation, 202)
      if (config.url?.endsWith('/documents')) return success(config, { items: [first, second] })
      if (config.url === `/manuscript-documents/${first.id}`) return pending
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const router = createAppRouter(createMemoryHistory())
    await router.push('/manuscripts/imports/job-1')
    await router.isReady()
    track(mount(ManuscriptPipelineView, {
      props: { jobId: 'job-1' },
      attachTo: document.body,
      global: { plugins: [router], stubs: { teleport: true, transition: false } },
    }))
    await vi.waitFor(() => {
      expect(document.querySelector('[data-test="document-version-select"]')).not.toBeNull()
    })
    const select = document.querySelector('[data-test="document-version-select"]') as HTMLSelectElement
    select.value = second.id
    select.dispatchEvent(new Event('change', { bubbles: true }))
    await flushPromises()
    resolveDocument(success({} as InternalAxiosRequestConfig, first))
    await flushPromises()
    expect(document.querySelector('[data-test="document-version"]')?.textContent).toContain('2')
  })

  it('resets the workflow when jobId changes on the same component', async () => {
    const first = { ...job, id: 'job-1', status: 'PENDING' }
    const second = { ...job, id: 'job-2', status: 'CANCELLED', current_step: 'CANCELLED' }
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscript-imports/job-1') return success(config, first)
      if (config.url === '/manuscript-imports/job-2') return success(config, second)
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const router = createAppRouter(createMemoryHistory())
    await router.push('/manuscripts/imports/job-1')
    await router.isReady()
    const wrapper = track(mount(ManuscriptPipelineView, {
      props: { jobId: 'job-1' },
      global: { plugins: [router] },
    }))
    await flushPromises()
    expect(wrapper.text()).toContain('job-1')
    await wrapper.setProps({ jobId: 'job-2' })
    await flushPromises()
    expect(wrapper.text()).toContain('job-2')
    expect(wrapper.text()).toContain('CANCELLED')
  })

  it('passes readable author options into the actual review workflow', async () => {
    const reviewJob = { ...job, status: 'AWAITING_REVIEW', current_step: 'REVIEW_REQUIRED', progress: 100 }
    const review = {
      job: reviewJob,
      items: [{
        id: 'item-main', member_name: 'main.docx', size_bytes: 10,
        kind: 'MAIN_MANUSCRIPT', confidence: 0.98, review_status: 'ACCEPTED',
        sensitive: false, duplicate_group: null,
      }],
      candidates: [{
        id: 'candidate-author', entity_type: 'author', field_path: 'author.email',
        value_json: 'author@example.org', original_value_json: 'author@example.org',
        source_anchor: {}, confidence: 0.9, matched_author_id: null,
        review_status: 'PENDING', safe_for_review: true,
      }],
      requires_main_selection: false, blocking_issues: [], sensitive_message: null,
    }
    api.defaults.adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscript-imports/job-1') return success(config, reviewJob)
      if (config.url === '/manuscript-imports/job-1/review') return success(config, review)
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = track(mount(ManuscriptPipelineView, { props: { jobId: 'job-1' } }))
    await flushPromises()

    expect(wrapper.get('[data-test="candidate-author-email-match"]').text()).toContain('Owner One')
  })

  it('does not let a late poll for generation A replace generation B', async () => {
    const completed = { ...job, status: 'COMPLETED', manuscript_id: 'm1', current_step: 'COMPLETED' }
    const documentFixture = makeDocument('MANUSCRIPT', 1)
    const generationA = {
      id: 'generation-a', manuscript_id: 'm1', manuscript_version_id: 'v1', status: 'PENDING',
      current_step: 'POLL-A', progress: 10, attempt_count: 1, retryable: false,
      documents_url: '/manuscripts/m1/versions/v1/documents', target_document_id: null,
      created_at: now, completed_at: null,
    }
    const generationB = { ...generationA, id: 'generation-b', current_step: 'POLL-B', target_document_id: documentFixture.id }
    let resolveA!: (value: AxiosResponse) => void
    const pendingA = new Promise<AxiosResponse>((resolve) => { resolveA = resolve })
    let pollAcalls = 0
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/manuscript-imports/job-1') return success(config, completed)
      if (config.url === '/manuscripts/m1') return success(config, manuscript)
      if (config.url?.endsWith('/documents/generate')) return success(config, generationA, 202)
      if (config.url?.endsWith('/documents')) return success(config, { items: [documentFixture] })
      if (config.url === `/manuscript-documents/${documentFixture.id}`) return success(config, documentFixture)
      if (config.url === '/manuscript-generation-jobs/generation-a') {
        pollAcalls += 1
        return pendingA
      }
      if (config.url === `/manuscript-documents/${documentFixture.id}/approve`) return success(config, generationB, 202)
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    track(mount(ManuscriptPipelineView, {
      props: { jobId: 'job-1' }, attachTo: document.body,
    }))
    await vi.waitFor(() => {
      expect(document.querySelector('[data-test="document-version"]')).not.toBeNull()
    })
    await vi.waitFor(() => { expect(pollAcalls).toBeGreaterThan(0) })
    const approve = Array.from(document.querySelectorAll('button')).find((button) => button.textContent === '批准当前版本') as HTMLButtonElement
    approve.click()
    await flushPromises()
    expect(document.querySelector('.generation-status')?.textContent).toContain('POLL-B')
    resolveA(success({} as InternalAxiosRequestConfig, { ...generationA, status: 'COMPLETED', current_step: 'POLL-A' }))
    await flushPromises()
    expect(document.querySelector('.generation-status')?.textContent).toContain('POLL-B')
  })
})
