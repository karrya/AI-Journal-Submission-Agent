from alembic import command
from sqlalchemy import inspect, text


def test_0019_backfills_only_active_primary_affiliation(
    db_engine, registration_migration_config
):
    config = registration_migration_config
    command.downgrade(config, "0018")
    with db_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM author_institutions WHERE author_id = 'author-migration'")
        )
        connection.execute(text("DELETE FROM authors WHERE id = 'author-migration'"))
        connection.execute(
            text(
                "DELETE FROM institutions WHERE id IN "
                "('institution-migration', 'institution-deleted')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO authors "
                "(id, display_name, alternate_names, status, created_at, updated_at) "
                "VALUES ('author-migration', '迁移作者', JSON_ARRAY(), 'active', "
                "NOW(6), NOW(6))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO institutions "
                "(id, name, normalized_name, city, postal_code, created_at, updated_at) "
                "VALUES "
                "('institution-migration', '示例大学', '示例大学', '郑州', '451150', "
                "NOW(6), NOW(6)), "
                "('institution-deleted', '已删除大学', '已删除大学', '北京', '100000', "
                "NOW(6), NOW(6))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO author_institutions "
                "(id, author_id, institution_id, department, is_current, "
                "display_order, deleted_at, created_at, updated_at) VALUES "
                "('link-deleted', 'author-migration', 'institution-deleted', "
                "'删除学院', 1, 0, '2026-01-01 00:00:00', NOW(6), NOW(6)), "
                "('link-migration', 'author-migration', 'institution-migration', "
                "'体育学院', 1, 1, NULL, NOW(6), NOW(6))"
            )
        )
    command.upgrade(config, "0019")
    with db_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT affiliation_zh, affiliation_en, biography_zh, "
                "biography_en, notes FROM authors WHERE id = 'author-migration'"
            )
        ).one()
    assert "示例大学" in row.affiliation_zh
    assert "体育学院" in row.affiliation_zh
    assert "郑州" in row.affiliation_zh
    assert "451150" in row.affiliation_zh
    assert "已删除大学" not in row.affiliation_zh
    assert row.affiliation_en is None
    assert row.biography_zh is None
    assert row.biography_en is None
    assert row.notes is None
    command.upgrade(config, "head")


def test_0020_adds_extended_profile_columns_without_backfilling_biography(db_engine):
    expected = {
        "birth_date",
        "gender",
        "ethnicity_zh",
        "ethnicity_en",
        "native_place_zh",
        "native_place_en",
        "degree_zh",
        "degree_en",
        "professional_title_zh",
        "professional_title_en",
        "research_areas_zh",
        "research_areas_en",
    }
    columns = {column["name"] for column in inspect(db_engine).get_columns("authors")}
    assert expected <= columns

    author_id = "author-extended-migration"
    try:
        with db_engine.begin() as connection:
            connection.execute(text("DELETE FROM authors WHERE id = :id"), {"id": author_id})
            connection.execute(
                text(
                    "INSERT INTO authors "
                    "(id, display_name, alternate_names, status, created_at, updated_at) "
                    "VALUES (:id, '迁移作者', JSON_ARRAY(), 'active', NOW(6), NOW(6))"
                ),
                {"id": author_id},
            )
            row = connection.execute(
                text(
                    "SELECT * FROM authors WHERE id = :id"
                ),
                {"id": author_id},
            ).one()._mapping
        assert all(row[field] is None for field in expected)
    finally:
        with db_engine.begin() as connection:
            connection.execute(text("DELETE FROM authors WHERE id = :id"), {"id": author_id})


def test_0026_adds_registration_contact_columns(db_engine):
    expected = {
        "salutation",
        "department_zh",
        "department_en",
        "address_line1",
        "address_line2",
        "city",
        "region",
        "postal_code",
        "country_code",
    }
    columns = {column["name"] for column in inspect(db_engine).get_columns("authors")}
    assert expected <= columns
