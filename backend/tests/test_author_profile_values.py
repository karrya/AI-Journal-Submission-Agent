from app.services.author_profile_values import preferred_affiliation


def test_preferred_affiliation_uses_language_and_fallbacks(author):
    author.affiliation_zh = "中文单位"
    author.affiliation_en = "English affiliation"
    assert preferred_affiliation(author) == "English affiliation"
    assert preferred_affiliation(author, "en") == "English affiliation"
    assert preferred_affiliation(author, "zh-CN") == "中文单位"
    author.affiliation_en = None
    assert preferred_affiliation(author, "en") == "中文单位"
    author.affiliation_zh = None
    author.affiliation_en = "English affiliation"
    assert preferred_affiliation(author, "zh") == "English affiliation"
    author.affiliation_en = None
    assert preferred_affiliation(author, "en") == ""
