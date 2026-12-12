# 作者档案完整解析与投稿使用 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复作者 Word 导入的整体分流错误，完整提取并保存明确的中英文作者资料，并让声明了性别控件的投稿平台精确使用已确认性别。

**Architecture:** 主工作区沿用现有本地确定性解析器、SQLAlchemy 作者模型、聚合资料事务和 Vue 表单。投稿工作树与 main 已分别分叉 17/129 个提交且迁移序列不同，因此不做全量合并，只回移 `gender` 及其投稿快照/适配器支持；其他个人资料留在主档案中，等目标平台有明确合同后再逐项启用。

**Tech Stack:** Python 3.13、FastAPI、Pydantic 2、SQLAlchemy 2、Alembic、MySQL 8、pytest、Vue 3、TypeScript、Vitest。

**Spec:** `docs/superpowers/specs/2026-12-12-author-profile-completeness-design.md`

## Global Constraints

- 只提取文档明确值；不根据姓名、照片或称谓推断性别，不自动翻译，不补造出生日期精度。
- 测试和文档使用同构虚构数据；不得提交真实文档、真实个人资料、邮箱或密码。
- 解析接口保持只读；密码和文档全文不进入日志、审计、警告或浏览器持久化。
- 普通稿件共同作者最小响应、历史文档和既有投稿任务快照保持不变。
- 所有后端命令从对应工作区的 `backend/` 运行，使用 `../.venv/bin/python`；前端命令使用 `npm --prefix frontend ...`（投稿工作树同理）。
- 不创建提交或推送，除非用户另行明确要求；每个任务以完整测试和 diff 审查收尾。
- 数据库变更后连续运行两次迁移及 `alembic check`，再用 launchctl 重启既有服务，不启动第二个 Uvicorn。

## Review Focus

- 文档以“期刊”“选题”开头：Task 2 必须证明后续姓名和中英文单位不再丢失。
- 中文简介或英文简介包含研究女性的内容但没有作者性别：Task 2 必须保持 `gender=None`。
- 显式 `Given name` / `Family name` 与全名顺序不同：Task 2 必须保留显式值并避免位置覆盖。
- 历史作者新 JSON 列为 `NULL`：Task 1/3 必须让 API 返回空数组而不是 500。
- 投稿合同声明性别控件但作者未说明：Task 5 必须在任何浏览器调用前失败；未声明时不得把性别写入快照。

---

### Task 1: 扩展作者模型、迁移和 API 合同

**Files:**
- Create: `backend/alembic/versions/0020_author_extended_profile.py`
- Modify: `backend/app/models/authors.py`
- Modify: `backend/app/schemas/authors.py`
- Test: `backend/tests/test_author_profile_migration.py`
- Test: `backend/tests/test_author_profiles_api.py`
- Test: `backend/tests/test_authors_api.py`

**Interfaces:**
- Produces: `Author.birth_date`, `Author.gender`, `Author.ethnicity_zh/en`, `Author.native_place_zh/en`, `Author.degree_zh/en`, `Author.professional_title_zh/en`, `Author.research_areas_zh/en`。
- Produces: Pydantic `Gender = Literal["male", "female", "other"]` 和部分日期校验；上述字段在普通/聚合资料请求响应及 `AuthorProfileImportDraft` 中同名。
- `research_areas_zh/en` 的 API 类型为 `list[str]`；导入草稿为 `list[str] | None`。

- [ ] **Step 1: 写迁移与 Schema 失败测试**

在 `test_author_profile_migration.py` 添加从 `0019` 升级后的列测试，并验证既有作者新文本值为 `None`、研究列表读取为空。至少断言：

```python
expected = {
    "birth_date", "gender", "ethnicity_zh", "ethnicity_en",
    "native_place_zh", "native_place_en", "degree_zh", "degree_en",
    "professional_title_zh", "professional_title_en",
    "research_areas_zh", "research_areas_en",
}
columns = {column["name"] for column in inspect(db_engine).get_columns("authors")}
assert expected <= columns
```

在资料 API 测试的 `profile_payload()` 加入全部新字段，使用 `birth_date="1978-04"`、`gender="female"`、成对的中英文背景字段和 `research_areas_zh=["体育教育", "体育养生"]`。新增非法值参数测试：`gender="unknown"`、`birth_date="1978-13"`、`birth_date="1978-02-30"`、研究方向含非字符串或空白项均应返回 422。

- [ ] **Step 2: 运行测试确认 RED**

Run: `../.venv/bin/python -m pytest tests/test_author_profile_migration.py tests/test_author_profiles_api.py -q`
Expected: 新迁移测试因列不存在而失败，新 API 字段/校验测试因合同未实现而失败；既有测试不得被误删。

