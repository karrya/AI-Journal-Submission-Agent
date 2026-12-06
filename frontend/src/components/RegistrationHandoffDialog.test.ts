import { flushPromises, mount } from '@vue/test-utils'
import RegistrationHandoffDialog from './RegistrationHandoffDialog.vue'

const handoff = {
  task_id: 'task-1',
  reason: '需要完成验证码',
  manual_url: 'https://register.example/start',
  browser_handoff_id: 'handoff-1',
  current_step: 'HANDOFF_CAPTCHA',
  resumable: true,
}

describe('RegistrationHandoffDialog', () => {
  it('opens the official page and resumes the same task', async () => {
    vi.stubGlobal('open', vi.fn())
    const wrapper = mount(RegistrationHandoffDialog, {
      props: { handoff },
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()

    await wrapper.get('[data-test="open-manual-page"]').trigger('click')
    expect(window.open).toHaveBeenCalledWith(handoff.manual_url, '_blank', 'noopener,noreferrer')
    await wrapper.get('[data-test="resume-registration"]').trigger('click')
    expect(wrapper.emitted('resume')).toEqual([[handoff.task_id]])
  })

  it('requires evidence before confirming manual completion', async () => {
    const wrapper = mount(RegistrationHandoffDialog, {
      props: { handoff },
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()
    const confirm = wrapper.get('[data-test="confirm-manual-registration"]')
    expect(confirm.attributes('disabled')).toBeDefined()

    await wrapper.get('[data-test="manual-evidence"]').setValue('account-123')
    expect(confirm.attributes('disabled')).toBeUndefined()
    await confirm.trigger('click')

    expect(wrapper.emitted('confirmManual')).toEqual([
      [handoff.task_id, 'account-123'],
    ])
  })

  it('hides resume when no browser handoff exists', async () => {
    const wrapper = mount(RegistrationHandoffDialog, {
      props: {
        handoff: {
          ...handoff,
          browser_handoff_id: null,
          current_step: 'SUBMISSION_UNKNOWN',
          resumable: false,
        },
      },
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()

    expect(wrapper.find('[data-test="resume-registration"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="confirm-manual-registration"]').exists()).toBe(true)
  })

  it('shows a manual confirmation error without closing', async () => {
    const wrapper = mount(RegistrationHandoffDialog, {
      props: { handoff, error: '人工确认失败，请重试。' },
      global: { stubs: { teleport: true, transition: false } },
    })
    await flushPromises()

    expect(wrapper.get('[data-test="manual-confirm-error"]').text()).toContain(
      '人工确认失败',
    )
  })
})
