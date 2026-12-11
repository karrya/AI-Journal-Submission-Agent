# Author Profile and Word Import Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将作者、单位、简介、主邮箱和投稿平台注册密码合并为一份作者信息表单，并支持一份 DOC/DOCX 本地解析、预览后填入一位作者。

**Architecture:** 在 `authors` 上增加四个中英文文本字段，以 `AuthorProfileService` 作为作者、主邮箱和密码的原子事务边界。独立纯解析器负责作者 Word 文本识别，上传服务只负责校验、临时解析和权限检查；Vue 表单负责预览应用，解析本身不写业务数据库。旧单位表和 API 保留，自动注册及文档生成优先读取新字段并回退旧关系。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、Pydantic、MySQL 8、python-docx、LibreOffice、Vue 3、TypeScript、Vitest、pytest。

**Spec:** `docs/superpowers/specs/2026-12-09-author-profile-import-design.md`

## Global Constraints

- 一份 DOC/DOCX 只解析一位作者；不自动翻译，不调用 Kimi 或其他外部模型。
- 密码是投稿平台新账号的注册密码，不是邮箱登录密码；创建必填，长度 8–128 字符，复用 `registration_password_ciphertext` 加密存储。
- 资料响应只返回 `registration_password_set`，不得返回密码、密文、长度或掩码；解析响应和密码显示响应均为 `Cache-Control: no-store`。
- 不删除 `institutions`、`author_institutions`、历史额外邮箱或旧 API；稿件及快照作者仍只有 `author_id`、`display_name`、`position`、`is_corresponding`。
- 上传文件只进入临时目录，成功和异常路径都清理；不进入正式存储，不记录文档全文或密码。
- 所有写接口及 Word 解析接口要求 CSRF；继续使用现有角色、逐作者和邮箱细粒度权限。
- 测试、日志、截图和验收证据只使用虚构作者、虚构邮箱和虚构密码。
- 后端测试必须使用独立 `_test` MySQL 数据库和隔离存储；不得对开发库执行迁移测试。
- 每个提交信息末尾使用 `Co-Authored-By: Kimi <noreply@moonshot.cn>`。

## Review Focus

- 旧作者可能没有主邮箱或注册密码：聚合 GET 应返回空邮箱和 `registration_password_set=false`，PUT 应明确拒绝而不是静默生成密码；由 Task 4 的兼容测试固定。
- 主邮箱可能与软删除记录冲突：保存应返回确定的 `409 AUTHOR_PROFILE_CONFLICT` 并回滚，而不是 500 或半保存；由 Task 4 的冲突测试固定。
- 未识别文本可能含有密码：警告、日志和错误不得回显秘密；由 Task 2 和 Task 3 的 canary 测试固定。
- 作者可能有多个备用姓名：更新规范英文署名不得删除其他语言或其他备用姓名；由 Task 4 的备用姓名测试固定。
- 新自由文本单位与旧单位关系可能同时存在：自动注册不得混入旧院系、城市或邮编；由 Task 5 的混合数据测试固定。

---

### Task 1: 作者扩展字段与历史单位迁移

**Files:**
- Modify: `backend/app/models/authors.py:29-48`
- Modify: `backend/app/schemas/authors.py:70-116`
- Create: `backend/alembic/versions/0019_author_profile_text_fields.py`
- Modify: `backend/tests/test_identity_models.py`
- Modify: `backend/tests/test_registration_schema.py:44-75`
- Modify: `backend/app/main.py` 的 Schema 标题映射
- Create: `backend/tests/test_author_profile_migration.py`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Consumes: 当前 Alembic head `0018`，现有 `Author`、`AuthorCreate`、`AuthorUpdate`、`AuthorResponse`。
- Produces: 可空文本字段 `affiliation_zh`、`affiliation_en`、`biography_zh`、`biography_en`；新 head `0019`；后续任务可直接读写这些 ORM/Schema 字段。

- [ ] **Step 1: 编写字段和迁移失败测试**

在 `test_identity_models.py` 增加：

```python
from sqlalchemy import TEXT


def test_author_has_bilingual_affiliation_and_biography_text_columns():
    for name in (
        "affiliation_zh",
        "affiliation_en",
        "biography_zh",
        "biography_en",
    ):
        column = Author.__table__.c[name]
        assert isinstance(column.type, TEXT)
        assert column.nullable is True
```

把 `test_registration_schema_is_at_current_head` 中的版本改为 `0019`，并增加：

```python
def test_author_profile_text_columns_exist(db_engine):
    columns = {
        column["name"] for column in inspect(db_engine).get_columns("authors")
    }
    assert {
        "affiliation_zh",
        "affiliation_en",
        "biography_zh",
        "biography_en",
    } <= columns
```

在 `test_author_profile_migration.py` 使用 `registration_migration_config`，先降到 `0018`，用纯 SQL 插入旧作者、当前单位和软删除单位，再升级：

```python
from sqlalchemy import text
from alembic import command


def test_0019_backfills_only_active_primary_affiliation(
    db_engine, registration_migration_config
):
    config = registration_migration_config
    command.downgrade(config, "0018")
    with db_engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO authors (id, display_name, alternate_names, status) "
            "VALUES ('author-migration', '迁移作者', JSON_ARRAY(), 'active')"
        ))
        connection.execute(text(
            "INSERT INTO institutions "
            "(id, name, normalized_name, city, postal_code) VALUES "
            "('institution-migration', '示例大学', '示例大学', '郑州', '451150'), "
            "('institution-deleted', '已删除大学', '已删除大学', '北京', '100000')"
        ))
        connection.execute(text(
            "INSERT INTO author_institutions "
            "(id, author_id, institution_id, department, is_current, display_order, deleted_at) "
            "VALUES "
            "('link-deleted', 'author-migration', 'institution-deleted', "
            "'删除学院', 1, 0, '2026-01-01 00:00:00'), "
            "('link-migration', 'author-migration', 'institution-migration', "
            "'体育学院', 1, 1, NULL)"
        ))
    command.upgrade(config, "0019")
    with db_engine.connect() as connection:
        row = connection.execute(text(
            "SELECT affiliation_zh, affiliation_en, biography_zh, biography_en, notes "
            "FROM authors WHERE id = 'author-migration'"
        )).one()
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
```

测试结束继续使用 fixture 的 `command.upgrade(config, "head")` 恢复测试库。

- [ ] **Step 2: 运行测试并确认因缺少字段/迁移失败**

Run:

```bash
cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_identity_models.py tests/test_registration_schema.py tests/test_author_profile_migration.py -q
```

Expected: FAIL，出现 `KeyError: affiliation_zh` 或版本仍为 `0018`。

- [ ] **Step 3: 实现 ORM、Schema 和 0019 迁移**

在 `Author` 中增加：

```python
    affiliation_zh: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    affiliation_en: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    biography_zh: Mapped[str | None] = mapped_column(TEXT, nullable=True)
    biography_en: Mapped[str | None] = mapped_column(TEXT, nullable=True)
```

在 `AuthorCreate`、`AuthorUpdate`、`AuthorResponse` 中分别增加同名的 `str | None = None` 字段。不要把它们加入 `AuthorService.SAFE_FIELDS`，避免审计记录地址和简介全文。在 `backend/app/main.py` 的标题映射中同步加入“中文单位”“英文单位”“中文简介”“英文简介”，保证生成的 OpenAPI 中文标题检查通过。

迁移使用以下核心结构；`CONCAT_WS` 配合 `NULLIF` 忽略空片段：