- [ ] **Step 3: 实现迁移、模型和 Schema**

迁移 `revision="0020"`、`down_revision="0019"`，添加十个可空文本列和两个可空 JSON 列；`downgrade` 逆序删除。出生日期用共享校验函数仅接受有效的 `YYYY`、`YYYY-MM`、`YYYY-MM-DD`，`datetime` 仅用于验证真实日历日期，不把部分日期转成完整日期。

所有文本字段可空并限制合理长度；`gender` 使用 `Gender`；研究方向在请求中使用非空白字符串列表，在响应中使用 `Field(default_factory=list)`。导入草稿研究列表保持可空以区分“未提取”和空列表。

- [ ] **Step 4: 运行模型/合同测试**

Run: `../.venv/bin/python -m pytest tests/test_author_profile_migration.py tests/test_author_profiles_api.py tests/test_authors_api.py -q`
Expected: 迁移测试通过；持久化断言若因 Service 尚未投影而失败，保留该 RED 供 Task 3 关闭，不改测试降低要求。

- [ ] **Step 5: 审查迁移差异**

Run: `git diff -- backend/app/models/authors.py backend/app/schemas/authors.py backend/alembic/versions/0020_author_extended_profile.py`
Expected: 只有本任务字段、校验和测试，无真实作者数据。

### Task 2: 修复解析分流并完整提取明确字段

**Files:**
- Modify: `backend/app/services/author_profile_parser.py`
- Test: `backend/tests/test_author_profile_parser.py`

**Interfaces:**
- Consumes: Task 1 的 `AuthorProfileImportDraft` 字段。
- Produces: 现有 `parse_author_profile_text(text: str) -> AuthorProfileImportResponse`，不新增网络或数据库依赖。

- [ ] **Step 1: 写同构文档回归测试**

新增包含“期刊”“选题”、中文姓名、中文单位、英文署名、英文单位、中英文简介、虚构邮箱/密码的测试。断言：

```python
assert draft.display_name == "韩某"
assert draft.affiliation_zh.startswith("示例大学")
assert draft.english_display_name == "San Zhang"
assert draft.affiliation_en.startswith("Example University")
assert draft.birth_date == "1978-04"
assert draft.gender == "female"
assert draft.ethnicity_zh == "汉"
assert draft.native_place_zh == "河南新乡"
assert draft.degree_zh == "硕士"
assert draft.professional_title_zh == "副教授"
assert draft.research_areas_zh == ["武术与民族传统体育", "体育养生", "运动与情绪疏导"]
assert "有 6 行内容未识别" not in result.warnings
```

英文简介独立断言 `ethnicity_en`、`native_place_en`、`degree_en`、`professional_title_en` 和英文研究列表；不要假设中英文列表数量相同。

- [ ] **Step 2: 添加显式姓名与不确定输入测试**

覆盖 `Family name: Zhang`、`Given name: San`、`Middle name: Alex` 和中文同义标签；显式部件不得被 `english_display_name="San Alex Zhang"` 的位置规则覆盖。只有全名时必须出现“请确认英文姓和英文名”。覆盖 `性别：男`、`Gender: Female`、`Sex: Male`、明确 `other`，以及姓名、“先生/女士”、研究方向包含“女性/female”均不能单独决定性别。中英文性别或日期冲突时字段为 `None` 且有字段级警告。

- [ ] **Step 3: 运行解析测试确认 RED**

Run: `../.venv/bin/python -m pytest tests/test_author_profile_parser.py -q`
Expected: 同构文档复现姓名/单位缺失，新结构化字段和显式姓名标签失败。

- [ ] **Step 4: 实现最小解析改造**

将 `_first_label_index` 改为只识别 `_LABELS` 和凭据标签，不把任意 `标签：内容` 当起点；已知 `期刊`、`选题`行单独跳过。向 `_LABELS` 添加英文姓名部件和扩展字段标签，并保持显式值优先。

把简介结构提取拆成文件内小函数：按语言提取出生日期、性别、民族、籍贯、学位、职称和研究方向，再比较中英文性别/日期。性别使用带上下文的独立值模式，不做全文子串猜测；出生日期先规范再比较。研究方向只按明确分隔符拆分，不拆分普通英文 `and`。

- [ ] **Step 5: 运行解析及导入接口回归**

Run: `../.venv/bin/python -m pytest tests/test_author_profile_parser.py tests/test_author_profile_import_api.py -q`
Expected: 全部通过，密码仍不进入警告，DOC/DOCX 接口仍不写业务数据库。

### Task 3: 完成资料规范化、持久化和审计边界

