from dataclasses import replace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.models import Manuscript
from app.schemas.manuscript_pipeline import (
    CreditAssignment,
    DocumentType,
    MaterialDraftResult,
)
from app.services.document_templates import (
    AuthorContext,
    DocumentContext,
    build_document,
    validate_for_approval,
)


@pytest.fixture
def manuscript_context(owner):
    manuscript = Manuscript(
        id=str(uuid4()),
        internal_number="MS-TEMPLATE",
        owner_author_id=owner.id,
        title="Synthetic study",
        abstract="Synthetic abstract",
        keywords=["synthetic"],
        article_type="research",
        language="en",
    )
    return DocumentContext(
        manuscript=manuscript,
        authors=[
            AuthorContext(
                author_id=owner.id,
                display_name="Synthetic Author",
                email="author@example.org",
                affiliation="Synthetic University",
                is_corresponding=True,
            )
        ],
        source_file_id=str(uuid4()),
    )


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
    assert validate_for_approval(coi.content)


def test_cover_letter_is_generic_until_actual_submission(manuscript_context):
    imported_context = replace(
        manuscript_context,
        target_journal="Imported Journal",
        editor="Imported Editor",
    )

    cover = build_document(DocumentType.COVER_LETTER, imported_context)

    assert cover.content.target_journal == ""
    assert cover.content.editor == ""
    assert all(issue.code != "TARGET_JOURNAL_REQUIRED" for issue in cover.issues)


def test_highlights_require_three_to_five_traceable_items(manuscript_context):
    draft = MaterialDraftResult(
        document_type=DocumentType.HIGHLIGHTS,
        content={"items": ["First result", "Second result", "Third result"]},
        source_anchors=["p1", "p1", "p2"],
    )
    result = build_document(DocumentType.HIGHLIGHTS, manuscript_context, draft)
    assert result.content.items == ["First result", "Second result", "Third result"]
    assert validate_for_approval(result.content) == []

    unlocated = MaterialDraftResult(
        document_type=DocumentType.HIGHLIGHTS,
        content={"items": ["One", "Two", "Three"]},
        source_anchors=[],
    )
    unlocated_result = build_document(DocumentType.HIGHLIGHTS, manuscript_context, unlocated)
    assert all(issue.code != "HIGHLIGHT_SOURCE_REQUIRED" for issue in unlocated_result.issues)
    assert validate_for_approval(unlocated_result.content) == []


def test_credit_role_matrix_rejects_unknown_roles():
    with pytest.raises(ValidationError):
        CreditAssignment(
            author_id=uuid4(), author_name="Author", roles=["Invented role"]
        )


def test_explicit_omissions_and_not_applicable_choices(manuscript_context):
    cover_context = replace(
        manuscript_context,
        target_journal="Synthetic Journal",
        omit_reviewers=True,
        originality_confirmed=True,
    )
    cover = build_document(DocumentType.COVER_LETTER, cover_context)
    assert all(issue.code != "REVIEWERS_REQUIRED" for issue in cover.issues)

    na_context = replace(
        manuscript_context,
        ethics_not_applicable=True,
        permission_not_applicable=True,
    )
    ethics = build_document(DocumentType.ETHICS, na_context)
    permission = build_document(DocumentType.PERMISSION, na_context)
    assert "PENDING" not in ethics.content.statement
    assert "PENDING" not in permission.content.statement
    assert validate_for_approval(ethics.content) == []
    assert validate_for_approval(permission.content) == []


def test_manuscript_keeps_source_language(manuscript_context):
    manuscript_context.manuscript.language = "zh"
    result = build_document(DocumentType.MANUSCRIPT, manuscript_context)
    assert result.content.language == "zh"


def test_graphical_abstract_supports_image_or_confirmed_flow_layout(manuscript_context):
    missing = build_document(DocumentType.GRAPHICAL_ABSTRACT, manuscript_context)
    assert "PENDING" in missing.content.caption

    draft = MaterialDraftResult(
        document_type=DocumentType.GRAPHICAL_ABSTRACT,
        content={
            "caption": "Synthetic monitoring pipeline",
            "blocks": [
                {"kind": "flow", "text": "Collect", "position": 1},
                {"kind": "flow", "text": "Fuse", "position": 2},
                {"kind": "flow", "text": "Monitor", "position": 3},
            ],
        },
        source_anchors=["p1", "p1", "p1"],
    )
    context = replace(manuscript_context, graphical_layout_confirmed=True)
    result = build_document(DocumentType.GRAPHICAL_ABSTRACT, context, draft)
    assert result.content.landscape is True
    assert len(result.content.blocks) == 3
    assert validate_for_approval(result.content) == []
