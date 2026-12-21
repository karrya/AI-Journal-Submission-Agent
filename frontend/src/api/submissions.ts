import { api } from './client'
import type { Page } from './authors'
import type { ManuscriptAuthor, ManuscriptSnapshot } from './manuscripts'

export type SubmissionStatus =
  | 'planned' | 'preparing' | 'awaiting_confirmation' | 'submitted'
  | 'under_review' | 'revision_requested' | 'submission_unknown'
  | 'accepted' | 'rejected' | 'withdrawn' | 'cancelled'

export interface Submission {
  id: string
  manuscript_id: string
  author_id: string
  journal_id: string
  journal_name: string
  publisher_name: string
  portal_id: string
  platform_code: string
  automation_enabled?: boolean
  required_declarations?: string[]
  latest_task_status?: SubmissionTaskStatus | null
  latest_task_step?: string | null
  round_number: number
  status: SubmissionStatus
  external_manuscript_id: string | null
  external_status: string | null
  notes: string | null
  submitted_at: string | null
  last_checked_at: string | null
  allowed_transitions: SubmissionStatus[]
  created_at: string
  updated_at: string
  created_by: string | null
}

export interface SubmissionListQuery {
  page?: number
  page_size?: number
  status?: SubmissionStatus
}

export interface SubmissionCreate {
  author_id: string
  journal_id: string
  portal_id: string
  notes?: string | null
}

export interface SubmissionStartPayload {
  journal_id: string
  portal_id?: string
  journal_account_id?: string
  idempotency_key: string
}

export interface SubmissionTransition {
  target: SubmissionStatus
  note: string
  submitted_at?: string | null
  external_manuscript_id?: string | null
  external_status?: string | null
}

export type SubmissionTaskStatus =
  | 'PENDING' | 'PROCESSING' | 'NEEDS_MANUAL_ACTION'
  | 'NEEDS_SUBMISSION_CONFIRMATION' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED'

export interface SubmissionTask {
  id: string
  submission_id: string
  manuscript_version_id: string
  journal_account_id: string
  portal_id: string
  registration_task_id: string | null
  task_type: string
  task_status: SubmissionTaskStatus
  current_step: string | null
  adapter_code: string
  adapter_version: string
  metadata_snapshot: ManuscriptSnapshot
  authors_snapshot: ManuscriptAuthor[]
  declarations: Record<string, boolean>
  checkpoint: Record<string, unknown>
  confirmation_summary: Record<string, unknown> | null
  payload_hash: string
  retry_count: number
  retryable: boolean
  available_at: string
  cancel_requested: boolean
  error_code: string | null
  error_message: string | null
  files?: Array<{
    purpose: string
    original_filename: string
    size_bytes: number
    sha256: string
  }>
  created_at: string
  updated_at: string
}

export interface SubmissionHistory {
  id: string
  submission_id: string
  from_status: SubmissionStatus | null
  to_status: SubmissionStatus
  source: string
  task_id: string | null
  actor_user_id: string | null
  note: string
  created_at: string
}

export interface SubmissionEvidence {
  id: string
  submission_id: string
  submission_task_id: string | null
  kind: string
  content_type: string
  sha256: string
  collected_at: string
  created_at: string
}

export interface SubmissionPreparePayload {
  manuscript_version_id: string
  journal_account_id: string
  idempotency_key: string
  declarations: Record<string, boolean>
  files: Array<{ manuscript_file_id: string; purpose: string }>
}

export interface SubmissionConfirmationContext {
  submission_id: string
  task_id: string
  task_status: string
  summary: {
    title?: string
    account?: string
    manuscript_version_id?: string
    journal_id?: string
    journal_name?: string
    portal_id?: string
    review_excerpt?: string
    review_authors?: string[] | null
    review_files?: string[] | null
    authors?: ManuscriptAuthor[]
    files?: Array<{ purpose: string; sha256: string; filename?: string; file_id?: string }>
    declarations?: Record<string, boolean>
    [key: string]: unknown
  }
  summary_hash: string
  evidence_ids: string[]
  allowed_actions: string[]
}

export interface SubmissionReconcilePayload {
  outcome: 'submitted' | 'not_submitted'
  note: string
  external_manuscript_id?: string
  evidence_ids: string[]
}

