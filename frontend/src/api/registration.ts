import { api } from './client'
import type { Page } from './authors'
import type { JournalOption } from './identification'

export type RegistrationSupportStatus = 'SUPPORTED' | 'TESTING' | 'DISABLED'

export interface RegistrationPublisher {
  id: string
  publisher_id: string
  publisher_code: string
  display_name: string
  support_status: RegistrationSupportStatus
  support_level: 'V0_1' | 'V0_2'
  official_domains: string[] | null
  notes: string | null
  created_at: string
  updated_at: string
}

export interface RegistrationTask {
  id: string
  author_id: string
  publisher_id: string
  journal_id: string
  platform_code: string
  task_status: string
  current_step: string | null
  retryable: boolean
  created_at: string
  entry_source?: string | null
  channel_mode?: string | null
  trust_domain_set?: string[] | null
  mailbox_authorized?: boolean
  already_registered?: boolean
}

export interface RegistrationTaskCreate {
  author_id: string
  publisher_id: string
  journal_id: string
  authorization_id: string
  registration_email_id: string
  confirm_registration_email: true
  platform_code?: string
  idempotency_key: string
  entry_url?: string
  entry_source?: 'USER_PROVIDED'
}

export interface MailboxAuthorization {
  id: string
  author_id: string
  provider: string
  masked_email: string
  imap_host: string
  imap_port: number
  use_tls: boolean
  status: string
  last_used_at: string | null
  created_at: string
}

export interface MailboxAuthorizationCreate {
  author_id: string
  authorization_id: string
  mailbox_email: string
  imap_host: string
  imap_port: number
  use_tls: boolean
  username: string
  password: string
}

export interface RegistrationAccount {
  author_id: string
  author_name: string
  publisher_id: string
  publisher_name: string
  journal_id: string | null
  journal_name: string
  registration_email: string
  result: 'SUCCESS' | 'FAILED' | 'PENDING' | 'CANCELLED'
  task_status: string
  current_step: string | null
  last_activity_at: string
  success_count: number
  failed_count: number
  cancelled_count: number
  total_count: number
}

export interface RegistrationAccountQuery {
  page?: number
  page_size?: number
  author_id?: string
  publisher_id?: string
  journal_id?: string
  result?: RegistrationAccount['result']
}

export interface RegistrationTaskQuery {
  page?: number
  page_size?: number
  author_id?: string
  publisher_id?: string
  journal_id?: string
  task_status?: string
  created_from?: string
  created_to?: string
}

export async function getRegistrationPublishers(): Promise<RegistrationPublisher[]> {
  const response = await api.get<{ items: RegistrationPublisher[] }>('/registration/publishers')
  return response.data.items
}

export async function getRegistrationJournals(publisherId: string): Promise<JournalOption[]> {
  const response = await api.get<{ items: JournalOption[] }>(
    `/registration/publishers/${encodeURIComponent(publisherId)}/journals`,
  )
  return response.data.items
}

export async function getRegistrationTasks(
  query: RegistrationTaskQuery = {},
): Promise<Page<RegistrationTask>> {
  const response = await api.get<Page<RegistrationTask>>('/registration/tasks', {
    params: { page: 1, page_size: 20, ...query },
  })
  return response.data
}

export async function getRegistrationAccounts(
  query: RegistrationAccountQuery = {},
): Promise<Page<RegistrationAccount>> {
  const response = await api.get<Page<RegistrationAccount>>('/registration/accounts', {
    params: { page: 1, page_size: 20, ...query },
  })
  return response.data
}

export interface RegistrationHandoff {
  task_id: string
  reason: string
  manual_url: string
  browser_handoff_id: string | null
  current_step: string
  resumable: boolean
}

export async function getRegistrationHandoff(taskId: string): Promise<RegistrationHandoff> {
  const response = await api.get<RegistrationHandoff>(
    `/registration/tasks/${encodeURIComponent(taskId)}/handoff`,
  )
  return response.data
}

export async function confirmRegistrationManually(
  taskId: string,
  evidenceRef: string,
): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>(
    `/registration/tasks/${encodeURIComponent(taskId)}/manual-confirm`,
    { evidence_ref: evidenceRef },
  )
  return response.data
}

export async function resumeRegistrationTask(taskId: string): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>(
    `/registration/tasks/${encodeURIComponent(taskId)}/resume`,
  )
  return response.data
}

export async function openManualRegistrationBrowser(
  taskId: string,
  mode: 'playwright' | 'cdp' = 'playwright',
): Promise<{ status: 'STARTED' | 'FOCUSED' | 'CDP_STARTED' }> {
  const response = await api.post<{ status: 'STARTED' | 'FOCUSED' | 'CDP_STARTED' }>(
    `/registration/tasks/${encodeURIComponent(taskId)}/manual-browser`,
    undefined,
    { params: { mode } },
  )
  return response.data
}

export async function getMailboxAuthorizations(
  authorId: string,
): Promise<MailboxAuthorization[]> {
  const response = await api.get<{ items: MailboxAuthorization[] }>(
    '/registration/mailbox-authorizations',
    { params: { author_id: authorId } },
  )
  return response.data.items
}

export async function createMailboxAuthorization(
  payload: MailboxAuthorizationCreate,
): Promise<MailboxAuthorization> {
  const response = await api.post<MailboxAuthorization>(
    '/registration/mailbox-authorizations',
    payload,
  )
  return response.data
}

export async function revokeMailboxAuthorization(
  id: string,
): Promise<MailboxAuthorization> {
  const response = await api.delete<MailboxAuthorization>(
    `/registration/mailbox-authorizations/${encodeURIComponent(id)}`,
  )
  return response.data
}

export async function createRegistrationTask(payload: RegistrationTaskCreate): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>('/registration/tasks', payload)
  return response.data
}

export async function deleteRegistrationTask(taskId: string): Promise<void> {
  await api.delete(`/registration/tasks/${encodeURIComponent(taskId)}`)
}

export async function cancelRegistrationTask(taskId: string): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>(
    `/registration/tasks/${encodeURIComponent(taskId)}/cancel`,
  )
  return response.data
}

export async function reconcileRegistrationTaskNotRegistered(
  taskId: string,
): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>(
    `/registration/tasks/${encodeURIComponent(taskId)}/reconcile`,
    { outcome: 'not_registered', note: '用户确认已在官方平台核查：该账号尚未注册成功' },
  )
  return response.data
}

export async function retryRegistrationTask(taskId: string): Promise<RegistrationTask> {
  const response = await api.post<RegistrationTask>(
    `/registration/tasks/${encodeURIComponent(taskId)}/retry`,
  )
  return response.data
}
