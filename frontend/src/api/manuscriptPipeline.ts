import type { AxiosProgressEvent } from 'axios'
import { api } from './client'

export type DocumentType = 'MANUSCRIPT' | 'TITLE_PAGE' | 'ANONYMOUS' | 'COVER_LETTER' | 'DECLARATION' | 'CONFLICT_OF_INTEREST' | 'AUTHOR_CONTRIBUTION' | 'ETHICS' | 'PERMISSION' | 'HIGHLIGHTS' | 'GRAPHICAL_ABSTRACT'
export type DocumentStatus = 'DRAFT' | 'NEEDS_INPUT' | 'READY' | 'APPROVED' | 'SUPERSEDED'
export type ImportItemKind = 'MAIN_MANUSCRIPT' | 'AUTHOR_METADATA' | 'COVER_LETTER' | 'CONFLICT_OF_INTEREST' | 'AUTHOR_CONTRIBUTION' | 'ETHICS_STATEMENT' | 'ETHICS_EVIDENCE' | 'PERMISSION' | 'PERMISSION_EVIDENCE' | 'HIGHLIGHTS' | 'GRAPHICAL_ABSTRACT' | 'FIGURE' | 'TABLE' | 'SUPPLEMENT' | 'SENSITIVE_CREDENTIAL' | 'UNKNOWN'
export type ReviewStatus = 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'EDITED'

export interface ImportJob {
  id: string
  manuscript_id: string | null
  owner_author_id: string
  original_filename: string
  status: string
  current_step: string
  progress: number
  attempt_count: number
  retryable: boolean
  created_at: string
  updated_at: string
  completed_at?: string | null
}

export interface ImportItem {
  id: string
  member_name: string
  display_name: string
  sha256: string
  mime_type: string
  size_bytes: number
  kind: ImportItemKind
  confidence: number
  review_status: ReviewStatus
  sensitive: boolean
  duplicate_group?: string | null
  parsed_summary: Record<string, unknown>
  review_note?: string | null
}

export interface MetadataCandidate {
  id: string
  item_id: string
  entity_type: string
  field_path: string
  value_json: unknown
  original_value_json: unknown
  source_anchor: Record<string, unknown>
  confidence: number
  matched_author_id?: string | null
  review_status: ReviewStatus
}

export interface ImportReview {
  job: ImportJob
  items: ImportItem[]
  candidates: MetadataCandidate[]
  requires_main_selection: boolean
  blocking_issues: string[]
  sensitive_message?: string | null
}

export interface DocumentRendition {
  id: string
  file_id: string
  format: 'DOCX' | 'PDF'
  rendition_kind: 'DRAFT' | 'FINAL'
  renderer_version: string
  sha256: string
  created_at: string
}

export interface ManuscriptDocument {
  id: string
  manuscript_id: string
  manuscript_version_id: string
  document_type: DocumentType
  logical_version: number
  content: Record<string, unknown>
  content_hash: string
  template_version: string
  status: DocumentStatus
  validation_issues: Array<{ code: string; message: string; field_path: string; blocking: boolean }>
  parent_id?: string | null
  approved_by?: string | null
  approved_at?: string | null
  created_at: string
  renditions: DocumentRendition[]
  generation_job_id?: string | null
}

export interface GenerationJob {
  id: string
  manuscript_id: string
  manuscript_version_id: string
  status: string
  current_step: string
  progress: number
  attempt_count: number
  retryable: boolean
  documents_url: string
  target_document_id?: string | null
  created_at: string
  completed_at?: string | null
}

interface ArchiveUploadOptions {
  archive: File
  ownerAuthorId: string
  manuscriptId?: string
  idempotencyKey: string
  onUploadProgress?: (event: AxiosProgressEvent) => void
}

export async function createManuscriptImport(options: ArchiveUploadOptions): Promise<ImportJob> {
  const form = new FormData()
  form.append('archive', options.archive)
  form.append('owner_author_id', options.ownerAuthorId)
  form.append('idempotency_key', options.idempotencyKey)
  if (options.manuscriptId) form.append('manuscript_id', options.manuscriptId)
  const response = await api.post<ImportJob>('/manuscript-imports', form, {
    onUploadProgress: options.onUploadProgress,
  })
  return response.data
}

export async function listManuscriptImports(params: {
  page?: number
  page_size?: number
  active_only?: boolean
} = {}): Promise<{ items: ImportJob[]; page: number; page_size: number; total: number }> {
  const response = await api.get<{ items: ImportJob[]; page: number; page_size: number; total: number }>(
    '/manuscript-imports', { params },
  )
  return response.data
}