```python
"""Add bilingual author affiliation and biography text.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_FIELDS = ("affiliation_zh", "affiliation_en", "biography_zh", "biography_en")


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("authors")}
    for field in _FIELDS:
        if field not in existing:
            op.add_column("authors", sa.Column(field, sa.TEXT(), nullable=True))
    op.execute("""
        UPDATE authors AS a
        SET affiliation_zh = (
            SELECT CONCAT_WS(
                '\n', NULLIF(i.name, ''), NULLIF(ai.department, ''),
                NULLIF(i.address_line1, ''), NULLIF(i.address_line2, ''),
                NULLIF(i.region, ''), NULLIF(i.city, ''),
                NULLIF(i.postal_code, ''), NULLIF(i.country_code, '')
            )
            FROM author_institutions AS ai
            JOIN institutions AS i ON i.id = ai.institution_id
            WHERE ai.author_id = a.id
              AND ai.deleted_at IS NULL AND i.deleted_at IS NULL
            ORDER BY ai.is_current DESC, ai.display_order ASC, ai.created_at ASC
            LIMIT 1
        )
        WHERE a.affiliation_zh IS NULL
    """)


def downgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("authors")}
    for field in reversed(_FIELDS):
        if field in existing:
            op.drop_column("authors", field)
```

- [ ] **Step 4: 运行迁移与字段测试并更新 OpenAPI**

Run:

```bash
cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_identity_models.py tests/test_registration_schema.py tests/test_author_profile_migration.py tests/test_authors_api.py -q
cd .. && .venv/bin/python scripts/export_openapi.py
```

Expected: 测试 PASS；OpenAPI 只增加四个作者字段。

- [ ] **Step 5: 提交独立迁移任务**

```bash
git add backend/app/models/authors.py backend/app/schemas/authors.py backend/app/main.py backend/alembic/versions/0019_author_profile_text_fields.py backend/tests/test_identity_models.py backend/tests/test_registration_schema.py backend/tests/test_author_profile_migration.py docs/api/v0.1-openapi.json
git commit -m "feat: add bilingual author profile fields" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 2: 纯作者资料文本解析器

**Files:**
- Modify: `backend/app/schemas/authors.py`
- Modify: `backend/app/main.py` 的 Schema 标题映射
- Create: `backend/app/services/author_profile_parser.py`
- Create: `backend/tests/test_author_profile_parser.py`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Consumes: `ParsedDocument.model_text` 的纯文本。
- Produces: `parse_author_profile_text(text: str) -> AuthorProfileImportResponse`；响应含 `draft: AuthorProfileImportDraft` 和 `warnings: list[str]`，不写数据库、不读取文件。

- [ ] **Step 1: 编写样例、标签、秘密和不确定输入测试**

使用运行时拼接的虚构邮箱：

```python
from app.services.author_profile_parser import parse_author_profile_text

EMAIL = "@".join(("author", "example.org"))
PASSWORD = "Synthetic-Passphrase-123!"
SAMPLE = "\n".join([
    "韩某",
    "示例大学，体育学院，河南 新郑 451150",
    "San Zhang",
    "Example University, School of Physical Education, Xinzheng, Henan 451150, China.",
    "作者简介：（英文翻译）",
    "韩某（1980.1-），女，硕士，副教授，研究领域为体育教育。",
    "San Zhang (born January 1980), associate professor, researches physical education.",
    f"邮箱信息：{EMAIL}  密码：{PASSWORD}",
])


def test_parses_one_bilingual_author_without_external_inference():
    result = parse_author_profile_text(SAMPLE)
    draft = result.draft
    assert draft.display_name == "韩某"
    assert draft.affiliation_zh.startswith("示例大学")
    assert draft.english_display_name == "San Zhang"
    assert draft.family_name == "San"
    assert draft.given_name == "Zhang"
    assert draft.affiliation_en.startswith("Example University")
    assert draft.biography_zh.startswith("韩某")
    assert draft.biography_en.startswith("San Zhang")
    assert draft.primary_email == EMAIL
    assert draft.registration_password == PASSWORD
    assert draft.phone_number is None


def test_labels_orcid_and_phone_are_supported():
    result = parse_author_profile_text(
        "中文姓名：李某\n英文姓名：Si Li\n单位：示例学院\n"
        "Affiliation: Example College\nBiography: Example biography.\n"
        "ORCID: 0000-0002-1825-0097\n手机号：+86 13800000000"
    )
    assert result.draft.display_name == "李某"
    assert result.draft.english_display_name == "Si Li"
    assert result.draft.orcid == "0000-0002-1825-0097"
    assert result.draft.phone_country_code == "+86"
    assert result.draft.phone_number == "13800000000"


def test_tab_separated_docx_table_rows_are_supported():
    result = parse_author_profile_text(
        "中文姓名\t李某\n英文姓名\tSi Li\n"
        "中文单位\t示例学院\n英文单位\tExample College"
    )
    assert result.draft.display_name == "李某"
    assert result.draft.english_display_name == "Si Li"
    assert result.draft.affiliation_zh == "示例学院"
    assert result.draft.affiliation_en == "Example College"


def test_secret_never_appears_in_warnings_or_unparsed_summary():
    secret = "Synthetic-Canary-Password-999!"
    result = parse_author_profile_text(f"无法识别内容 密码：{secret}")
    assert secret not in "\n".join(result.warnings)


def test_missing_fields_are_blank_and_warned_without_translation():
    result = parse_author_profile_text("姓名：王某")
    assert result.draft.display_name == "王某"
    assert result.draft.biography_en is None
    assert result.draft.registration_password is None
    assert any("密码" in warning for warning in result.warnings)


def test_email_prefix_is_not_inferred_as_phone():
    email = "@".join(("15600000000", "example.org"))
    result = parse_author_profile_text(f"邮箱：{email}")
    assert result.draft.primary_email == email
    assert result.draft.phone_number is None
```

- [ ] **Step 2: 运行解析器测试并确认导入失败**

Run: `cd backend && PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_parser.py -q`
Expected: FAIL，`ModuleNotFoundError: app.services.author_profile_parser`。

- [ ] **Step 3: 定义草稿 Schema 并实现本地状态机**

在 Schema 中增加输出模型；导入草稿使用普通字符串，格式错误由预览和最终保存校验处理：

```python
class AuthorProfileImportDraft(OutputModel):
    display_name: str | None = None
    english_display_name: str | None = None
    given_name: str | None = None
    middle_name: str | None = None
    family_name: str | None = None
    orcid: str | None = None
    phone_country_code: str | None = None
    phone_number: str | None = None
    affiliation_zh: str | None = None
    affiliation_en: str | None = None
    biography_zh: str | None = None
    biography_en: str | None = None
    primary_email: str | None = None
    registration_password: str | None = None


class AuthorProfileImportResponse(OutputModel):
    draft: AuthorProfileImportDraft
    warnings: list[str]
```

解析器只保留以下公开函数，内部使用 `dict[str, str]` 累积值：

```python
def parse_author_profile_text(text: str) -> AuthorProfileImportResponse:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    values: dict[str, str] = {}
    warnings: list[str] = []
    _extract_credentials_and_identifiers(lines, values, warnings)
    _extract_labeled_blocks(lines, values, warnings)
    _extract_ordered_prefix(lines, values)
    _fill_english_name_parts(values, warnings)
    _warn_missing_required_fields(values, warnings)
    return AuthorProfileImportResponse(
        draft=AuthorProfileImportDraft(**values), warnings=warnings
    )
