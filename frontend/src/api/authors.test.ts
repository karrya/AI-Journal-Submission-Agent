import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { api } from './client'
import {
  createAuthorProfile,
  getAuthorProfile,
  listAuthorInstitutions,
  listEmails,
  parseAuthorProfileImport,
  updateAuthorProfile,
  type AuthorProfileCreate,
  type AuthorProfileResponse,
} from './authors'

function success(config: InternalAxiosRequestConfig, data: unknown): AxiosResponse {
  return { data, status: 200, statusText: '200', headers: {}, config }
}

function pagedResponse(config: InternalAxiosRequestConfig, items: object[]) {
  const page = Number(config.params?.page ?? 1)
  return success(config, {
    items: items.slice((page - 1) * 100, page * 100),
    page,
    page_size: 100,
    total: items.length,
  })
}

describe('complete author relation fetching', () => {
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
  })

  it('fetches every email page instead of truncating at 100', async () => {
    const items = Array.from({ length: 101 }, (_, index) => ({ id: `e${index}` }))
    adapter.mockImplementation(async (config) => pagedResponse(config, items))

    const result = await listEmails('a1')

    expect(result.items).toHaveLength(101)
    expect(result.items.at(-1)?.id).toBe('e100')
    expect(adapter.mock.calls.map(([config]) => config.params.page)).toEqual([1, 2])
  })

  it('fetches every affiliation page instead of truncating at 100', async () => {
    const items = Array.from({ length: 101 }, (_, index) => ({ id: `l${index}` }))
    adapter.mockImplementation(async (config) => pagedResponse(config, items))

    const result = await listAuthorInstitutions('a1')

    expect(result.items).toHaveLength(101)
    expect(result.items.at(-1)?.id).toBe('l100')
    expect(adapter.mock.calls.map(([config]) => config.params.page)).toEqual([1, 2])
  })
})

describe('aggregate author profiles', () => {
  const email = ['author', 'example.org'].join('@')
  const payload: AuthorProfileCreate = {
    display_name: '韩某',
    english_display_name: 'San Zhang',
    given_name: 'Zhang',
    family_name: 'San',
    primary_email: email,
    email_authorized: true,
    registration_password: 'Synthetic-Passphrase-123!',
    confirm_identity_change: true,
    confirm_email_binding: true,
  }
  const profile: AuthorProfileResponse = {
    id: 'a1',
    display_name: '韩某',
    english_display_name: 'San Zhang',
    alternate_names: [],
    status: 'active',
    registration_password_set: true,
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
  }
  let adapter: ReturnType<typeof vi.fn<AxiosAdapter>>

  beforeEach(() => {
    adapter = vi.fn<AxiosAdapter>()
    api.defaults.adapter = adapter
    adapter.mockImplementation(async (config) => success(config, profile))
  })

  it('creates through the aggregate endpoint', async () => {
    const result = await createAuthorProfile(payload)
    expect(result.id).toBe('a1')
    expect(adapter.mock.calls[0][0].method).toBe('post')
    expect(adapter.mock.calls[0][0].url).toBe('/author-profiles')
    expect(JSON.parse(adapter.mock.calls[0][0].data)).toEqual(payload)
  })

  it('loads and updates through the aggregate endpoint', async () => {
    await getAuthorProfile('a1')
    await updateAuthorProfile('a1', payload)
    expect(adapter.mock.calls.map(([config]) => [config.method, config.url])).toEqual([
      ['get', '/author-profiles/a1'],
      ['put', '/author-profiles/a1'],
    ])
    expect(JSON.parse(adapter.mock.calls[1][0].data)).toEqual(payload)
  })

  it('uploads one Word file with the optional author id', async () => {
    adapter.mockImplementation(async (config) => success(config, { draft: {}, warnings: [] }))
    const file = new File(['docx'], 'author.docx')
    const result = await parseAuthorProfileImport(file, 'a1')
    expect(result.warnings).toEqual([])
    const config = adapter.mock.calls[0][0]
    expect(config.method).toBe('post')
    expect(config.url).toBe('/author-profile-imports/parse')
    expect(config.data).toBeInstanceOf(FormData)
    expect(config.data.get('file')).toBe(file)
    expect(config.data.get('author_id')).toBe('a1')
  })
})
