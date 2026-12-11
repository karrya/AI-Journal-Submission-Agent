import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ElMessageBox } from 'element-plus'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../../api/client'
import { expectSaveSuccessToast } from '../../test/toast'
import { useAuthStore, type User } from '../../stores/auth'
import AuthorListView from './AuthorListView.vue'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

const admin: User = {
  id: 'u1', username: 'admin', display_name: 'Admin', roles: ['system_admin'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const author = {
  id: 'a1', display_name: 'Listed Author', alternate_names: [], status: 'active',
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
}
const emptyPage = { items: [], page: 1, page_size: 20, total: 0 }
const stubs = { RouterLink: { template: '<a><slot /></a>' }, teleport: true, transition: false }

async function fillCreateForm(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-test="display-name"]').setValue('New Author')
  await wrapper.get('[data-test="english-display-name"]').setValue('New Author')
  await wrapper.get('[data-test="family-name"]').setValue('New')
  await wrapper.get('[data-test="given-name"]').setValue('Author')
  await wrapper.get('[data-test="primary-email"]').setValue(['new', 'example.org'].join('@'))
  await wrapper.get('[data-test="registration-password"]').setValue('Synthetic-Passphrase-123!')
  await wrapper.get('[data-test="identity-confirm"]').setValue(true)
  await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
}

describe('AuthorListView', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useAuthStore().setSession(admin, 'csrf')
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
  })

  function mountList() {
    return mount(AuthorListView, { global: { stubs } })
  }

  it('uses server pagination, search, and allowlisted author sorting', async () => {
    adapter.mockImplementation(async (config) => success(config, {
      items: [author], page: 1, page_size: 20, total: 42,
    }))
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('Listed Author')
    expect(wrapper.get('h1').text()).toBe('作者信息')
    expect(wrapper.find('[data-test="institutions-tab"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('添加单位')
    expect(adapter.mock.calls[0][0].params).toMatchObject({
      page: 1, page_size: 20, sort: 'display_name', order: 'asc',
    })

    await wrapper.get('[data-test="author-name-filter"]').setValue('Listed')
    await wrapper.get('[data-test="author-name-filter"]').trigger('change')
    await flushPromises()
    expect(adapter.mock.calls.at(-1)?.[0].params).toMatchObject({ name: 'Listed', page: 1 })
    await wrapper.get('[data-test="next-authors"]').trigger('click')
    await flushPromises()
    expect(adapter.mock.calls.at(-1)?.[0].params).toMatchObject({ page: 2 })
    await wrapper.get('[data-test="author-sort"]').setValue('created_at')
    await flushPromises()
    expect(adapter.mock.calls.at(-1)?.[0].params).toMatchObject({ page: 1, sort: 'created_at' })
  })

  it('creates once through the aggregate profile endpoint', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.method === 'post') return success(config, author)
      return success(config, emptyPage)
    })
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('[data-test="add-author"]').trigger('click')
    await fillCreateForm(wrapper)
    await wrapper.get('[data-test="author-create-form"]').trigger('submit')
    await flushPromises()

    const creates = adapter.mock.calls.filter(([config]) => config.method === 'post')
    expect(creates).toHaveLength(1)
    expect(creates[0][0].url).toBe('/author-profiles')
    expect(JSON.parse(String(creates[0][0].data))).toMatchObject({
      primary_email: ['new', 'example.org'].join('@'),
      registration_password: 'Synthetic-Passphrase-123!',
    })
    expectSaveSuccessToast()
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('keeps the form and its values when aggregate creation fails', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.method === 'post') throw new Error('synthetic save failure')
      return success(config, emptyPage)
    })
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('[data-test="add-author"]').trigger('click')
    await fillCreateForm(wrapper)
    await wrapper.get('[data-test="author-create-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('无法创建作者')
    expect(
      (wrapper.get('[data-test="display-name"]').element as HTMLInputElement).value,
    ).toBe('New Author')
    expect(adapter.mock.calls.filter(([config]) => config.method === 'post')).toHaveLength(1)
  })

  it('routes the form cancel button through the dirty-close guard', async () => {
    const confirm = vi.spyOn(ElMessageBox, 'confirm').mockRejectedValue('cancel')
    adapter.mockImplementation(async (config) => success(config, emptyPage))
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('[data-test="add-author"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Unsaved Author')
    await wrapper.get('[data-test="author-create-form"] button[type="button"]').trigger('click')
    await flushPromises()

    expect(confirm).toHaveBeenCalledWith(
      '关闭后将丢失未保存的修改。',
      '放弃未保存的修改？',
      expect.objectContaining({ confirmButtonText: '放弃修改' }),
    )
    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    confirm.mockRestore()
  })

  it('requires separate confirmation before soft-deleting an author', async () => {
    adapter.mockImplementation(async (config) => success(config,
      config.method === 'delete' ? null : { ...emptyPage, items: [author], total: 1 },
    ))
    const wrapper = mountList()
    await flushPromises()
    await wrapper.get('[data-test="delete-author-a1"]').trigger('click')
    await wrapper.get('[data-test="confirm-delete-author-a1"]').trigger('click')
    expect(adapter.mock.calls.some(([config]) => config.method === 'delete')).toBe(false)

    await wrapper.get('[data-test="author-delete-confirm"]').setValue(true)
    await wrapper.get('[data-test="confirm-delete-author-a1"]').trigger('click')
    await flushPromises()
    expect(adapter.mock.calls.some(([config]) => config.method === 'delete' && config.url === '/authors/a1')).toBe(true)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  })

  it('does not show an empty state when author loading fails', async () => {
    adapter.mockImplementation(async () => { throw new Error('offline') })
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('无法加载作者')
    expect(wrapper.text()).not.toContain('未找到作者')
  })
})