```

内部函数按以下规则实现：

1. 邮箱使用本地正则提取；密码使用 `(?i)(?:密码|口令|password|passwd|pwd)\s*[:：=]\s*([^\s,;，；]+)` 提取。两者只写各自字段，不能进入单位或简介。
2. 标签分隔符支持冒号、全角冒号和 DOCX 表格行产生的制表符。标签映射固定为：中文姓名/作者姓名/姓名→`display_name`；英文姓名/英文署名→`english_display_name`；中文单位/单位/单位名称→`affiliation_zh`；英文单位/Affiliation→`affiliation_en`；中文简介/作者简介→中英文简介自动分段；英文简介/Biography→`biography_en`。
3. `作者简介：（英文翻译）` 的括号提示不是简介正文；后续含中文的段落进入 `biography_zh`，拉丁字符段落进入 `biography_en`。
4. 第一个显式标签前的有序段落按中文姓名、中文单位、英文署名、英文单位识别；中文姓名只接受 2–4 个连续中文字符，英文署名只接受 2–5 个字母词。
5. 英文署名首个词写入 `family_name`，其余词写入 `given_name`；单词姓名保留原值并产生“请手动确认英文姓和英文名”警告。
6. 仅显式“手机号/电话/Phone”标签解析电话；`+86` 等独立国家码与号码分开，其他数字不得推断为电话。
7. 警告只包含字段名和固定中文提示，不包含原始未识别行；未识别内容只追加“有 N 行内容未识别，请手动检查原文”的数量概要。密码短于 8 或长于 128 字符时保留候选供用户修改，并增加长度警告。
8. 缺少中文姓名、英文署名、英文姓、英文名、主邮箱或密码时分别追加固定警告；不生成任何翻译文本。

- [ ] **Step 4: 运行解析器全部测试并同步 OpenAPI**

在 `backend/app/main.py` 为导入草稿、警告、英文署名、主邮箱和注册密码增加中文标题。

Run:

```bash
cd backend && PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_parser.py -q
cd .. && .venv/bin/python scripts/export_openapi.py
```

Expected: PASS，包括秘密不出现在警告、邮箱前缀不推断手机号；OpenAPI 包含导入草稿 Schema。

- [ ] **Step 5: 提交解析器**

```bash
git add backend/app/schemas/authors.py backend/app/main.py backend/app/services/author_profile_parser.py backend/tests/test_author_profile_parser.py docs/api/v0.1-openapi.json
git commit -m "feat: parse bilingual author profile text" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 3: DOC/DOCX 校验、临时解析与权限 API

**Files:**
- Create: `backend/app/services/author_profile_imports.py`
- Modify: `backend/app/api/v1/authors.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Modify: `backend/app/main.py` 的 Schema 标题映射
- Create: `backend/tests/test_author_profile_import_api.py`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Consumes: `FileValidator.store/inspect`、`parse_document(path, media_type)`、`parse_author_profile_text(text)`。
- Produces: `POST /api/v1/author-profile-imports/parse`，multipart 字段 `file` 和可选 `author_id`；返回 `AuthorProfileImportResponse`，不写业务表。

- [ ] **Step 1: 编写 DOCX 上传、无持久化和安全失败测试**

复用 `manuscript_pipeline_fixtures.make_text_docx` 和 Task 2 的 `SAMPLE`：

```python
from sqlalchemy import func, select
from app.models import Author, OperationLog
from manuscript_pipeline_fixtures import make_text_docx

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_docx_parse_returns_no_store_draft_without_database_writes(
    client, admin_context, db_session, tmp_path, caplog
):
    source = make_text_docx(tmp_path / "author.docx", SAMPLE.splitlines())
    before_authors = db_session.scalar(select(func.count(Author.id)))
    before_logs = db_session.scalar(select(func.count(OperationLog.id)))
    with source.open("rb") as stream:
        response = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["draft"]["display_name"] == "韩某"
    assert db_session.scalar(select(func.count(Author.id))) == before_authors
    assert db_session.scalar(select(func.count(OperationLog.id))) == before_logs
    assert PASSWORD not in caplog.text
    assert "storage_path" not in response.text


def test_parse_requires_csrf(client, admin_context, tmp_path):
    source = make_text_docx(tmp_path / "author.docx", ["姓名：韩某"])
    client.headers["X-CSRF-Token"] = "wrong"
    with source.open("rb") as stream:
        denied = client.post(
            "/api/v1/author-profile-imports/parse",
            files={"file": ("author.docx", stream, DOCX_MIME)},
        )
    assert denied.status_code == 403
```

恢复 CSRF 后，将 DOCX 字节以 `author.doc` 和 `application/msword` 上传，断言 `415 UNSUPPORTED_FILE_TYPE`。以无 `author_id` 的非管理员上下文上传，断言 403；以未授权 `author_id` 上传，断言 404。增加 monkeypatch 测试：让 `ManuscriptModelClient` 的任何调用都抛错，接口仍成功，证明未走外部模型。

DOC 集成测试沿用 `test_document_extraction.py:156-179` 的方式，先用受控 `soffice` 从虚构 DOCX 生成真实 DOC，再上传并断言同一草稿；无 LibreOffice 时明确 skip。

- [ ] **Step 2: 运行 API 测试并确认路由不存在**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_import_api.py -q`
Expected: FAIL，上传路径返回 404 或 405。

- [ ] **Step 3: 实现临时上传服务**

`AuthorProfileImportService` 继承 `DomainService`，在读取上传前检查权限；无 `author_id` 调用 `_require_admin()`，有 ID 调用 `_require_author(author_id, Permission.AUTHOR_PROFILE_UPDATE, Permission.AUTHOR_PROFILE_READ)`。

核心文件流程：

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from app.core.config import get_settings
from app.core.errors import AppError
from app.services.document_extraction import DocumentExtractionError, parse_document
from app.services.file_validation import FileValidator


def parse_upload(self, upload, author_id: str | None) -> AuthorProfileImportResponse:
    self._authorize(author_id)
    suffix = Path(upload.filename or "").suffix.lower()
    safe_suffix = suffix if suffix in {".doc", ".docx"} else ".invalid"
    with TemporaryDirectory(prefix="author-profile-import-") as temporary:
        path = Path(temporary) / f"source{safe_suffix}"
        validator = FileValidator(max_bytes=get_settings().max_upload_bytes)
        validator.store(upload.file, path)
        validated = validator.inspect(
            path, upload.filename or "", upload.content_type or ""
        )
        try:
            document = parse_document(path, validated.mime_type)
        except DocumentExtractionError:
            raise AppError(
                422,
                "AUTHOR_PROFILE_IMPORT_PARSE_FAILED",
                "无法解析作者 Word 文档，请检查文件内容",
            ) from None
        return parse_author_profile_text(document.model_text)
```

`TemporaryDirectory` 必须包住校验和解析全过程；不要记录路径或文本，不调用 `self._commit()`。

- [ ] **Step 4: 添加路由、契约和中文标题**

路由参数按 Python 非默认参数在前排列：

```python
@router.post(
    "/author-profile-imports/parse",
    response_model=AuthorProfileImportResponse,
)
def parse_author_profile_import(
    request: Request,
    response: Response,
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
    author_id: Annotated[UUID | None, Form()] = None,
) -> AuthorProfileImportResponse:
    response.headers["Cache-Control"] = "no-store"
    return AuthorProfileImportService(
        db, principal.user, request.state.request_id
    ).parse_upload(file, str(author_id) if author_id else None)