export async function getManuscriptImport(jobId: string): Promise<ImportJob> {
  const response = await api.get<ImportJob>(`/manuscript-imports/${encodeURIComponent(jobId)}`)
  return response.data
}

export async function getImportReview(jobId: string): Promise<ImportReview> {
  const response = await api.get<ImportReview>(`/manuscript-imports/${encodeURIComponent(jobId)}/review`)
  return response.data
}

export async function updateImportItem(jobId: string, itemId: string, payload: {
  kind?: ImportItemKind
  review_status?: ReviewStatus
  review_note?: string
}): Promise<ImportItem> {
  const response = await api.patch<ImportItem>(`/manuscript-imports/${encodeURIComponent(jobId)}/items/${encodeURIComponent(itemId)}`, payload)
  return response.data
}

export async function updateMetadataCandidate(jobId: string, candidateId: string, payload: {
  review_status?: 'ACCEPTED' | 'REJECTED' | 'EDITED'
  matched_author_id?: string | null
  value?: unknown
}): Promise<MetadataCandidate> {
  const response = await api.patch<MetadataCandidate>(`/manuscript-imports/${encodeURIComponent(jobId)}/candidates/${encodeURIComponent(candidateId)}`, payload)
  return response.data
}

export async function confirmManuscriptImport(jobId: string): Promise<{
  job_id: string
  manuscript_id: string
  manuscript_version_id: string
  generation_job_id: string
}> {
  const response = await api.post(`/manuscript-imports/${encodeURIComponent(jobId)}/confirm`)
  return response.data
}

export async function cancelManuscriptImport(jobId: string): Promise<ImportJob> {
  const response = await api.post<ImportJob>(`/manuscript-imports/${encodeURIComponent(jobId)}/cancel`)
  return response.data
}

export async function retryManuscriptImport(jobId: string): Promise<ImportJob> {
  const response = await api.post<ImportJob>(`/manuscript-imports/${encodeURIComponent(jobId)}/retry`)
  return response.data
}

export async function generateDocuments(manuscriptId: string, versionId: string, idempotencyKey: string): Promise<GenerationJob> {
  const response = await api.post<GenerationJob>(`/manuscripts/${encodeURIComponent(manuscriptId)}/versions/${encodeURIComponent(versionId)}/documents/generate`, { idempotency_key: idempotencyKey })
  return response.data
}

export async function listDocuments(manuscriptId: string, versionId: string, includeHistory = true): Promise<ManuscriptDocument[]> {
  const response = await api.get<{ items: ManuscriptDocument[] }>(`/manuscripts/${encodeURIComponent(manuscriptId)}/versions/${encodeURIComponent(versionId)}/documents`, { params: { include_history: includeHistory } })
  return response.data.items
}

export async function getDocument(documentId: string): Promise<ManuscriptDocument> {
  const response = await api.get<ManuscriptDocument>(`/manuscript-documents/${encodeURIComponent(documentId)}`)
  return response.data
}

export async function updateDocument(documentId: string, payload: {
  content: Record<string, unknown>
  expected_version: number
  expected_content_hash?: string
}): Promise<ManuscriptDocument> {
  const response = await api.put<ManuscriptDocument>(`/manuscript-documents/${encodeURIComponent(documentId)}`, payload)
  return response.data
}

export async function approveDocument(documentId: string, payload: {
  expected_version: number
  expected_content_hash?: string
}): Promise<GenerationJob> {
  const response = await api.post<GenerationJob>(`/manuscript-documents/${encodeURIComponent(documentId)}/approve`, payload)
  return response.data
}

export async function regenerateDocument(documentId: string, payload: {
  expected_version: number
  expected_content_hash?: string
}): Promise<GenerationJob> {
  const response = await api.post<GenerationJob>(`/manuscript-documents/${encodeURIComponent(documentId)}/regenerate`, payload)
  return response.data
}

export async function getGenerationJob(jobId: string): Promise<GenerationJob> {
  const response = await api.get<GenerationJob>(`/manuscript-generation-jobs/${encodeURIComponent(jobId)}`)
  return response.data
}

export async function cancelGeneration(jobId: string): Promise<GenerationJob> {
  const response = await api.post<GenerationJob>(`/manuscript-generation-jobs/${encodeURIComponent(jobId)}/cancel`)
  return response.data
}

export async function retryGeneration(jobId: string): Promise<GenerationJob> {
  const response = await api.post<GenerationJob>(`/manuscript-generation-jobs/${encodeURIComponent(jobId)}/retry`)
  return response.data
}
