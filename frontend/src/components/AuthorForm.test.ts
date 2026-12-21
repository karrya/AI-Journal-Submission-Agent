import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import AuthorForm from './AuthorForm.vue'
import { emptyAuthorProfileForm } from './authorFormState'
import {
  parseAuthorProfileImport,
  type AuthorProfileResponse,
} from '../api/authors'

vi.mock('../api/authors', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/authors')>()
  return { ...actual, parseAuthorProfileImport: vi.fn() }
})

const parseMock = vi.mocked(parseAuthorProfileImport)

const primaryEmail = ['author', 'example.org'].join('@')
const password = 'Synthetic-Passphrase-123!'

const fullAuthor: AuthorProfileResponse = {
  id: 'a1',
  display_name: '韩某',
  english_display_name: 'San Zhang',
  given_name: 'Zhang',
  middle_name: 'Middle',
  family_name: 'San',
  alternate_names: [{ language: 'en', display_name: 'San Zhang' }],
  orcid: '0000-0002-1825-0097',
  phone_country_code: '+86',
  phone_number: '13800000000',
  affiliation_zh: '示例大学，体育学院',
  affiliation_en: 'Example University, School of Physical Education',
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
  notes: '内部备注',
  status: 'active',
  primary_email: primaryEmail,
  email_verification_status: 'verified',
  email_authorization_status: 'authorized',
  registration_password_set: true,
  created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z',
}

async function fillRequiredFields(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-test="display-name"]').setValue('韩某')
  await wrapper.get('[data-test="english-display-name"]').setValue('San Zhang')
  await wrapper.get('[data-test="given-name"]').setValue('Zhang')
  await wrapper.get('[data-test="family-name"]').setValue('San')
  await wrapper.get('[data-test="primary-email"]').setValue(primaryEmail)
  await wrapper.get('[data-test="identity-confirm"]').setValue(true)
  await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
}

