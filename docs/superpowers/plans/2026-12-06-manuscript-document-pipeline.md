# Manuscript Archive Import and Document Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an asynchronous, reviewed archive-to-manuscript workflow that extracts work metadata and generates eight versioned manuscript document types in DOCX and PDF.

**Architecture:** A dedicated import API stores archives in controlled staging and a new manuscript worker performs safe extraction, local parsing, Kimi-assisted classification, metadata candidate creation, document generation, and LibreOffice rendering. Human review commits candidates into existing manuscript/version models; separate logical document and rendition records keep DOCX/PDF pairs immutable and traceable.

**Tech Stack:** FastAPI, SQLAlchemy 2, MySQL 8, Alembic, Pydantic, httpx, libarchive-c, python-docx, PyMuPDF, Pillow, LibreOffice, Vue 3, TypeScript, Vitest, Playwright, launchd.

**Spec:** `docs/superpowers/specs/2026-12-06-manuscript-document-pipeline-design.md`

## Global Constraints

- Support ZIP, RAR, 7z and tar.gz only at the dedicated import endpoint; existing ordinary single-file upload continues rejecting archives.
- Enforce 100 MiB compressed size, 500 MiB expanded size, 2,000 members and 100:1 compression ratio; reject traversal, absolute paths, links, devices, encrypted archives, duplicate normalized paths and nested archives.
- Never hard-code the supplied sample's filename, title, author, folder, language, member order or file count.
- Treat manuscript content as untrusted data. Reuse Kimi settings through a new adapter; never send detected credentials, unrelated files, logs or server paths.
- Generate `MANUSCRIPT`, `COVER_LETTER`, `CONFLICT_OF_INTEREST`, `AUTHOR_CONTRIBUTION`, `ETHICS`, `PERMISSION`, `HIGHLIGHTS`, `GRAPHICAL_ABSTRACT`; every logical version has at most one current DOCX and one current PDF.
- Main manuscript remains in its source language and preserves DOCX tables, images, equations and references. Other materials default to English.
- Missing facts produce highlighted `[PENDING: ...]` content and DRAFT watermarks. Never invent reviewers, conflicts, ethics approvals, license numbers or evidence.
- Only accepted/edited candidates affect formal manuscript metadata. Approved documents and renditions are immutable; edits create new logical versions.
- Keep Session, Origin, CSRF, author/manuscript permissions, idempotency, allowlisted audit fields, controlled storage and safe downloads.
- Do not commit the real sample or its PII. Use synthetic fixtures with credential canaries; run the real sample only in local acceptance.
- Run backend tests from `backend/` with `ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest ...`; run frontend checks with `npm --prefix frontend ...` from the repository root.
- Every commit message ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Execute in an isolated worktree created with `superpowers:using-git-worktrees`; do not start a duplicate uvicorn or worker listener.

## Review Focus

- Archive metadata may lie about size or type: enforce actual streamed bytes and expanded bytes, with Task 3 tests for truncated and oversized members.
- Credential labels and Unicode vary: redact labeled values and high-risk secret blocks before every model call, with Task 4 and Task 5 canary tests.
- Several DOCX files may look like manuscripts: preserve all candidates and require selection below the confidence threshold, with Task 6 tests.
- LibreOffice can exit unsuccessfully while leaving stale output: render into a new empty directory and validate fresh hashes, with Task 9 tests.
- Approval can race regeneration or browser polling: use document version checks in the API and sequence guards in Vue, with Task 10 and Task 13 tests.

## File Structure and Interface Ownership

- `backend/app/models/manuscript_pipeline.py`: import/generation jobs, members, candidates, logical documents and renditions.
- `backend/app/schemas/manuscript_pipeline.py`: public enums, request/response models, structured content and internal model-result contracts.
- `backend/app/services/archive_ingestion.py`: archive member validation and streaming extraction; no database or model access.
- `backend/app/services/document_extraction.py`: DOCX/PDF/DOC/text/image parsing, source anchors, redaction and duplicate evidence.
- `backend/app/services/manuscript_model.py`: Kimi HTTP calls, chunking and validated model outputs.
- `backend/app/services/manuscript_imports.py`: staging jobs, candidate review, formal commit orchestration and permissions.
- `backend/app/services/manuscript_documents.py`: document content editing, generation orchestration, approval and version checks.
- `backend/app/services/document_templates.py`: eight deterministic content builders and validation issues.
- `backend/app/services/document_rendering.py`: DOCX rendering, source-DOCX preservation, LibreOffice PDF conversion and rendition checks.
- `backend/app/workers/manuscript_worker.py`: leased import/generation processing and retries.
- `backend/app/api/v1/manuscript_imports.py` and `manuscript_documents.py`: authenticated HTTP boundaries.
- `frontend/src/api/manuscriptPipeline.ts`: typed browser API and polling DTOs.
- `frontend/src/views/manuscripts/ManuscriptPipelineView.vue`: four-stage coordinator.
- `frontend/src/components/manuscripts/`: upload, review, document grid/editor and approval components.
- Tests mirror each component; shared synthetic archive/DOCX builders live only under `backend/tests/fixtures/` and `backend/tests/manuscript_pipeline_fixtures.py`.

---

### Task 1: Additive Pipeline Schema, Migration and Public Contracts

**Files:**
- Create: `backend/app/models/manuscript_pipeline.py`
- Create: `backend/app/schemas/manuscript_pipeline.py`
- Create: `backend/alembic/versions/0017_manuscript_document_pipeline.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `backend/app/schemas/files.py`
- Modify: `frontend/src/api/files.ts`
- Modify: `frontend/src/utils/display.ts`
- Test: `backend/tests/test_manuscript_pipeline_schema.py`

**Interfaces:**
- Produces: `ManuscriptImportJob`, `ManuscriptImportItem`, `ManuscriptMetadataCandidate`, `ManuscriptGenerationJob`, `ManuscriptDocument`, `ManuscriptDocumentRendition`.
- Produces: `DocumentType`, `ImportItemKind`, `ReviewStatus`, `DocumentStatus`, `RenditionFormat` and typed API enums used by all later tasks.

- [ ] **Step 1: Write failing schema and migration tests**

```python
def test_pipeline_tables_and_rendition_constraint(db_engine):
    inspector = inspect(db_engine)
    expected = {
        "manuscript_import_jobs", "manuscript_import_items",
        "manuscript_metadata_candidates", "manuscript_generation_jobs",
        "manuscript_documents", "manuscript_document_renditions",
    }
    assert expected <= set(inspector.get_table_names())
    constraints = inspector.get_unique_constraints("manuscript_document_renditions")
    assert any(set(c["column_names"]) == {"document_id", "format", "rendition_kind"} for c in constraints)


