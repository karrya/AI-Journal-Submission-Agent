from sqlalchemy import inspect

from app.schemas.manuscript_pipeline import DocumentType


def test_pipeline_tables_and_rendition_constraint(db_engine):
    inspector = inspect(db_engine)
    expected = {
        "manuscript_import_jobs",
        "manuscript_import_items",
        "manuscript_metadata_candidates",
        "manuscript_generation_jobs",
        "manuscript_documents",
        "manuscript_document_renditions",
    }
    assert expected <= set(inspector.get_table_names())
    constraints = inspector.get_unique_constraints("manuscript_document_renditions")
    assert any(
        set(constraint["column_names"])
        == {"document_id", "format", "rendition_kind"}
        for constraint in constraints
    )


def test_document_types_cover_all_required_outputs():
    assert set(DocumentType) == {
        DocumentType.MANUSCRIPT,
        DocumentType.TITLE_PAGE,
        DocumentType.ANONYMOUS,
        DocumentType.COVER_LETTER,
        DocumentType.DECLARATION,
        DocumentType.CONFLICT_OF_INTEREST,
        DocumentType.AUTHOR_CONTRIBUTION,
        DocumentType.ETHICS,
        DocumentType.PERMISSION,
        DocumentType.HIGHLIGHTS,
        DocumentType.GRAPHICAL_ABSTRACT,
    }
