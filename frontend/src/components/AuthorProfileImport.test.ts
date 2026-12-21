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
  salutation: 'Prof.',
  department_zh: '体育学院',
  department_en: 'School of Physical Education',
  address_line1: '1 Example Road',
  city: 'Xinzheng',
  region: 'Henan',
  postal_code: '451150',
  country_code: 'CN',
  research_areas_zh: ['体育教育', '体育养生'],
  research_areas_en: ['Physical education', 'Health preservation'],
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
  parseMock.mockResolvedValue({
    draft,
    warnings: ['英文姓名部件来自全名位置候选，请确认英文姓和英文名'],
    warning_fields: ['english_display_name', 'family_name', 'given_name'],
  })
})

describe('AuthorProfileImport', () => {
  it('accepts DOC and DOCX files', () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    const accept = wrapper.get('input[type="file"]').attributes('accept')
    expect(accept).toContain('.docx')
    expect(accept).toContain('.doc')
  })

  it('fills blank fields directly and preserves existing values without a preview table', async () => {
    const wrapper = mount(AuthorProfileImport, {
      props: { existingFields: ['affiliation_zh'] },
    })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    const applied = wrapper.emitted('apply')?.[0]?.[0] as AuthorProfileImportDraft
    expect(applied).not.toHaveProperty('affiliation_zh')
    expect(applied.primary_email).toBe(importedEmail)
    expect(applied.registration_password).toBe(password)
    expect(wrapper.find('[data-test="apply-import"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="import-gender"]').exists()).toBe(false)
    expect(wrapper.find('.author-import__preview').exists()).toBe(false)
    expect(createAuthorProfile).not.toHaveBeenCalled()
    expect(updateAuthorProfile).not.toHaveBeenCalled()
  })

  it('emits structured warning fields without rendering a duplicate secret editor', async () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.doc')
    await flushPromises()
    expect(wrapper.text()).toContain('请确认英文姓和英文名')
    expect(wrapper.emitted('warnings')?.at(-1)).toEqual([
      ['英文姓名部件来自全名位置候选，请确认英文姓和英文名'],
      ['english_display_name', 'family_name', 'given_name'],
    ])
    expect(wrapper.find('[data-test="import-registration-password"]').exists()).toBe(false)
  })

  it('applies all extended scalar and research list fields directly', async () => {
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    const applied = wrapper.emitted('apply')?.[0]?.[0] as AuthorProfileImportDraft
    expect(applied.gender).toBe('female')
    expect(applied.birth_date).toBe('1978-04')
    expect(applied.professional_title_en).toBe('Associate Professor')
    expect(applied.salutation).toBe('Prof.')
    expect(applied.department_en).toBe('School of Physical Education')
    expect(applied.address_line1).toBe('1 Example Road')
    expect(applied.region).toBe('Henan')
    expect(applied.postal_code).toBe('451150')
    expect(applied.country_code).toBe('CN')
    expect(applied.research_areas_zh).toEqual(['体育教育', '体育养生'])
  })

  it('reports upload errors without emitting an apply payload', async () => {
    parseMock.mockRejectedValue(new Error('synthetic upload failure'))
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('无法解析作者 Word 文档')
    expect(wrapper.emitted('apply')).toBeUndefined()
  })

  it('does not write imported values into Web Storage', async () => {
    const localSpy = vi.spyOn(Storage.prototype, 'setItem')
    const wrapper = mount(AuthorProfileImport, { props: { existingFields: [] } })
    await selectFile(wrapper, 'author.docx')
    await flushPromises()
    expect(localSpy).not.toHaveBeenCalled()
    localSpy.mockRestore()
  })
})