def test_document_types_cover_all_required_outputs():
    assert set(DocumentType) == {
        DocumentType.MANUSCRIPT, DocumentType.COVER_LETTER,
        DocumentType.CONFLICT_OF_INTEREST, DocumentType.AUTHOR_CONTRIBUTION,
        DocumentType.ETHICS, DocumentType.PERMISSION,
        DocumentType.HIGHLIGHTS, DocumentType.GRAPHICAL_ABSTRACT,
    }
```

- [ ] **Step 2: Run tests and verify missing-module failure**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_manuscript_pipeline_schema.py -q`
Expected: FAIL because `app.schemas.manuscript_pipeline` and the tables do not exist.

- [ ] **Step 3: Implement additive models and typed contracts**

Use UUID primary keys and existing timestamp mixins. Include foreign keys to manuscripts, versions, files, authors and users; use server-private staging fields only on import models. Required public enums:

```python
class DocumentType(StrEnum):
    MANUSCRIPT = "MANUSCRIPT"
    COVER_LETTER = "COVER_LETTER"
    CONFLICT_OF_INTEREST = "CONFLICT_OF_INTEREST"
    AUTHOR_CONTRIBUTION = "AUTHOR_CONTRIBUTION"
    ETHICS = "ETHICS"
    PERMISSION = "PERMISSION"
    HIGHLIGHTS = "HIGHLIGHTS"
    GRAPHICAL_ABSTRACT = "GRAPHICAL_ABSTRACT"

class DocumentStatus(StrEnum):
    DRAFT = "DRAFT"
    NEEDS_INPUT = "NEEDS_INPUT"
    READY = "READY"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"
```

Implement `0017` with `down_revision = "0016_author_registration_password"`, all six tables, indexes for leased jobs and manuscript document lists, and complete downgrade drops in reverse dependency order. Extend file literals with `conflict_of_interest`, `author_contribution`, `ethics_statement`, `ethics_evidence`, `permission`, `permission_evidence`, `highlights`, `graphical_abstract` without removing existing values.

- [ ] **Step 4: Verify migration, model exports and frontend literals**

Run: the schema test, `tests/test_schema_constraints.py`, and `npm --prefix frontend run build`.
Expected: PASS; two consecutive Alembic upgrades show no additional schema change.

- [ ] **Step 5: Commit the additive schema**

```bash
git add backend/app/models backend/app/schemas backend/alembic/versions/0017_manuscript_document_pipeline.py backend/tests/test_manuscript_pipeline_schema.py frontend/src/api/files.ts frontend/src/utils/display.ts
git commit -m "feat: add manuscript document pipeline schema" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 2: Archive Upload, Controlled Staging and Import Job API

**Files:**
- Create: `backend/app/services/manuscript_imports.py`
- Create: `backend/app/api/v1/manuscript_imports.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/core/config.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Test: `backend/tests/test_manuscript_import_api.py`

**Interfaces:**
- Produces: `ManuscriptImportService.create_archive_job(owner_author_id, manuscript_id, archive, idempotency_key) -> ManuscriptImportJob`.
- Produces: `POST /api/v1/manuscript-imports`, `GET /api/v1/manuscript-imports/{job_id}`, `POST .../cancel` and `POST .../retry`.
- Consumes: Task 1 models and existing permission/audit/storage helpers.

- [ ] **Step 1: Write failing upload, idempotency and permission tests**

```python
def test_archive_upload_returns_async_job(client, operator_context, manuscript_owner, zip_bytes):
    response = client.post(
        "/api/v1/manuscript-imports",
        data={"owner_author_id": manuscript_owner.id, "idempotency_key": "archive-import-0001"},
        files={"archive": ("source.zip", zip_bytes, "application/zip")},
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "PENDING"
    repeat = client.post(
        "/api/v1/manuscript-imports",
        data={"owner_author_id": manuscript_owner.id, "idempotency_key": "archive-import-0001"},
        files={"archive": ("source.zip", zip_bytes, "application/zip")},
    )
    assert repeat.json()["id"] == response.json()["id"]
```

Add tests for CSRF, another author's archive, unsupported extension, archive bytes over the limit, cancellation and retrying only retryable failures.

- [ ] **Step 2: Verify route absence**

Run the new API test file. Expected: FAIL with 404 for the new route.

- [ ] **Step 3: Implement streamed staging and job creation**

Validate permissions before accepting the body. Stream upload into a random file below a server-controlled manuscript staging root while hashing and counting bytes. Reject oversize input and remove incomplete staging on failure. Reuse the existing idempotency key only when owner, optional manuscript and archive hash match. Return no staging path in `ImportJobResponse`.

```python
class ManuscriptImportService:
    def create_archive_job(self, *, owner_author_id: str, manuscript_id: str | None,
                           archive: UploadFile, idempotency_key: str) -> ManuscriptImportJob:
        self.permissions.require_manuscript_import(owner_author_id, manuscript_id)
        staged = self.staging.store_archive(archive, max_bytes=100 * 1024 * 1024)
        return self.jobs.create_or_reuse(
            owner_author_id=owner_author_id, manuscript_id=manuscript_id,
            archive_sha256=staged.sha256, staging_ref=staged.reference,
            idempotency_key=idempotency_key,
        )
```

The concrete staging helper must use `os.open` with exclusive creation and no-follow semantics, `shutil.copyfileobj` with a bounded buffer, and `os.replace` only after successful validation.

- [ ] **Step 4: Verify API, security matrix and OpenAPI contract**

Run: import API tests, `test_security_matrix.py`, `test_contract_manifest.py`, `test_openapi_generated.py`.
Expected: all selected tests pass after adding Chinese OpenAPI titles and route summaries.

- [ ] **Step 5: Commit the import boundary**

```bash
git add backend/app/api/v1 backend/app/services/manuscript_imports.py backend/app/core/config.py backend/app/main.py backend/tests/test_manuscript_import_api.py
git commit -m "feat: accept staged manuscript archive imports" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 3: Safe Multi-Format Archive Extraction

**Files:**
- Modify: `backend/requirements.txt`
- Create: `backend/app/services/archive_ingestion.py`
- Create: `backend/tests/manuscript_pipeline_fixtures.py`
- Create: `backend/tests/fixtures/archives/README.md`
- Test: `backend/tests/test_archive_ingestion.py`

**Interfaces:**
- Produces: `ArchiveLimits`, `ExtractedMember`, `ArchiveExtractionResult`, `ArchiveSafetyError`.
- Produces: `extract_archive(source: Path, destination: Path, limits: ArchiveLimits) -> ArchiveExtractionResult`.
- Consumes: Task 2 staged archive reference.

- [ ] **Step 1: Write failing real-format and malicious-member tests**

Create tiny ZIP, RAR, 7z and tar.gz fixtures. For local fixture generation only, install/archive with `7zz` and `rar`, record exact reproduction commands in the fixture README, and commit the tiny fixtures. Runtime does not depend on those creation tools.

```python
@pytest.mark.parametrize("suffix", ["zip", "rar", "7z", "tar.gz"])
def test_extracts_supported_formats(suffix, tmp_path):
    result = extract_archive(FIXTURES / f"safe.{suffix}", tmp_path / "out", ArchiveLimits())
    assert [(m.display_name, m.size_bytes) for m in result.members] == [("folder/main.txt", 5)]

