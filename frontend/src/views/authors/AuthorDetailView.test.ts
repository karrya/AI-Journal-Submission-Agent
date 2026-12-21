import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../../api/client'
import type { PermissionCode } from '../../api/authors'
import { expectSaveSuccessToast } from '../../test/toast'
import { useAuthStore, type User } from '../../stores/auth'
import AuthorDetailView from './AuthorDetailView.vue'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

const baseUser: User = {
  id: 'u1', username: 'operator', display_name: 'Operator', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const primaryEmail = ['author', 'example.org'].join('@')
const fullPermissions: PermissionCode[] = ['author:profile:read', 'author:profile:update', 'author:email:read']
const stubs = { RouterLink: { template: '<a><slot /></a>' }, teleport: true, transition: false }

function author(id: string, displayName: string) {
  return {
    id, display_name: displayName, alternate_names: [], status: 'active',
    created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  }
}

function profile(id: string, displayName: string) {
  return {
    ...author(id, displayName),
    english_display_name: 'San Zhang',
    given_name: 'Zhang',
    family_name: 'San',
    affiliation_zh: '中文单位',
    affiliation_en: 'English affiliation',
    biography_zh: '中文简介',
    biography_en: 'English biography',
    birth_date: '1978-04',
    gender: 'female',
    ethnicity_zh: '汉',
    ethnicity_en: 'Han',
    native_place_zh: '河南新乡',
    native_place_en: 'Xinxiang, Henan',
    degree_zh: '硕士',
    degree_en: "Master's degree",
    professional_title_zh: '副教授',
    professional_title_en: 'Associate Professor',
    research_areas_zh: ['体育教育', '体育养生'],
    research_areas_en: ['Physical education', 'Health preservation'],
    primary_email: primaryEmail,
    email_verification_status: 'verified',
    email_authorization_status: 'authorized',
    registration_password_set: true,
  }
}

async function confirmAndSubmit(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-test="identity-confirm"]').setValue(true)
  await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
  await wrapper.get('[data-test="author-edit-form"]').trigger('submit')
}

