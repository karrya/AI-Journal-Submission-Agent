import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useAuthStore, type User } from './stores/auth'
import App from './App.vue'

const user: User = {
  id: 'u1', username: 'user', display_name: 'User', roles: ['submission_operator'],
  status: 'active', must_change_password: false, last_login_at: null,
}
const global = {
  plugins: [createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })],
  stubs: {
    RouterLink: { template: '<a><slot /></a>' },
    RouterView: true,
    ElContainer: { template: '<div><slot /></div>' },
    ElHeader: { template: '<header><slot /></header>' },
    ElMain: { template: '<main><slot /></main>' },
    ElButton: { template: '<button><slot /></button>' },
  },
}

describe('App navigation', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('links business users to manuscripts but not audit logs', () => {
    useAuthStore().setSession(user, 'csrf')
    const wrapper = mount(App, { global })

    const logo = wrapper.get('[data-test="app-logo"]')
    expect(logo.attributes('aria-label')).toBe('学术投稿助手标志')
    expect(wrapper.text()).toContain('稿件')
    expect(wrapper.text()).not.toContain('审计日志')
  })

  it('links auditors to the read-only audit workflow', () => {
    useAuthStore().setSession({ ...user, roles: ['auditor'] }, 'csrf')
    const wrapper = mount(App, { global })

    expect(wrapper.text()).toContain('审计日志')
  })

  it('orders the primary navigation for system administrators', () => {
    useAuthStore().setSession({ ...user, roles: ['system_admin'] }, 'csrf')
    const wrapper = mount(App, { global })

    const labels = wrapper.findAll('.app-nav-link')
      .map((link) => link.text())
      .filter((label) => label !== '审计日志')
    expect(labels).toEqual([
      '工作台', '作者信息', '作者授权', '期刊管理', '注册任务', '稿件管理', '用户管理',
    ])
  })

  it('shows user management only to system administrators', () => {
    useAuthStore().setSession({ ...user, roles: ['system_admin'] }, 'csrf')
    const adminWrapper = mount(App, { global })
    expect(adminWrapper.text()).toContain('用户管理')

    useAuthStore().setSession({ ...user, roles: ['submission_operator'] }, 'csrf')
    const operatorWrapper = mount(App, { global })
    expect(operatorWrapper.text()).not.toContain('用户管理')
  })
})