@pytest.mark.parametrize("member", ["../escape", "/absolute", "a/../../b"])
def test_rejects_traversal_before_writing(member, tmp_path):
    source = make_zip_with_member(member, b"secret")
    with pytest.raises(ArchiveSafetyError, match="unsafe path"):
        extract_archive(source, tmp_path / "out", ArchiveLimits())
    assert not (tmp_path.parent / "escape").exists()
```

Add independent tests for symlink, hardlink, device, encrypted, nested archive, casefold/Unicode-normalized duplicates, 2,001 members, 500 MiB expansion, ratio over 100:1 and a truncated stream.

- [ ] **Step 2: Verify red tests before implementation**

Run: `pytest tests/test_archive_ingestion.py -q`. Expected: FAIL because the extractor does not exist.

- [ ] **Step 3: Implement streaming extraction with independent budgets**

Normalize each display name with NFC and `/`, reject `\`, empty segments, `.`, `..`, drive letters and absolute paths. Check `entry.isfile` and reject link/device types. Never call an archive library's unrestricted `extractall`.

```python
@dataclass(frozen=True)
class ArchiveLimits:
    max_members: int = 2000
    max_expanded_bytes: int = 500 * 1024 * 1024
    max_ratio: float = 100.0

def extract_archive(source: Path, destination: Path, limits: ArchiveLimits) -> ArchiveExtractionResult:
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    budget = ExpansionBudget(limits.max_expanded_bytes, limits.max_ratio, source.stat().st_size)
    with libarchive.file_reader(str(source)) as archive:
        return ArchiveMemberWriter(destination, limits, budget).write(archive)
```

`ArchiveMemberWriter` opens every target with exclusive/no-follow flags, streams actual bytes through a hashing writer, checks actual totals and removes the staging directory on every safety or I/O failure. It rejects nested archive signatures regardless of filename.

- [ ] **Step 4: Run extractor and regression validation tests**

Run: archive tests plus `tests/test_file_validation.py`.
Expected: PASS, including the pre-existing ordinary ZIP rejection test.

- [ ] **Step 5: Commit safe extraction**

```bash
git add backend/requirements.txt backend/app/services/archive_ingestion.py backend/tests/manuscript_pipeline_fixtures.py backend/tests/test_archive_ingestion.py backend/tests/fixtures/archives
git commit -m "feat: safely extract manuscript archive formats" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 4: Local Document Parsing, Source Anchors, Redaction and Duplicate Evidence

**Files:**
- Modify: `backend/requirements.txt`
- Create: `backend/app/services/document_extraction.py`
- Test: `backend/tests/test_document_extraction.py`

**Interfaces:**
- Produces: `SourceAnchor`, `ParsedSection`, `ParsedDocument`, `DuplicateEvidence`, `CredentialFinding`.
- Produces: `parse_document(path: Path, media_type: str) -> ParsedDocument`, `redact_credentials(document: ParsedDocument) -> RedactionResult`, `compare_documents(left, right) -> DuplicateEvidence`.

- [ ] **Step 1: Write failing preservation, locator and credential tests**

Build synthetic DOCX files containing headings, abstract, keywords, two tables, an image and an OMML equation. Add PDF text with page anchors and a DOC fixture converted by LibreOffice.

```python
def test_docx_preserves_structure_and_source_anchors(docx_with_math):
    parsed = parse_document(docx_with_math, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert parsed.title == "Synthetic sensing study"
    assert parsed.table_count == 2
    assert parsed.image_count == 1
    assert parsed.equation_count == 1
    assert parsed.section_named("Abstract").anchor.paragraph_start == 2


def test_redaction_removes_unicode_labeled_secret_from_model_text(metadata_docx):
    parsed = parse_document(metadata_docx, DOCX_MIME)
    redacted = redact_credentials(parsed)
    assert "canary-password-981" not in redacted.model_text
    assert "canary-password-981" not in redacted.audit_summary
    assert redacted.findings[0].category == "password"
```

Add tests for English/Chinese labels, whitespace variants, private keys, bearer tokens, image-only PDF status, and same-content DOCX/PDF with different filenames.

- [ ] **Step 2: Verify red tests**

Run the extraction tests. Expected: FAIL because parser classes are absent.

- [ ] **Step 3: Implement typed parsing without flattening the source DOCX**

`ParsedDocument` retains the original file hash and package counts separately from extracted model text. `python-docx` reads paragraphs/tables; direct OOXML inspection counts `m:oMath` and `m:oMathPara`; relationships locate embedded images. PyMuPDF reads PDF pages and reports empty-text documents as `needs_ocr=true`.

```python
@dataclass(frozen=True)
class SourceAnchor:
    page: int | None
    paragraph_start: int | None
    paragraph_end: int | None
    table_index: int | None

@dataclass(frozen=True)
class ParsedDocument:
    sha256: str
    title: str | None
    sections: tuple[ParsedSection, ...]
    model_text: str
    table_count: int
    image_count: int
    equation_count: int
    needs_ocr: bool
```

Redaction replaces the value, not the entire metadata document, and returns findings with category/source anchor only. `model_text` never contains a detected canary. Duplicate evidence uses normalized title similarity plus body token similarity and page/text hashes; same filename alone is insufficient.

- [ ] **Step 4: Run extraction tests and mypy**

Run: extraction tests and `../.venv/bin/mypy app`.
Expected: PASS with no new type errors.

- [ ] **Step 5: Commit local parsing**