export async function listSubmissions(
  manuscriptId: string,
  query: SubmissionListQuery = {},
): Promise<Page<Submission>> {
  const response = await api.get<Page<Submission>>(`/manuscripts/${manuscriptId}/submissions`, {
    params: { page: 1, page_size: 20, ...query },
  })
  return response.data
}

export async function createSubmission(
  manuscriptId: string,
  payload: SubmissionCreate,
): Promise<Submission> {
  const response = await api.post<Submission>(`/manuscripts/${manuscriptId}/submissions`, payload)
  return response.data
}

export async function startUniversalSubmission(
  manuscriptId: string,
  payload: SubmissionStartPayload,
): Promise<SubmissionTask> {
  const response = await api.post<SubmissionTask>(
    `/manuscripts/${manuscriptId}/ai-submissions`,
    payload,
  )
  return response.data
}

export async function getSubmission(submissionId: string): Promise<Submission> {
  const response = await api.get<Submission>(`/submissions/${submissionId}`)
  return response.data
}

export async function transitionSubmission(
  submissionId: string,
  payload: SubmissionTransition,
): Promise<Submission> {
  const response = await api.post<Submission>(`/submissions/${submissionId}/transitions`, payload)
  return response.data
}

export async function prepareSubmission(
  submissionId: string,
  payload: SubmissionPreparePayload,
): Promise<SubmissionTask> {
  const response = await api.post<SubmissionTask>(`/submissions/${submissionId}/prepare`, payload)
  return response.data
}

export async function getLatestSubmissionTask(submissionId: string): Promise<SubmissionTask> {
  const response = await api.get<SubmissionTask>(`/submissions/${submissionId}/tasks/latest`)
  return response.data
}

export async function listSubmissionHistory(submissionId: string): Promise<SubmissionHistory[]> {
  const response = await api.get<{ items: SubmissionHistory[] }>(`/submissions/${submissionId}/history`)
  return response.data.items
}

export async function listSubmissionEvidence(submissionId: string): Promise<SubmissionEvidence[]> {
  const response = await api.get<{ items: SubmissionEvidence[] }>(`/submissions/${submissionId}/evidence`)
  return response.data.items
}

export async function downloadSubmissionEvidence(
  submissionId: string,
  evidenceId: string,
): Promise<Blob> {
  const response = await api.get<Blob>(`/submissions/${submissionId}/evidence/${evidenceId}`, {
    responseType: 'blob',
  })
  return response.data
}

export async function uploadSubmissionEvidence(
  submissionId: string,
  file: File,
  kind = 'manual_reconciliation',
): Promise<SubmissionEvidence> {
  const body = new FormData()
  body.append('kind', kind)
  body.append('file', file)
  const response = await api.post<SubmissionEvidence>(`/submissions/${submissionId}/evidence`, body)
  return response.data
}

export async function getSubmissionConfirmationContext(
  submissionId: string,
): Promise<SubmissionConfirmationContext> {
  const response = await api.get<SubmissionConfirmationContext>(
    `/submissions/${submissionId}/confirmation-context`,
  )
  return response.data
}

export async function confirmSubmissionWithChallenge(
  submissionId: string,
): Promise<SubmissionTask> {
  const challenge = await api.post<{
    id: string
    token: string
    summary_hash: string
  }>(`/submissions/${submissionId}/confirmation-challenges`)
  const response = await api.post<SubmissionTask>(`/submissions/${submissionId}/confirm-submission`, {
    confirmation_id: challenge.data.id,
    token: challenge.data.token,
    summary_hash: challenge.data.summary_hash,
  })
  return response.data
}

export async function reconcileSubmission(
  submissionId: string,
  payload: SubmissionReconcilePayload,
): Promise<Submission> {
  const response = await api.post<Submission>(`/submissions/${submissionId}/reconcile`, payload)
  return response.data
}

async function taskAction(submissionId: string, action: 'cancel' | 'retry' | 'resume'): Promise<SubmissionTask> {
  const response = await api.post<SubmissionTask>(`/submissions/${submissionId}/${action}`)
  return response.data
}

export const cancelSubmission = (submissionId: string) => taskAction(submissionId, 'cancel')
export const retrySubmission = (submissionId: string) => taskAction(submissionId, 'retry')
export const resumeSubmission = (submissionId: string) => taskAction(submissionId, 'resume')
