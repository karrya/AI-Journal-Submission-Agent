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
const handoffTask = {
  id: 'task-1', author_id: 'a1', publisher_id: 'p1', journal_id: 'j1', platform_code: 'EM',
  task_status: 'NEEDS_MANUAL_REVIEW', current_step: 'HANDOFF_CAPTCHA', retryable: false, created_at: now,
}
const captchaHandoff = {
  task_id: 'task-1', reason: '需要完成验证码', manual_url: 'https://register.example/start',
  browser_handoff_id: 'handoff-1', current_step: 'HANDOFF_CAPTCHA', resumable: true,
}

const formChangedHandoff = {
  ...captchaHandoff,
  reason: '页面结构已变化，请人工核对后继续',
  current_step: 'HANDOFF_FORM_CHANGED',
}

function success(config: InternalAxiosRequestConfig, data: unknown, status = 200): AxiosResponse {
  return { data, status, statusText: String(status), headers: {}, config }
}

describe('Registration handoff flow', () => {
  it('does not auto-open the modal for a challenge handoff', async () => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    const currentTask = {
      ...handoffTask,
    }
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/registration/publishers') return success(config, { items: [] })
      if (config.url === '/registration/tasks') {
        return success(config, { items: [currentTask], page: 1, page_size: 20, total: 1 })
      }
      if (config.url === '/registration/tasks/task-1/handoff') {
        return success(config, captchaHandoff)
      }
      if (config.url === '/author-authorizations/options') {
        return success(config, { authors: [], users: [] })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const wrapper = mount(RegistrationView, {
      attachTo: document.body,
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="open-handoff-task-1"]').exists()).toBe(true)

    await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)

    wrapper.unmount()
    vi.useRealTimers()
  })

  it('opens a form-change handoff only from the task row and resumes it', async () => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    let currentTask = { ...handoffTask, task_status: 'PENDING', current_step: 'PROCESSING' }
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/registration/publishers') return success(config, { items: [] })
      if (config.url === '/registration/tasks') {
        return success(config, { items: [currentTask], page: 1, page_size: 20, total: 1 })
      }
      if (config.url === '/registration/tasks/task-1/handoff') {
        return success(config, formChangedHandoff)
      }
      if (config.method === 'post' && config.url === '/registration/tasks/task-1/resume') {
        currentTask = { ...handoffTask, task_status: 'PENDING', current_step: 'RESUMING' }
        return success(config, currentTask)
      }
      if (config.url === '/author-authorizations/options') {
        return success(config, { authors: [], users: [] })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const wrapper = mount(RegistrationView, {
      attachTo: document.body,
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    currentTask = { ...handoffTask, current_step: 'HANDOFF_FORM_CHANGED' }
    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()

    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(false)
    await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
    await wrapper.get('[data-test="resume-registration"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(false)
    wrapper.unmount()
    vi.useRealTimers()
  })

  it('asks the backend to autofill a robots-blocked site in its own Chrome', async () => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    const robotsTask = {
      ...handoffTask,
      current_step: 'HANDOFF_ROBOTS',
    }
    const robotsHandoff = {
      ...captchaHandoff,
      current_step: 'HANDOFF_ROBOTS',
      resumable: false,
      reason: '目标站点禁止自动访问，请使用官方人工页面',
    }
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/registration/publishers') return success(config, { items: [] })
      if (config.url === '/registration/tasks') {
        return success(config, { items: [robotsTask], page: 1, page_size: 20, total: 1 })
      }
      if (config.url === '/registration/tasks/task-1/handoff') {
        return success(config, robotsHandoff)
      }
      if (
        config.method === 'post'
        && config.url === '/registration/tasks/task-1/manual-browser'
      ) {
        return success(config, { status: 'CDP_STARTED' }, 202)
      }
      if (config.url === '/author-authorizations/options') {
        return success(config, { authors: [], users: [] })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const open = vi.fn()
    vi.stubGlobal('open', open)
    const wrapper = mount(RegistrationView, {
      attachTo: document.body,
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-test="open-manual-page"]').trigger('click')
    await flushPromises()

    expect(adapter.mock.calls.some(([config]) => (
      config.method === 'post'
      && config.url === '/registration/tasks/task-1/manual-browser'
      && (config.params as { mode?: string } | undefined)?.mode === 'cdp'
    ))).toBe(true)
    expect(open).not.toHaveBeenCalled()
    wrapper.unmount()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('opens manual review for a submission-unknown task without a browser handoff', async () => {
    vi.useFakeTimers()
    setActivePinia(createPinia())
    useAuthStore().setSession(operator, 'csrf')
    const unknownTask = {
      ...handoffTask,
      task_status: 'SUBMISSION_UNKNOWN',
      current_step: 'SUBMISSION_UNKNOWN',
    }
    const unknownHandoff = {
      ...captchaHandoff,
      browser_handoff_id: null,
      current_step: 'SUBMISSION_UNKNOWN',
      resumable: false,
      reason: '提交结果未知，请核查平台实际状态',
    }
    const adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/registration/publishers') return success(config, { items: [] })
      if (config.url === '/registration/tasks') {
        return success(config, { items: [unknownTask], page: 1, page_size: 20, total: 1 })
      }
      if (config.url === '/registration/tasks/task-1/handoff') {
        return success(config, unknownHandoff)
      }
      if (config.url === '/author-authorizations/options') {
        return success(config, { authors: [], users: [] })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
    const wrapper = mount(RegistrationView, {
      attachTo: document.body,
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    await wrapper.get('[data-test="open-handoff-task-1"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="resume-registration"]').exists()).toBe(false)
    await wrapper.get('[data-test="manual-evidence"]').setValue('account-unknown-1')
    expect(
      wrapper.get('[data-test="confirm-manual-registration"]').attributes('disabled'),
    ).toBeUndefined()

    await vi.advanceTimersByTimeAsync(2000)
    await flushPromises()
    expect(wrapper.find('[data-test="registration-handoff-dialog"]').exists()).toBe(true)
    expect(
      (wrapper.get('[data-test="manual-evidence"]').element as HTMLInputElement).value,
    ).toBe('account-unknown-1')

    wrapper.unmount()
    vi.useRealTimers()
  })
})
