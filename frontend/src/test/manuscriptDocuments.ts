import type { DocumentType, ManuscriptDocument } from '../api/manuscriptPipeline'

const now = '2026-12-07T00:00:00Z'
const contents: Record<DocumentType, Record<string, unknown>> = {
  MANUSCRIPT: { document_type: 'MANUSCRIPT', title: 'Synthetic study', source_file_id: 'source-1', language: 'en', declarations: {} },
  TITLE_PAGE: {
    document_type: 'TITLE_PAGE', title: 'Synthetic study', article_type: 'research', language: 'en',
    keywords: ['sensors', 'monitoring'],
    authors: [
      { name: 'Author One', affiliation: 'Synthetic University', email: 'author@example.test', is_corresponding: true },
    ],
  },
  ANONYMOUS: {
    document_type: 'ANONYMOUS', title: 'Anonymous Manuscript — Synthetic study',
    source_file_id: 'source-1', language: 'en', redacted_terms: ['Author One', 'Synthetic University'],
  },
  COVER_LETTER: {
    document_type: 'COVER_LETTER', title: 'Cover Letter', date: '2026-12-07', target_journal: 'Synthetic Journal', editor: 'Editor',
    manuscript_title: 'Synthetic study', highlights: ['Finding one'], reviewers: [], omit_reviewers: true,
    originality_confirmed: true, conflict_summary: 'No competing interests.', corresponding_author: 'Author One',
  },
  DECLARATION: {
    document_type: 'DECLARATION', title: 'Declaration — Synthetic study',
    funding: 'Supported by Synthetic Grant Fund.', conflict_of_interest: 'No competing interests.',
    author_contributions: 'Author One: Conceptualization.', ethics: 'Not applicable.',
    data_availability: 'Data on request.', acknowledgements: 'None.',
  },
  CONFLICT_OF_INTEREST: { document_type: 'CONFLICT_OF_INTEREST', title: 'COI', statement: 'No competing interests.', confirmed_declaration: 'No competing interests.', per_author: {} },
  AUTHOR_CONTRIBUTION: {
    document_type: 'AUTHOR_CONTRIBUTION', title: 'CRediT', narrative: 'Author One: Conceptualization.', credit_confirmed: true,
    assignments: [{ author_id: 'a1', author_name: 'Author One', roles: ['Conceptualization'] }],
  },
  ETHICS: { document_type: 'ETHICS', title: 'Ethics', statement: 'Not applicable.', not_applicable: true, evidence_file_ids: [] },
  PERMISSION: { document_type: 'PERMISSION', title: 'Permission', statement: 'Not applicable.', not_applicable: true, entries: [] },
  HIGHLIGHTS: { document_type: 'HIGHLIGHTS', title: 'Highlights', items: ['Finding one', 'Finding two', 'Finding three'], source_anchors: ['p1', 'p1', 'p2'] },
  GRAPHICAL_ABSTRACT: {
    document_type: 'GRAPHICAL_ABSTRACT', title: 'Graphical Abstract', caption: 'Synthetic pipeline', landscape: true, layout_confirmed: true,
    blocks: [
      { kind: 'flow', text: 'Collect', position: 1 },
      { kind: 'flow', text: 'Fuse', position: 2 },
      { kind: 'flow', text: 'Monitor', position: 3 },
    ],
  },
}

export function makeDocument(documentType: DocumentType, version = 1): ManuscriptDocument {
  const id = `${documentType.toLowerCase()}-${version}`
  return {
    id,
    manuscript_id: 'm1',
    manuscript_version_id: 'v1',
    document_type: documentType,
    logical_version: version,
    content: structuredClone(contents[documentType]),
    content_hash: `${version}`.repeat(64).slice(0, 64),
    template_version: 'generic-v1',
    status: 'READY',
    validation_issues: [],
    parent_id: version > 1 ? `${documentType.toLowerCase()}-1` : null,
    created_at: now,
    renditions: (['DOCX', 'PDF'] as const).map((format) => ({
      id: `${id}-${format}`,
      file_id: `${id}-${format}`,
      format,
      rendition_kind: 'DRAFT',
      renderer_version: 'test-renderer',
      sha256: 'a'.repeat(64),
      created_at: now,
    })),
  }
}

export function allDocumentFixtures(): ManuscriptDocument[] {
  return (Object.keys(contents) as DocumentType[]).map((type) => makeDocument(type))
}