**Files:**
- Modify: `backend/app/services/authors.py`
- Modify: `backend/app/services/author_profiles.py`（仅在响应归一化需要时）
- Test: `backend/tests/test_author_profiles_api.py`
- Test: `backend/tests/test_authors_api.py`
- Test: `backend/tests/test_authorization_boundaries.py`

**Interfaces:**
- Consumes: Task 1 模型/Schema。
- Produces: 普通及聚合资料 API 对新字段的完整创建、读取和部分更新；`SAFE_FIELDS` 只额外包含 `gender`。

- [ ] **Step 1: 写持久化和隐私失败测试**

创建后逐项断言数据库和响应相等；更新只修改 `gender` 时其他新字段不变；历史作者 JSON 列为 `None` 时响应为 `[]`。审计文本允许出现规范化的 `female`，但不得出现出生日期、民族、籍贯、学位、职称、研究方向、简介或真实秘密。非法部分日期/性别不得改变数据库。

- [ ] **Step 2: 运行测试确认 RED**

Run: `../.venv/bin/python -m pytest tests/test_author_profiles_api.py tests/test_authors_api.py -q`
Expected: 新字段尚未规范化/投影或审计边界相关断言按实际缺口失败。

- [ ] **Step 3: 实现规范化与响应投影**

在 `AuthorService._normalized_values` 对八个新增文本字段做 NFC/trim/空串转 `None`，对两个研究列表做防御性复制并保持顺序；Schema 已拒绝空白项。`AuthorService._response` 将数据库 `None` 研究列表投影为 `[]`。`SAFE_FIELDS` 只增加 `gender`；聚合服务继续复用该投影和安全摘要，不另建持久化路径。

- [ ] **Step 4: 运行资料、权限和最小响应回归**

Run: `../.venv/bin/python -m pytest tests/test_author_profiles_api.py tests/test_authors_api.py tests/test_authorization_boundaries.py tests/test_manuscripts_api.py -q`
Expected: 全部通过；共同作者响应没有新增个人资料字段。

### Task 4: 前端完整预览和作者表单

**Files:**
- Modify: `frontend/src/api/authors.ts`
- Modify: `frontend/src/components/authorFormState.ts`
- Modify: `frontend/src/components/AuthorProfileImport.vue`
- Modify: `frontend/src/components/AuthorForm.vue`
- Test: `frontend/src/components/AuthorProfileImport.test.ts`
- Test: `frontend/src/components/AuthorForm.test.ts`
- Test: `frontend/src/views/authors/AuthorListView.test.ts`
- Test: `frontend/src/views/authors/AuthorDetailView.test.ts`

**Interfaces:**
- Consumes: Task 1/3 的 API 字段和 Task 2 的草稿字段。
- Produces: 表单状态 `birth_date: string`、`gender: '' | 'male' | 'female' | 'other'`、八个文本字段及 `research_areas_zh/en: string[]`。

- [ ] **Step 1: 写前端失败测试**

导入草稿加入全部新字段，验证每项显示、可编辑、可勾选，已有值不默认覆盖，研究方向按每行一项编辑，性别用选择框。验证应用后 `AuthorForm` 状态及提交 payload 完整，空性别提交 `null`，研究列表为空时提交 `[]`；更新响应重新填充表单不丢字段，dirty guard 能发现列表变化。

- [ ] **Step 2: 运行测试确认 RED**

Run: `npm --prefix frontend run test -- --run src/components/AuthorProfileImport.test.ts src/components/AuthorForm.test.ts`
Expected: 新字段不存在或提交缺失导致失败。

- [ ] **Step 3: 实现类型、预览和表单**

为导入字段元数据增加 `kind: 'text' | 'multiline' | 'secret' | 'gender' | 'list'` 等明确类型，避免对数组使用 `String(value)` 判断。所有非秘密预览字段可编辑；列表用换行与 `string[]` 互转。表单新增“个人背景”和“学术信息”分组，复用统一 `submit` 和状态映射；已有内容检测同时覆盖非空数组。

- [ ] **Step 4: 运行前端测试、类型检查和构建**

Run: `npm --prefix frontend run test -- --run src/components/AuthorProfileImport.test.ts src/components/AuthorForm.test.ts src/views/authors/AuthorListView.test.ts src/views/authors/AuthorDetailView.test.ts`
Run: `npm --prefix frontend exec vue-tsc -- --noEmit && npm --prefix frontend run build`
Expected: 全部通过，无 TypeScript 动态字段类型绕过。

### Task 5: 投稿工作树的性别快照与精确填写

