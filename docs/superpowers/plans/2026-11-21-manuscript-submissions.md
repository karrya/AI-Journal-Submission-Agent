# Manuscript Multi-Journal Submissions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为一篇稿件提供多期刊、多轮次投稿管理，并交付 Editorial Manager 的可恢复自动化、人工最终确认和回执证据闭环。

**Architecture:** 投稿业务状态与浏览器任务状态分离。`Submission` 保存稿件对某期刊的一轮关系，`SubmissionTask` 保存每次自动化执行的冻结材料和恢复点，独立 Worker 通过平台适配器执行；最终 Submit 以数据库外部动作标记为临界点，标记后任何异常都只能进入人工核查。

**Tech Stack:** FastAPI 0.115.12、Pydantic 2.11.4、SQLAlchemy 2.0.41、MySQL 8、Alembic 1.16.1、Playwright 1.65.2、cryptography 50.0.2、Vue 3、TypeScript、Vitest、Element Plus、pytest。

**Spec:** `docs/superpowers/specs/2026-11-21-manuscript-submissions-design.md`

## Global Constraints

- 主键使用 `CHAR(36)` UUID；MySQL InnoDB、utf8mb4；UTC 时间使用 `DATETIME(6)`。
- 不同期刊允许并行投稿；同一稿件、同一期刊最多一条未结束轮次，由数据库生成列和唯一约束最终保证。
- 每次执行冻结版本、作者、文件、账号和表单摘要；重试使用原任务，修改材料必须创建新任务，不覆盖历史快照。
- `last_external_action=FINAL_SUBMIT_STARTED` 必须在最终点击前独立提交；写入后发生任何异常都禁止自动重放。
- 最终提交确认令牌有效期 600 秒、仅本人、仅一次、绑定任务和规范化摘要；CI 和自动化测试不得访问真实期刊网站。
- 真实注册和投稿只能在用户明确授权的目标期刊、账号和材料上执行；真实最终提交必须由用户现场单独确认。
- 不保存明文密码、Cookie、Session Storage 或确认令牌；不绕过 CAPTCHA、MFA、邮箱验证和网站访问限制。
- Editorial Manager 自动化默认关闭；未支持平台只能人工登记，页面不得展示自动化按钮。
- 测试只能使用 `ENVIRONMENT=test` 和固定 `academic_submission_agent_test` MySQL 数据库，不得连接开发或生产数据。
- 所有任务先写失败测试，再做最小实现；每个任务只提交本任务文件，禁止 `git add .` 或 `git add -A`。
- 执行前调用 `superpowers:using-git-worktrees` 建立隔离环境，并以当时 `git status` 为准排除已有改动；不得覆盖或提交其他会话的弹窗组件及测试修改。
- 提交信息末尾使用 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。

## Review Focus

- **MySQL 并发与可空唯一键**：两个并发请求创建同一期刊有效轮次只能成功一个，不同期刊均可成功；Task 1 和 Task 2 用生成列及双 Session 测试固定。
- **跨稿件版本、文件、作者、入口或账号的混淆输入**：必须拒绝且不得创建任务；Task 7 用组合错误和文件哈希变化测试固定。
- **最终动作标记后、实际点击前 Worker 崩溃**：必须保守进入 `submission_unknown`，不能认为“没点击所以安全”；Task 9 用故障注入测试固定。
- **确认令牌重放、跨用户、过期或摘要变化**：只能有一个请求成功且不得触发外部动作；Task 10 用并发消费和篡改测试固定。
- **Editorial Manager 页面漂移、异常域名或挑战页面**：必须失败关闭并转人工，不能猜字段或继续点击；Task 11、12、13 用 DOM 变异、重定向和 CAPTCHA 测试固定。

---

### Task 1: 建立投稿轮次与状态历史数据模型

**Files:**
- Create: `backend/alembic/versions/0011_submission_management.py`
- Create: `backend/app/models/submissions.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `backend/tests/conftest.py`
- Create: `backend/tests/test_submission_schema.py`

**Interfaces:**
- Consumes: 现有 `Base`、`UUIDPrimaryKeyMixin`、`CreatedUpdatedByMixin`、`CreatedAtMixin`、`Manuscript`、`ManuscriptAuthor`、`JournalSubmissionPortal`。
- Produces: `Submission`、`SubmissionStatusHistory`、`TERMINAL_SUBMISSION_STATUSES`；迁移头 `0011`；测试夹具 `submission_records`。

- [ ] **Step 1: 写迁移和唯一约束失败测试**

```python
from sqlalchemy import inspect, text
from app.models import Submission


def test_submission_schema_is_at_0011(db_engine):
    with db_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0011"
    assert {"submissions", "submission_status_history"} <= set(
        inspect(db_engine).get_table_names()
    )


def test_active_scope_only_blocks_unfinished_rounds():
    expression = str(Submission.__table__.c.active_scope.computed.expression)
    for status in ("accepted", "rejected", "withdrawn", "cancelled"):
        assert f"'{status}'" in expression
    assert Submission.__table__.c.active_scope.computed is not None
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_schema.py -q`
Expected: FAIL，`app.models.submissions` 不存在，迁移头不是 `0011`。

- [ ] **Step 3: 实现迁移、ORM 和可复用测试夹具**

```python
TERMINAL_SUBMISSION_STATUSES = frozenset(
    {"accepted", "rejected", "withdrawn", "cancelled"}
)


