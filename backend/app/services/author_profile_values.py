"""Shared value selection for bilingual author profile fields."""

from app.models import Author


def preferred_affiliation(author: Author, language: str | None = None) -> str:
    chinese = (author.affiliation_zh or "").strip()
    english = (author.affiliation_en or "").strip()
    if language is None or language.casefold().startswith("en"):
        return english or chinese
    return chinese or english
