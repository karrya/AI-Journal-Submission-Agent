import { api } from './client'
import type { Page } from './authors'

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

export interface SubmissionTransition {
  target: SubmissionStatus
  note: string
  submitted_at?: string | null
  external_manuscript_id?: string | null
  external_status?: string | null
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