class Submission(UUIDPrimaryKeyMixin, CreatedUpdatedByMixin, Base):
    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint(
            "manuscript_id", "journal_id", "round_number",
            name="uq_submissions_manuscript_journal_round",
        ),
        UniqueConstraint(
            "manuscript_id", "journal_id", "active_scope",
            name="uq_submissions_manuscript_journal_active",
        ),
        Index("ix_submissions_manuscript_status", "manuscript_id", "status"),
        MYSQL_TABLE_OPTIONS,
    )

    manuscript_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("manuscripts.id", ondelete="RESTRICT"), nullable=False
    )
    author_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("authors.id", ondelete="RESTRICT"), nullable=False
    )
    journal_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("journals.id", ondelete="RESTRICT"), nullable=False
    )
    portal_id: Mapped[str] = mapped_column(
        CHAR(36), ForeignKey("journal_submission_portals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(VARCHAR(40), default="planned", nullable=False)
    active_scope: Mapped[str | None] = mapped_column(
        VARCHAR(7),
        Computed(
            "CASE WHEN status NOT IN ('accepted','rejected','withdrawn','cancelled') "
            "THEN 'BLOCKED' ELSE NULL END",
            persisted=True,
        ),
        nullable=True,
    )
```

迁移同时加入平台代码、外部稿件编号、外部原状态、备注、提交时间、最近核查时间和创建更新字段。`submission_status_history` 保存投稿、前后状态、来源、可选任务、操作者、备注和时间；历史外键全部 `RESTRICT`。

在 `conftest.py` 增加 `submission_records`，创建两个出版社、各一个期刊及已验证入口、一篇稿件和一名通讯作者。第一入口固定为 `platform_code='EDITORIAL_MANAGER'`、`adapter_code='EDITORIAL_MANAGER'`、`adapter_version='1.0.0'`、`adapter_support_status='SUPPORTED'`、`support_status='SUPPORTED'`，供后续自动化测试使用；第二入口使用不支持的平台，供人工管理测试使用。第一出版社补充 `registration_code='ELSEVIER'` 和支持的注册配置，供 Task 13 使用。稿件至少包含以下必要字段：

```python
record = Manuscript(
    internal_number=f"M-{uuid4()}",
    owner_author_id=author.id,
    title="Multi-journal study",
    abstract="Abstract",
    keywords=[],
    article_type="research",
    language="en",
)
```

清理顺序依次加入 `submission_status_history`、`submissions`，位置在 `manuscripts`、`journals`、`authors` 之前；保留既有清理逻辑。

- [ ] **Step 4: 验证迁移、模型和既有清理测试**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_schema.py tests/test_schema_constraints.py tests/test_manuscripts_api.py -q`
Expected: PASS；测试数据库能重复升级和清理。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/alembic/versions/0011_submission_management.py backend/app/models/submissions.py backend/app/models/__init__.py backend/tests/conftest.py backend/tests/test_submission_schema.py
git commit -m "feat: add manuscript submission rounds" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: 实现投稿权限、创建查询和人工状态机

**Files:**
- Modify: `backend/app/services/permissions.py`
- Create: `backend/app/schemas/submissions.py`
- Create: `backend/app/repositories/submissions.py`
- Create: `backend/app/services/submission_workflow.py`
- Create: `backend/app/services/submissions.py`
- Create: `backend/tests/test_submission_service.py`

**Interfaces:**
- Consumes: Task 1 `Submission`、`submission_records`，现有 `grant_factory`、`operator` 和 `AppError`。
- Produces: `SubmissionService.create_for_manuscript/list/get/transition`、`SubmissionWorkflowService.transition`、`SubmissionCreate`、`SubmissionTransition`、`SubmissionResponse`、`SubmissionPage`。

- [ ] **Step 1: 写多期刊、同刊冲突和权限失败测试**

```python
def test_same_manuscript_can_plan_different_journals(
    db_session, operator, submission_records, grant_factory
):
    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["submission:read", "submission:manage"],
    )
    service = SubmissionService(db_session, operator, "request-create")
    first = service.create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.journal.id,
            portal_id=submission_records.portal.id,
        ),
    )
    second = service.create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.second_journal.id,
            portal_id=submission_records.second_portal.id,
        ),
    )
    assert first.id != second.id
    assert first.round_number == second.round_number == 1
    assert db_session.get(Manuscript, first.manuscript_id).status == "active"


def test_manage_requires_explicit_author_grant(db_session, operator, submission_records):
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "request-denied").create_for_manuscript(
            submission_records.manuscript.id,
            SubmissionCreate(
                author_id=submission_records.author.id,
                journal_id=submission_records.journal.id,
                portal_id=submission_records.portal.id,
            ),
        )
    assert caught.value.status_code == 403
```

增加同刊第二条有效记录 `409 SUBMISSION_ROUND_ACTIVE`，拒稿后新记录 `round_number=2`，跨入口、跨作者和非署名作者均 `422`，归档稿件 `409`。

- [ ] **Step 2: 运行服务测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_service.py -q`
Expected: FAIL，权限枚举、Schema 和 Service 不存在。

- [ ] **Step 3: 实现创建、查询和作者授权**

```python
class Permission(str, Enum):
    # 保留既有成员，并增加：
    SUBMISSION_READ = "submission:read"
    SUBMISSION_MANAGE = "submission:manage"
    SUBMISSION_PREPARE = "submission:prepare"
    SUBMISSION_CONFIRM = "submission:confirm"
```

`SubmissionService.create_for_manuscript` 锁定稿件行以串行化轮次号分配，验证稿件、作者、署名、期刊和入口归属，计算 `MAX(round_number)+1`，并在创建第一条记录与 `draft → active` 的同一事务中写审计。数据库唯一冲突转换为 `409 SUBMISSION_ROUND_ACTIVE`，不依赖前端预检查。

```python
class SubmissionWorkflowService:
    _manual_targets = frozenset({
        "preparing", "submitted", "under_review", "revision_requested",
        "accepted", "rejected", "withdrawn", "cancelled",
    })

    def transition(self, submission: Submission, target: str) -> None:
        allowed = {
            "planned": {"preparing", "submitted", "cancelled"},
            "preparing": {"submitted", "cancelled"},
            "awaiting_confirmation": {"cancelled"},
            "submitted": {"under_review", "revision_requested", "accepted", "rejected", "withdrawn"},
            "under_review": {"revision_requested", "accepted", "rejected", "withdrawn"},
            "revision_requested": {"preparing"},
        }
        if target not in self._manual_targets or target not in allowed.get(submission.status, set()):
            raise AppError(409, "INVALID_SUBMISSION_STATE", "当前投稿状态不允许该流转")
        submission.status = target
```

`SubmissionService.transition` 要求非空备注，人工登记 `submitted` 时必须提供实际 `submitted_at`，追加 `SubmissionStatusHistory(source="manual")` 并写审计。不得提供任意状态 PATCH。

- [ ] **Step 4: 增加双 Session 并发和状态历史测试**

```python
def test_concurrent_same_journal_round_has_one_winner(
    db_engine, submission_records, operator, grant_factory
):
    grant_factory(
        user=operator, author=submission_records.author,
        permissions=["submission:read", "submission:manage"],
    )

    def create(journal_id: str, portal_id: str) -> str:
        try:
            with Session(bind=db_engine, expire_on_commit=False) as session:
                user = session.get(User, operator.id)
                SubmissionService(session, user, "request-concurrent").create_for_manuscript(
                    submission_records.manuscript.id,
                    SubmissionCreate(
                        author_id=submission_records.author.id,
                        journal_id=journal_id,
                        portal_id=portal_id,
                    ),
                )
                return "created"
        except AppError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(
            lambda args: create(*args),
            [
                (submission_records.journal.id, submission_records.portal.id),
                (submission_records.journal.id, submission_records.portal.id),
            ],
        ))
    assert sorted(outcomes) == ["SUBMISSION_ROUND_ACTIVE", "created"]
```

将最后两个输入替换为两个不同期刊及各自入口，断言结果为 `["created", "created"]`。状态测试断言每次变更只追加一行历史且操作者、备注正确。

- [ ] **Step 5: 运行服务和既有权限回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_service.py tests/test_permissions.py tests/test_authorization_boundaries.py -q`
Expected: PASS。

- [ ] **Step 6: 提交本任务**

```bash
git add backend/app/services/permissions.py backend/app/schemas/submissions.py backend/app/repositories/submissions.py backend/app/services/submission_workflow.py backend/app/services/submissions.py backend/tests/test_submission_service.py
git commit -m "feat: manage multi-journal submission states" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 暴露投稿管理 API 与契约

**Files:**
- Create: `backend/app/api/v1/submissions.py`
- Modify: `backend/app/api/v1/manuscripts.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/test_submissions_api.py`
- Modify: `backend/tests/test_contract_manifest.py`

**Interfaces:**
- Consumes: Task 2 Service 和 Schema。
- Produces: `GET/POST /api/v1/manuscripts/{id}/submissions`、`GET /api/v1/submissions/{id}`、`POST /transitions`、`GET /history`。

- [ ] **Step 1: 写 API 失败测试**

```python
def test_create_and_transition_submission(
    client, operator_context, submission_records, grant_factory, operator
):
    grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["manuscript:read", "submission:read", "submission:manage"],
    )
    created = client.post(
        f"/api/v1/manuscripts/{submission_records.manuscript.id}/submissions",
        json={
            "author_id": submission_records.author.id,
            "journal_id": submission_records.journal.id,
            "portal_id": submission_records.portal.id,
            "notes": "first target",
        },
    )
    assert created.status_code == 201, created.text
    submission_id = created.json()["id"]
    submitted = client.post(
        f"/api/v1/submissions/{submission_id}/transitions",
        json={
            "target": "submitted",
            "note": "Submitted directly on journal site",
            "submitted_at": "2026-11-21T08:00:00Z",
        },
    )
    assert submitted.status_code == 200, submitted.text
    history = client.get(f"/api/v1/submissions/{submission_id}/history")
    assert history.json()["items"][-1]["source"] == "manual"
```

补充未认证 `401`、无 CSRF 写请求拒绝、跨作者 `403`、同刊冲突 `409`、非法流转 `409`、错误归属 `422` 和不存在资源 `404`。

- [ ] **Step 2: 运行 API 测试并确认路由缺失**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submissions_api.py -q`
Expected: FAIL，投稿路由返回 `404` 或模块不存在。

- [ ] **Step 3: 实现路由和 OpenAPI 摘要**

```python
@router.post(
    "/manuscripts/{manuscript_id}/submissions",
    response_model=SubmissionResponse,
    status_code=201,
)
def create_submission(
    manuscript_id: UUID,
    payload: SubmissionCreate,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    principal: Annotated[Principal, Depends(require_csrf)],
):
    return SubmissionService(db, principal.user, request.state.request_id).create_for_manuscript(
        str(manuscript_id), payload
    )
```

将详情、列表、历史、流转接到同一 Service；所有请求使用专用 Schema，列表支持页码、页大小和状态白名单。更新 `main.py` 路由注册、tags、操作摘要和字段标题，并在契约清单加入四个路由及响应 Schema。

- [ ] **Step 4: 运行 API、契约和稿件回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submissions_api.py tests/test_contract_manifest.py tests/test_manuscripts_api.py tests/test_security_matrix.py -q`
Expected: PASS。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/api/v1/submissions.py backend/app/api/v1/manuscripts.py backend/app/api/v1/contract_manifest.py backend/app/main.py backend/tests/test_submissions_api.py backend/tests/test_contract_manifest.py
git commit -m "feat: expose manuscript submission APIs" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: 建立前端投稿 API、标签和独立组件

**Files:**
- Create: `frontend/src/api/submissions.ts`
- Create: `frontend/src/api/submissions.test.ts`
- Modify: `frontend/src/utils/display.ts`
- Create: `frontend/src/components/SubmissionList.vue`
- Create: `frontend/src/components/SubmissionList.test.ts`
- Create: `frontend/src/components/SubmissionCreateForm.vue`
- Create: `frontend/src/components/SubmissionCreateForm.test.ts`
- Create: `frontend/src/components/SubmissionStatusForm.vue`
- Create: `frontend/src/components/SubmissionStatusForm.test.ts`

**Interfaces:**
- Consumes: Task 3 API、现有 `api` Axios 客户端、期刊选项和 `AppModal`。
- Produces: `Submission`、`SubmissionStatus`、`list/create/get/transitionSubmission`、`SubmissionList` 的 `create/status` 事件。

- [ ] **Step 1: 写 API 和组件失败测试**

```typescript
it('creates a journal round without sending publisher_id', async () => {
  const adapter = vi.fn().mockResolvedValue({ data: submission })
  mockedApi.post = adapter
  await createSubmission('manuscript-1', {
    author_id: 'author-1', journal_id: 'journal-1', portal_id: 'portal-1', notes: '',
  })
  expect(adapter).toHaveBeenCalledWith('/manuscripts/manuscript-1/submissions', {
    author_id: 'author-1', journal_id: 'journal-1', portal_id: 'portal-1', notes: '',
  })
})

