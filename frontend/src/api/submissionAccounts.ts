import { api } from './client'
import type { Page } from './authors'

export type JournalAccountStatus = 'pending_verification' | 'active' | 'locked' | 'disabled'

export interface JournalAccount {
  id: string
  author_id: string
  portal_id: string
  login_name: string
  status: JournalAccountStatus
  has_session: boolean
  last_login_at: string | null
  last_verified_at: string | null
  created_at: string
  updated_at: string
  created_by: string | null
}

export interface JournalAccountCreate {
  author_id: string
  portal_id: string
  login_name: string
  password: string
}

export async function listJournalAccounts(
  authorId: string,
  portalId?: string,
): Promise<Page<JournalAccount>> {
  const response = await api.get<Page<JournalAccount>>('/journal-accounts', {
    params: { author_id: authorId, portal_id: portalId, page: 1, page_size: 100 },
  })
  return response.data
}

export async function createJournalAccount(
  payload: JournalAccountCreate,
): Promise<JournalAccount> {
  const response = await api.post<JournalAccount>('/journal-accounts', payload)
  return response.data
}

export async function revokeJournalAccountSession(accountId: string): Promise<JournalAccount> {
  const response = await api.post<JournalAccount>(
    `/journal-accounts/${accountId}/revoke-session`,
  )
  return response.data
}