async function selectImportFile(wrapper: VueWrapper): Promise<void> {
  const input = wrapper.get('[data-test="author-import-file"]')
  const file = new File(['docx'], 'author.docx')
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('AuthorForm', () => {
  it('requires bilingual registration fields and a password on create', async () => {
    const wrapper = mount(AuthorForm)
    await wrapper.get('[data-test="identity-confirm"]').setValue(true)
    await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.text()).toContain('请填写中文姓名')
  })

  it('keeps an existing password when the password input is blank', async () => {
    const wrapper = mount(AuthorForm, { props: { author: fullAuthor } })
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="registration-password"]').setValue('')
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('registration_password')
    expect(payload.registration_password_set).toBeUndefined()
  })

  it('rejects an existing profile that still has no password', async () => {
    const wrapper = mount(AuthorForm, {
      props: { author: { ...fullAuthor, registration_password_set: false } },
    })
    await fillRequiredFields(wrapper)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.text()).toContain('请设置投稿平台注册密码')
  })

  it('submits every bilingual, contact, email, and password field', async () => {
    const wrapper = mount(AuthorForm)
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="middle-name"]').setValue('Middle')
    await wrapper.get('[data-test="orcid"]').setValue(fullAuthor.orcid!)
    await wrapper.get('[data-test="phone-country-code"]').setValue('+86')
    await wrapper.get('[data-test="phone-number"]').setValue('13800000000')
    await wrapper.get('[data-test="affiliation-zh"]').setValue(fullAuthor.affiliation_zh!)
    await wrapper.get('[data-test="affiliation-en"]').setValue(fullAuthor.affiliation_en!)
    await wrapper.get('[data-test="biography-zh"]').setValue(fullAuthor.biography_zh!)
    await wrapper.get('[data-test="biography-en"]').setValue(fullAuthor.biography_en!)
    await wrapper.get('[data-test="birth-date"]').setValue(fullAuthor.birth_date!)
    await wrapper.get('[data-test="gender"]').setValue(fullAuthor.gender!)
    await wrapper.get('[data-test="ethnicity-zh"]').setValue(fullAuthor.ethnicity_zh!)
    await wrapper.get('[data-test="ethnicity-en"]').setValue(fullAuthor.ethnicity_en!)
    await wrapper.get('[data-test="native-place-zh"]').setValue(fullAuthor.native_place_zh!)
    await wrapper.get('[data-test="native-place-en"]').setValue(fullAuthor.native_place_en!)
    await wrapper.get('[data-test="degree-zh"]').setValue(fullAuthor.degree_zh!)
    await wrapper.get('[data-test="degree-en"]').setValue(fullAuthor.degree_en!)
    await wrapper.get('[data-test="professional-title-zh"]').setValue(fullAuthor.professional_title_zh!)
    await wrapper.get('[data-test="professional-title-en"]').setValue(fullAuthor.professional_title_en!)
    await wrapper.get('[data-test="research-areas-zh"]').setValue(fullAuthor.research_areas_zh!.join('\n'))
    await wrapper.get('[data-test="research-areas-en"]').setValue(fullAuthor.research_areas_en!.join('\n'))
    await wrapper.get('[data-test="notes"]').setValue(fullAuthor.notes!)
    await wrapper.get('[data-test="email-authorized"]').setValue(true)
    await wrapper.get('[data-test="registration-password"]').setValue(password)
    await wrapper.get('form').trigger('submit')

    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload).toMatchObject({
      display_name: '韩某',
      english_display_name: 'San Zhang',
      given_name: 'Zhang',
      middle_name: 'Middle',
      family_name: 'San',
      orcid: fullAuthor.orcid,
      phone_country_code: '+86',
      phone_number: '13800000000',
      affiliation_zh: fullAuthor.affiliation_zh,
      affiliation_en: fullAuthor.affiliation_en,
      biography_zh: fullAuthor.biography_zh,
      biography_en: fullAuthor.biography_en,
      birth_date: fullAuthor.birth_date,
      gender: fullAuthor.gender,
      ethnicity_zh: fullAuthor.ethnicity_zh,
      ethnicity_en: fullAuthor.ethnicity_en,
      native_place_zh: fullAuthor.native_place_zh,
      native_place_en: fullAuthor.native_place_en,
      degree_zh: fullAuthor.degree_zh,
      degree_en: fullAuthor.degree_en,
      professional_title_zh: fullAuthor.professional_title_zh,
      professional_title_en: fullAuthor.professional_title_en,
      research_areas_zh: fullAuthor.research_areas_zh,
      research_areas_en: fullAuthor.research_areas_en,
      notes: fullAuthor.notes,
      primary_email: primaryEmail,
      email_authorized: true,
      registration_password: password,
      confirm_identity_change: true,
      confirm_email_binding: true,
    })
    expect(payload).not.toHaveProperty('email_verification_status')
    expect(payload).not.toHaveProperty('registration_password_set')
  })

  it('submits null for unspecified gender and empty arrays for research areas', async () => {
    const wrapper = mount(AuthorForm)
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="registration-password"]').setValue(password)
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload.gender).toBeNull()
    expect(payload.research_areas_zh).toEqual([])
    expect(payload.research_areas_en).toEqual([])
  })

  it('submits salutation, department, and structured contact address', async () => {
    const wrapper = mount(AuthorForm)
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="registration-password"]').setValue(password)
    await wrapper.get('[data-test="salutation"]').setValue('Prof.')
    await wrapper.get('[data-test="department-en"]').setValue('School of Physical Education')
    await wrapper.get('[data-test="address-line1"]').setValue('1 Example Road')
    await wrapper.get('[data-test="address-line2"]').setValue('Building B')
    await wrapper.get('[data-test="city"]').setValue('Xinzheng')
    await wrapper.get('[data-test="region"]').setValue('Henan')
    await wrapper.get('[data-test="postal-code"]').setValue('451150')
    await wrapper.get('[data-test="country-code"]').setValue('CN')
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload).toMatchObject({
      salutation: 'Prof.',
      department_en: 'School of Physical Education',
      address_line1: '1 Example Road',
      address_line2: 'Building B',
      city: 'Xinzheng',
      region: 'Henan',
      postal_code: '451150',
      country_code: 'CN',
    })
  })

  it('loads extended fields and tracks research list edits as dirty', async () => {
    const wrapper = mount(AuthorForm, { props: { author: fullAuthor } })
    expect(
      (wrapper.get('[data-test="birth-date"]').element as HTMLInputElement).value,
    ).toBe('1978-04')
    expect(
      (wrapper.get('[data-test="gender"]').element as HTMLSelectElement).value,
    ).toBe('female')
    expect(
      (wrapper.get('[data-test="research-areas-zh"]').element as HTMLTextAreaElement).value,
    ).toBe('体育教育\n体育养生')
    await wrapper.get('[data-test="research-areas-zh"]').setValue('体育教育\n运动心理')
    expect(wrapper.emitted('dirty-change')?.at(-1)).toEqual([true])
  })

  it('combines English name parts until the display name is manually edited', async () => {
    const wrapper = mount(AuthorForm)
    await wrapper.get('[data-test="family-name"]').setValue('San')
    await wrapper.get('[data-test="given-name"]').setValue('Zhang')
    expect(
      (wrapper.get('[data-test="english-display-name"]').element as HTMLInputElement).value,
    ).toBe('San Zhang')
    await wrapper.get('[data-test="english-display-name"]').setValue('Custom Name')
    await wrapper.get('[data-test="given-name"]').setValue('Changed')
    expect(
      (wrapper.get('[data-test="english-display-name"]').element as HTMLInputElement).value,
    ).toBe('Custom Name')
  })

  it('shows verification status without making it editable', async () => {
    const wrapper = mount(AuthorForm, { props: { author: fullAuthor } })
    expect(wrapper.text()).toContain('已验证')
    expect(wrapper.find('[data-test="email-verification-status"]').exists()).toBe(false)
  })

  it('requires identity and email binding confirmations', async () => {
    const wrapper = mount(AuthorForm)
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="registration-password"]').setValue(password)
    await wrapper.get('[data-test="identity-confirm"]').setValue(false)
    await wrapper.get('[data-test="email-binding-confirm"]').setValue(false)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
    await wrapper.get('[data-test="identity-confirm"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toBeUndefined()
    await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
    await wrapper.get('form').trigger('submit')
    expect(wrapper.emitted('submit')).toHaveLength(1)
  })

  it('applies imported blank fields without overwriting or submitting', async () => {
    parseMock.mockResolvedValue({
      draft: {
        affiliation_zh: '导入覆盖单位',
        affiliation_en: 'Imported English affiliation',
        gender: 'male',
        research_areas_en: ['Imported research'],
        primary_email: primaryEmail,
        registration_password: password,
      },
      warnings: [],
      warning_fields: [],
    })
    const wrapper = mount(AuthorForm, {
      props: {
        author: {
          ...fullAuthor,
          affiliation_en: null,
          gender: null,
          research_areas_en: [],
          primary_email: null,
          registration_password_set: false,
          email_verification_status: 'unverified',
          email_authorization_status: 'unconfirmed',
        },
      },
    })
    await selectImportFile(wrapper)
    await flushPromises()

    expect(
      (wrapper.get('[data-test="affiliation-zh"]').element as HTMLTextAreaElement).value,
    ).toBe(fullAuthor.affiliation_zh)
    expect(
      (wrapper.get('[data-test="affiliation-en"]').element as HTMLTextAreaElement).value,
    ).toBe('Imported English affiliation')
    expect(
      (wrapper.get('[data-test="primary-email"]').element as HTMLInputElement).value,
    ).toBe(primaryEmail)
    expect(
      (wrapper.get('[data-test="gender"]').element as HTMLSelectElement).value,
    ).toBe('male')
    expect(
      (wrapper.get('[data-test="research-areas-en"]').element as HTMLTextAreaElement).value,
    ).toBe('Imported research')
    const passwordInput = wrapper.get('[data-test="registration-password"]')
    expect(passwordInput.attributes('type')).toBe('password')
    expect((passwordInput.element as HTMLInputElement).value).toBe(password)
    expect(wrapper.emitted('submit')).toBeUndefined()
    expect(wrapper.emitted('dirty-change')?.at(-1)).toEqual([true])
  })

  it('marks imported warning fields red and exposes aria-invalid', async () => {
    parseMock.mockResolvedValue({
      draft: {
        gender: 'female',
        family_name: 'San',
        research_areas_zh: ['体育教育'],
      },
      warnings: ['请确认英文姓', '请确认研究方向'],
      warning_fields: ['gender', 'family_name', 'research_areas_zh'],
    })
    const wrapper = mount(AuthorForm)
    await selectImportFile(wrapper)
    await flushPromises()
    for (const testId of ['gender', 'family-name', 'research-areas-zh']) {
      const control = wrapper.get(`[data-test="${testId}"]`)
      expect(control.classes()).toContain('field-error')
      expect(control.attributes('aria-invalid')).toBe('true')
    }
    expect(wrapper.get('[data-test="display-name"]').attributes('aria-invalid')).toBeUndefined()
  })

  it('keeps unsaved values when Word parsing fails', async () => {
    parseMock.mockRejectedValue(new Error('synthetic parse failure'))
    const wrapper = mount(AuthorForm)
    await wrapper.get('[data-test="display-name"]').setValue('未保存姓名')
    await selectImportFile(wrapper)
    await flushPromises()
    expect(
      (wrapper.get('[data-test="display-name"]').element as HTMLInputElement).value,
    ).toBe('未保存姓名')
    expect(wrapper.get('[role="alert"]').text()).toContain('无法解析作者 Word 文档')
    expect(wrapper.emitted('submit')).toBeUndefined()
  })

  it('keeps values when submitting toggles', async () => {
    const wrapper = mount(AuthorForm)
    await wrapper.get('[data-test="display-name"]').setValue('未保存姓名')
    await wrapper.setProps({ submitting: true })
    await wrapper.setProps({ submitting: false })
    expect(
      (wrapper.get('[data-test="display-name"]').element as HTMLInputElement).value,
    ).toBe('未保存姓名')
  })

  it('submits safely when form state misses newly added optional keys', async () => {
    const legacyState = {
      ...emptyAuthorProfileForm(),
      salutation: undefined,
      department_zh: undefined,
      department_en: undefined,
      address_line1: undefined,
      address_line2: undefined,
      city: undefined,
      region: undefined,
      postal_code: undefined,
      country_code: undefined,
    }
    const wrapper = mount(AuthorForm, {
      props: { formState: legacyState as never },
    })
    await fillRequiredFields(wrapper)
    await wrapper.get('[data-test="registration-password"]').setValue(password)
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload.salutation).toBeNull()
    expect(payload.country_code).toBeNull()
  })

  it('omits hidden phone fields instead of clearing them', async () => {
    const restricted = { ...fullAuthor }
    delete restricted.phone_country_code
    delete restricted.phone_number
    const wrapper = mount(AuthorForm, { props: { author: restricted } })
    await fillRequiredFields(wrapper)
    await wrapper.get('form').trigger('submit')
    const payload = wrapper.emitted('submit')?.[0]?.[0] as Record<string, unknown>
    expect(payload).not.toHaveProperty('phone_country_code')
    expect(payload).not.toHaveProperty('phone_number')
  })
})