it('shows publisher, journal, round and independent status', () => {
  const wrapper = mount(SubmissionList, { props: { items: [submission], busy: false } })
  expect(wrapper.text()).toContain('Elsevier')
  expect(wrapper.text()).toContain('Journal A')
  expect(wrapper.text()).toContain('第 1 轮')
  expect(wrapper.text()).toContain('审稿中')
})
```

状态表单覆盖 `submitted` 必须填写实际时间、备注必填、非法目标不显示、提交期间防重复点击；创建表单覆盖期刊变化后重新加载入口、无可用入口禁止提交。

- [ ] **Step 2: 运行前端测试并确认模块不存在**

Run: `npm --prefix frontend test -- src/api/submissions.test.ts src/components/SubmissionList.test.ts src/components/SubmissionCreateForm.test.ts src/components/SubmissionStatusForm.test.ts`
Expected: FAIL，投稿模块和组件不存在。

- [ ] **Step 3: 实现类型、API 和中文显示**

```typescript
export type SubmissionStatus =
  | 'planned' | 'preparing' | 'awaiting_confirmation' | 'submitted'
  | 'under_review' | 'revision_requested' | 'submission_unknown'
  | 'accepted' | 'rejected' | 'withdrawn' | 'cancelled'

export interface Submission {
  id: string
  manuscript_id: string
  journal_id: string
  journal_name: string
  publisher_name: string
  portal_id: string
  platform_code: string
  round_number: number
  status: SubmissionStatus
  external_manuscript_id: string | null
  submitted_at: string | null
  updated_at: string
}
```

中文标签固定为候选、准备中、待确认、已投稿、审稿中、待修改、结果待核查、已录用、已拒稿、已撤稿、已取消。组件只根据后端 `allowed_transitions` 展示操作，不在前端复制状态机。

- [ ] **Step 4: 运行组件和 API 测试**

Run: `npm --prefix frontend test -- src/api/submissions.test.ts src/components/SubmissionList.test.ts src/components/SubmissionCreateForm.test.ts src/components/SubmissionStatusForm.test.ts`
Expected: PASS。

- [ ] **Step 5: 提交本任务**

```bash
git add frontend/src/api/submissions.ts frontend/src/api/submissions.test.ts frontend/src/utils/display.ts frontend/src/components/SubmissionList.vue frontend/src/components/SubmissionList.test.ts frontend/src/components/SubmissionCreateForm.vue frontend/src/components/SubmissionCreateForm.test.ts frontend/src/components/SubmissionStatusForm.vue frontend/src/components/SubmissionStatusForm.test.ts
git commit -m "feat: add submission management components" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: 集成稿件详情并完成人工管理检查点

**Files:**
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.test.ts`
- Modify: `backend/tests/postman/v0.1.postman_collection.json`
- Modify: `docs/api/v0.1-openapi.json`

**Interfaces:**
- Consumes: Task 4 组件和 API。
- Produces: 稿件详情“投稿”工作区；可独立验收的人工多期刊管理功能。

- [ ] **Step 1: 写详情集成失败测试**

```typescript
it('loads and creates multiple journal rounds in the manuscript workspace', async () => {
  const wrapper = mount(ManuscriptDetailView, detailOptions)
  await flushPromises()
  expect(wrapper.find('[data-test="submission-workspace"]').exists()).toBe(true)
  await wrapper.find('[data-test="add-submission"]').trigger('click')
  expect(wrapper.find('[data-test="submission-create-form"]').exists()).toBe(true)
})

it('does not request automation for an unsupported platform', async () => {
  const wrapper = mount(ManuscriptDetailView, unsupportedPlatformOptions)
  await flushPromises()
  expect(wrapper.find('[data-test="prepare-submission"]').exists()).toBe(false)
})
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `npm --prefix frontend test -- src/views/manuscripts/ManuscriptDetailView.test.ts`
Expected: FAIL，投稿工作区尚未挂载。

- [ ] **Step 3: 挂载独立组件并同步 OpenAPI／Postman**

在稿件详情的版本文件区域之后挂载 `SubmissionList`，将加载序列和错误处理与现有工作区一致；创建或流转成功后同时刷新投稿列表和稿件状态。不要修改现有 `AppModal.vue`、`AppConfirmDialog.vue` 或其测试。

Postman 增加创建两个不同期刊、重复同刊冲突、人工登记提交、状态历史请求，并断言状态码及 `round_number`。运行 `PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py` 生成 OpenAPI，不手工编辑生成结果。

- [ ] **Step 4: 运行人工管理检查点验证**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submissions_api.py tests/test_submission_service.py tests/test_contract_manifest.py -q`
Run: `npm --prefix frontend test -- src/views/manuscripts/ManuscriptDetailView.test.ts src/components/SubmissionList.test.ts src/components/SubmissionCreateForm.test.ts src/components/SubmissionStatusForm.test.ts`
Run: `bash scripts/test_api.sh`
Expected: 全部 PASS；一篇稿件可人工管理多个期刊和轮次。

- [ ] **Step 5: 提交本任务**

```bash
git add frontend/src/views/manuscripts/ManuscriptDetailView.vue frontend/src/views/manuscripts/ManuscriptDetailView.test.ts backend/tests/postman/v0.1.postman_collection.json docs/api/v0.1-openapi.json
git commit -m "feat: integrate submissions into manuscript workspace" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: 实现期刊账号、Keychain 凭据和加密会话

**Files:**
- Create: `backend/alembic/versions/0012_submission_accounts.py`
- Create: `backend/app/models/submission_accounts.py`
- Create: `backend/app/services/credentials.py`
- Create: `backend/app/services/submission_accounts.py`
- Create: `backend/app/schemas/submission_accounts.py`
- Create: `backend/app/api/v1/submission_accounts.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `backend/app/main.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Modify: `backend/requirements.txt`
- Modify: `backend/tests/conftest.py`
- Create: `backend/tests/test_submission_accounts.py`

**Interfaces:**
- Consumes: 作者授权、投稿入口、`cryptography`。
- Produces: `JournalAccount`、`CredentialStore.put/get/delete`、`SessionCipher.seal/open`、`JournalAccountService` 和账号 API。

- [ ] **Step 1: 写秘密边界和账号归属失败测试**

```python
def test_account_response_never_contains_secret_fields():
    fields = JournalAccountResponse.model_fields
    assert not {"password", "credential_ref", "session_ref", "cookies"} & set(fields)


def test_keychain_store_uses_opaque_reference(fake_keyring):
    store = MacOSKeychainCredentialStore(keyring=fake_keyring, service="asa-test")
    reference = store.put(login_name="author@example.test", secret="correct horse")
    assert reference != "author@example.test"
    assert store.get(reference) == "correct horse"
    store.delete(reference)
    assert store.get(reference) is None


def test_cross_author_account_is_rejected(db_session, operator, submission_records):
    with pytest.raises(AppError) as caught:
        JournalAccountService(db_session, operator, "request-account").create(
            JournalAccountCreate(
                author_id=uuid4(), portal_id=submission_records.portal.id,
                login_name="author@example.test", password="not-persisted",
            )
        )
    assert caught.value.status_code in {403, 404, 422}
```

- [ ] **Step 2: 运行账号测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_accounts.py -q`
Expected: FAIL，账号模型和凭据服务不存在。

- [ ] **Step 3: 实现账号模型与安全存储**

`JournalAccount` 保存作者、入口、脱敏登录名、随机 `credential_ref`、可选 `session_ref`、状态、最近登录／验证时间和审计字段；唯一键为 `(author_id, portal_id, normalized_login_name)`。

`CredentialStore` 使用 `keyring` 访问 macOS Keychain，依赖版本锁定为 `keyring==25.6.2`。生产代码不提供明文数据库或环境变量备用存储；测试注入内存实现。

```python
class SessionCipher:
    def __init__(self, key: bytes):
        self._fernet = Fernet(key)

    def seal(self, value: dict) -> bytes:
        plaintext = json.dumps(value, separators=(",", ":")).encode()
        return self._fernet.encrypt(plaintext)

    def open(self, value: bytes) -> dict:
        result = json.loads(self._fernet.decrypt(value))
        if not isinstance(result, dict):
            raise ValueError("invalid session payload")
        return result
