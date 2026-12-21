import pytest

from app.automation.adapters import AdapterContractError
from app.automation.ai_browser import DraftReference
from test_submission_agent import FakeBrowser, adapter_context, pages


def build_summary(review_text, *, authors=None, files=None):
    from app.automation.submission_summary import SubmissionSummaryBuilder

    browser = FakeBrowser(pages(), review_text=review_text)
    if authors is not None:
        browser.review_authors = authors
    if files is not None:
        browser.review_files = files
    return SubmissionSummaryBuilder(browser).build(
        adapter_context(),
        DraftReference(id="DRAFT-0001", url="https://journal.example/draft/DRAFT-0001/review"),
        "r-review",
        "obs-4",
    )


def test_summary_uses_actual_review_evidence_and_frozen_identities():
    summary = build_summary(FakeBrowser(pages()).review_text + "\nOriginal answers")

    assert summary["draft_id"] == "DRAFT-0001"
    assert summary["title"] == "Synthetic title"
    assert summary["authors"][0]["display_name"] == "Synthetic Author"
    assert summary["files"][0]["file_id"] == "file-1"
    assert summary["review_text_sha256"]


@pytest.mark.parametrize(
    "review_text",
    [
        "Authors: Synthetic Author\nFiles: main.pdf",
        "Title: Synthetic title\nFiles: main.pdf",
        "Title: Synthetic title\nAuthors: Synthetic Author",
    ],
)
def test_summary_rejects_missing_review_material(review_text):
    with pytest.raises(AdapterContractError):
        build_summary(review_text)


def test_summary_rejects_wrong_abstract_and_article_type():
    complete = FakeBrowser(pages()).review_text
    for old, new in (
        ("Synthetic abstract", "Wrong abstract"),
        ("Article Type: research", "Article Type: editorial"),
    ):
        with pytest.raises(AdapterContractError):
            build_summary(complete.replace(old, new))


def test_summary_rejects_unexpected_author_and_file_when_structure_is_available():
    complete = FakeBrowser(pages()).review_text
    with pytest.raises(AdapterContractError):
        build_summary(complete, authors=["Synthetic Author", "Unexpected Author"])
    with pytest.raises(AdapterContractError):
        build_summary(complete, files=["main.pdf", "unexpected.pdf"])
