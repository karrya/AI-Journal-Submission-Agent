import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { createPinia, setActivePinia } from 'pinia'
import { api } from '../../api/client'
import { useAuthStore, type User } from '../../stores/auth'
import RegistrationView from './RegistrationView.vue'

const now = '2026-11-22T00:00:00Z'
const operator: User = {
  id: 'operator-1', username: 'operator', display_name: 'Operator', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const publisher = {
  id: 'support-1', publisher_id: 'p1', publisher_code: 'WILEY', display_name: 'Wiley',
  support_status: 'SUPPORTED', support_level: 'V0_1', official_domains: null,
  notes: null, created_at: now, updated_at: now,
}
const grant = {
  id: 'grant-1', author_id: 'a1', user_id: operator.id, permissions: ['account:register'],
  valid_from: now, valid_to: '2099-01-01T00:00:00Z', evidence_ref: null,
  notes: null, revoked_at: null, reviewed_by: null, reviewed_at: null,
  created_at: now, updated_at: now, validity_status: 'active',
}
const email = {
  id: 'email-1', author_id: 'a1', email: 'author@example.com', normalized_email: 'author@example.com',
  purpose: 'registration', is_primary: true, verification_status: 'verified',
  authorization_status: 'authorized', created_at: now, updated_at: now,
}

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

describe('Registration without selecting a platform', () => {
  it('creates a manual review task after selecting only journal and author', async () => {
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    const createdTask = {
      id: 'task-1', author_id: 'a1', publisher_id: 'p1', journal_id: 'j1',
      platform_code: 'UNKNOWN', task_status: 'PENDING', current_step: null,
      retryable: false, created_at: now,
    }
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/registration/publishers') return success(config, { items: [publisher] })
      if (config.url === '/registration/publishers/p1/journals') return success(config, { items: [{ id: 'j1', publisher_id: 'p1', name: 'APEC', issn: null, eissn: null, website_url: null }] })
      if (config.method === 'get' && config.url === '/journals/j1/submission-portals') return success(config, { items: [] })
      if (config.method === 'post' && config.url === '/registration/tasks') return success(config, createdTask, 202)
      if (config.url === '/registration/tasks') return success(config, { items: [], page: 1, page_size: 20, total: 0 })
      if (config.url === '/author-authorizations/options') return success(config, { authors: [{ id: 'a1', display_name: 'Author One' }], users: [] })
      if (config.url === '/author-authorizations') return success(config, { items: [grant], page: 1, page_size: 20, total: 1 })
      if (config.url === '/authors/a1/emails') return success(config, { items: [email], page: 1, page_size: 20, total: 1 })
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const wrapper = mount(RegistrationView, {
      attachTo: document.body,
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    await wrapper.get('[data-test="open-create-registration"]').trigger('click')
    await wrapper.get('[data-test="registration-author"]').setValue('a1')
    await flushPromises()
    const grantRequest = adapter.mock.calls.filter(([config]) => config.url === '/author-authorizations').at(-1)
    expect(grantRequest?.[0].params).toMatchObject({ permission: 'account:register', validity_status: 'active' })
    expect(grantRequest?.[0].params.user_id).toBeUndefined()
    await wrapper.get('[data-test="registration-publisher"]').setValue('p1')
    await flushPromises()
    await wrapper.get('[data-test="registration-journal"]').setValue('j1')
    await flushPromises()

    expect((wrapper.get('[data-test="registration-platform"]').element as HTMLSelectElement).value).toBe('')
    await wrapper.get('[data-test="registration-email"]').setValue('email-1')
    expect(wrapper.get('[data-test="create-registration-task"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="confirm-registration-email"]').setValue(true)
    expect(wrapper.get('[data-test="create-registration-task"]').attributes('disabled')).toBeUndefined()
    await wrapper.get('[data-test="create-registration-task"]').trigger('click')
    await flushPromises()

    const createCall = adapter.mock.calls.find(([config]) => config.method === 'post' && config.url === '/registration/tasks')
    const payload = JSON.parse(String(createCall?.[0].data))
    expect(payload).not.toHaveProperty('platform_code')
    expect(payload).toMatchObject({
      author_id: 'a1', publisher_id: 'p1', journal_id: 'j1', authorization_id: 'grant-1',
      registration_email_id: 'email-1', confirm_registration_email: true,
    })
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
