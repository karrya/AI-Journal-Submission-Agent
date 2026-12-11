import type { AuthorProfileResponse } from '../api/authors'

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
    notes: author.notes ?? '',
    status: author.status,
    primary_email: author.primary_email ?? '',
    email_authorized: author.email_authorization_status === 'authorized',
    registration_password: '',
    confirm_identity_change: false,
    confirm_email_binding: false,
  }
}
