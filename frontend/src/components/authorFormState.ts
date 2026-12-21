import type { AuthorProfileResponse, Gender, Salutation } from '../api/authors'

export interface AuthorProfileFormState {
  display_name: string
  english_display_name: string
  given_name: string
  middle_name: string
  family_name: string
  orcid: string
  phone_country_code: string
  phone_number: string
  affiliation_zh: string
  affiliation_en: string
  biography_zh: string
  biography_en: string
  birth_date: string
  gender: Gender | ''
  ethnicity_zh: string
  ethnicity_en: string
  native_place_zh: string
  native_place_en: string
  degree_zh: string
  degree_en: string
  professional_title_zh: string
  professional_title_en: string
  salutation: Salutation | ''
  department_zh: string
  department_en: string
  address_line1: string
  address_line2: string
  city: string
  region: string
  postal_code: string
  country_code: string
  research_areas_zh: string[]
  research_areas_en: string[]
  notes: string
  status: 'active' | 'inactive'
  primary_email: string
  email_authorized: boolean
  registration_password: string
  confirm_identity_change: boolean
  confirm_email_binding: boolean
}

export function emptyAuthorProfileForm(): AuthorProfileFormState {
  return {
    display_name: '',
    english_display_name: '',
    given_name: '',
    middle_name: '',
    family_name: '',
    orcid: '',
    phone_country_code: '',
    phone_number: '',
    affiliation_zh: '',
    affiliation_en: '',
    biography_zh: '',
    biography_en: '',
    birth_date: '',
    gender: '',
    ethnicity_zh: '',
    ethnicity_en: '',
    native_place_zh: '',
    native_place_en: '',
    degree_zh: '',
    degree_en: '',
    professional_title_zh: '',
    professional_title_en: '',
    salutation: '',
    department_zh: '',
    department_en: '',
    address_line1: '',
    address_line2: '',
    city: '',
    region: '',
    postal_code: '',
    country_code: '',
    research_areas_zh: [],
    research_areas_en: [],
    notes: '',
    status: 'active',
    primary_email: '',
    email_authorized: false,
    registration_password: '',
    confirm_identity_change: false,
    confirm_email_binding: false,
  }
}

export function authorProfileFormFromResponse(
  author: AuthorProfileResponse,
): AuthorProfileFormState {
  return {
    display_name: author.display_name,
    english_display_name: author.english_display_name ?? '',
    given_name: author.given_name ?? '',
    middle_name: author.middle_name ?? '',
    family_name: author.family_name ?? '',
    orcid: author.orcid ?? '',
    phone_country_code: author.phone_country_code ?? '',
    phone_number: author.phone_number ?? '',
    affiliation_zh: author.affiliation_zh ?? '',
    affiliation_en: author.affiliation_en ?? '',
    biography_zh: author.biography_zh ?? '',
    biography_en: author.biography_en ?? '',
    birth_date: author.birth_date ?? '',
    gender: author.gender ?? '',
    ethnicity_zh: author.ethnicity_zh ?? '',
    ethnicity_en: author.ethnicity_en ?? '',
    native_place_zh: author.native_place_zh ?? '',
    native_place_en: author.native_place_en ?? '',
    degree_zh: author.degree_zh ?? '',
    degree_en: author.degree_en ?? '',
    professional_title_zh: author.professional_title_zh ?? '',
    professional_title_en: author.professional_title_en ?? '',
    salutation: (author.salutation ?? '') as Salutation | '',
    department_zh: author.department_zh ?? '',
    department_en: author.department_en ?? '',
    address_line1: author.address_line1 ?? '',
    address_line2: author.address_line2 ?? '',
    city: author.city ?? '',
    region: author.region ?? '',
    postal_code: author.postal_code ?? '',
    country_code: author.country_code ?? '',
    research_areas_zh: [...(author.research_areas_zh ?? [])],
    research_areas_en: [...(author.research_areas_en ?? [])],
    notes: author.notes ?? '',
    status: author.status,
    primary_email: author.primary_email ?? '',
    email_authorized: author.email_authorization_status === 'authorized',
    registration_password: '',
    confirm_identity_change: false,
    confirm_email_binding: false,
  }
}