```

会话主密钥本身存入 Keychain，密文只写 `storage/accounts/{account_uuid}/session.enc`，文件模式 `0600`。账号 API 提供列表、创建、状态更新和撤销会话；撤销同时删除 Keychain 会话密钥和密文，响应只有脱敏字段。

- [ ] **Step 4: 运行账号、安全与迁移测试**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_accounts.py tests/test_security_matrix.py tests/test_schema_constraints.py -q`
Expected: PASS，数据库、日志和响应无秘密。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/alembic/versions/0012_submission_accounts.py backend/app/models/submission_accounts.py backend/app/services/credentials.py backend/app/services/submission_accounts.py backend/app/schemas/submission_accounts.py backend/app/api/v1/submission_accounts.py backend/app/models/__init__.py backend/app/main.py backend/app/api/v1/contract_manifest.py backend/requirements.txt backend/tests/conftest.py backend/tests/test_submission_accounts.py
git commit -m "feat: secure journal submission accounts" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: 建立自动化任务、文件快照和准备接口

**Files:**
- Create: `backend/alembic/versions/0013_submission_automation.py`
- Create: `backend/app/models/submission_automation.py`
- Create: `backend/app/services/submission_preparation.py`
- Modify: `backend/app/schemas/submissions.py`
- Modify: `backend/app/repositories/submissions.py`
- Modify: `backend/app/api/v1/submissions.py`
- Modify: `backend/app/models/__init__.py`
- Modify: `backend/tests/conftest.py`
- Create: `backend/tests/test_submission_preparation.py`

**Interfaces:**
- Consumes: Task 1、2、6 的投稿、账号和文件模型。
- Produces: `SubmissionTask`、`SubmissionFile`、`SubmissionConfirmation`、`SubmissionEvidence`、`SubmissionPreparationService.prepare` 和 `POST /submissions/{id}/prepare`。

- [ ] **Step 1: 写冻结快照和归属失败测试**

```python
def test_prepare_freezes_version_files_and_payload(
    db_session, operator, prepared_submission, manuscript_version, manuscript_file, journal_account
):
    task = SubmissionPreparationService(db_session, operator, "request-prepare").prepare(
        prepared_submission.id,
        SubmissionPrepare(
            manuscript_version_id=manuscript_version.id,
            journal_account_id=journal_account.id,
            idempotency_key="prepare-key-00000001",
            declarations={"original_work": True},
            files=[SubmissionFileInput(manuscript_file_id=manuscript_file.id, purpose="main_document")],
        ),
    )
    assert task.manuscript_version_id == manuscript_version.id
    assert len(task.payload_hash) == 64
    snapshot = db_session.scalar(select(SubmissionFile).where(
        SubmissionFile.submission_task_id == task.id
    ))
    assert snapshot.sha256 == manuscript_file.sha256


def test_prepare_rejects_file_from_another_version(
    db_session, operator, prepared_submission, other_version_file, journal_account, manuscript_version
):
    with pytest.raises(AppError) as caught:
        SubmissionPreparationService(db_session, operator, "request-cross-version").prepare(
            prepared_submission.id,
            SubmissionPrepare(
                manuscript_version_id=manuscript_version.id,
                journal_account_id=journal_account.id,
                idempotency_key="prepare-key-cross-version",
                declarations={"original_work": True},
                files=[SubmissionFileInput(manuscript_file_id=other_version_file.id, purpose="main_document")],
            ),
        )
    assert caught.value.status_code == 422
    assert db_session.scalar(select(func.count(SubmissionTask.id))) == 0
```

补充账号作者／入口不匹配、稿件归档、非 Editorial Manager、未支持适配器、重复文件用途、缺失必需声明、重复幂等键不同材料和同投稿并发准备的拒绝测试。

- [ ] **Step 2: 运行准备测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_preparation.py -q`
Expected: FAIL，自动化模型和准备服务不存在。

- [ ] **Step 3: 实现任务模型和规范化快照**

任务包含 `submission_id`、版本、账号、注册任务、`task_status`、步骤、非秘密 `checkpoint`、`confirmation_summary`、`payload_hash`、幂等键、租约、重试、取消、外部动作、证据、接管、错误、`reconciled_at` 和时间字段。

```python
def canonical_payload_hash(value: dict) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
```

`active_scope` 在未结束时为 `BLOCKED`；`FAILED/CANCELLED` 且存在未核查外部动作时仍为 `BLOCKED`；`SUCCEEDED` 或无外部动作的失败任务释放。唯一键 `(submission_id, active_scope)` 防活动任务重复，账号活动作用域防同一账号并行浏览器任务。

`SubmissionFile` 绑定任务、文件、版本、用途、原文件名、大小和 SHA-256。`SubmissionConfirmation` 保存任务、动作、摘要哈希、令牌哈希、请求人、过期和消费时间。`SubmissionEvidence` 保存投稿、任务、类型、MIME、受控路径、哈希和采集时间。

测试清理顺序新增 `submission_confirmations`、`submission_evidence`、`submission_files`、`submission_tasks`、`journal_accounts`，全部放在 `submission_status_history`、`submissions` 和注册任务之前，避免外键清理失败。

准备服务校验 `submission:prepare` 与 `credential:use`，锁定投稿和账号，验证版本文件归属及文件状态，冻结 `metadata_snapshot` 和署名，创建 `PENDING` 任务并把投稿转为 `preparing`。同幂等键同摘要返回原任务，不同摘要返回 `409 IDEMPOTENCY_CONFLICT`。

在 `conftest.py` 用以下工厂建立本任务及后续任务共用的输入，测试不访问真实 Keychain：

```python
@pytest.fixture
def prepared_submission(db_session, operator, submission_records, grant_factory):
    grant_factory(
        user=operator, author=submission_records.author,
        permissions=[
            "manuscript:read", "manuscript:update", "manuscript:file:manage",
            "submission:read", "submission:manage", "submission:prepare", "credential:use",
        ],
    )
    return SubmissionService(db_session, operator, "fixture-submission").create_for_manuscript(
        submission_records.manuscript.id,
        SubmissionCreate(
            author_id=submission_records.author.id,
            journal_id=submission_records.journal.id,
            portal_id=submission_records.portal.id,
        ),
    )


@pytest.fixture
def journal_account(db_session, submission_records):
    record = JournalAccount(
        author_id=submission_records.author.id,
        portal_id=submission_records.portal.id,
        login_name="author@example.test",
        normalized_login_name="author@example.test",
        credential_ref=str(uuid4()),
        status="active",
    )
    db_session.add(record)
    db_session.commit()
    return record
```

新增 `version_file_factory`，为指定稿件创建 `ManuscriptVersion`、`FileFamily` 和 `ManuscriptFile`，写入真实临时 PDF，填充全部非空文件字段及实际 SHA-256；`manuscript_version`、`manuscript_file` 和 `other_version_file` 都由该工厂生成，避免使用不存在或跨版本的隐式夹具。

- [ ] **Step 4: 运行准备、并发和文件回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_preparation.py tests/test_manuscript_concurrency.py tests/test_files_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/alembic/versions/0013_submission_automation.py backend/app/models/submission_automation.py backend/app/services/submission_preparation.py backend/app/schemas/submissions.py backend/app/repositories/submissions.py backend/app/api/v1/submissions.py backend/app/models/__init__.py backend/tests/conftest.py backend/tests/test_submission_preparation.py
git commit -m "feat: freeze submission automation snapshots" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: 实现受控证据、人工上传和归档阻塞

**Files:**
- Create: `backend/app/services/submission_evidence.py`
- Modify: `backend/app/services/storage.py`
- Modify: `backend/app/services/submissions.py`
- Modify: `backend/app/services/manuscripts.py`
- Modify: `backend/app/api/v1/submissions.py`
- Modify: `backend/app/api/v1/manuscripts.py`
- Modify: `backend/app/schemas/submissions.py`
- Create: `backend/tests/test_submission_evidence.py`

**Interfaces:**
- Consumes: Task 7 `SubmissionEvidence`、活动任务和 `StorageService`。
- Produces: `SubmissionEvidenceService.save/open`、`POST /submissions/{id}/evidence`、`GET /evidence/{evidence_id}`、`POST /manuscripts/{id}/archive`。

- [ ] **Step 1: 写证据越权和归档失败测试**

```python
def test_evidence_cannot_be_read_through_another_submission(
    client, operator_context, submission_records, evidence_record, other_submission
):
    response = client.get(
        f"/api/v1/submissions/{other_submission.id}/evidence/{evidence_record.id}"
    )
    assert response.status_code == 404


def test_archive_rejected_while_task_waits_for_confirmation(
    db_session, operator, submission_records, waiting_task
):
    with pytest.raises(AppError) as caught:
        ManuscriptService(db_session, operator, "request-archive").archive(
            submission_records.manuscript.id
        )
    assert caught.value.code == "MANUSCRIPT_AUTOMATION_ACTIVE"
```

补充证据内容哈希不匹配、路径穿越、非白名单 MIME、人工上传空文件和归档后历史仍可读测试。

- [ ] **Step 2: 运行测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_evidence.py -q`
Expected: FAIL，证据服务和归档动作不存在。

- [ ] **Step 3: 实现证据写入、读取和归档事务**