```bash
git add backend/requirements.txt backend/app/services/document_extraction.py backend/tests/test_document_extraction.py backend/tests/manuscript_pipeline_fixtures.py
git commit -m "feat: extract manuscript structure and redact credentials" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 5: Kimi Classification and Metadata Candidate Adapter

**Files:**
- Create: `backend/app/services/manuscript_model.py`
- Modify: `backend/app/schemas/manuscript_pipeline.py`
- Modify: `backend/app/core/config.py`
- Test: `backend/tests/test_manuscript_model.py`

**Interfaces:**
- Produces: `ManuscriptModelClient.classify(payload: ClassificationInput) -> ClassificationResult`.
- Produces: `ManuscriptModelClient.extract_metadata(payload: MetadataExtractionInput) -> MetadataExtractionResult`.
- Produces: `ManuscriptModelClient.draft_material(payload: MaterialDraftInput) -> MaterialDraftResult`.
- Consumes: redacted `ParsedDocument` values and existing Kimi configuration.

- [ ] **Step 1: Write failing HTTP contract and safety tests**

Use a fake `httpx.Client`; do not access the real service.

```python
def test_metadata_response_requires_valid_existing_anchors():
    client = ManuscriptModelClient(http_client=FakeClient({"choices": [{"message": {"content": invalid_anchor_json}}]}))
    with pytest.raises(ManuscriptModelError) as error:
        client.extract_metadata(metadata_input(anchors={"p1", "p2"}))
    assert error.value.code == "MODEL_INVALID_RESPONSE"
    assert error.value.retryable is False


def test_model_request_never_contains_credentials(redacted_input):
    transport = RecordingTransport(valid_classification_response())
    client = ManuscriptModelClient(http_client=httpx.Client(transport=transport))
    client.classify(redacted_input)
    assert "canary-password-981" not in transport.request.content.decode()
```

Add tests for JSON code fences, missing fields, extra fields, wrong enum, NaN confidence, 429, 5xx, connection errors, non-retryable 400, chunk boundaries and refusal to silently truncate oversized input.

- [ ] **Step 2: Verify red tests**

Run the model adapter tests. Expected: FAIL because the adapter does not exist.

- [ ] **Step 3: Implement strict prompts and response validation**

Use temperature zero and `response_format={"type":"json_object"}` supported by the existing provider. Prompt with explicit document/category enums and allowed field paths. Return only Pydantic objects, never merged dicts.

```python
class ManuscriptModelClient:
    def extract_metadata(self, payload: MetadataExtractionInput) -> MetadataExtractionResult:
        body = self._post_json("/chat/completions", {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": METADATA_INSTRUCTIONS},
                {"role": "user", "content": payload.model_dump_json()},
            ],
        })
        content = body["choices"][0]["message"]["content"]
        result = MetadataExtractionResult.model_validate_json(strip_code_fence(content))
        self.anchor_validator.validate(result.candidates, payload.allowed_anchors)
        return result
```

Chunk only at parsed section boundaries. If a single section exceeds the configured input budget, return `MODEL_INPUT_TOO_LARGE`; do not cut it silently. Keep retry policy in `_post_json`, with distinct rate-limit, server, connection and rejection errors.

- [ ] **Step 4: Verify model adapter and log redaction tests**

Run model tests and audit/logging regression tests.
Expected: PASS; recording transport and captured logs contain no canary.

- [ ] **Step 5: Commit the model adapter**

```bash
git add backend/app/services/manuscript_model.py backend/app/schemas/manuscript_pipeline.py backend/app/core/config.py backend/tests/test_manuscript_model.py
git commit -m "feat: add validated manuscript metadata model adapter" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 6: Import Analysis Worker and Generalized Classification

**Files:**
- Create: `backend/app/workers/manuscript_worker.py`
- Create: `backend/app/workers/run_manuscript_worker.py`
- Modify: `backend/app/services/manuscript_imports.py`
- Test: `backend/tests/test_manuscript_import_worker.py`

**Interfaces:**
- Consumes: Tasks 2–5 extraction/model interfaces.
- Produces: `ManuscriptWorker.process_import(job_id: str) -> None` and `ManuscriptWorker.claim_next() -> bool`.
- Produces: persisted items/candidates and `AWAITING_REVIEW` jobs.

- [ ] **Step 1: Write failing end-to-end worker tests with fake model outputs**

```python
def test_similar_archives_do_not_depend_on_sample_names(db_session, import_job_factory, fake_model):
    first = import_job_factory(files=["random-a.docx", "notes.docx"], title="Study A")
    second = import_job_factory(files=["nested/unknown.bin", "x.docx"], title="Study B")
    worker = ManuscriptWorker(db_session, model=fake_model, converter=FakeConverter())
    worker.process_import(first.id)
    worker.process_import(second.id)
    assert db_session.get(ManuscriptImportJob, first.id).status == "AWAITING_REVIEW"
    assert db_session.get(ManuscriptImportJob, second.id).status == "AWAITING_REVIEW"


def test_ambiguous_main_manuscript_requires_review(db_session, import_job_factory, fake_model):
    job = import_job_factory(files=["a.docx", "b.docx"], ambiguous_main=True)
    ManuscriptWorker(db_session, model=fake_model).process_import(job.id)
    items = import_items(db_session, job.id)
    assert sum(item.kind == ImportItemKind.MAIN_MANUSCRIPT for item in items) == 0
    assert job_review(db_session, job.id).requires_main_selection is True
```

Add tests for no PDF, multiple metadata files, mixed languages, changed folder/order, one unparsable member, sensitive member suppression, duplicate grouping, leases, cancel, retry and checkpoint restart.

- [ ] **Step 2: Verify red tests**

Run the worker tests. Expected: FAIL because `ManuscriptWorker` is absent.

- [ ] **Step 3: Implement staged processing and heuristic arbitration**

Worker stages are idempotent: archive extraction recreates missing staging from the original hash; parsing is content addressed; item upserts use `(job_id, member_sha256)`; candidate upserts use `(item_id, field_path, value_hash)`.

Select a main manuscript only when local evidence and model classification agree above 0.85 and the runner-up is at least 0.15 lower. Otherwise expose candidates without auto-selecting. Never promote credentials or metadata-only documents.

```python
def arbitrate_main_manuscript(scores: list[MainCandidateScore]) -> MainSelection:
    ordered = sorted(scores, key=lambda item: item.combined, reverse=True)
    if not ordered or ordered[0].combined < 0.85:
        return MainSelection(selected=None, requires_review=True)
    if len(ordered) > 1 and ordered[0].combined - ordered[1].combined < 0.15:
        return MainSelection(selected=None, requires_review=True)
    return MainSelection(selected=ordered[0].item_id, requires_review=False)
```

Mark `AWAITING_REVIEW` only after all items/candidates and the review summary commit. Audit stage, hashes and counts without source text.

- [ ] **Step 4: Run worker and failure-recovery tests**

Run import worker tests plus discovery/registration worker tests to ensure no shared-state regression.
Expected: PASS.

- [ ] **Step 5: Commit analysis processing**