```

契约清单加入：

```python
RouteContract(
    "POST",
    "/author-profile-imports/parse",
    "AuthorProfileImportResponse",
),
```

为 `affiliation_zh`、`affiliation_en`、`biography_zh`、`biography_en`、`english_display_name`、`primary_email`、`registration_password`、`draft`、`warnings` 增加中文标题。

- [ ] **Step 5: 运行安全/API/文档回归并更新 OpenAPI**

Run:

```bash
cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_import_api.py tests/test_document_extraction.py tests/test_file_validation.py tests/test_contract_manifest.py -q
cd .. && .venv/bin/python scripts/export_openapi.py
```

Expected: PASS；恶意 DOC 被拒绝，真实 DOC/DOCX 均只返回草稿。

- [ ] **Step 6: 提交上传解析 API**

```bash
git add backend/app/services/author_profile_imports.py backend/app/api/v1/authors.py backend/app/api/v1/contract_manifest.py backend/app/main.py backend/tests/test_author_profile_import_api.py docs/api/v0.1-openapi.json
git commit -m "feat: import author profiles from Word documents" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 4: 作者、主邮箱和密码的聚合并原子保存

**Files:**
- Modify: `backend/app/schemas/authors.py`
- Modify: `backend/app/repositories/authors.py:106-156`
- Create: `backend/app/services/author_profiles.py`
- Modify: `backend/app/api/v1/authors.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/test_author_profiles_api.py`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Consumes: Task 1 的四个作者字段、现有密码加解密、作者/邮箱 Repository 和权限。
- Produces: `POST /api/v1/author-profiles`、`GET/PUT /api/v1/author-profiles/{author_id}`；`AuthorProfileCreate`、`AuthorProfileUpdate`、`AuthorProfileResponse`；前端后续只调用这三个聚合接口。

- [ ] **Step 1: 编写聚合创建、密码和响应测试**

定义完整虚构 payload：

```python
EMAIL = "@".join(("author", "example.org"))
PASSWORD = "Synthetic-Passphrase-123!"


def profile_payload(**overrides):
    payload = {
        "display_name": "韩某",
        "english_display_name": "San Zhang",
        "given_name": "Zhang",
        "middle_name": None,
        "family_name": "San",
        "orcid": None,
        "phone_country_code": None,
        "phone_number": None,
        "affiliation_zh": "示例大学，体育学院",
        "affiliation_en": "Example University, School of Physical Education",
        "biography_zh": "中文简介",
        "biography_en": "English biography",
        "notes": "内部备注",
        "status": "active",
        "primary_email": EMAIL,
        "email_authorized": True,
        "registration_password": PASSWORD,
        "confirm_identity_change": True,
        "confirm_email_binding": True,
    }
    payload.update(overrides)
    return payload


def test_create_profile_is_atomic_and_password_is_write_only(
    client, admin_context, db_session
):
    response = client.post("/api/v1/author-profiles", json=profile_payload())
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["display_name"] == "韩某"
    assert body["english_display_name"] == "San Zhang"
    assert body["primary_email"] == EMAIL
    assert body["email_authorization_status"] == "authorized"
    assert body["email_verification_status"] == "unverified"
    assert body["registration_password_set"] is True
    assert "registration_password" not in body
    author = db_session.get(Author, body["id"])
    assert author.registration_password_ciphertext != PASSWORD
    assert PASSWORD not in response.text


def test_create_profile_requires_password(client, admin_context):
    payload = profile_payload()
    del payload["registration_password"]
    response = client.post("/api/v1/author-profiles", json=payload)
    assert response.status_code == 422
```

- [ ] **Step 2: 编写旧数据、更新、回滚、权限和备用姓名测试**

覆盖并断言：

1. 旧作者无邮箱/密码时 GET 返回 `primary_email=null`、`registration_password_set=false`；PUT 不提交密码返回 422，且不修改任何字段。
2. 已设置密码的 PUT 省略 `registration_password` 保持密文不变；提交新密码则更换密文。
3. 邮箱值不变时保留 `verification_status`；邮箱变化时重置为 `unverified`，授权按 `email_authorized` 更新。
4. monkeypatch `app.services.author_profiles.encrypt_author_password` 在作者和邮箱 flush 后抛错；请求失败后作者数和邮箱数不增加。
5. 软删除同作者同邮箱记录后，再以该邮箱保存返回 `409 AUTHOR_PROFILE_CONFLICT`，作者姓名和原邮箱保持不变。
6. 操作员有资料权限但没有 `author:email:read` 时不能读写聚合资料；缺失 CSRF 返回 403；非管理员创建返回 403。
7. 作者已有 `[{"language":"en","display_name":"Old Name"},{"language":"fr","display_name":"Nom"}]` 时，更新英文署名只替换规范 `en` 项，`fr` 和其他备用姓名保持不变。
8. 审计不包含密码、单位全文、简介全文或邮箱地址；稿件作者测试中的最小字段集合不变。

冲突测试示例：

```python
def test_reusing_soft_deleted_email_rolls_back_profile(
    client, admin_context, db_session
):
    created = client.post("/api/v1/author-profiles", json=profile_payload()).json()
    email = db_session.scalar(select(AuthorEmail).where(
        AuthorEmail.author_id == created["id"]
    ))
    email.deleted_at = utc_now()
    db_session.commit()
    response = client.put(
        f"/api/v1/author-profiles/{created['id']}",
        json=profile_payload(display_name="不应保存", registration_password=None),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "AUTHOR_PROFILE_CONFLICT"
    assert db_session.get(Author, created["id"]).display_name == "韩某"
```

实现时允许查询并识别这条历史冲突，但不要复活旧验证或授权状态。

- [ ] **Step 3: 运行聚合 API 测试并确认 404**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profiles_api.py -q`
Expected: FAIL，三个聚合路径不存在。

- [ ] **Step 4: 定义聚合 Schema 和主邮箱查询**

`AuthorProfileFields` 包含 payload 示例中除密码和两个确认字段之外的全部字段；`given_name`、`family_name`、`display_name`、`english_display_name` 和 `primary_email` 必填并去除纯空白。`AuthorProfileCreate` 增加：

```python
    registration_password: str = Field(min_length=8, max_length=128)
    confirm_identity_change: Literal[True]
    confirm_email_binding: Literal[True]
```

`AuthorProfileUpdate` 使用相同完整字段，但密码为：

```python
    registration_password: str | None = Field(
        default=None, min_length=8, max_length=128
    )
```

`AuthorProfileResponse` 继承 `AuthorResponse` 并增加：

```python
    english_display_name: str | None = None
    primary_email: str | None = None
    email_verification_status: Literal["unverified", "verified"] | None = None
    email_authorization_status: Literal[
        "unconfirmed", "authorized", "revoked"
    ] | None = None
    registration_password_set: bool
```

在 `EmailRepository` 增加：

```python
def primary_for_author(self, author_id: str) -> AuthorEmail | None:
    return self.db.scalar(
        select(AuthorEmail)
        .where(
            AuthorEmail.author_id == author_id,
            AuthorEmail.is_primary.is_(True),
            AuthorEmail.deleted_at.is_(None),
        )
        .order_by(AuthorEmail.created_at.asc(), AuthorEmail.id.asc())
        .limit(1)
    )