```python
def save(self, *, submission: Submission, task: SubmissionTask | None,
         kind: str, content_type: str, content: bytes) -> SubmissionEvidence:
    if content_type not in {"image/png", "application/json", "text/plain"}:
        raise AppError(422, "EVIDENCE_TYPE_INVALID", "不支持的证据类型")
    if not content or len(content) > 10 * 1024 * 1024:
        raise AppError(422, "EVIDENCE_SIZE_INVALID", "证据文件为空或超过限制")
    record_id = str(uuid4())
    relative = self.storage.evidence_relative_path(
        submission.id, record_id, content_type
    )
    target = self.storage.resolve(relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    record = SubmissionEvidence(
        id=record_id,
        submission_id=submission.id,
        submission_task_id=task.id if task else None,
        kind=kind,
        content_type=content_type,
        storage_path=relative.as_posix(),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    self.db.add(record)
    self.db.flush()
    return record
```

PNG 必须检查文件签名，JSON 必须可解析且不含 `password/cookie/token` 键，文本必须是合法 UTF-8；数据库失败时删除刚创建的孤立证据文件。

在 `StorageService` 增加专用 `evidence_relative_path`，只接受规范 UUID 和 `png/json/txt`，不复用稿件文件扩展名白名单。读取时同时校验证据 ID 属于路径中的投稿，并重新计算文件哈希。

```python
@pytest.fixture
def waiting_task(prepared_submission, manuscript_version, manuscript_file, journal_account):
    return prepare_submission_task(
        prepared_submission, manuscript_version, manuscript_file, journal_account
    )


@pytest.fixture
def evidence_record(db_session, prepared_submission, waiting_task):
    return SubmissionEvidenceService(db_session).save(
        submission=prepared_submission,
        task=waiting_task,
        kind="before_final_submit",
        content_type="image/png",
        content=PNG_1X1,
    )
```

`prepare_submission_task` 直接调用 Task 7 的 `SubmissionPreparationService.prepare`；`other_submission` 使用 Task 2 服务和第二期刊创建。`PNG_1X1` 在测试文件中定义为有效的 1×1 PNG 字节，不使用伪造扩展名。

归档服务锁定稿件，查询存在 `active_scope='BLOCKED'` 的任务时返回 `409`；否则将 `draft/active` 改为 `archived` 并写审计。归档不删除投稿、任务或证据。

- [ ] **Step 4: 运行证据、归档和存储回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_evidence.py tests/test_file_failures.py tests/test_manuscripts_api.py -q`
Expected: PASS。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/services/submission_evidence.py backend/app/services/storage.py backend/app/services/submissions.py backend/app/services/manuscripts.py backend/app/api/v1/submissions.py backend/app/api/v1/manuscripts.py backend/app/schemas/submissions.py backend/tests/test_submission_evidence.py
git commit -m "feat: protect submission evidence and archive state" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: 实现 Submission Worker 与外部动作临界点

**Files:**
- Create: `backend/app/automation/__init__.py`
- Create: `backend/app/automation/adapters.py`
- Create: `backend/app/services/submission_task_workflow.py`
- Create: `backend/app/workers/submission_worker.py`
- Modify: `backend/app/services/submissions.py`
- Modify: `backend/app/api/v1/submissions.py`
- Create: `backend/tests/test_submission_worker.py`

**Interfaces:**
- Consumes: Task 7 任务快照、Task 8 证据服务。
- Produces: `SubmissionAdapter`、`AdapterExecutionError`、`AdapterContractError`、`AdapterContext`、`PreparationResult`、`SubmissionReceipt`、`SubmissionWorker.claim_next/run_one`、`cancel/retry/resume` 服务端动作。

- [ ] **Step 1: 写恢复点和最终动作失败测试**

```python
class InjectedCrash(AdapterExecutionError):
    def __init__(self, message: str):
        super().__init__(message, retryable=True, code="INJECTED_CRASH")


class CrashAfterMarkerAdapter:
    def submit(self, context, expected_summary):
        raise InjectedCrash("crash before adapter can click")


def test_crash_after_external_marker_before_click_requires_reconciliation(
    db_engine, waiting_submission_task
):
    worker = SubmissionWorker(
        db_engine,
        worker_id="worker-test",
        adapter_registry=registry_with(CrashAfterMarkerAdapter()),
    )
    worker.run_one()
    task = get_task(db_engine, waiting_submission_task.id)
    assert task.last_external_action == "FINAL_SUBMIT_STARTED"
    assert task.retryable is False
    assert get_submission(db_engine, task.submission_id).status == "submission_unknown"
    assert worker.claim_next() is None


def test_crash_before_external_marker_can_resume_same_snapshot(
    db_engine, pending_submission_task
):
    worker = SubmissionWorker(
        db_engine, worker_id="worker-test",
        adapter_registry=registry_with(CrashBeforeMarkerAdapter()),
    )
    worker.run_one()
    task = get_task(db_engine, pending_submission_task.id)
    assert task.last_external_action is None
    assert task.retryable is True
    assert task.manuscript_version_id == pending_submission_task.manuscript_version_id
```

增加租约竞争只有一个所有者、取消、最终确认前不点击、确认消费后普通取消拒绝、无外部标记可重试、有标记重试 `409`、账号串行和文件哈希执行前变化测试。

- [ ] **Step 2: 运行 Worker 测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_worker.py -q`
Expected: FAIL，Worker 和适配器协议不存在。

- [ ] **Step 3: 定义适配器 DTO 和 Worker**

```python
@dataclass(frozen=True)
class FrozenUpload:
    path: Path
    purpose: str
    filename: str
    sha256: str


@dataclass(frozen=True)
class AdapterContext:
    portal_url: str
    allowed_hosts: tuple[str, ...]
    login_name: str
    secret: str
    metadata: dict[str, Any]
    authors: tuple[dict[str, Any], ...]
    declarations: dict[str, bool]
    files: tuple[FrozenUpload, ...]
    checkpoint: dict[str, Any]


class SubmissionAdapter(Protocol):
    def prepare(self, context: AdapterContext) -> PreparationResult: ...
    def submit(self, context: AdapterContext, expected_summary: dict[str, Any]) -> SubmissionReceipt: ...
```

`PreparationResult` 包含非秘密 checkpoint、确认摘要和证据输入；`SubmissionReceipt` 包含外部稿件编号、原状态和回执证据。

```python
class CrashBeforeMarkerAdapter:
    def prepare(self, context: AdapterContext) -> PreparationResult:
        raise InjectedCrash("crash during prepare")


class AdapterContractError(AdapterExecutionError):
    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message, retryable=retryable, code="ADAPTER_CONTRACT_ERROR")
```

`pending_submission_task` 直接使用 Task 7 准备服务生成。`waiting_submission_task` 在同一快照上写入非秘密 `confirmation_summary` 和 checkpoint，并直接插入一条 `consumed_at` 非空的 `SubmissionConfirmation`，使 Worker 进入最终路径；Task 10 再实现该确认记录的 API 签发与消费。`registry_with` 返回只含当前 fake adapter 的内存 Registry，`get_task/get_submission` 各自打开新 Session 读取已提交结果。

Worker 初始执行准备并进入 `NEEDS_SUBMISSION_CONFIRMATION`；确认后的任务重新为 `PENDING`，Worker 检查已消费确认后走最终提交。最终路径必须先提交 `FINAL_SUBMIT_STARTED`，再调用 `adapter.submit`。标记后的异常统一将任务置为不可重试失败并将投稿置为 `submission_unknown`；标记前仅可恢复错误退避。

Worker 通过 `StorageService.open_verified` 校验文件后，从同一已校验文件描述符复制到任务私有临时文件，复核复制后的 SHA-256，再把该路径交给 Playwright；任务结束删除临时文件，禁止上传未校验的原路径或任意本机路径。

`cancel/retry/resume` API 只调用 Service：取消在确认消费后拒绝，重试要求 `FAILED + retryable + last_external_action IS NULL`，恢复仅处理 `NEEDS_MANUAL_ACTION` 且无未核查外部动作。

- [ ] **Step 4: 运行 Worker 和注册 Worker 回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_worker.py tests/test_registration_worker.py -q`
Expected: PASS，故障注入证明标记后不会重放。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/automation/__init__.py backend/app/automation/adapters.py backend/app/services/submission_task_workflow.py backend/app/workers/submission_worker.py backend/app/services/submissions.py backend/app/api/v1/submissions.py backend/tests/test_submission_worker.py
git commit -m "feat: add recoverable submission worker" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: 接通最终确认与结果人工核查

**Files:**
- Create: `backend/app/services/submission_confirmation.py`
- Create: `backend/app/services/submission_reconciliation.py`
- Modify: `backend/app/api/v1/submissions.py`
- Modify: `backend/app/schemas/submissions.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Create: `backend/tests/test_submission_confirmation.py`
- Create: `backend/tests/test_submission_reconciliation.py`

**Interfaces:**
- Consumes: Task 7 确认表、Task 9 Worker 的已确认任务恢复约定。
- Produces: `SubmissionConfirmationService.create_challenge/consume`、`confirmation-context/challenges/confirm-submission/reconcile` API。

- [ ] **Step 1: 写令牌与并发失败测试**