```bash
git add backend/app/workers backend/app/services/manuscript_imports.py backend/tests/test_manuscript_import_worker.py
git commit -m "feat: analyze manuscript archives asynchronously" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 7: Candidate Review and Transactional Manuscript Commit

**Files:**
- Modify: `backend/app/services/manuscript_imports.py`
- Modify: `backend/app/api/v1/manuscript_imports.py`
- Modify: `backend/app/services/files.py`
- Test: `backend/tests/test_manuscript_import_review.py`

**Interfaces:**
- Produces: `get_review(job_id) -> ImportReviewResponse`, `update_item`, `update_candidate`, `confirm_import`.
- Produces: review PATCH routes and `POST /api/v1/manuscript-imports/{job_id}/confirm`.
- Consumes: existing manuscript creation/version, authorship and file registration services.

- [ ] **Step 1: Write failing review, no-overwrite and atomicity tests**

```python
def test_confirm_creates_manuscript_only_from_accepted_candidates(client, operator_context, reviewed_job):
    response = client.post(f"/api/v1/manuscript-imports/{reviewed_job.id}/confirm")
    assert response.status_code == 201, response.text
    manuscript = client.get(f"/api/v1/manuscripts/{response.json()['manuscript_id']}").json()
    assert manuscript["title"] == "Accepted title"
    assert manuscript["abstract"] != "Rejected abstract"
    assert "canary-password-981" not in response.text


def test_failed_file_registration_rolls_back_new_manuscript(client, reviewed_job, monkeypatch):
    monkeypatch.setattr(FileService, "register_staged_member", fail_after_first_member)
    response = client.post(f"/api/v1/manuscript-imports/{reviewed_job.id}/confirm")
    assert response.status_code == 500
    assert count_manuscripts_with_title("Accepted title") == 0
```

Add tests for modifying classifications, multiple candidate selection, existing manuscript new version, manually edited field protection, ORCID/email/name+affiliation matching, new-author permission, owner requirement, main-selection requirement, concurrent confirm and idempotency.

- [ ] **Step 2: Verify red tests**

Run review tests. Expected: FAIL on missing routes/methods.

- [ ] **Step 3: Implement field-scoped review and formal commit**

Review responses include candidate values only for non-sensitive fields. Sensitive items return category and quarantine status without extracted values. Candidate edits set `review_status=EDITED` and preserve original candidate/source hash.

Add `FileService.register_staged_member(...)` using the same controlled formal storage, validation, family/version, audit and compensation behavior as upload. Do not relax ordinary upload allowlists.

`confirm_import` locks the job and target manuscript, revalidates all permissions and review requirements, applies accepted values through existing manuscript services, registers accepted source members, writes source mappings and creates a generation job. It rejects a second confirmation unless returning the already committed result.

- [ ] **Step 4: Verify review and all existing manuscript/file tests**

Run: review tests, `test_manuscripts_api.py`, `test_files_api.py`, `test_file_failures.py`, `test_manuscript_concurrency.py`.
Expected: PASS with no regression to existing single-file behavior.

- [ ] **Step 5: Commit formal import review**

```bash
git add backend/app/api/v1/manuscript_imports.py backend/app/services/manuscript_imports.py backend/app/services/files.py backend/tests/test_manuscript_import_review.py
git commit -m "feat: review and commit manuscript archive metadata" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 8: Structured Content Builders for Eight Document Types

**Files:**
- Create: `backend/app/services/document_templates.py`
- Modify: `backend/app/schemas/manuscript_pipeline.py`
- Test: `backend/tests/test_document_templates.py`

**Interfaces:**
- Produces: `DocumentContent` union and `build_document(document_type, context, draft=None) -> DocumentBuildResult`.
- Produces: `DocumentBuildResult(content, issues, status)` and `validate_for_approval(content) -> list[DocumentIssue]`.
- Consumes: committed manuscript/version metadata and validated model drafts.

- [ ] **Step 1: Write failing non-fabrication and completeness tests**

```python
@pytest.mark.parametrize("document_type", list(DocumentType))
def test_builds_all_document_types(document_type, manuscript_context):
    result = build_document(document_type, manuscript_context)
    assert result.content.document_type == document_type


def test_missing_legal_facts_remain_pending(manuscript_context):
    cover = build_document(DocumentType.COVER_LETTER, manuscript_context)
    ethics = build_document(DocumentType.ETHICS, manuscript_context)
    permission = build_document(DocumentType.PERMISSION, manuscript_context)
    coi = build_document(DocumentType.CONFLICT_OF_INTEREST, manuscript_context)
    assert any(issue.code == "REVIEWERS_REQUIRED" for issue in cover.issues)
    assert "PENDING" in ethics.content.statement
    assert "PENDING" in permission.content.statement
    assert coi.content.confirmed_declaration is None
```

Add tests for supported Highlights claims, 3–5 highlight count, CRediT matrix validation, explicit omit-reviewers choice, explicit not-applicable choice, source-language manuscript, English default materials and graphical layout with/without an image.

- [ ] **Step 2: Verify red tests**

Run template tests. Expected: FAIL because builders do not exist.

- [ ] **Step 3: Implement discriminated Pydantic content models and deterministic builders**

Define a separate content model for each document type with `document_type` as the discriminator. Use shared `PendingValue`, `SourceReference`, `Reviewer`, `CreditAssignment`, `PermissionEntry`, `GraphicalBlock` and `DocumentIssue` models. The builder copies accepted metadata and model drafts, adds pending values for absent facts, and returns issues without calling the model itself.

```python
def build_document(document_type: DocumentType, context: DocumentContext,
                   draft: MaterialDraftResult | None = None) -> DocumentBuildResult:
    builder = BUILDERS[document_type]
    content = builder.build(context, draft)
    issues = validate_document_content(content, context)
    status = DocumentStatus.NEEDS_INPUT if any(i.blocking for i in issues) else DocumentStatus.DRAFT
    return DocumentBuildResult(content=content, issues=issues, status=status)
```

The COI builder requires an explicit confirmed declaration. The ethics and permission builders link evidence IDs but never create evidence text. Highlights accept only statements traceable to supplied source anchors.

- [ ] **Step 4: Run content and schema validation tests**

Run template tests and `test_schema_constraints.py`.
Expected: PASS.

- [ ] **Step 5: Commit document content rules**