describe('AuthorDetailView', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useAuthStore().setSession(baseUser, 'csrf')
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
  })

  afterEach(() => vi.restoreAllMocks())

  it('loads and displays the aggregate profile without independent resource panels', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1') return success(config, profile('a1', 'Profile Author'))
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()

    expect(adapter.mock.calls.map(([config]) => config.url)).toEqual(['/author-profiles/a1'])
    expect(wrapper.text()).toContain('Profile Author')
    expect(wrapper.text()).toContain('中文单位')
    expect(wrapper.text()).toContain('English affiliation')
    expect(wrapper.text()).toContain('中文简介')
    expect(wrapper.text()).toContain('English biography')
    expect(wrapper.text()).toContain('1978-04')
    expect(wrapper.text()).toContain('女')
    expect(wrapper.text()).toContain('河南新乡')
    expect(wrapper.text()).toContain("Master's degree")
    expect(wrapper.text()).toContain('Associate Professor')
    expect(wrapper.text()).toContain('体育教育；体育养生')
    expect(wrapper.text()).toContain('Physical education；Health preservation')
    expect(wrapper.text()).toContain(primaryEmail)
    expect(wrapper.text()).toContain('已设置')
    expect(wrapper.find('[data-test="add-affiliation"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('注册密码管理')
  })

  it('falls back to a read-only basic profile without email permission', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/authors/a1') return success(config, author('a1', 'Basic Author'))
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs },
      props: { authorId: 'a1', permissions: ['author:profile:read', 'author:profile:update'] },
    })
    await flushPromises()

    expect(adapter.mock.calls.map(([config]) => config.url)).toEqual(['/authors/a1'])
    expect(wrapper.text()).toContain('Basic Author')
    expect(wrapper.text()).toContain('缺少邮箱读取权限，不能编辑完整作者信息')
    expect(wrapper.text()).not.toContain(primaryEmail)
    expect(wrapper.find('[data-test="edit-author"]').exists()).toBe(false)
    expect(adapter.mock.calls.some(([config]) => config.method === 'put')).toBe(false)
  })

  it('updates once through the aggregate endpoint', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1' && config.method === 'get') {
        return success(config, profile('a1', 'Original Name'))
      }
      if (config.url === '/author-profiles/a1' && config.method === 'put') {
        return success(config, profile('a1', 'Confirmed Name'))
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()
    await wrapper.get('[data-test="edit-author"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Confirmed Name')
    await confirmAndSubmit(wrapper)
    await flushPromises()

    const updates = adapter.mock.calls.filter(([config]) => config.method === 'put')
    expect(updates).toHaveLength(1)
    expect(updates[0][0].url).toBe('/author-profiles/a1')
    expect(JSON.parse(String(updates[0][0].data))).toMatchObject({
      display_name: 'Confirmed Name', confirm_identity_change: true,
    })
    expect(JSON.parse(String(updates[0][0].data))).not.toHaveProperty('registration_password')
    expect(wrapper.text()).toContain('Confirmed Name')
    expectSaveSuccessToast()
  })

  it('keeps edit values when aggregate update fails', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1' && config.method === 'get') {
        return success(config, profile('a1', 'Original Name'))
      }
      if (config.url === '/author-profiles/a1' && config.method === 'put') {
        throw new Error('synthetic update failure')
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()
    await wrapper.get('[data-test="edit-author"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Unsaved Change')
    await confirmAndSubmit(wrapper)
    await flushPromises()

    expect(wrapper.find('[role="dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('无法更新作者')
    expect(
      (wrapper.get('[data-test="display-name"]').element as HTMLInputElement).value,
    ).toBe('Unsaved Change')
  })

  it('preserves a custom English display name across edits and failed-save remounts', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1' && config.method === 'get') {
        return success(config, {
          ...profile('a1', 'Original Name'),
          english_display_name: 'Custom Byline',
        })
      }
      if (config.url === '/author-profiles/a1' && config.method === 'put') {
        throw new Error('synthetic update failure')
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()
    await wrapper.get('[data-test="edit-author"]').trigger('click')
    await wrapper.get('[data-test="given-name"]').setValue('Changed')
    expect(
      (wrapper.get('[data-test="english-display-name"]').element as HTMLInputElement).value,
    ).toBe('Custom Byline')
    await confirmAndSubmit(wrapper)
    await flushPromises()
    expect(
      (wrapper.get('[data-test="english-display-name"]').element as HTMLInputElement).value,
    ).toBe('Custom Byline')
  })

  it('does not apply a stale aggregate response after navigation', async () => {
    let finishFirst!: (response: AxiosResponse) => void
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1') {
        return new Promise<AxiosResponse>((resolve) => { finishFirst = resolve })
      }
      if (config.url === '/author-profiles/a2') return success(config, profile('a2', 'Author B'))
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await wrapper.setProps({ authorId: 'a2' })
    await flushPromises()
    const firstConfig = adapter.mock.calls.find(([config]) => config.url === '/author-profiles/a1')?.[0]
    finishFirst(success(firstConfig!, profile('a1', 'Stale Author A')))
    await flushPromises()

    expect(wrapper.text()).toContain('Author B')
    expect(wrapper.text()).not.toContain('Stale Author A')
  })

  it('does not apply an in-flight aggregate save after navigation', async () => {
    let finishSave!: (response: AxiosResponse) => void
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1' && config.method === 'get') {
        return success(config, profile('a1', 'Author A'))
      }
      if (config.url === '/author-profiles/a2' && config.method === 'get') {
        return success(config, profile('a2', 'Author B'))
      }
      if (config.url === '/author-profiles/a1' && config.method === 'put') {
        return new Promise<AxiosResponse>((resolve) => { finishSave = resolve })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()
    await wrapper.get('[data-test="edit-author"]').trigger('click')
    await wrapper.get('[data-test="display-name"]').setValue('Stale Author A')
    await confirmAndSubmit(wrapper)
    await vi.waitFor(() => expect(adapter.mock.calls.some(([config]) => config.method === 'put')).toBe(true))

    await wrapper.setProps({ authorId: 'a2' })
    await flushPromises()
    const saveConfig = adapter.mock.calls.find(([config]) => config.method === 'put')?.[0]
    finishSave(success(saveConfig!, profile('a1', 'Stale Author A')))
    await flushPromises()

    expect(wrapper.text()).toContain('Author B')
    expect(wrapper.text()).not.toContain('Stale Author A')
  })

  it('shows a safe error when aggregate loading fails', async () => {
    adapter.mockImplementation(async () => { throw new Error('offline') })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('无法加载该作者')
    expect(wrapper.find('[data-test="edit-author"]').exists()).toBe(false)
  })
})


describe('AuthorDetailView contact address section', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    const pinia = createPinia()
    setActivePinia(pinia)
    useAuthStore().setSession(baseUser, 'csrf')
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
  })

  it('always shows the contact address section and indicates when it is empty', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1') return success(config, profile('a1', 'Profile Author'))
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="contact-address-section"]').text()).toContain('投稿联系地址')
    expect(wrapper.get('[data-test="contact-address-empty"]').text()).toContain('尚未填写投稿联系地址')
  })

  it('shows saved contact address fields', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/author-profiles/a1') {
        return success(config, {
          ...profile('a1', 'Profile Author'),
          address_line1: 'Synthetic Street 1',
          city: 'Synthetic City',
          region: 'Henan',
          postal_code: '000000',
          country_code: 'CN',
        })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mount(AuthorDetailView, {
      global: { stubs }, props: { authorId: 'a1', permissions: fullPermissions },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="detail-address-line1"]').text()).toBe('Synthetic Street 1')
    expect(wrapper.text()).toContain('Synthetic City')
    expect(wrapper.find('[data-test="contact-address-empty"]').exists()).toBe(false)
  })
})