```python
def test_changed_summary_invalidates_confirmation(
    db_session, waiting_submission_task, operator
):
    service = SubmissionConfirmationService(db_session)
    challenge = service.create_challenge(task=waiting_submission_task, user=operator)
    waiting_submission_task.confirmation_summary = {
        **waiting_submission_task.confirmation_summary,
        "title": "changed",
    }
    db_session.commit()
    with pytest.raises(AppError) as caught:
        service.consume(
            task=waiting_submission_task,
            confirmation_id=challenge.id,
            token=challenge.token,
            summary_hash=challenge.summary_hash,
            user=operator,
        )
    assert caught.value.code == "CONFIRMATION_INVALID"
```

并发测试用两个独立 Session 调用同一 `consume` 参数，断言一个成功、一个 `CONFIRMATION_CONSUMED`，数据库只有一条带消费时间的记录且任务只有一次 `PENDING/FINAL_SUBMIT_AUTHORIZED` 迁移。补充其他用户、过期、错误令牌、任务状态不符、权限撤销和重复确认测试；核查覆盖已提交必须有外部编号和说明，未提交回到 `preparing`，普通重试不能代替核查。

- [ ] **Step 2: 运行确认和核查测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_confirmation.py tests/test_submission_reconciliation.py -q`
Expected: FAIL，确认与核查服务不存在。

- [ ] **Step 3: 实现一次性确认服务**

```python
def confirmation_summary_hash(task: SubmissionTask) -> str:
    return canonical_payload_hash({
        "payload_hash": task.payload_hash,
        "summary": task.confirmation_summary,
    })
```

`create_challenge(task, user, ttl_seconds=600)` 仅接受 `NEEDS_SUBMISSION_CONFIRMATION`，检查 `submission:confirm` 和作者授权，生成 32 字节 URL 安全随机令牌，数据库只存 SHA-256，600 秒过期。`consume(task, confirmation_id, token, summary_hash, user)` 先重算当前任务摘要，再在单行原子 UPDATE 中匹配任务、本人、动作、当前摘要、客户端摘要、有效期和未消费状态，并将任务改为 `PENDING/FINAL_SUBMIT_AUTHORIZED`；任何失败都回滚。失败分类先读取确认记录：已消费返回 `CONFIRMATION_CONSUMED`，过期返回 `CONFIRMATION_EXPIRED`，然后再检查任务状态和摘要不匹配，保证并发测试结果稳定。

确认上下文返回冻结摘要、证据 ID 和可用动作，不签发令牌；单独 challenge 接口才返回一次明文令牌。确认后禁止材料更新和普通取消。

- [ ] **Step 4: 实现结果核查**

```python
if payload.outcome == "submitted":
    if not payload.external_manuscript_id:
        raise AppError(422, "EXTERNAL_MANUSCRIPT_ID_REQUIRED", "确认已提交时必须填写外部稿件编号")
    submission.status = "submitted"
    task.task_status = "SUCCEEDED"
else:
    submission.status = "preparing"
task.reconciled_at = utc_now()
task.retryable = False
```

核查只接受 `submission_unknown`，备注必填，可引用 Task 8 上传的证据；追加状态历史 `source="reconciliation"`，清除任务阻塞作用域但不删除外部动作标记。核查后禁止再次核查同一任务。

- [ ] **Step 5: 运行确认、核查和 Worker 回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_confirmation.py tests/test_submission_reconciliation.py tests/test_submission_worker.py tests/test_registration_confirmation.py -q`
Expected: PASS。

- [ ] **Step 6: 提交本任务**

```bash
git add backend/app/services/submission_confirmation.py backend/app/services/submission_reconciliation.py backend/app/api/v1/submissions.py backend/app/schemas/submissions.py backend/app/api/v1/contract_manifest.py backend/tests/test_submission_confirmation.py backend/tests/test_submission_reconciliation.py
git commit -m "feat: confirm and reconcile final submissions" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 11: 建立隔离浏览器与本地 Editorial Manager 模拟站点

**Files:**
- Create: `backend/app/automation/browser.py`
- Create: `backend/app/automation/network_policy.py`
- Create: `backend/tests/em_simulator/__init__.py`
- Create: `backend/tests/em_simulator/app.py`
- Modify: `backend/tests/conftest.py`
- Create: `backend/tests/test_automation_browser.py`

**Interfaces:**
- Consumes: Playwright 1.65.2、Task 6 加密会话、Task 8 PNG 证据。
- Produces: `AutomationBrowser`、`BrowserNetworkPolicy`、本地模拟站点 `em_server` 和测试账号。

- [ ] **Step 1: 写网络边界和浏览器操作失败测试**

```python
def test_browser_aborts_unapproved_host(em_server):
    policy = BrowserNetworkPolicy(allowed_hosts=(em_server.host,), allow_loopback=True)
    with AutomationBrowser(policy, headless=True) as browser:
        with pytest.raises(BrowserSecurityError):
            browser.goto("https://unapproved.example/submit")


def test_browser_fills_uploads_and_captures_png(em_server, minimal_pdf):
    with AutomationBrowser(em_server.policy, headless=True) as browser:
        browser.goto(em_server.url)
        browser.fill("#username", "author@example.test")
        browser.fill("#password", "test-password")
        browser.click("#login")
        browser.set_input_files("#main-document", minimal_pdf)
        image = browser.screenshot()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
```

补充 HTTPS 强制、测试外私网 IP 拒绝、跳转 host 变化、子资源未批准、会话 JSON 不落入 HTML 或日志、非测试环境 `allow_loopback=True` 拒绝。

- [ ] **Step 2: 运行浏览器测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_automation_browser.py -q`
Expected: FAIL，自动化浏览器和模拟站点不存在。

- [ ] **Step 3: 实现网络策略和浏览器封装**

`BrowserNetworkPolicy` 只接受明确 host 白名单；生产要求 HTTPS 并拒绝解析到环回、私网、链路本地或保留地址，测试显式允许 `127.0.0.1`。Playwright route 对页面及子资源逐请求校验 host，跳转后再次校验，未知 host 直接 abort。

```python
class AutomationBrowser:
    def goto(self, url: str) -> None:
        self.policy.validate(url)
        self.page.goto(url, wait_until="domcontentloaded")
        self.policy.validate(self.page.url)

    def set_input_files(self, selector: str, path: Path) -> None:
        if not path.is_file() or path.is_symlink():
            raise BrowserSecurityError("invalid upload path")
        self.page.locator(selector).set_input_files(str(path))
```

浏览器封装只暴露 `goto/fill/click/set_input_files/text/screenshot/storage_state`，不向适配器暴露任意 `page.evaluate`。会话通过 Task 6 `SessionCipher` 读写，禁止写明文 `storage_state.json`。

模拟站点使用 FastAPI 和临时目录，提供 `/login`、`/submission/new`、`/submission/{id}/upload`、`/submission/{id}/review`、`/submission/{id}/submit` 和 `/receipt/{id}`；固定测试账号，保存上传哈希，可配置 CAPTCHA、DOM 漂移、提交超时和回执。服务只绑定 `127.0.0.1`。`em_server` fixture 必须放在根 `backend/tests/conftest.py`，在线程中启动随机空闲端口的 Uvicorn，测试结束关闭服务器和临时目录；放在子目录 conftest 无法注入父目录测试。

- [ ] **Step 4: 运行浏览器安全和原只读爬虫回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_automation_browser.py tests/test_browser_security.py tests/test_url_security.py -q`
Expected: PASS，未放宽原爬虫限制。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/automation/browser.py backend/app/automation/network_policy.py backend/tests/em_simulator/__init__.py backend/tests/em_simulator/app.py backend/tests/conftest.py backend/tests/test_automation_browser.py
git commit -m "test: add isolated editorial manager simulator" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 12: 实现 Editorial Manager 准备、上传、确认与回执适配器

**Files:**
- Create: `backend/app/automation/editorial_manager.py`
- Create: `backend/app/automation/editorial_manager_config.py`
- Create: `backend/app/automation/registry.py`
- Modify: `backend/app/workers/submission_worker.py`
- Create: `backend/tests/test_editorial_manager_adapter.py`
- Create: `backend/tests/test_submission_end_to_end.py`

**Interfaces:**
- Consumes: Task 9 DTO、Task 11 浏览器和模拟站点。
- Produces: `EditorialManagerAdapter`、`EditorialManagerAdapterConfig`、`AdapterRegistry.get` 和模拟站点完整 Worker 闭环。

- [ ] **Step 1: 写完整准备与提交失败测试**

```python
def test_editorial_manager_prepares_exact_snapshot(em_server, adapter_context):
    result = EditorialManagerAdapter(em_server.browser).prepare(adapter_context)
    assert result.summary["title"] == adapter_context.metadata["title"]
    assert result.summary["files"] == [
        {"purpose": "main_document", "sha256": adapter_context.files[0].sha256}
    ]
    assert result.checkpoint["draft_id"]
    assert any(item.kind == "before_final_submit" for item in result.evidence)


def test_editorial_manager_refuses_changed_review_summary(em_server, adapter_context):
    adapter = EditorialManagerAdapter(em_server.browser)
    prepared = adapter.prepare(adapter_context)
    with pytest.raises(AdapterContractError):
        adapter.submit(adapter_context, {**prepared.summary, "title": "changed"})
    assert em_server.submit_count == 0