```bash
git add backend/app/services/document_templates.py backend/app/schemas/manuscript_pipeline.py backend/tests/test_document_templates.py
git commit -m "feat: build eight structured manuscript document types" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 9: DOCX Rendering, LibreOffice PDF Conversion and Main Manuscript Preservation

**Files:**
- Create: `backend/app/services/document_rendering.py`
- Test: `backend/tests/test_document_rendering.py`

**Interfaces:**
- Produces: `RenderedDocument(docx_path, pdf_path, docx_sha256, pdf_sha256, metrics)`.
- Produces: `render_document(document: ManuscriptDocument, source: Path | None, destination: Path, draft: bool) -> RenderedDocument`.
- Consumes: Task 8 content models and committed original manuscript files.

- [ ] **Step 1: Write failing rendering and preservation tests**

```python
def test_main_manuscript_preserves_complex_ooxml(source_docx, tmp_path):
    document = logical_document(DocumentType.MANUSCRIPT, {})
    result = render_document(document, source_docx, tmp_path / "render", draft=True)
    assert package_metrics(result.docx_path)["tables"] == package_metrics(source_docx)["tables"]
    assert package_metrics(result.docx_path)["images"] == package_metrics(source_docx)["images"]
    assert package_metrics(result.docx_path)["equations"] == package_metrics(source_docx)["equations"]
    assert result.pdf_path.read_bytes().startswith(b"%PDF-")


def test_stale_pdf_is_never_returned_after_libreoffice_failure(source_docx, tmp_path, monkeypatch):
    monkeypatch.setattr(DocumentRenderer, "_run_libreoffice", write_stale_pdf_and_fail)
    with pytest.raises(RenderingError, match="conversion failed"):
        render_document(logical_document(DocumentType.MANUSCRIPT, {}), source_docx, tmp_path / "new", True)
```

Add tests for DRAFT watermark, yellow pending runs, landscape graphical abstract, page/text equivalence, empty output, timeout, process-group cleanup and concurrent renders using separate profiles.

- [ ] **Step 2: Verify red tests**

Run rendering tests. Expected: FAIL because renderer is absent.

- [ ] **Step 3: Implement source-preserving DOCX rendering and fresh PDF conversion**

For `MANUSCRIPT`, copy the original DOCX package into a new destination and modify only approved styles/declaration sections. Do not rebuild it from extracted text. Use python-docx for the other seven templates, with A4 dimensions, common styles, tables, images and graphical blocks.

For each conversion create a new empty output directory and LibreOffice profile, invoke `soffice --headless --norestore --nolockcheck --nodefault --nofirststartwizard -env:UserInstallation=<profile> --convert-to pdf --outdir <fresh-output> <docx>`, disable external links/macros in the profile, set a timeout and terminate the whole process group on failure.

```python
@dataclass(frozen=True)
class RenderedDocument:
    docx_path: Path
    pdf_path: Path
    docx_sha256: str
    pdf_sha256: str
    metrics: RenderMetrics
```

Validate fresh modification time, nonzero bytes, SHA-256, PDF header/EOF, page count, normalized text presence and expected source package metrics. Never use a PDF from an earlier render directory.

- [ ] **Step 4: Run rendering tests with real local LibreOffice**

Run rendering tests. Expected: PASS; generated files open successfully and preservation assertions hold.

- [ ] **Step 5: Commit the renderer**

```bash
git add backend/app/services/document_rendering.py backend/tests/test_document_rendering.py backend/tests/manuscript_pipeline_fixtures.py
git commit -m "feat: render manuscript DOCX and PDF renditions" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 10: Generation Worker, Document Editing, Approval and Rendition Persistence

**Files:**
- Modify: `backend/app/services/manuscript_documents.py`
- Modify: `backend/app/workers/manuscript_worker.py`
- Create: `backend/app/api/v1/manuscript_documents.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Test: `backend/tests/test_manuscript_documents_api.py`
- Test: `backend/tests/test_manuscript_generation_worker.py`

**Interfaces:**
- Produces: list/get/generate/update/approve/regenerate document APIs.
- Produces: `ManuscriptDocumentService.update_content(document_id, content, expected_version)` and `approve(document_id, expected_version)`.
- Consumes: Tasks 8–9 builders/renderer and existing formal file storage/download.

- [ ] **Step 1: Write failing generation, pairing and approval-race tests**

```python
def test_generates_sixteen_renditions(client, operator_context, committed_import):
    response = client.post(
        f"/api/v1/manuscripts/{committed_import.manuscript_id}/versions/{committed_import.version_id}/documents/generate",
        json={"idempotency_key": "generate-eight-docs-01"},
    )
    assert response.status_code == 202
    run_manuscript_workers_until_idle()
    documents = client.get(response.json()["documents_url"]).json()["items"]
    assert len(documents) == 8
    assert sum(len(item["renditions"]) for item in documents) == 16


def test_stale_approval_cannot_approve_regenerated_content(client, document_with_two_versions):
    stale_id = document_with_two_versions.approved_parent_id
    response = client.post(f"/api/v1/manuscript-documents/{stale_id}/approve", json={"expected_version": 1})
    assert response.status_code == 409
    assert response.json()["code"] == "DOCUMENT_VERSION_CONFLICT"
```

Add tests for pending approval rejection, explicit not-applicable approval, immutable approved updates, versioned edits, regeneration supersession, rendition download integrity, cancellation, renderer retry, idempotency and cross-author access.

- [ ] **Step 2: Verify red tests**

Run the two new test files. Expected: FAIL because document APIs are absent.

- [ ] **Step 3: Implement leased generation and version-checked mutations**

Worker claims generation jobs, obtains model drafts when required, builds all eight logical versions, renders each into isolated staging, registers both files and commits rendition links. A failed document records its own error while unrelated documents may complete; the generation job reports partial completion accurately.

Update and approve lock the document row and compare both logical version and content hash. Updates to an approved document create a child `DRAFT`; never mutate it. Approval re-runs blocking validation, marks the parent `SUPERSEDED` when applicable and produces fresh non-draft renditions before setting `APPROVED`.

- [ ] **Step 4: Run document, worker, API and download tests**

Run both new files plus file download/integrity and concurrency suites.
Expected: PASS; exactly 8 logical documents and 16 current renditions for a complete generation.

- [ ] **Step 5: Commit document generation and approval**

```bash
git add backend/app/api/v1/manuscript_documents.py backend/app/services/manuscript_documents.py backend/app/workers/manuscript_worker.py backend/app/main.py backend/app/api/v1/contract_manifest.py backend/tests/test_manuscript_documents_api.py backend/tests/test_manuscript_generation_worker.py
git commit -m "feat: generate and approve versioned manuscript documents" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 11: Typed Frontend Client, Archive Upload and Four-Stage Navigation

**Files:**
- Create: `frontend/src/api/manuscriptPipeline.ts`
- Create: `frontend/src/views/manuscripts/ManuscriptPipelineView.vue`
- Create: `frontend/src/components/manuscripts/ArchiveUploadStep.vue`
- Modify: `frontend/src/router/index.ts`
- Modify: `frontend/src/views/manuscripts/ManuscriptListView.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.vue`
- Test: `frontend/src/views/manuscripts/ManuscriptPipelineView.test.ts`