```

- [ ] **Step 5: 实现单事务 AuthorProfileService**

公开签名固定为 `create(payload: AuthorProfileCreate) -> AuthorProfileResponse`、`get(author_id: str) -> AuthorProfileResponse`、`update(author_id: str, payload: AuthorProfileUpdate) -> AuthorProfileResponse`。

实现要求：

1. `_author_values` 调用 `AuthorService._normalized_values`，把 `english_display_name` 映射到规范 `en` 备用姓名，保留其他备用姓名；排除邮箱、密码和确认字段。
2. `create` 先 `_require_admin()`；`get` 要求 `AUTHOR_PROFILE_READ` 与 `AUTHOR_EMAIL_READ`；`update` 另外要求 `AUTHOR_PROFILE_UPDATE`。
3. `_upsert_primary_email` 创建或更新唯一有效主邮箱，固定 `purpose="registration"`、`is_primary=True`，保存原始邮箱及 `normalize_comparison` 后的规范化值。邮箱变化重置验证状态；授权映射为 `authorized` 或 `unconfirmed`。
4. 先写入作者和主邮箱并 flush，再调用 `encrypt_author_password` 写入新密码，使加密失败测试能够证明前两步也会回滚。更新未提交密码时调用现有 `_stored_registration_password` 检查已有作者密码；没有则抛 `422 REGISTRATION_PASSWORD_REQUIRED`。
5. 作者、邮箱、密码和审计在同一个 `try` 中 flush；`IntegrityError` 回滚并转换为 `409 AUTHOR_PROFILE_CONFLICT`，其他异常也回滚后原样抛出。不得调用现有会自行提交的 `create/update/set_registration_password` 公开方法。
6. 新密码提交成功后再删除旧钥匙串记录；删除失败只忽略，不记录秘密。
7. 响应通过 `AuthorService._response` 保留电话权限投影，再加入英文署名、主邮箱状态和密码布尔状态。GET 的邮箱/电话敏感读取审计沿用现有方式。
8. 审计只使用现有安全字段和邮箱状态/密码布尔值，不增加全文或邮箱地址。

- [ ] **Step 6: 添加三个路由与契约并运行回归**

路由分别返回 201/200，PUT 使用完整 `AuthorProfileUpdate`，POST/PUT 使用 `require_csrf`。契约清单加入：

```python
RouteContract("POST", "/author-profiles", "AuthorProfileResponse"),
RouteContract("GET", "/author-profiles/{author_id}", "AuthorProfileResponse"),
RouteContract("PUT", "/author-profiles/{author_id}", "AuthorProfileResponse"),
```

Run:

```bash
cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profiles_api.py tests/test_authors_api.py tests/test_authorization_boundaries.py tests/test_manuscripts_api.py tests/test_audit_transactions.py tests/test_contract_manifest.py -q
cd .. && .venv/bin/python scripts/export_openapi.py
```

Expected: PASS，尤其是回滚、软删除邮箱冲突、权限和最小稿件作者字段。

- [ ] **Step 7: 提交聚合资料资源**

```bash
git add backend/app/schemas/authors.py backend/app/repositories/authors.py backend/app/services/author_profiles.py backend/app/api/v1/authors.py backend/app/api/v1/contract_manifest.py backend/app/main.py backend/tests/test_author_profiles_api.py docs/api/v0.1-openapi.json
git commit -m "feat: save complete author profiles atomically" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 5: 自动注册密码前置校验和中英文单位读取

**Files:**
- Create: `backend/app/services/author_profile_values.py`
- Modify: `backend/app/automation/registration_data.py:107-129,197-247`
- Modify: `backend/app/services/registration.py:65-96,459-478`
- Modify: `backend/tests/test_registration_data.py`
- Modify: `backend/tests/test_registration_api.py:26-107`
- Modify: `backend/tests/test_registration_service.py:31-123`
- Create: `backend/tests/test_author_profile_values.py`

**Interfaces:**
- Consumes: 新 `affiliation_zh/affiliation_en` 和现有作者密码。
- Produces: `preferred_affiliation(author: Author, language: str | None = None) -> str`；新注册任务创建前密码校验；自动注册不再生成随机秘密。

- [ ] **Step 1: 编写单位选择和无密码失败测试**

```python
from app.services.author_profile_values import preferred_affiliation


def test_preferred_affiliation_uses_language_and_fallbacks(author):
    author.affiliation_zh = "中文单位"
    author.affiliation_en = "English affiliation"
    assert preferred_affiliation(author) == "English affiliation"
    assert preferred_affiliation(author, "en") == "English affiliation"
    assert preferred_affiliation(author, "zh-CN") == "中文单位"
    author.affiliation_en = None
    assert preferred_affiliation(author, "en") == "中文单位"
```

在 `test_registration_data.py` 增加：作者同时有新英文单位和旧单位关系时，`institution_name` 等于新英文单位，`department/position_title/city/postal_code/country_code` 全为 `""`；新字段为空时保留旧结构值。

把 `test_loads_author_data_and_keeps_secret_out_of_checkpoint` 改为在 FakeCredentialStore 预置作者密码引用，并新增：

```python
def test_missing_all_passwords_is_rejected_without_generating_secret(db_session):
    task = build_task(db_session)
    store = FakeCredentialStore()
    with pytest.raises(RegistrationAutomationError) as error:
        RegistrationDataProvider(store=store).load(task, db_session)
    assert error.value.code == "REGISTRATION_DATA_INCOMPLETE"
    assert store.values == {}
```

在任务创建测试中增加：无密码作者返回 `422 REGISTRATION_PASSWORD_REQUIRED`；同一 idempotency key 的既有任务重试仍按 `_reuse_existing` 返回，不因后来清除密码而创建新任务。

- [ ] **Step 2: 运行测试并确认当前行为不符合要求**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_values.py tests/test_registration_data.py tests/test_registration_service.py tests/test_registration_api.py -q`
Expected: 新测试 FAIL；现有部分测试也会暴露 fixture 没有注册密码。

- [ ] **Step 3: 实现单位选择、创建前校验和移除随机生成**

`preferred_affiliation` 对值做 `strip()`；`language is None` 时英文优先，以 `en` 开头时英文优先，其他语言中文优先，各自回退另一语言，均为空返回 `""`。

在 `RegistrationDataProvider.load` 中，先取得 `preferred_affiliation(author)`。非空时构造：

```python
affiliation_values = {
    "institution_name": preferred,
    "department": "",
    "position_title": "",
    "city": "",
    "postal_code": "",
    "country_code": "",
}
```

为空时保留当前 `Institution`/`AuthorInstitution` 映射。将密码尾部改为：

```python
if secret is None:
    secret = self.store.get(credential_reference)
if secret is None:
    raise RegistrationAutomationError(
        "REGISTRATION_DATA_INCOMPLETE", "作者注册密码未设置"
    )
```

删除 `secrets.token_urlsafe(24)` 和对应的自动 `store.put`。保留既有任务级 `credential_reference` 回退，供历史任务兼容。

`RegistrationService` 构造函数接受可选 `credential_store=None`，默认 `KeychainRegistrationCredentialStore()`。在 `_create_task` 第一次 idempotency 返回之后、确认新邮箱之前调用 `_require_author_registration_password`：作者密文或旧作者钥匙串引用存在即通过，否则抛 `AppError(422, "REGISTRATION_PASSWORD_REQUIRED", "请先设置作者投稿平台注册密码")`。钥匙串异常转换为现有 `CREDENTIAL_STORE_UNAVAILABLE`，不记录秘密。

在 `test_registration_api.py` 和 `test_registration_service.py` 的作者 fixture 中用 `encrypt_author_password("Synthetic-Registration-Passphrase!")` 设置密文；专门测试缺失密码的用例先将该字段置空并清空旧钥匙串 fake。

- [ ] **Step 4: 运行注册全套回归**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_values.py tests/test_registration_data.py tests/test_registration_service.py tests/test_registration_api.py tests/test_registration_without_platform.py tests/test_registration_hardening.py tests/test_registration_worker.py -q`
Expected: PASS；没有密码时不生成或保存随机秘密。

