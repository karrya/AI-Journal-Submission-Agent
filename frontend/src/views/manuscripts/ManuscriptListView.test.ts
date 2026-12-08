import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../../api/client'
import { useAuthStore, type User } from '../../stores/auth'
import ManuscriptListView from './ManuscriptListView.vue'

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

const operator: User = {
  id: 'u1', username: 'operator', display_name: 'Operator', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const owner = {
  id: 'a1', display_name: 'Owner One', alternate_names: [], status: 'active',
  orcid: 'private-owner-orcid', created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
}
const manuscript = {
  id: 'm1', internal_number: 'MS-1', owner_author_id: 'a1', title: 'Visible manuscript',
  abstract: 'Abstract', keywords: ['ai'], article_type: 'research', language: 'en',
  status: 'draft', current_version_id: 'v1',
  authors: [{ author_id: 'a1', display_name: 'Owner One', position: 1, is_corresponding: true }],
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
}
const activeImportJob = {
  id: 'job-active', manuscript_id: null, owner_author_id: 'a1', original_filename: 'submission.zip',
  status: 'PENDING', current_step: 'UPLOADED', progress: 40, attempt_count: 1,
  retryable: false, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  completed_at: null,
}
const emptyPage = { items: [], page: 1, page_size: 20, total: 0 }
const stubs = { RouterLink: { template: '<a><slot /></a>' }, teleport: true, transition: false }

describe('ManuscriptListView', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('uses server pagination and allowlisted filters without exposing sensitive author fields', async () => {
    adapter.mockImplementation(async (config) => success(config, {
      items: [{ ...manuscript, authors: [{ ...manuscript.authors[0], notes: 'private-coauthor-notes' }] }],
      page: 1, page_size: 20, total: 21,
    }))
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.text()).toContain('Visible manuscript')
    const workspaceLink = wrapper.findAll('a').find((link) => link.text() === '打开工作区')
    expect(workspaceLink?.classes()).toContain('action-button--view')
    expect(wrapper.get('[data-test="apply-filters"]').classes()).toContain('action-button--neutral')
    expect(wrapper.text()).not.toContain('private-coauthor-notes')
    expect(wrapper.text()).not.toContain('private-owner-orcid')
    expect(adapter.mock.calls[0][0].params).toMatchObject({ sort: 'created_at', order: 'desc' })
    await wrapper.get('[data-test="status-filter"]').setValue('draft')
    await wrapper.get('[data-test="apply-filters"]').trigger('click')
    await flushPromises()
    expect(adapter.mock.calls.at(-1)?.[0].params).toMatchObject({ status: 'draft', page: 1 })
    await wrapper.get('[data-test="next-manuscripts"]').trigger('click')
    await flushPromises()
    expect(adapter.mock.calls.at(-1)?.[0].params).toMatchObject({ page: 2 })
  })

  it('creates a manuscript with selected owner, metadata, and minimal confirmed authorship', async () => {
    vi.useFakeTimers()
    const extendedMetadata = {
      funding_number: 'FUND-2026-001',
      funding_name: 'National Research Foundation',
      publication_statement: 'Publication statement',
      acknowledgements: 'Acknowledgements',
      author_contributions: 'Author contributions',
      clinical_trial_number: 'NCT20260001',
    }
    adapter.mockImplementation(async (config) => {
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      if (config.method === 'post') return success(config, manuscript, 201)
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()
    await wrapper.get('[data-test="add-manuscript"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    await wrapper.get('[data-test="owner-author"]').setValue('a1')
    await wrapper.get('[data-test="title"]').setValue('New manuscript')
    await wrapper.get('[data-test="abstract"]').setValue('A complete abstract')
    await wrapper.get('[data-test="keywords"]').setValue('ai, methods')
    await wrapper.get('[data-test="article-type"]').setValue('research')
    const languageSelect = wrapper.get('[data-test="language"]')
    expect(languageSelect.element.tagName).toBe('SELECT')
    expect(languageSelect.findAll('option').map((option) => [option.attributes('value'), option.text()])).toEqual([
      ['en', '英语'],
      ['zh', '中文'],
    ])
    await languageSelect.setValue('zh')
    await wrapper.get('[data-test="funding-number"]').setValue(extendedMetadata.funding_number)
    await wrapper.get('[data-test="funding-name"]').setValue(extendedMetadata.funding_name)
    await wrapper.get('[data-test="clinical-trial-number"]').setValue(extendedMetadata.clinical_trial_number)
    await wrapper.get('[data-test="create-step-next"]').trigger('click')
    expect(wrapper.find('[data-test="create-step-declarations"]').exists()).toBe(true)
    for (const [field, value] of Object.entries({
      publication_statement: extendedMetadata.publication_statement,
      acknowledgements: extendedMetadata.acknowledgements,
      author_contributions: extendedMetadata.author_contributions,
    })) {
      await wrapper.get(`[data-test="${field.replace(/_/g, '-')}"]`).setValue(value)
    }
    await wrapper.get('[data-test="create-step-next"]').trigger('click')
    expect(wrapper.find('[data-test="create-step-authors"]').exists()).toBe(true)
    await wrapper.get('[data-test="authorship-confirm"]').setValue(true)
    await wrapper.get('[data-test="create-authorship-form"]').trigger('submit')
    await flushPromises()

    const createCall = adapter.mock.calls.find(([config]) => config.method === 'post')
    expect(createCall?.[0].url).toBe('/manuscripts')
    const payload = JSON.parse(String(createCall?.[0].data))
    expect(payload).toMatchObject({
      owner_author_id: 'a1', title: 'New manuscript', abstract: 'A complete abstract',
      keywords: ['ai', 'methods'], article_type: 'research', language: 'zh',
      ...extendedMetadata,
    })
    expect(payload.authors).toEqual([{ author_id: 'a1', position: 1, is_corresponding: true }])
    expect(JSON.stringify(payload)).not.toContain('display_name')
    expect(JSON.stringify(payload)).not.toContain('private-owner-orcid')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)

    const toast = document.body.querySelector<HTMLElement>('.el-message--success')
    expect(toast?.textContent).toContain('保存成功')
    expect(toast?.getAttribute('role')).toBe('alert')
    await vi.advanceTimersByTimeAsync(999)
    expect(toast?.style.display).not.toBe('none')
    await vi.advanceTimersByTimeAsync(1)
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()
    expect(document.body.querySelector('.el-message--success')).toBeNull()
  })

  it('shows all fields in separate creation steps instead of one clipped long form', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/authors') return success(config, { ...emptyPage, items: [owner], total: 1 })
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()
    await wrapper.get('[data-test="add-manuscript"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="create-step-basic"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="create-step-declarations"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="create-step-authors"]').exists()).toBe(false)
    await wrapper.get('[data-test="create-step-next"]').trigger('click')
    expect(wrapper.find('[data-test="create-step-declarations"]').exists()).toBe(true)
    await wrapper.get('[data-test="create-step-next"]').trigger('click')
    expect(wrapper.find('[data-test="create-step-authors"]').exists()).toBe(true)
    await wrapper.get('[data-test="create-step-prev"]').trigger('click')
    expect(wrapper.find('[data-test="create-step-declarations"]').exists()).toBe(true)
  })

  it('does not show an empty state when manuscript loading fails', async () => {
    adapter.mockRejectedValue(new Error('offline'))
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.text()).toContain('无法加载稿件')
    expect(wrapper.text()).not.toContain('未找到稿件')
  })

  it('finds and resumes an archive import after leaving and reopening the manuscript list', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/manuscript-imports' && config.method === 'get') {
        return success(config, {
          ...emptyPage,
          items: [{ ...activeImportJob, status: 'AWAITING_REVIEW', current_step: 'REVIEW_REQUIRED', progress: 100 }],
          total: 1,
        })
      }
      return success(config, emptyPage)
    })
    const linkStubs = {
      ...stubs,
      RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' },
    }
    const firstVisit = mount(ManuscriptListView, { global: { stubs: linkStubs } })
    await flushPromises()
    firstVisit.unmount()

    const reopened = mount(ManuscriptListView, { global: { stubs: linkStubs } })
    await flushPromises()

    expect(reopened.text()).toContain('待处理导入任务')
    expect(reopened.text()).toContain('submission.zip')
    expect(reopened.text()).toContain('待复核')
    const resume = reopened.get('[data-test="resume-import-job"]')
    expect(resume.attributes('href')).toBe('/manuscripts/imports/job-active')
    const listCalls = adapter.mock.calls.filter(([config]) => (
      config.url === '/manuscript-imports' && config.method === 'get'
    ))
    expect(listCalls).toHaveLength(2)
    expect(listCalls[1][0].params).toMatchObject({ active_only: true })
  })

  it('refreshes executing imports every five seconds and stops after unmount', async () => {
    vi.useFakeTimers()
    adapter.mockImplementation(async (config) => {
      if (config.url === '/manuscript-imports' && config.method === 'get') {
        return success(config, { ...emptyPage, items: [activeImportJob], total: 1 })
      }
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()
    const requestCount = () => adapter.mock.calls.filter(([config]) => (
      config.url === '/manuscript-imports' && config.method === 'get'
    )).length
    expect(requestCount()).toBe(1)
    expect(wrapper.get('[data-test="import-job-progress"]').attributes('value')).toBe('40')

    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(requestCount()).toBe(2)

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10000)
    expect(requestCount()).toBe(2)
  })

  it('hard-deletes a manuscript only after explicit confirmation', async () => {
    let deleted = false
    adapter.mockImplementation(async (config) => {
      if (config.url === '/manuscripts/m1' && config.method === 'delete') {
        deleted = true
        return success(config, null, 204)
      }
      if (config.url === '/manuscripts') {
        return success(config, deleted ? emptyPage : { ...emptyPage, items: [manuscript], total: 1 })
      }
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()

    await wrapper.get('[data-test="delete-m1"]').trigger('click')
    expect(wrapper.text()).toContain('Visible manuscript')
    expect(wrapper.text()).toContain('MS-1')
    expect(wrapper.text()).toContain('不可恢复')
    expect(wrapper.text()).toContain('磁盘文件保留')
    const confirm = wrapper.get('[data-test="confirm-delete-m1"]')
    expect(confirm.attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="manuscript-delete-confirm"]').setValue(true)
    await wrapper.get('[data-test="confirm-delete-m1"]').trigger('click')
    await flushPromises()

    const request = adapter.mock.calls.find(([config]) => config.method === 'delete')
    expect(request?.[0].url).toBe('/manuscripts/m1')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('未找到稿件')
  })

  it('keeps the delete dialog and manuscript when hard deletion fails', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.method === 'delete') throw new Error('database unavailable')
      if (config.url === '/manuscripts') return success(config, { ...emptyPage, items: [manuscript], total: 1 })
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()
    await wrapper.get('[data-test="delete-m1"]').trigger('click')
    await wrapper.get('[data-test="manuscript-delete-confirm"]').setValue(true)
    await wrapper.get('[data-test="confirm-delete-m1"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('无法删除稿件')
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Visible manuscript')
  })

  it('returns to the previous page after deleting the only item on a later page', async () => {
    let deleted = false
    adapter.mockImplementation(async (config) => {
      if (config.method === 'delete') {
        deleted = true
        return success(config, null, 204)
      }
      if (config.url === '/manuscripts') {
        const page = config.params?.page ?? 1
        if (deleted) return success(config, { ...emptyPage, page: 1, total: 20 })
        return success(config, {
          ...emptyPage,
          items: [{ ...manuscript, id: page === 1 ? 'm1' : 'm2', title: `Page ${page}` }],
          page,
          total: 21,
        })
      }
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()
    await wrapper.get('[data-test="next-manuscripts"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-test="delete-m2"]').trigger('click')
    await wrapper.get('[data-test="manuscript-delete-confirm"]').setValue(true)
    await wrapper.get('[data-test="confirm-delete-m2"]').trigger('click')
    await flushPromises()

    const listRequests = adapter.mock.calls.filter(([config]) => config.url === '/manuscripts')
    expect(listRequests.at(-1)?.[0].params).toMatchObject({ page: 1 })
  })

  it('hides hard deletion from users without manuscript management roles', async () => {
    useAuthStore().setSession({ ...operator, roles: [] }, 'csrf')
    adapter.mockImplementation(async (config) => {
      if (config.url === '/manuscripts') return success(config, { ...emptyPage, items: [manuscript], total: 1 })
      return success(config, emptyPage)
    })
    const wrapper = mount(ManuscriptListView, { global: { stubs } })
    await flushPromises()

    expect(wrapper.find('[data-test="delete-m1"]').exists()).toBe(false)
  })
})