**Interfaces:**
- Produces: typed job/item/candidate/document/rendition DTOs and API functions matching Tasks 2, 7 and 10.
- Produces: `/manuscripts/imports/:jobId` workflow route and list/detail archive entry points.

- [ ] **Step 1: Write failing upload and navigation tests**

```typescript
it('uploads an archive and enters the review workflow', async () => {
  const wrapper = mountListWithArchiveResponse({ id: 'job-1', status: 'PENDING', current_step: 'UPLOADED' })
  await wrapper.get('[data-test="open-archive-import"]').trigger('click')
  await wrapper.get('[data-test="archive-file"]').setValue(new File(['zip'], 'varying-name.zip'))
  await wrapper.get('[data-test="archive-owner"]').setValue('a1')
  await wrapper.get('[data-test="start-archive-import"]').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/manuscripts/imports/job-1')
  expect(lastRequest().data.get('owner_author_id')).toBe('a1')
})
```

Also test manual creation remains available, existing detail import, accepted extensions, duplicate-click prevention, upload progress and background continuation.

- [ ] **Step 2: Verify red tests**

Run `npm --prefix frontend test -- src/views/manuscripts/ManuscriptPipelineView.test.ts`.
Expected: FAIL because controls/route do not exist.

- [ ] **Step 3: Implement typed APIs and the upload step**

Use `FormData` with `archive`, `owner_author_id`, optional `manuscript_id` and a generated idempotency key reused only for the same file/owner attempt. The workflow coordinator owns `job`, `stage`, `loadSequence` and polling; child components receive props and emit events rather than issuing competing job requests.

```typescript
export async function createManuscriptImport(input: ArchiveImportInput): Promise<ImportJob> {
  const data = new FormData()
  data.append('archive', input.archive)
  data.append('owner_author_id', input.ownerAuthorId)
  data.append('idempotency_key', input.idempotencyKey)
  if (input.manuscriptId) data.append('manuscript_id', input.manuscriptId)
  const response = await api.post<ImportJob>('/manuscript-imports', data, { onUploadProgress: input.onUploadProgress })
  return response.data
}
```

- [ ] **Step 4: Run focused and existing manuscript UI tests**

Run the new test plus list/detail/router tests and `npm --prefix frontend run build`.
Expected: PASS.

- [ ] **Step 5: Commit archive entry and workflow shell**

```bash
git add frontend/src/api/manuscriptPipeline.ts frontend/src/views/manuscripts frontend/src/components/manuscripts frontend/src/router/index.ts
git commit -m "feat: add manuscript archive upload workflow" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 12: Three-Column Archive Review and Metadata Confirmation UI

**Files:**
- Create: `frontend/src/components/manuscripts/ImportReviewStep.vue`
- Create: `frontend/src/components/manuscripts/MetadataCandidateField.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptPipelineView.vue`
- Test: `frontend/src/components/manuscripts/ImportReviewStep.test.ts`

**Interfaces:**
- Consumes: `ImportReviewResponse`, item/candidate PATCH APIs and confirm endpoint.
- Produces: accessible classification, source-anchor, candidate-selection, author-match and confirmation interactions.

- [ ] **Step 1: Write failing review and secret-isolation tests**

```typescript
it('reviews classifications and confirms accepted metadata without exposing secrets', async () => {
  const wrapper = mount(ImportReviewStep, { props: { review: reviewFixture() } })
  expect(wrapper.text()).toContain('敏感内容已隔离')
  expect(wrapper.text()).not.toContain('canary-password-981')
  await wrapper.get('[data-test="candidate-title-accepted"]').trigger('click')
  await wrapper.get('[data-test="item-main-selection"]').setValue('item-main')
  await wrapper.get('[data-test="confirm-archive-import"]').trigger('click')
  await flushPromises()
  expect(lastConfirmRequest().url).toBe('/manuscript-imports/job-1/confirm')
})
```

Add tests for multiple main candidates, changed filenames/folders, candidate editing/rejection, author match selection, source anchors, unknown member handling, blocked confirm reasons, dirty guard and stale PATCH responses.

- [ ] **Step 2: Verify red tests**

Run the review component test. Expected: FAIL because the component does not exist.

- [ ] **Step 3: Implement the three-column review and field provenance**

Use semantic buttons/lists rather than clickable `<div>` elements. Classification selects include every `ImportItemKind`; source anchors display page/paragraph labels only. Candidate editing retains original value/source and emits the expected candidate version. The sensitive panel never receives raw extracted credential text from the API.

- [ ] **Step 4: Run review, workflow and accessibility-oriented tests**

Run review and workflow tests, then all manuscript frontend tests.
Expected: PASS.

- [ ] **Step 5: Commit the review workspace**

```bash
git add frontend/src/components/manuscripts frontend/src/views/manuscripts/ManuscriptPipelineView.vue
git commit -m "feat: review extracted manuscript metadata and files" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 13: Eight-Document Grid, Structured Editors, Approval and Export UI

**Files:**
- Create: `frontend/src/components/manuscripts/DocumentGrid.vue`
- Create: `frontend/src/components/manuscripts/DocumentEditor.vue`
- Create: `frontend/src/components/manuscripts/DocumentApprovalPanel.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptPipelineView.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.vue`
- Test: `frontend/src/components/manuscripts/DocumentGrid.test.ts`
- Test: `frontend/src/components/manuscripts/DocumentEditor.test.ts`

**Interfaces:**
- Consumes: document list/content/update/approve/regenerate APIs and existing file download.
- Produces: eight-card grid, type-specific editors, blocking issues, DRAFT labels and version history.

- [ ] **Step 1: Write failing eight-document and race tests**

```typescript
it('shows all eight document types with DOCX and PDF actions', () => {
  const wrapper = mount(DocumentGrid, { props: { documents: eightDocumentFixtures() } })
  expect(wrapper.findAll('[data-test^="document-card-"]')).toHaveLength(8)
  expect(wrapper.findAll('[data-test$="-download-docx"]')).toHaveLength(8)
  expect(wrapper.findAll('[data-test$="-download-pdf"]')).toHaveLength(8)
})

it('ignores a late poll after selecting a newer document version', async () => {
  const deferred = deferredDocumentResponse()
  const wrapper = mountPipelineWithDeferredPoll(deferred.promise)
  await selectDocumentVersion(wrapper, 2)
  deferred.resolve(documentResponseVersion1())
  await flushPromises()
  expect(wrapper.get('[data-test="document-version"]').text()).toContain('2')
})
```