**Files:**
- Create in submission worktree: `backend/alembic/versions/0014_submission_author_gender.py`
- Modify in submission worktree: `backend/app/models/authors.py`
- Modify in submission worktree: `backend/app/services/submission_preparation.py`
- Modify in submission worktree: `backend/app/automation/editorial_manager_config.py`
- Modify in submission worktree: `backend/app/automation/editorial_manager.py`
- Test in submission worktree: `backend/tests/test_submission_preparation.py`
- Test in submission worktree: `backend/tests/test_editorial_manager_adapter.py`

**Interfaces:**
- Consumes: 投稿工作树现有 `_authors_snapshot`、`portal.adapter_capability_config`、`AdapterContext.authors` 和合成 Editorial Manager 页面。
- Produces: 只有配置包含 `author_gender` 选择器时，新快照作者项才包含 `gender`；适配器使用同一配置填写并回读。

- [ ] **Step 1: 写快照最小化与必填缺失测试**

默认门户配置的快照不得包含 `gender`。在配置中加入 `author_gender="#author-{position}-gender"` 后，明确性别的作者快照包含规范值；任一作者为 `None` 时 `prepare` 抛出数据不完整错误，且不得创建任务或触发 Worker/浏览器。

- [ ] **Step 2: 写适配器失败测试**

合成页面增加性别 input/select 和回读 JSON。声明选择器时填写 `female` 等精确值，`_expected_authors` 包含性别；缺失、未知值或页面回读不同均抛 `AdapterContractError`。未声明选择器时保持现有作者填写和摘要完全不变。

- [ ] **Step 3: 运行投稿测试确认 RED**

Run from submission worktree `backend/`: `../.venv/bin/python -m pytest tests/test_submission_preparation.py tests/test_editorial_manager_adapter.py -q`
Expected: 新配置键、快照性别及失败关闭行为尚未实现而失败。

- [ ] **Step 4: 实现分支内最小回移**

分支迁移 `revision="0014"`、`down_revision="0013"`，仅添加可空 `gender`，避免复制主分支其他迁移。`_authors_snapshot(manuscript_id, *, include_gender: bool)` 按配置决定是否投影性别；在准备阶段、冻结任务之前校验必填值。配置允许带一个 `{position}` 的 `author_gender`，但不加入现有全局必填选择器集合，因此旧配置仍有效。适配器只在配置存在时读取、填写和回读性别，禁止默认猜测。

- [ ] **Step 5: 运行投稿回归并审查两个工作树**

Run: `../.venv/bin/python -m pytest tests/test_submission_preparation.py tests/test_editorial_manager_adapter.py tests/test_submission_worker.py -q`
Expected: 全部通过。分别运行 `git status --short`，确认投稿工作树原有未跟踪设计文档未被覆盖，主工作区文件未被该任务意外修改。

### Task 6: 完整验证和实际文档本地验收

**Files:**
- Modify: `docs/acceptance-author-profile-import.md`（只记录真实执行结果）
- No source files unless verification exposes a specific reproducible defect.

**Interfaces:**
- Consumes: Tasks 1–5 的实现。

- [ ] **Step 1: 运行主工作区完整后端/前端检查**

Run from repository root: `bash scripts/verify.sh`
Expected: 退出码 0；若失败，记录完整失败并回到所属任务修复，不跳过。

- [ ] **Step 2: 运行投稿工作树相关完整检查**

Run from submission worktree: 后端至少运行完整 `../.venv/bin/python -m pytest`；若该分支存在验证脚本，再运行其 `bash scripts/verify.sh`。
Expected: 记录通过数量和失败；不得把主工作区结果冒充投稿分支结果。

- [ ] **Step 3: 迁移开发库并重启服务**

Run from main `backend/`: 连续两次 `../.venv/bin/python -m alembic upgrade head`，随后 `../.venv/bin/python -m alembic check`。使用 `launchctl kickstart -k gui/$(id -u)/com.academic-submission-agent.backend` 及受模型影响的既有 Worker 标签重启。检查 8000 健康接口且只有一个监听进程。

- [ ] **Step 4: 对用户文档执行掩码对照验收**

调用现有 `parse_document` 和 `parse_author_profile_text`，只输出字段是否成功及掩码后的值。逐项核对姓名、单位、简介、出生年月、性别、民族、籍贯、学位、职称、研究方向、邮箱和密码。不得保存真实文档到仓库或把真实密码写入输出。

- [ ] **Step 5: 浏览器验收与最终报告**

使用项目运行技能复用本地前端，通过合成作者数据验证预览、编辑、保存、重新打开和缺失性别投稿拦截。真实文档只验证导入预览，不自动点击持久化或外部投稿。最终明确区分：自动化测试通过、真实文档本地解析通过、真实外部网站未验证（除非实际执行并有回读证据）。