- [ ] **Step 5: 提交注册兼容改动**

```bash
git add backend/app/services/author_profile_values.py backend/app/automation/registration_data.py backend/app/services/registration.py backend/tests/test_author_profile_values.py backend/tests/test_registration_data.py backend/tests/test_registration_api.py backend/tests/test_registration_service.py
git commit -m "feat: require author passwords for registration" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 6: 稿件文档按语言读取新单位并保留旧回退

**Files:**
- Modify: `backend/app/services/manuscript_generation.py:189-227`
- Modify: `backend/tests/test_author_profile_values.py`
- Modify: `backend/tests/test_manuscript_generation_worker.py`

**Interfaces:**
- Consumes: Task 5 的 `preferred_affiliation(author, language)`。
- Produces: 文档作者 `AuthorContext.affiliation` 的新字段优先逻辑；旧回退只查询未软删除关联。

- [ ] **Step 1: 编写文档单位失败测试**

在 `test_author_profile_values.py` 固定：英文稿件英文优先、中文稿件中文优先、缺失一种语言回退另一种、两者皆空返回 `""`。

在 `test_manuscript_generation_worker.py` 使用现有 `committed_import` fixture：

```python
def test_generation_context_uses_manuscript_language_affiliation(
    committed_import, db_session
):
    job = db_session.get(ManuscriptGenerationJob, committed_import.generation_job_id)
    manuscript = db_session.get(Manuscript, job.manuscript_id)
    manuscript.language = "en"
    owner = db_session.get(Author, manuscript.owner_author_id)
    owner.affiliation_zh = "中文单位"
    owner.affiliation_en = "English affiliation"
    db_session.commit()
    service = ManuscriptGenerationService(db_session)
    context = service._context(job)
    assert context.authors[0].affiliation == "English affiliation"
```

沿用该测试文件的隔离存储环境，不新建正式存储目录。增加一个旧关联 `deleted_at` 非空且新字段为空的用例，断言不会读到已删除单位。

- [ ] **Step 2: 运行文档上下文测试并确认失败**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_author_profile_values.py tests/test_manuscript_generation_worker.py -q`
Expected: 新上下文测试 FAIL，仍读取旧单位或空值。

- [ ] **Step 3: 实现文档生成选择和软删除过滤**

在 `_context` 中先计算：

```python
affiliation = preferred_affiliation(author, manuscript.language)
```

仅当该值为空时查询旧 `AuthorInstitution`，并在查询中同时加入：

```python
AuthorInstitution.deleted_at.is_(None),
Institution.deleted_at.is_(None),
```

通过 join `Institution` 一次取得名称，避免先读软删除关联再取机构。`AuthorContext.affiliation` 使用新值或旧机构名；不改动稿件响应和快照结构。

- [ ] **Step 4: 运行文档生成回归**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_manuscript_generation_worker.py tests/test_document_templates.py tests/test_manuscript_pipeline_acceptance.py -q`
Expected: PASS，生成文档行为除单位来源外无变化。

- [ ] **Step 5: 提交文档兼容改动**

```bash
git add backend/app/services/manuscript_generation.py backend/tests/test_author_profile_values.py backend/tests/test_manuscript_generation_worker.py
git commit -m "feat: use bilingual affiliations in generated documents" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 7: 前端聚合 API 与完整作者表单

**Files:**
- Modify: `frontend/src/api/authors.ts:57-128,291-356`
- Modify: `frontend/src/api/authors.test.ts`
- Modify: `frontend/src/components/AuthorForm.vue`
- Modify: `frontend/src/components/AuthorForm.test.ts`

**Interfaces:**
- Consumes: Task 4 的三个聚合端点和 Task 2 的草稿字段。
- Produces: `AuthorProfileCreate`、`AuthorProfileUpdate`、`AuthorProfileResponse`、`AuthorProfileImportDraft`；`createAuthorProfile/getAuthorProfile/updateAuthorProfile`；表单 submit 仍只发一个事件，不直接保存。

- [ ] **Step 1: 编写完整表单失败测试**

用完整 `AuthorProfileResponse` fixture 替代旧的 minimal author fixture，并增加：

```typescript
it('requires bilingual registration fields and a password on create', async () => {
  const wrapper = mount(AuthorForm)
  await wrapper.get('[data-test="identity-confirm"]').setValue(true)
  await wrapper.get('[data-test="email-binding-confirm"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  expect(wrapper.emitted('submit')).toBeUndefined()
  expect(wrapper.text()).toContain('请填写中文姓名')
})

it('keeps an existing password when the password input is blank', async () => {
  const wrapper = mount(AuthorForm, { props: { author: fullAuthor } })
  await fillRequiredFields(wrapper)
  await wrapper.get('[data-test="registration-password"]').setValue('')
  await wrapper.get('form').trigger('submit')
  const payload = wrapper.emitted('submit')?.[0]?.[0]
  expect(payload).not.toHaveProperty('registration_password')
  expect(payload.registration_password_set).toBeUndefined()
})

it('rejects an existing profile that still has no password', async () => {
  const wrapper = mount(AuthorForm, {
    props: { author: { ...fullAuthor, registration_password_set: false } },
  })
  await fillRequiredFields(wrapper)
  await wrapper.get('form').trigger('submit')
  expect(wrapper.emitted('submit')).toBeUndefined()
  expect(wrapper.text()).toContain('请设置投稿平台注册密码')
})
```

增加字段映射断言：中英文单位、简介、主邮箱、邮箱授权、英文备用署名、ORCID、电话和内部备注全部进入 payload；验证状态只展示，不作为输入提交。英文姓/名变化在英文署名未被手动修改时自动组合，手动修改或导入后不再覆盖。

- [ ] **Step 2: 运行前端测试并确认旧表单失败**

Run: `npm --prefix frontend test -- AuthorForm.test.ts`
Expected: FAIL，缺少新 `data-test` 控件和聚合类型。

- [ ] **Step 3: 定义前端类型和 API 方法**

新增与后端一致的类型：

```typescript
export interface AuthorProfileImportDraft {
  display_name?: string | null
  english_display_name?: string | null
  given_name?: string | null
  middle_name?: string | null
  family_name?: string | null
  orcid?: string | null
  phone_country_code?: string | null
  phone_number?: string | null
  affiliation_zh?: string | null
  affiliation_en?: string | null
  biography_zh?: string | null
  biography_en?: string | null
  primary_email?: string | null
  registration_password?: string | null
}

export interface AuthorProfileResponse extends AuthorResponse {
  english_display_name?: string | null
  primary_email?: string | null
  email_verification_status?: 'unverified' | 'verified' | null
  email_authorization_status?: 'unconfirmed' | 'authorized' | 'revoked' | null
  registration_password_set: boolean
}
```

`AuthorProfileCreate/Update` 使用完整字段、`primary_email: string`、`email_authorized: boolean`、两个 `true` 确认字段；Create 的密码为 `string`，Update 为可选 `string`。