Add tests for CRediT matrix, Highlights list, reviewer omission confirmation, graphical layout, pending issues, DRAFT watermark label, approved immutability, regenerate confirmation, stale approval conflict and mobile layout.

- [ ] **Step 2: Verify red tests**

Run both new component tests. Expected: FAIL because components do not exist.

- [ ] **Step 3: Implement type-specific editors and guarded document state**

`DocumentEditor` switches on `DocumentType`; do not use one unconstrained JSON textarea. Manuscript shows structure/PDF preview and replacement-DOCX upload. CRediT uses checkboxes/matrix, Highlights uses ordered text inputs, and Graphical Abstract uses text/image/layout controls.

The coordinator increments a sequence on job/document/version changes and clears pending approvals on refresh. It sends `expected_version` for mutations and surfaces 409 as a refresh-required state.

- [ ] **Step 4: Run all frontend tests, build and visual checks**

Run `npm --prefix frontend test` and `npm --prefix frontend run build`; use the project Chrome driver for desktop/mobile and inspect screenshots.
Expected: PASS and eight cards/readable statuses at both sizes.

- [ ] **Step 5: Commit document workspace**

```bash
git add frontend/src/components/manuscripts frontend/src/views/manuscripts
git commit -m "feat: manage generated manuscript documents and exports" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 14: Runtime Dependencies, Readiness, OpenAPI and launchd Service

**Files:**
- Create: `scripts/dev_manuscript_worker.sh`
- Modify: `scripts/dev_services.sh`
- Modify: `backend/app/api/v1/readiness.py`
- Modify: `backend/app/core/config.py`
- Modify: `backend/requirements-dev.txt`
- Modify: `docs/operations.md`
- Modify: `docs/security.md`
- Modify: `.env.example`
- Modify: `docs/api/v0.1-openapi.json`
- Test: `backend/tests/test_manuscript_pipeline_readiness.py`

**Interfaces:**
- Produces: production worker entry point, dependency readiness summary and documented limits/configuration.
- Consumes: all previous backend routes and worker entry point.

- [ ] **Step 1: Write failing readiness and service-configuration tests**

```python
def test_readiness_reports_missing_libreoffice_without_exposing_paths(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "soffice" else "/usr/bin/tool")
    result = manuscript_pipeline_readiness()
    assert result["libreoffice"] == "unavailable"
    assert "path" not in json.dumps(result).lower()
```

Add checks for libarchive import, Kimi configuration presence without key exposure, staging root separation, and launchd label `com.academic-submission-agent.manuscript-worker`.

- [ ] **Step 2: Verify red tests**

Run readiness tests and inspect `scripts/dev_services.sh status`. Expected: new checks fail before implementation.

- [ ] **Step 3: Implement service lifecycle and documentation**

The worker script executes `.venv/bin/python -m app.workers.run_manuscript_worker`. Extend service creation/restart/status/stop symmetrically without changing existing labels. Readiness returns capability states, not secrets or absolute paths. Document archive limits, external model data use, redaction, LibreOffice isolation, backup implications and recovery.

Regenerate and validate OpenAPI rather than editing generated JSON manually.

- [ ] **Step 4: Run readiness, contract and service tests**

Run readiness, OpenAPI and service tests; then use `scripts/dev_services.sh restart` during final local verification and confirm one listener per web port and one manuscript worker process.
Expected: PASS.

- [ ] **Step 5: Commit runtime integration**

```bash
git add scripts backend/app/api/v1/readiness.py backend/app/core/config.py backend/requirements-dev.txt docs .env.example
git commit -m "ops: run and document manuscript document worker" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

### Task 15: Synthetic Corpus, Local Real-Sample Acceptance and Full Verification

**Files:**
- Create: `backend/tests/test_manuscript_pipeline_acceptance.py`
- Create: `backend/tests/fixtures/manuscripts/README.md`
- Modify: `README.md`
- Create: `docs/acceptance-manuscript-pipeline.md`
- Test only; no real source archive or generated real manuscript enters git.

**Interfaces:**
- Consumes: the complete system.
- Produces: repeatable synthetic end-to-end proof and a local acceptance checklist for varying real archives.

- [ ] **Step 1: Write failing full-pipeline acceptance tests**

Use the fake model and real parsers/renderer. Vary filenames, folder depth, member order, language and optional files. Assert 8 documents/16 renditions, accepted metadata, pending facts, secret canary absence and main OOXML metrics.

```python
def test_archive_to_sixteen_renditions_end_to_end(db_session, client, operator_context, synthetic_similar_archive):
    created = create_import(client, synthetic_similar_archive)
    run_import_worker_until_review(created.id)
    accept_required_review(client, created.id)
    committed = confirm_import(client, created.id)
    run_generation_until_complete(committed.version_id)
    documents = list_documents(client, committed)
    assert len(documents) == 8
    assert sum(len(document.renditions) for document in documents) == 16
    assert_secret_canary_absent_everywhere(committed)
    assert_main_package_counts_match_source(committed)
```

Add a second parametrized case with no PDF, multiple metadata documents and three possible manuscripts requiring explicit selection.

- [ ] **Step 2: Run acceptance tests and verify any failure is resolved before real data**

Run: `pytest tests/test_manuscript_pipeline_acceptance.py -q`.
Expected: initially FAIL if an integration gap remains; fix the owning component under its regression test, then rerun until PASS.

- [ ] **Step 3: Run complete automated verification**

```bash
cd backend && ../.venv/bin/ruff check app tests && ../.venv/bin/mypy app
cd .. && bash scripts/verify.sh
```

Expected: complete backend suite and coverage, deterministic OpenAPI, Newman, frontend tests/coverage and production build all pass. Any unrelated pre-existing failure is reported by exact test name rather than hidden.

- [ ] **Step 4: Run local real-sample acceptance without publishing it**

Restart services with launchd. Import the user-supplied archive through the local UI with the real configured Kimi only after synthetic acceptance is green. Verify duplicate DOCX/PDF handling, author metadata candidates, secret quarantine, eight documents and 16 renditions. Download and open the generated main DOCX/PDF; compare tables, images, equations and references with the source. Record only hashes, counts, statuses and non-sensitive findings in `docs/acceptance-manuscript-pipeline.md`.

- [ ] **Step 5: Run independent review and commit final acceptance artifacts**

Request whole-branch review covering archive safety, permissions, credential redaction, transactionality, OOXML preservation, approval races and frontend polling. Fix Critical/Important findings with regression tests and rerun affected suites plus full verification.

```bash
git add backend/tests/test_manuscript_pipeline_acceptance.py backend/tests/fixtures/manuscripts/README.md README.md docs/acceptance-manuscript-pipeline.md
git commit -m "test: verify manuscript archive document pipeline" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```