```

完整 Worker 测试必须断言准备后未提交、确认后仅一次提交、外部编号和 PNG 回执入库；DOM 漂移、未知必填项、异常跳转、上传回显文件名／大小或平台提供的哈希不符均不点击最终按钮。`adapter_context` 使用 Task 7 冻结快照，并在测试事务中把第一入口的 `final_url`、`normalized_host`、`adapter_allowed_domains` 和 `adapter_capability_config` 指向 `em_server`；不得修改全局 fixture 让其他测试隐式访问模拟站点。

- [ ] **Step 2: 运行适配器测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_editorial_manager_adapter.py tests/test_submission_end_to_end.py -q`
Expected: FAIL，Editorial Manager 适配器不存在。

- [ ] **Step 3: 实现显式配置和适配器**

```python
class EditorialManagerAdapterConfig(InputModel):
    adapter_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    login_path: str
    new_submission_path: str
    selectors: dict[str, str]
    required_declarations: list[str]


class EditorialManagerAdapter:
    def prepare(self, context: AdapterContext) -> PreparationResult:
        self._login(context)
        draft_id = self._start_draft()
        self._fill_metadata(context.metadata)
        self._fill_authors(context.authors)
        self._confirm_declarations(context.declarations)
        self._upload_and_verify(context.files)
        summary = self._read_review_summary()
        evidence = (EvidenceInput("before_final_submit", "image/png", self.browser.screenshot()),)
        return PreparationResult(summary=summary, checkpoint={"draft_id": draft_id}, evidence=evidence)
```

配置只接受相对路径和非空选择器白名单，不接受客户端传入任意 URL。`_read_review_summary` 从页面重新读取标题、作者、声明、文件名和大小，并合并冻结文件的 SHA-256；平台提供文件哈希时额外校验，未提供时不得伪造“平台已校验哈希”的结论。缺失或未知必填字段抛 `AdapterContractError(retryable=False)`。

`submit` 重新打开草稿并读取摘要，与 `expected_summary` 做规范化相等比较，然后点击配置的 final selector，等待明确回执并提取外部编号。适配器自身不写外部动作标记，由 Worker 独占该临界点。

`AdapterRegistry` 只注册 `platform_code='EDITORIAL_MANAGER'` 且配置版本完全匹配的适配器；其他代码抛 `ADAPTER_UNSUPPORTED`。

- [ ] **Step 4: 运行模拟闭环和安全回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_editorial_manager_adapter.py tests/test_submission_end_to_end.py tests/test_submission_worker.py tests/test_automation_browser.py -q`
Expected: PASS；模拟站点只有一次最终提交，完整证据可查。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/automation/editorial_manager.py backend/app/automation/editorial_manager_config.py backend/app/automation/registry.py backend/app/workers/submission_worker.py backend/tests/test_editorial_manager_adapter.py backend/tests/test_submission_end_to_end.py
git commit -m "feat: automate editorial manager submissions" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 13: 接通 Editorial Manager 注册和本地人工接管

**Files:**
- Create: `backend/alembic/versions/0014_submission_registration_handoff.py`
- Modify: `backend/app/models/registration.py`
- Create: `backend/app/automation/handoff.py`
- Create: `backend/app/automation/editorial_manager_registration.py`
- Modify: `backend/app/workers/registration_worker.py`
- Modify: `backend/app/services/registration_workflow.py`
- Modify: `backend/app/api/v1/registration.py`
- Modify: `backend/app/workers/submission_worker.py`
- Create: `backend/tests/test_submission_handoff.py`
- Create: `backend/tests/test_editorial_manager_registration.py`

**Interfaces:**
- Consumes: 现有 `RegistrationTask`、`RegistrationConfirmation`、Task 11 浏览器、Task 12 适配器配置。
- Produces: `RegistrationTask.submission_id`、`HandoffCoordinator`、EM 注册执行器、注册恢复／确认接口和投稿任务注册依赖。

- [ ] **Step 1: 写注册挑战与恢复失败测试**

```python
def test_captcha_pauses_without_external_submission(db_session, em_server, registration_task):
    em_server.captcha_required = True
    result = EditorialManagerRegistrationExecutor(em_server.browser_factory).execute(
        registration_task, db_session
    )
    assert result.status == "NEEDS_MANUAL_ACTION"
    assert result.checkpoint["browser_handoff_id"]
    assert em_server.registration_submit_count == 0


def test_registration_completion_resumes_original_submission(
    db_engine, submission_task_waiting_for_account
):
    complete_registration(db_engine, submission_task_waiting_for_account.registration_task_id)
    task = get_task(db_engine, submission_task_waiting_for_account.id)
    assert task.task_status == "PENDING"
    assert task.registration_task_id == submission_task_waiting_for_account.registration_task_id
```

补充邮箱验证、MFA、注册最终提交一次性确认、注册结果未知禁止重试、接管过期、非 Worker 主机远程接管请求拒绝和非 EM 注册仍走原人工复核行为。

- [ ] **Step 2: 运行注册和接管测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_handoff.py tests/test_editorial_manager_registration.py -q`
Expected: FAIL，接管协调器和真实注册执行器不存在。

- [ ] **Step 3: 实现本地接管和注册关联**

迁移为 `registration_tasks` 增加可空 `submission_id` 和 `journal_account_id`，外键 `RESTRICT`；`submission_tasks.registration_task_id` 保持唯一，避免多次注册恢复不同任务。

```python
@pytest.fixture
def registration_task(db_session, operator, submission_records, grant_factory):
    grant = grant_factory(
        user=operator,
        author=submission_records.author,
        permissions=["account:register", "credential:use"],
    )
    record = RegistrationTask(
        author_id=submission_records.author.id,
        publisher_id=submission_records.publisher.id,
        journal_id=submission_records.journal.id,
        portal_id=submission_records.portal.id,
        authorization_id=grant.id,
        platform_code="EDITORIAL_MANAGER",
        adapter_code="EDITORIAL_MANAGER",
        adapter_version="1.0.0",
        idempotency_key=f"registration-{uuid4()}",
        created_by=operator.id,
    )
    db_session.add(record)
    db_session.commit()
    return record
```

`submission_task_waiting_for_account` 使用 Task 7 准备快照创建任务后关联该注册任务，并将状态设为 `NEEDS_MANUAL_ACTION`；`complete_registration` 在独立 Session 中把注册状态置为 `REGISTERED` 并写入受控证据，验证只恢复原 `submission_task_id`。

```python
@dataclass(frozen=True)
class HandoffRequest:
    id: str
    task_id: str
    reason: Literal["captcha", "mfa", "email_verification"]
    expires_at: datetime


class HandoffCoordinator(Protocol):
    def open(self, request: HandoffRequest) -> None: ...
    def complete(self, handoff_id: str) -> None: ...
```

本机实现打开受控可视浏览器并写非秘密 handoff 状态；远程网页请求只收到“请在 Worker 主机处理”的 `409 HANDOFF_LOCAL_ONLY`。测试注入 fake coordinator，不在 CI 打开窗口。

EM 注册执行器复用显式配置完成注册表单，遇到挑战返回 `NEEDS_MANUAL_ACTION`；注册最终提交复用现有哈希绑定确认，外部动作未知使用现有 `SUBMISSION_UNKNOWN` 防重放。扩展注册 Workflow 的专用 `resume` 只允许无未知动作的人工暂停恢复，不改变其他平台默认 `_default_executor`。

注册完成后将账号标记 `active` 并保存加密会话，再把关联投稿任务恢复为 `PENDING`；投稿准备检测到无账号时创建并关联注册任务，自身进入 `NEEDS_MANUAL_ACTION`，不得绕过注册直接投稿。

- [ ] **Step 4: 运行注册、接管和完整回归**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_handoff.py tests/test_editorial_manager_registration.py tests/test_registration_worker.py tests/test_registration_confirmation.py tests/test_submission_end_to_end.py -q`
Expected: PASS，既有非 EM 注册行为不变。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/alembic/versions/0014_submission_registration_handoff.py backend/app/models/registration.py backend/app/automation/handoff.py backend/app/automation/editorial_manager_registration.py backend/app/workers/registration_worker.py backend/app/services/registration_workflow.py backend/app/api/v1/registration.py backend/app/workers/submission_worker.py backend/tests/test_submission_handoff.py backend/tests/test_editorial_manager_registration.py
git commit -m "feat: connect registration and submission handoff" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 14: 实现前端自动化准备、进度、确认和核查

**Files:**
- Modify: `frontend/src/api/submissions.ts`
- Create: `frontend/src/api/submissionAccounts.ts`
- Modify: `frontend/src/api/manuscripts.ts`
- Modify: `frontend/src/api/manuscripts.test.ts`
- Create: `frontend/src/components/SubmissionPrepareForm.vue`
- Create: `frontend/src/components/SubmissionTaskDetail.vue`
- Create: `frontend/src/components/SubmissionConfirmDialog.vue`
- Create: `frontend/src/components/SubmissionReconcileForm.vue`
- Create: `frontend/src/components/SubmissionAutomation.test.ts`
- Modify: `frontend/src/components/SubmissionList.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.vue`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.test.ts`