API 路径：

```typescript
export async function createAuthorProfile(
  payload: AuthorProfileCreate,
): Promise<AuthorProfileResponse> {
  return (await api.post<AuthorProfileResponse>('/author-profiles', payload)).data
}

export async function getAuthorProfile(authorId: string) {
  return (await api.get<AuthorProfileResponse>(`/author-profiles/${authorId}`)).data
}

export async function updateAuthorProfile(
  authorId: string,
  payload: AuthorProfileUpdate,
) {
  return (await api.put<AuthorProfileResponse>(
    `/author-profiles/${authorId}`, payload,
  )).data
}
```

保留旧 `createAuthor/updateAuthor`、邮箱、单位和密码 API 类型，不删除兼容接口。

- [ ] **Step 4: 重写 AuthorForm 为四组统一字段**

`props.author` 改为 `AuthorProfileResponse | null`。`FormState` 包含所有可编辑值、两个确认框；密码不回填。模板使用字段集：

- `display-name`、`english-display-name`、`given-name`、`middle-name`、`family-name`、`orcid`、`phone-country-code`、`phone-number`。
- `affiliation-zh`、`affiliation-en`，均为多行 `textarea`。
- `biography-zh`、`biography-en`，均为多行 `textarea`。
- `primary-email`、`email-authorized`、`registration-password`、`status`、`notes`。
- `identity-confirm`、`email-binding-confirm`。

密码输入固定 `type="password" autocomplete="new-password"`。编辑时显示 `已设置` 或 `未设置`；留空不提交。邮箱验证状态只读展示。

提交时依次校验中文姓名、英文署名、英文姓、英文名、主邮箱、密码长度和两个确认框。可选空白值转 `null`，`registration_password` 只在非空时加入 Update payload。不得提交 `registration_password_set` 或验证状态。

- [ ] **Step 5: 运行表单和 API 测试及类型构建**

Run:

```bash
npm --prefix frontend test -- AuthorForm.test.ts authors.test.ts
npm --prefix frontend run build
```

Expected: PASS；类型检查和生产构建成功。

- [ ] **Step 6: 提交统一表单基础**

```bash
git add frontend/src/api/authors.ts frontend/src/api/authors.test.ts frontend/src/components/AuthorForm.vue frontend/src/components/AuthorForm.test.ts
git commit -m "feat: unify author profile form fields" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 8: Word 上传预览、逐字段应用与 dirty guard

**Files:**
- Modify: `frontend/src/api/authors.ts`
- Create: `frontend/src/components/AuthorProfileImport.vue`
- Create: `frontend/src/components/AuthorProfileImport.test.ts`
- Modify: `frontend/src/components/AuthorForm.vue`
- Modify: `frontend/src/components/AuthorForm.test.ts`

**Interfaces:**
- Consumes: `POST /author-profile-imports/parse` 和 Task 7 的 `AuthorProfileImportDraft`。
- Produces: `parseAuthorProfileImport(file, authorId?)`；`AuthorProfileImport` 的 `apply` 事件只发选中的草稿字段，不触发资料保存。

- [ ] **Step 1: 编写上传预览和不覆盖测试**

Mock `parseAuthorProfileImport`，返回包含中英文单位、邮箱和虚构密码的草稿。邮箱在测试中运行时拼接：

```typescript
const importedEmail = ['author', 'example.org'].join('@')

it('defaults blank fields to selected and preserves existing values', async () => {
  const wrapper = mount(AuthorProfileImport, {
    props: { existingFields: ['affiliation_zh'] },
  })
  await selectFile(wrapper, 'author.docx')
  await flushPromises()
  expect(wrapper.findAll('input[type="checkbox"]').length).toBeGreaterThan(0)
  await wrapper.get('[data-test="apply-import"]').trigger('click')
  const applied = wrapper.emitted('apply')?.[0]?.[0]
  expect(applied).not.toHaveProperty('affiliation_zh')
  expect(applied.primary_email).toBe(importedEmail)
  expect(applied.registration_password).toBe('Synthetic-Passphrase-123!')
})
```

另覆盖：DOC/DOCX accept 属性；上传失败不 emit `apply`；警告可见；密码框为 `type=password`；应用只 emit 草稿，不调用 create/update API；在 AuthorForm 应用后 dirty 为 true、已有值不变、密码掩码；LocalStorage/SessionStorage 不发生写入。

- [ ] **Step 2: 运行导入组件测试并确认模块不存在**

Run: `npm --prefix frontend test -- AuthorProfileImport.test.ts`
Expected: FAIL，组件和 API 方法不存在。

- [ ] **Step 3: 实现 multipart API 和预览组件**

API 方法：

```typescript
export async function parseAuthorProfileImport(
  file: File,
  authorId?: string,
): Promise<{ draft: AuthorProfileImportDraft; warnings: string[] }> {
  const body = new FormData()
  body.append('file', file)
  if (authorId) body.append('author_id', authorId)
  const response = await api.post('/author-profile-imports/parse', body)
  return response.data
}
```

`AuthorProfileImport` props 为 `authorId?: string`、`disabled?: boolean`、`existingFields: string[]`。内部只保存当前 File、busy、error、解析结果和选中字段；关闭预览时清空草稿和密码，不写 Web Storage。

预览字段使用固定标签表，值控件按类型渲染：单位/简介为只读 textarea，密码为密码框，其余为文本输入；允许在预览中修正英文姓/名。默认选中所有非空候选，但 `existingFields` 中的字段不选中。点击应用时构造只含选中字段的新对象并 emit `apply`，随后清空本地秘密。

- [ ] **Step 4: 将预览应用接入 AuthorForm**

在表单顶部挂载组件，传入 `author?.id` 和当前非空字段名列表。应用处理器逐字段赋值，空值不覆盖；英文署名导入时设置手动编辑标记，邮箱授权和验证状态不变。不要调用 `guard.capture()`，让 `useDirtyGuard` 把导入后的值识别为未保存修改。

解析、预览和应用过程不得 emit 表单的 `submit`；最终保存仍由用户点击“保存作者”。

- [ ] **Step 5: 运行导入、表单和构建验证**

Run:

```bash
npm --prefix frontend test -- AuthorProfileImport.test.ts AuthorForm.test.ts
npm --prefix frontend run build
```

Expected: PASS；已有值默认不覆盖，应用不直接保存。

- [ ] **Step 6: 提交导入预览交互**

```bash
git add frontend/src/api/authors.ts frontend/src/components/AuthorProfileImport.vue frontend/src/components/AuthorProfileImport.test.ts frontend/src/components/AuthorForm.vue frontend/src/components/AuthorForm.test.ts
git commit -m "feat: preview imported author profile fields" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 9: 移除独立单位流程并接入作者列表和详情

**Files:**
- Modify: `frontend/src/views/authors/AuthorListView.vue`
- Modify: `frontend/src/views/authors/AuthorListView.test.ts`
- Modify: `frontend/src/views/authors/AuthorDetailView.vue`
- Modify: `frontend/src/views/authors/AuthorDetailView.test.ts`
- Delete: `frontend/src/components/InstitutionLinkForm.vue`
- Delete: `frontend/src/components/InstitutionLinkForm.test.ts`
- Delete: `frontend/src/components/EmailTable.vue`
- Delete: `frontend/src/components/EmailTable.test.ts`
- Modify: `frontend/src/App.vue:17-25`
- Modify: `frontend/src/views/dashboard/DashboardView.vue:99`
- Modify: 相关导航测试
- Modify: `frontend/src/style.css` 的表单分组和导入预览样式

