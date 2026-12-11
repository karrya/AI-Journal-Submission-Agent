import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import AuthorProfileImport from './AuthorProfileImport.vue'
import {
  createAuthorProfile,
  parseAuthorProfileImport,
  updateAuthorProfile,
  type AuthorProfileImportDraft,
} from '../api/authors'

vi.mock('../api/authors', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/authors')>()
  return {
    ...actual,
    parseAuthorProfileImport: vi.fn(),
    createAuthorProfile: vi.fn(),
    updateAuthorProfile: vi.fn(),
  }
})

const importedEmail = ['author', 'example.org'].join('@')
const password = 'Synthetic-Passphrase-123!'
const draft: AuthorProfileImportDraft = {
  display_name: '韩某',
  english_display_name: 'San Zhang',
  given_name: 'Zhang',
  family_name: 'San',
  affiliation_zh: '导入的中文单位',
  affiliation_en: 'Imported English affiliation',
  biography_zh: '导入的中文简介',
  biography_en: 'Imported English biography',
  primary_email: importedEmail,
  registration_password: password,
}
const parseMock = vi.mocked(parseAuthorProfileImport)

async function selectFile(wrapper: VueWrapper, name: string): Promise<void> {
  const input = wrapper.get('input[type="file"]')
  const file = new File(['synthetic word content'], name, {
    type: name.endsWith('.docx')
      ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
      : 'application/msword',
  })
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
}

beforeEach(() => {
  vi.clearAllMocks()
  parseMock.mockResolvedValue({ draft, warnings: ['未能确认英文姓，请手动填写'] })
})

describe('AuthorProfileImport', () => {
  it('accepts DOC and DOCX files', () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    const accept = wrapper.get('input[type="file"]').attributes('accept')
    expect(accept).toContain('.docx')
    expect(accept).toContain('.doc')
  })

  it('defaults blank fields to selected and preserves existing values', async () => {
    const wrapper = mount(AuthorProfileImport, {
      props: { existingFields: ['affiliation_zh'] },
    })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    expect(wrapper.findAll('input[type="checkbox"]').length).toBeGreaterThan(0)
    await wrapper.get('[data-test="apply-import"]').trigger('click')
    const applied = wrapper.emitted('apply')?.[0]?.[0] as Record<string, unknown>
    expect(applied).not.toHaveProperty('affiliation_zh')
    expect(applied.primary_email).toBe(importedEmail)
    expect(applied.registration_password).toBe(password)
    expect(createAuthorProfile).not.toHaveBeenCalled()
    expect(updateAuthorProfile).not.toHaveBeenCalled()
  })

  it('shows warnings and masks the parsed password', async () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.doc')
    await flushPromises()
    expect(wrapper.text()).toContain('未能确认英文姓')
    expect(wrapper.get('[data-test="import-registration-password"]').attributes('type')).toBe('password')
  })

  it('omits fields the user deselects and never saves directly', async () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    await wrapper.get('[data-test="select-primary-email"]').setValue(false)
    await wrapper.get('[data-test="apply-import"]').trigger('click')
    const applied = wrapper.emitted('apply')?.[0]?.[0] as Record<string, unknown>
    expect(applied).not.toHaveProperty('primary_email')
    expect(createAuthorProfile).not.toHaveBeenCalled()
    expect(updateAuthorProfile).not.toHaveBeenCalled()
  })

  it('reports upload errors without emitting an apply payload', async () => {
    parseMock.mockRejectedValue(new Error('synthetic upload failure'))
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('无法解析作者 Word 文档')
    expect(wrapper.emitted('apply')).toBeUndefined()
    expect(wrapper.find('[data-test="apply-import"]').exists()).toBe(false)
  })

  it('does not write imported values into Web Storage', async () => {
    const localSpy = vi.spyOn(Storage.prototype, 'setItem')
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    await wrapper.get('[data-test="apply-import"]').trigger('click')
    expect(localSpy).not.toHaveBeenCalled()
    localSpy.mockRestore()
  })
})