**Interfaces:**
- Consumes: Task 6、7、8、9、10 的账号、准备、证据、任务、确认和核查 API。
- Produces: 完整投稿自动化 UI；`SubmissionTaskDetail` 的 `confirm/reconcile/refresh` 事件。

- [ ] **Step 1: 写前端自动化失败测试**

```typescript
it('requires challenge token and exact summary before final confirmation', async () => {
  mockedApi.post.mockImplementation((url) => {
    if (url.endsWith('/confirmation-challenges')) {
      return Promise.resolve({ data: { id: 'challenge-1', token: 'raw-token', summary_hash: 'abc' } })
    }
    return Promise.resolve({ data: { id: 'submission-1', status: 'preparing' } })
  })
  const wrapper = mount(SubmissionConfirmDialog, { props: { context: confirmationContext } })
  await wrapper.find('[data-test="confirm-final-submission"]').trigger('click')
  await flushPromises()
  expect(mockedApi.post).toHaveBeenLastCalledWith(
    '/submissions/submission-1/confirm-submission',
    { confirmation_id: 'challenge-1', token: 'raw-token', summary_hash: 'abc' },
  )
})

it('unknown result exposes reconcile but never retry', () => {
  const wrapper = mount(SubmissionTaskDetail, { props: { submission: unknownSubmission } })
  expect(wrapper.find('[data-test="retry-submission"]').exists()).toBe(false)
  expect(wrapper.find('[data-test="reconcile-submission"]').exists()).toBe(true)
})
```

覆盖准备时版本文件用途和账号选择、任务轮询停止条件、人工接管本机提示、证据授权错误、确认中防重复、过期重新挑战、非 EM 无自动化按钮和归档时活动任务冲突。

- [ ] **Step 2: 运行前端测试并确认失败**

Run: `npm --prefix frontend test -- src/components/SubmissionAutomation.test.ts src/views/manuscripts/ManuscriptDetailView.test.ts`
Expected: FAIL，自动化组件尚未实现。

- [ ] **Step 3: 实现准备、轮询和证据交互**

准备请求体固定为：

```typescript
interface SubmissionPreparePayload {
  manuscript_version_id: string
  journal_account_id: string
  idempotency_key: string
  declarations: Record<string, boolean>
  files: Array<{ manuscript_file_id: string; purpose: string }>
}
```

准备表单支持选择或新建账号；密码字段只提交、不回显，停用账号不可选，可撤销会话。任务详情分开展示业务状态和 Worker 状态，展示冻结快照、状态历史和证据；仅活动任务每 2 秒轮询，组件卸载、终态或等待用户操作时清理定时器。证据使用授权 API Blob URL，并在组件卸载时 `URL.revokeObjectURL`。

最终确认先 GET 上下文，再 POST challenge，展示期刊、账号、版本、作者、文件 SHA-256、声明和 PNG；用户勾选材料一致与目标政策确认后才可提交。核查表单区分“确认已提交”和“确认未提交”，前者要求外部编号，两者均要求备注，并允许上传 PNG／JSON／TXT 证据后引用返回的证据 ID。

在 `manuscripts.ts` 增加 `archiveManuscript(manuscriptId)`，稿件详情提供归档按钮；后端返回 `MANUSCRIPT_AUTOMATION_ACTIVE` 时保留页面并提示先完成或核查任务，不自动重试归档。

- [ ] **Step 4: 运行前端自动化、类型和构建测试**

Run: `npm --prefix frontend test -- src/components/SubmissionAutomation.test.ts src/components/SubmissionList.test.ts src/views/manuscripts/ManuscriptDetailView.test.ts`
Run: `npm --prefix frontend run build`
Expected: PASS。

- [ ] **Step 5: 提交本任务**

```bash
git add frontend/src/api/submissions.ts frontend/src/api/submissionAccounts.ts frontend/src/api/manuscripts.ts frontend/src/api/manuscripts.test.ts frontend/src/components/SubmissionPrepareForm.vue frontend/src/components/SubmissionTaskDetail.vue frontend/src/components/SubmissionConfirmDialog.vue frontend/src/components/SubmissionReconcileForm.vue frontend/src/components/SubmissionAutomation.test.ts frontend/src/components/SubmissionList.vue frontend/src/views/manuscripts/ManuscriptDetailView.vue frontend/src/views/manuscripts/ManuscriptDetailView.test.ts
git commit -m "feat: add submission automation workspace" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 15: 完成运行开关、Worker 启动、契约和真实验收边界

**Files:**
- Modify: `backend/app/core/config.py`
- Create: `backend/app/workers/run_submission_worker.py`
- Modify: `scripts/dev_services.sh`
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `backend/app/main.py`
- Modify: `backend/app/api/v1/contract_manifest.py`
- Modify: `backend/tests/test_contract_manifest.py`
- Modify: `backend/tests/postman/v0.1.postman_collection.json`
- Modify: `docs/api/v0.1-openapi.json`
- Create: `docs/runbooks/editorial-manager-live-validation.md`
- Create: `backend/tests/test_submission_operational_guards.py`

**Interfaces:**
- Consumes: 全部前序任务。
- Produces: 默认关闭的运行配置、Submission Worker 进程、完整 API 契约、真实站点人工验收清单。

- [ ] **Step 1: 写运行保护失败测试**

```python
def test_submission_automation_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SUBMISSION_EM_AUTOMATION_ENABLED", raising=False)
    get_settings.cache_clear()
    assert get_settings().submission_em_automation_enabled is False


def test_worker_refuses_non_test_loopback_policy(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SUBMISSION_AUTOMATION_ALLOW_LOOPBACK", "true")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="loopback"):
        build_submission_worker_from_settings()


def test_live_adapter_requires_verified_supported_portal(unsupported_portal):
    with pytest.raises(AppError) as caught:
        AdapterRegistry.from_portal(unsupported_portal, enabled=True)
    assert caught.value.code == "ADAPTER_UNSUPPORTED"
```

- [ ] **Step 2: 运行运行保护测试并确认失败**

Run: `cd backend && ENVIRONMENT=test ../.venv/bin/python -m pytest tests/test_submission_operational_guards.py -q`
Expected: FAIL，配置和 Worker 入口不存在。

- [ ] **Step 3: 实现配置、入口和文档**

新增配置：

```python
submission_em_automation_enabled: bool = False
submission_automation_allow_loopback: bool = False
submission_worker_poll_interval: float = Field(default=2.0, gt=0, le=60)
submission_worker_max_concurrency: int = Field(default=1, ge=1, le=4)
submission_keychain_service: str = "academic-submission-agent"
```

`run_submission_worker.py` 与既有 Worker 入口一样处理信号和日志，但构建时强制检查 Keychain 可用、域名白名单、适配器版本和非测试环境网络策略。`dev_services.sh` 增加独立进程和日志，不改变 discovery／registration 服务配置。

README 写明启动命令、权限授权、账号配置、人工接管位置、结果核查和默认关闭行为。真实验收 runbook 固定顺序：

1. 用户书面指定期刊、入口、账号、稿件版本和授权范围。
2. 运行到 `awaiting_confirmation` 并核对页面、文件和声明。
3. 用户现场确认目标期刊政策后单独执行最终确认。
4. 核对外部编号、网站回执和系统证据。
5. 缺少任一真实条件时，结果只能记录“模拟链路通过”，不得写“真实平台验收完成”。

更新所有路由契约和 Postman：准备、任务动作、证据、挑战、确认、核查、账号和归档；重新导出 OpenAPI。

- [ ] **Step 4: 运行完整项目验证**

Run: `bash scripts/verify.sh`
Expected: PASS，包括 Ruff、mypy、pytest、覆盖率、OpenAPI 校验、Postman/Newman、Vitest、前端覆盖率和构建。

另运行真实网站保护检查：确认 `SUBMISSION_EM_AUTOMATION_ENABLED` 未在测试或文档命令中改为 `true`，测试报告没有真实期刊 host，Keychain 测试只使用 fake。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/core/config.py backend/app/workers/run_submission_worker.py scripts/dev_services.sh .env.example README.md backend/app/main.py backend/app/api/v1/contract_manifest.py backend/tests/test_contract_manifest.py backend/tests/postman/v0.1.postman_collection.json docs/api/v0.1-openapi.json docs/runbooks/editorial-manager-live-validation.md backend/tests/test_submission_operational_guards.py
git commit -m "chore: operationalize submission automation" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## 验收顺序

1. Task 1–5：人工多期刊、多轮次管理可独立使用。
2. Task 6–10：账号、快照、Worker、证据、确认和核查形成可靠执行核心。
3. Task 11–14：本地 Editorial Manager 模拟站点和前端形成完整自动化闭环。
4. Task 15：默认关闭的真实运行配置和完整项目验证通过。
5. 真实网站验收只能按 runbook 在用户另行授权后执行，不属于 CI 自动动作。
