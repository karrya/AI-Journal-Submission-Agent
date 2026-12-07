"""Deterministic structured content for the eight manuscript document types."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID
from typing import cast

from app.models import Manuscript
from app.schemas.manuscript_pipeline import (
    AuthorContributionContent,
    ConflictOfInterestContent,
    CoverLetterContent,
    CreditAssignment,
    DocumentContent,
    DocumentIssue,
    DocumentStatus,
    DocumentType,
    EthicsContent,
    GraphicalAbstractContent,
    GraphicalBlock,
    HighlightsContent,
    ManuscriptContent,
    MaterialDraftResult,
    PermissionContent,
    PermissionEntry,
    Reviewer,
)


@dataclass(frozen=True)
class AuthorContext:
    author_id: str
    display_name: str
    email: str = ""
    affiliation: str = ""
    is_corresponding: bool = False


@dataclass(frozen=True)
class DocumentContext:
    manuscript: Manuscript
    authors: list[AuthorContext]
    source_file_id: str | None = None
    target_journal: str = ""
    editor: str = ""
    reviewers: list[Reviewer] = field(default_factory=list)
    omit_reviewers: bool = False
    originality_confirmed: bool = False
    credit_assignments: list[CreditAssignment] = field(default_factory=list)
    credit_confirmed: bool = False
    ethics_not_applicable: bool = False
    ethics_evidence_file_ids: list[UUID] = field(default_factory=list)
    permission_not_applicable: bool = False
    permission_statement: str | None = None
    permission_entries: list[PermissionEntry] = field(default_factory=list)
    graphical_image_id: UUID | None = None
    graphical_layout_confirmed: bool = False


@dataclass(frozen=True)
class DocumentBuildResult:
    content: DocumentContent
    issues: list[DocumentIssue]
    status: DocumentStatus


def _issue(code: str, message: str, field_path: str = "") -> DocumentIssue:
    return DocumentIssue(code=code, message=message, field_path=field_path)


def _build_manuscript(context: DocumentContext, draft) -> ManuscriptContent:
    return ManuscriptContent(
        title=context.manuscript.title,
        source_file_id=UUID(context.source_file_id) if context.source_file_id else UUID(int=0),
        language=context.manuscript.language,
        declarations={
            "funding": context.manuscript.funding_statement,
            "acknowledgements": context.manuscript.acknowledgements,
            "conflict_of_interest": context.manuscript.conflict_of_interest_statement,
            "author_contributions": context.manuscript.author_contributions,
            "ethics": context.manuscript.ethics_statement,
            "data_availability": context.manuscript.data_availability_statement,
        },
    )


def _build_cover(context: DocumentContext, draft) -> CoverLetterContent:
    corresponding = next((author for author in context.authors if author.is_corresponding), None)
    content = draft.content if draft else {}
    return CoverLetterContent(
        title=f"Cover Letter — {context.manuscript.title}",
        date=datetime.now(UTC).date().isoformat(),
        target_journal=context.target_journal,
        editor=context.editor,
        manuscript_title=context.manuscript.title,
        highlights=[str(item) for item in content.get("highlights", [])],
        reviewers=context.reviewers,
        omit_reviewers=context.omit_reviewers,
        originality_confirmed=context.originality_confirmed,
        conflict_summary=context.manuscript.conflict_of_interest_statement or "[PENDING: conflict declaration confirmation]",
        corresponding_author=(
            f"{corresponding.display_name} <{corresponding.email}>"
            if corresponding and corresponding.email
            else corresponding.display_name if corresponding else "[PENDING: corresponding author]"
        ),
    )


def _build_coi(context: DocumentContext, draft) -> ConflictOfInterestContent:
    declaration = context.manuscript.conflict_of_interest_statement
    return ConflictOfInterestContent(
        title="Conflict of Interest Statement",
        confirmed_declaration=declaration,
        statement=declaration or "[PENDING: confirm the authors' conflict of interest declaration]",
    )


def _build_credit(context: DocumentContext, draft) -> AuthorContributionContent:
    assignments = list(context.credit_assignments)
    if not assignments and draft:
        by_name = {author.display_name: author for author in context.authors}
        for value in draft.content.get("assignments", []):
            author = by_name.get(str(value.get("author_name", "")))
            if author is None:
                continue
            try:
                assignments.append(
                    CreditAssignment(
                        author_id=UUID(author.author_id),
                        author_name=author.display_name,
                        roles=value.get("roles", []),
                    )
                )
            except ValueError:
                continue
    narrative = context.manuscript.author_contributions or ""
    if not narrative:
        narrative = "; ".join(
            f"{assignment.author_name}: {', '.join(role.value for role in assignment.roles)}"
            for assignment in assignments
        ) or "[PENDING: confirm CRediT author roles]"
    return AuthorContributionContent(
        title="Author Contributions (CRediT)",
        assignments=assignments,
        narrative=narrative,
        credit_confirmed=context.credit_confirmed,
    )


def _build_ethics(context: DocumentContext, draft) -> EthicsContent:
    statement = (
        "Not applicable, as explicitly confirmed by the authors."
        if context.ethics_not_applicable
        else context.manuscript.ethics_statement
        or "[PENDING: ethics committee, approval number, date and consent details]"
    )
    return EthicsContent(
        title="Ethics Statement",
        statement=statement,
        not_applicable=context.ethics_not_applicable,
        evidence_file_ids=context.ethics_evidence_file_ids,
    )


def _build_permission(context: DocumentContext, draft) -> PermissionContent:
    statement = (
        "Not applicable, as explicitly confirmed by the authors."
        if context.permission_not_applicable
        else context.permission_statement
        or "[PENDING: provide permission/license details or upload an authorization request draft]"
    )
    return PermissionContent(
        title="Permission and Copyright Statement",
        statement=statement,
        entries=context.permission_entries,
        not_applicable=context.permission_not_applicable,
    )


def _build_highlights(context: DocumentContext, draft) -> HighlightsContent:
    if draft is None:
        items = [f"[PENDING: highlight {index}]" for index in range(1, 4)]
        anchors: list[str] = []
    else:
        items = [str(item) for item in draft.content.get("items", [])]
        anchors = draft.source_anchors
    return HighlightsContent(
        title=f"Highlights — {context.manuscript.title}",
        items=items,
        source_anchors=anchors,
    )


def _build_graphical(context: DocumentContext, draft) -> GraphicalAbstractContent:
    content = draft.content if draft else {}
    blocks = [
        GraphicalBlock.model_validate(block) for block in content.get("blocks", [])
    ]
    if not blocks:
        blocks = [
            GraphicalBlock(kind="flow", text="[PENDING: input]", position=1),
            GraphicalBlock(kind="flow", text="[PENDING: method]", position=2),
            GraphicalBlock(kind="flow", text="[PENDING: outcome]", position=3),
        ]
    if context.graphical_image_id is not None:
        blocks.append(
            GraphicalBlock(
                kind="image",
                text="Manuscript figure",
                position=len(blocks) + 1,
                asset_id=context.graphical_image_id,
            )
        )
    return GraphicalAbstractContent(
        title=f"Graphical Abstract — {context.manuscript.title}",
        caption=content.get("caption") or "[PENDING: graphical abstract caption]",
        blocks=blocks,
        landscape=True,
        layout_confirmed=context.graphical_layout_confirmed,
    )


_BUILDERS = {
    DocumentType.MANUSCRIPT: _build_manuscript,
    DocumentType.COVER_LETTER: _build_cover,
    DocumentType.CONFLICT_OF_INTEREST: _build_coi,
    DocumentType.AUTHOR_CONTRIBUTION: _build_credit,
    DocumentType.ETHICS: _build_ethics,
    DocumentType.PERMISSION: _build_permission,
    DocumentType.HIGHLIGHTS: _build_highlights,
    DocumentType.GRAPHICAL_ABSTRACT: _build_graphical,
}


def _pending_issues(content: DocumentContent) -> list[DocumentIssue]:
    issues: list[DocumentIssue] = []

    def walk(value) -> None:
        if isinstance(value, str) and "[PENDING:" in value:
            issues.append(_issue("PENDING_CONTENT", "文档仍包含待补充内容"))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    walk(content.model_dump(mode="json"))
    return issues


def validate_for_approval(content: DocumentContent) -> list[DocumentIssue]:
    issues = _pending_issues(content)
    if isinstance(content, ManuscriptContent) and content.source_file_id == UUID(int=0):
        issues.append(_issue("SOURCE_MANUSCRIPT_REQUIRED", "缺少主稿件源文件"))
    elif isinstance(content, CoverLetterContent):
        if not content.target_journal:
            issues.append(_issue("TARGET_JOURNAL_REQUIRED", "缺少目标期刊", "target_journal"))
        if not content.originality_confirmed:
            issues.append(_issue("ORIGINALITY_CONFIRMATION_REQUIRED", "请确认原创及未一稿多投声明"))
        if not content.reviewers and not content.omit_reviewers:
            issues.append(_issue("REVIEWERS_REQUIRED", "请提供或明确省略推荐审稿人", "reviewers"))
    elif isinstance(content, ConflictOfInterestContent) and content.confirmed_declaration is None:
        issues.append(_issue("COI_CONFIRMATION_REQUIRED", "请确认利益冲突声明"))
    elif isinstance(content, AuthorContributionContent):
        if not content.credit_confirmed:
            issues.append(_issue("CREDIT_CONFIRMATION_REQUIRED", "请确认作者贡献矩阵"))
        if not content.assignments:
            issues.append(_issue("CREDIT_ASSIGNMENTS_REQUIRED", "至少一位作者需要贡献角色"))
    elif isinstance(content, HighlightsContent):
        if not 3 <= len(content.items) <= 5:
            issues.append(_issue("HIGHLIGHT_COUNT_INVALID", "Highlights 必须为 3 至 5 条"))
        if not content.source_anchors or len(content.source_anchors) < len(content.items):
            issues.append(_issue("HIGHLIGHT_SOURCE_REQUIRED", "每条 Highlight 都需要正文来源"))
    elif isinstance(content, GraphicalAbstractContent):
        if not content.layout_confirmed:
            issues.append(_issue("GRAPHICAL_LAYOUT_CONFIRMATION_REQUIRED", "请确认图文摘要布局"))
        if not 3 <= len(content.blocks) <= 5:
            issues.append(_issue("GRAPHICAL_BLOCK_COUNT_INVALID", "图文摘要需要 3 至 5 个内容块"))
    return issues


def build_document(
    document_type: DocumentType,
    context: DocumentContext,
    draft: MaterialDraftResult | None = None,
) -> DocumentBuildResult:
    content = cast(DocumentContent, _BUILDERS[document_type](context, draft))
    issues = validate_for_approval(content)
    status = DocumentStatus.NEEDS_INPUT if issues else DocumentStatus.DRAFT
    return DocumentBuildResult(content=content, issues=issues, status=status)