**Interfaces:**
- Consumes: Task 7/8 的聚合 API 和表单。
- Produces: 只有一个作者管理工作流；旧单位/邮箱 API 文件仍保留供兼容调用，但页面不再使用。

- [ ] **Step 1: 改写视图测试以固定单一工作流**

列表测试断言：

1. 标题为“作者信息”，不存在 `institutions-tab`、添加单位或单位表格。
2. 添加作者调用 `/author-profiles` 一次，payload 包含主邮箱和密码；成功后才关闭 modal 并刷新列表。
3. 保存失败保留表单和 dirty guard。
4. 作者删除、搜索、排序、分页保持原行为。

详情测试断言：

1. 有邮箱权限时调用 `GET /author-profiles/:id`；无邮箱权限时只回退 `GET /authors/:id` 的只读视图。
2. 编辑要求资料修改和邮箱读取权限，保存调用 `PUT /author-profiles/:id` 一次。
3. 页面不存在独立单位关联、EmailTable 和注册密码管理区。
4. 中英文单位和简介显示在作者详情中；主邮箱状态和密码是否设置只在聚合响应中展示。
5. 切换作者 ID 时，迟到的旧聚合响应不得覆盖新作者；沿用现有 sequence 测试方式。
6. 无邮箱权限但有资料修改权限时显示“缺少邮箱读取权限，不能编辑完整作者信息”，不发送聚合写请求。

- [ ] **Step 2: 运行视图测试并确认旧实现失败**

Run: `npm --prefix frontend test -- AuthorListView.test.ts AuthorDetailView.test.ts`
Expected: FAIL，仍有单位 tab、独立邮箱/密码流程和旧 API 调用。

- [ ] **Step 3: 简化列表为单一作者资源**

删除 `AuthorListView` 中 institution state、query、CRUD、guard、国家选项、tab 和模板。创建只调用：

```typescript
const result = await createAuthorProfile(payload as AuthorProfileCreate)
authors.value = [result, ...authors.value.filter((item) => item.id !== result.id)]
showAuthorForm.value = false
await loadAuthors()
showSaveSuccess()
```

如果刷新失败，保留已创建成功的事实并显示刷新错误，不重发创建请求。标题和 modal 描述统一为“作者信息”。

- [ ] **Step 4: 简化详情为聚合读取/更新**

`author` 类型为 `AuthorResponse | AuthorProfileResponse | null`。`canReadEmails` 时调用 `getAuthorProfile`，否则调用 `getAuthor`；`canManage` 必须同时包含资料读取、资料修改和邮箱读取。

保存调用 `updateAuthorProfile(authorId, payload as AuthorProfileUpdate)`，成功结果直接替换当前作者并关闭表单。删除全部 affiliation/email/password 独立 state、方法和模板；移除 `EmailTable`、`InstitutionLinkForm` 及其死代码文件。保留授权链接、删除保护和路由切换 sequence。

无邮箱权限的只读页面继续展示基本作者资料，不通过异常响应推断未授权邮箱或密码信息。

- [ ] **Step 5: 更新导航、文案和响应式样式**

将侧边栏和仪表盘快捷入口改为“作者信息”，说明改为“维护中英文资料、注册邮箱和密码”。表单按四组使用 `fieldset/legend` 或相等的语义分组；textarea 垂直调整大小；预览在窄屏保持单列，按钮沿用现有 action 样式，不引入新 UI 依赖。

- [ ] **Step 6: 运行作者与全部前端测试**

Run:

```bash
npm --prefix frontend test
npm --prefix frontend run build
```

Expected: PASS；没有组件引用已删除文件，旧 API 兼容类型测试仍通过。

- [ ] **Step 7: 提交页面整合**

```bash
git add frontend/src
git commit -m "feat: consolidate author information workflows" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

---

### Task 10: 文档、完整验证和真实浏览器验收

**Files:**
- Modify: `README.md`
- Modify: `docs/security.md`
- Create: `docs/acceptance-author-profile-import.md`
- Modify: 代码审查发现的必要文件及对应测试

**Interfaces:**
- Consumes: Tasks 1–9 的完整实现。
- Produces: 可复核的全量测试、构建和实际浏览器结果；所有服务按现有 launchd 约定运行。

- [ ] **Step 1: 更新安全与使用文档**

在 README 说明作者信息支持中英文资料、主邮箱、加密注册密码和一份 DOC/DOCX 一位作者的本地预览导入。安全文档明确：

- 注册密码仍为可解密的自动化凭据，不等同于用户登录密码哈希；只允许授权流程读取。
- 新任务缺少作者密码会失败，不再随机生成；历史任务级凭据只作兼容回退。
- Word 不发送外部模型，原文件只临时存在，解析响应禁止缓存，预览应用不直接入库。
- 旧单位 API 尚在，但标准前端已使用自由文本单位；稿件最小作者响应不变。

- [ ] **Step 2: 运行完整项目验证**

先调用 `superpowers:verification-before-completion`，再运行：

```bash
bash scripts/verify.sh
```

Expected: Ruff、mypy、MySQL pytest、覆盖率、OpenAPI/Newman、前端测试和生产构建全部实际退出码为 0。任何失败都回到所属 Task 修复并重跑该 Task 测试及完整 `verify.sh`，不得只记录成功部分。

- [ ] **Step 3: 启动真实应用并验收**

调用 `run-ai-journal-submission-agent` 技能启动或复用应用。遵守 launchd 约定：用项目脚本/status 和 `launchctl kickstart` 重启既有后端/Worker，绝不启动第二个 Uvicorn。

使用虚构作者和虚构密码在浏览器验证：

1. 新建作者，四组字段均可填写；缺少密码不能保存。
2. 重新打开详情，资料、主邮箱状态和 `已设置` 正确，普通响应无密码。
3. 导入同构虚构 DOCX，预览字段完整；已有中文单位默认不覆盖，勾选后才替换。
4. 导入真实转换的 DOC，结果与 DOCX 一致；无法识别字段有警告。
5. 应用预览后未产生保存请求，点击保存只产生一次聚合 PUT/POST。
6. 页面无单位 tab、单位关联、独立 EmailTable 和独立密码管理区；刷新后数据保持。
7. 准备自动注册数据，确认使用作者密码和新单位；缺少密码时显示明确错误。
8. 分别生成中英文稿件材料，确认单位语言及旧数据回退正确。

- [ ] **Step 4: 记录真实验收证据**

在 `docs/acceptance-author-profile-import.md` 记录实际执行的命令、退出码、浏览器操作、DOC/DOCX 类型、网络请求路径和结果。截图、请求和示例只使用虚构秘密；skip、未执行和失败项必须原样写明，不得写成通过。

- [ ] **Step 5: 进行最终代码审查并修复发现**

按所选执行方式完成 whole-branch review。重点检查密码/文档泄漏、事务回滚、旧作者兼容、权限、迟到响应、未识别字段默认不覆盖和下游旧单位回退。每个修复先添加失败测试，再运行对应测试和完整验证。

- [ ] **Step 6: 提交文档与验收结果**

```bash
git add README.md docs/security.md docs/acceptance-author-profile-import.md
git commit -m "docs: verify unified author profile import" -m "Co-Authored-By: Kimi <noreply@moonshot.cn>"
```

如审查修复涉及代码，将已审核的代码和测试文件一并明确加入，不使用 `git add .`。
