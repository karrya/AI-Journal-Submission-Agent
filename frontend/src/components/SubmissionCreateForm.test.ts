import { flushPromises, mount } from '@vue/test-utils'
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from '../api/client'
import type { JournalOption } from '../api/identification'
import SubmissionCreateForm from './SubmissionCreateForm.vue'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: 'OK', headers: {}, config }
}

const journals: JournalOption[] = [
  { id: 'journal-1', publisher_id: 'publisher-1', name: 'Journal A', issn: null, eissn: null, website_url: null },
  { id: 'journal-2', publisher_id: 'publisher-2', name: 'Journal B', issn: null, eissn: null, website_url: null },
]

function portal(id: string, journalId: string) {
  return {
    id,
    journal_id: journalId,
    original_url: 'https://journal.example/submit',
    final_url: 'https://journal.example/submit',
    redirect_chain: [],
    verification_status: 'VERIFIED',
    access_status: 'ACCESSIBLE',
    platform_code: 'editorial_manager',
    adapter_code: null,
    adapter_name: null,
    adapter_version: null,
    adapter_support_status: null,
    adapter_allowed_domains: null,
    adapter_last_verified_at: null,
    support_status: 'MANUAL_ONLY',
    confidence: 1,
    evidence_summary: [],
  }
}

describe('SubmissionCreateForm', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    adapter = vi.fn<AxiosAdapter>(async (config) => {
      if (config.url === '/journals/journal-1/submission-portals') {
        return success(config, { items: [portal('portal-1', 'journal-1')] })
      }
      if (config.url === '/journals/journal-2/submission-portals') {
        return success(config, { items: [portal('portal-2', 'journal-2')] })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    api.defaults.adapter = adapter
  })

  function mountForm() {
    return mount(SubmissionCreateForm, {
      props: { authorId: 'author-1', journals, submitting: false },
    })
  }

  it('reloads portals after journal changes and submits only the create contract', async () => {
    const wrapper = mountForm()
    const journal = wrapper.get('[data-test="submission-journal"]')

    await journal.setValue('journal-1')
    await flushPromises()
    expect(wrapper.get('[data-test="submission-portal"]').text()).toContain('editorial_manager')
    await wrapper.get('[data-test="submission-portal"]').setValue('portal-1')
    await wrapper.get('[data-test="submission-notes"]').setValue('First target')
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submit')?.[0]?.[0]).toEqual({
      author_id: 'author-1', journal_id: 'journal-1', portal_id: 'portal-1', notes: 'First target',
    })
    expect(wrapper.emitted('submit')?.[0]?.[0]).not.toHaveProperty('publisher_id')

    await journal.setValue('journal-2')
    await flushPromises()
    expect(adapter.mock.calls.map(([config]) => config.url)).toEqual([
      '/journals/journal-1/submission-portals',
      '/journals/journal-2/submission-portals',
    ])
    expect((wrapper.get('[data-test="submission-portal"]').element as HTMLSelectElement).value).toBe('')
    expect(wrapper.find('option[value="portal-1"]').exists()).toBe(false)
    expect(wrapper.find('option[value="portal-2"]').exists()).toBe(true)
  })

  it('disables and rejects submission when the selected journal has no portals', async () => {
    adapter.mockImplementation(async (config) => success(config, { items: [] }))
    const wrapper = mountForm()

    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()
    await wrapper.get('form').trigger('submit')

    expect(wrapper.get('[data-test="create-submission-submit"]').attributes('disabled')).toBeDefined()
    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.text()).toContain('该期刊暂无可用投稿入口')
  })

  it('does not let a stale portal response replace the current journal options', async () => {
    let resolveFirst: ((response: AxiosResponse) => void) | undefined
    adapter.mockImplementation((config) => {
      if (config.url === '/journals/journal-1/submission-portals') {
        return new Promise<AxiosResponse>((resolve) => { resolveFirst = resolve })
      }
      return Promise.resolve(success(config, { items: [portal('portal-2', 'journal-2')] }))
    })
    const wrapper = mountForm()
    const journal = wrapper.get('[data-test="submission-journal"]')

    await journal.setValue('journal-1')
    await journal.setValue('journal-2')
    await flushPromises()
    resolveFirst?.(success({} as InternalAxiosRequestConfig, { items: [portal('portal-1', 'journal-1')] }))
    await flushPromises()

    expect(wrapper.find('option[value="portal-1"]').exists()).toBe(false)
    expect(wrapper.find('option[value="portal-2"]').exists()).toBe(true)
  })

  it('deduplicates portals pointing to the same URL and prefers the verified one', async () => {
    adapter.mockImplementation(async (config) => {
      if (config.url === '/journals/journal-1/submission-portals') {
        return success(config, {
          items: [
            { ...portal('portal-legacy', 'journal-1'), platform_code: 'UNKNOWN', verification_status: 'UNVERIFIED', access_status: 'MANUAL_REVIEW' },
            portal('portal-verified', 'journal-1'),
          ],
        })
      }
      throw new Error(`Unexpected request: ${config.method} ${config.url}`)
    })
    const wrapper = mountForm()
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()

    expect(wrapper.find('option[value="portal-verified"]').exists()).toBe(true)
    expect(wrapper.find('option[value="portal-legacy"]').exists()).toBe(false)
  })

  it('prefers a supported duplicate over a verified manual-only record', async () => {
    adapter.mockImplementation(async (config) => success(config, {
      items: [
        portal('portal-verified-manual', 'journal-1'),
        {
          ...portal('portal-supported', 'journal-1'),
          verification_status: 'UNVERIFIED',
          support_status: 'SUPPORTED',
          adapter_support_status: 'SUPPORTED',
        },
      ],
    }))
    const wrapper = mountForm()
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()

    expect(wrapper.find('option[value="portal-supported"]').exists()).toBe(true)
    expect(wrapper.find('option[value="portal-verified-manual"]').exists()).toBe(false)
  })

  it('keeps submission paths with different case as separate portals', async () => {
    adapter.mockImplementation(async (config) => success(config, {
      items: [
        {
          ...portal('portal-upper', 'journal-1'),
          original_url: 'https://journal.example/Submit',
          final_url: 'https://journal.example/Submit',
        },
        portal('portal-lower', 'journal-1'),
      ],
    }))
    const wrapper = mountForm()
    await wrapper.get('[data-test="submission-journal"]').setValue('journal-1')
    await flushPromises()

    expect(wrapper.find('option[value="portal-upper"]').exists()).toBe(true)
    expect(wrapper.find('option[value="portal-lower"]').exists()).toBe(true)
  })
})
