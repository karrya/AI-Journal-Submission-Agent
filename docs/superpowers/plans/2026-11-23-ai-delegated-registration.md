# AI Delegated Registration Automation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让投稿操作员和系统管理员都能使用有效作者授权代办注册，通过任务级邮箱确认和“适配器优先、AI 自动接续”的 Worker 完成尽可能多的注册步骤。

**Architecture:** 统一角色与作者授权判定，在注册任务中冻结邮箱及确认证据。Worker 先使用版本化平台／出版社适配器，缺少适配器或页面变化时切换到受约束的 AI 浏览器代理；AI 只提出结构化动作，本地策略引擎和 Playwright 负责校验、秘密注入、执行、检查点与结果核查。

**Tech Stack:** FastAPI 0.115.12、Pydantic 2.11.4、SQLAlchemy 2.0.41、MySQL 8、Alembic 1.16.1、Playwright 1.65.2、httpx、Vue 3、TypeScript、Vitest、pytest。

**Spec:** `docs/superpowers/specs/2026-11-23-ai-delegated-registration-submissions-design.md`

## Global Constraints

- `submission_operator` 与 `system_admin` 均可代办；必须同时存在针对目标作者的有效显式授权，不能仅凭角色绕过作者授权。
- 任务级邮箱确认不修改全局 `verification_status` 或 `authorization_status`，重试不得静默换邮箱。
- 注册按钮可以在任务授权范围内自动点击；本计划不实现最终投稿，也不提供无人工确认的最终投稿。
- AI 只能返回结构化动作，不能执行任意 JavaScript、读取 Keychain、选择任意文件或访问白名单外域名。
- 不将密码、Cookie、令牌或无关个人数据发送给模型；邮箱和秘密由本地执行器注入。
- 不绕过 CAPTCHA、MFA、robots、网站访问限制或邮箱验证；结果不明时禁止重复点击。
- 测试只能使用 `ENVIRONMENT=test` 和固定 `academic_submission_agent_test` MySQL 数据库，不得连接开发或生产数据。
- CI 和自动化测试不得访问真实期刊网站或制造真实账号；模型 HTTP 测试使用本地假响应。
- 所有任务先写失败测试，再做最小实现；每个任务只提交本任务文件，禁止 `git add .` 或 `git add -A`。
- 执行前使用 `superpowers:using-git-worktrees` 建立隔离环境，并以当时 `git status` 为准排除现有未提交改动。
- 投稿业务继续沿用 `docs/superpowers/plans/2026-11-21-manuscript-submissions.md`；AI 投稿准备和最终确认在本注册切片验收后另写计划，不在本计划内假装完成。

## Review Focus

- 未全局验证邮箱经明确确认后可以注册，但全局状态不被改写，重试仍使用原邮箱：Task 2、Task 3。
- 投稿操作员可跨用户使用有效授权，而只读角色及无授权请求仍被拒绝：Task 1。
- 恶意或异常模型响应试图泄露值、执行脚本、访问外域或点击非注册动作时被拒绝：Task 5、Task 6。
- 注册点击后结果不明不得自动重放，适配器失败不能重复外部动作：Task 6、Task 7。
- 缺少适配器或普通页面变化应进入 AI，而 CAPTCHA、MFA 和结果不明应直接人工处理：Task 6、Task 7。

---

### Task 1: 统一两种角色的注册代办权限

**Files:**
- Modify: `backend/app/services/permissions.py`
- Modify: `backend/app/services/registration_authorization.py`
- Modify: `backend/app/services/registration.py`
- Modify: `backend/tests/test_registration_authorization.py`
- Modify: `backend/tests/test_registration_worker.py`
- Modify: `backend/tests/test_registration_api.py`
- Modify: `docs/registration-foundation.md`

**Interfaces:**
- Consumes: 现有 `_active_role_codes(db, user)`、`require_registration_consent(...)`、`RegistrationService._authorized_grant_ids()`。
- Produces: `has_delegated_submission_role(db: Session, user: User) -> bool`，供注册服务及后续投稿服务复用。

- [ ] **Step 1: 写投稿操作员跨用户代办和只读角色拒绝的失败测试**

将现有仅验证管理员的测试改为角色参数化，并增加操作员跨用户授权场景：

```python
@pytest.mark.parametrize("delegated_role", ["system_admin", "submission_operator"])
def test_delegated_roles_can_use_another_users_grant(
    db_session, admin, operator, author, user_factory, delegated_role
):
    actor = admin if delegated_role == "system_admin" else operator
    other = user_factory(f"grant-owner-{delegated_role}", roles=("submission_operator",))
    grant = create_grant(db_session, other, author, ["account:register"])

    result = require_registration_consent(
        db_session, actor, author.id, grant.id, {"account:register"}, "request-id"
    )

    assert result.id == author.id


def test_reviewer_cannot_delegate_with_another_users_grant(
    db_session, reviewer, operator, author
):
    grant = create_grant(db_session, operator, author, ["account:register"])
    error = assert_denied(
        db_session, reviewer, author.id, grant.id, {"account:register"}
    )
    assert error.code == "PERMISSION_DENIED"
```

将现有管理员 Worker 流程测试参数化为两种代办角色，并明确授权属于第三个用户：

```python
@pytest.mark.parametrize("actor_fixture", ["admin", "operator"])
def test_delegated_role_task_lifecycle_and_worker_revalidation(
    db_engine, db_session, request, actor_fixture, user_factory,
    registration_records
):
    actor = request.getfixturevalue(actor_fixture)
    owner = user_factory(f"other-owner-{actor_fixture}", roles=("submission_operator",))
    registration_records.grant.user_id = owner.id
    db_session.commit()
    payload = RegistrationTaskCreate(
        author_id=registration_records.author.id,
        publisher_id=registration_records.publisher.id,
        journal_id=registration_records.journal.id,
        authorization_id=registration_records.grant.id,
        platform_code="TEST_PLATFORM",
        idempotency_key=f"delegated-role-{actor_fixture}",
    )
    service = RegistrationService(db_session, actor, "delegated-role")

    delegated = service.create_task(payload)
    assert service.list_tasks()[1] == 1
    assert service.get_task(delegated.id).id == delegated.id
    service.cancel_task(delegated.id)
    assert service.retry_task(delegated.id).task_status == "PENDING"
    db_session.commit()

    worker = RegistrationWorker(
        db_engine,
        worker_id=f"worker-{actor_fixture}",
        executor=lambda task, session: RegistrationExecutionResult(
            "REGISTERED", checkpoint={"external_evidence_ref": "delegated-evidence"}
        ),
    )
    assert worker.claim_next() == delegated.id
    worker.execute_claimed(delegated.id)
    db_session.commit()
    assert db_session.get(RegistrationTask, delegated.id).task_status == "REGISTERED"
```

- [ ] **Step 2: 运行测试并确认操作员代办失败**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_authorization.py tests/test_registration_worker.py -q`

Expected: 管理员用例通过，`submission_operator` 使用他人授权时得到 `AUTHORIZATION_INVALID`。

- [ ] **Step 3: 实现共享代办角色判定并替换管理员专用分支**

```python
DELEGATED_SUBMISSION_ROLES = frozenset({"system_admin", "submission_operator"})


def has_delegated_submission_role(db: Session, user: User) -> bool:
    return not _active_role_codes(db, user).isdisjoint(DELEGATED_SUBMISSION_ROLES)
```

在 `registration_authorization.py` 中使用：

```python
can_delegate = has_delegated_submission_role(db, user)
grant_user_id = None if can_delegate else user.id
```

将 `repository.any_active(...)` 的 `user_id` 改为 `grant_user_id`。在 `RegistrationService._authorized_grant_ids()` 中使用同一函数决定查询本人授权还是全部有效授权；不要复制角色集合。

- [ ] **Step 4: 验证角色边界与完整注册测试**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_authorization.py tests/test_registration_service.py tests/test_registration_api.py tests/test_registration_worker.py -q`

Expected: PASS；无授权、失效授权、跨作者授权、只读角色仍失败。

- [ ] **Step 5: 更新权限文档并提交本任务**

在 `registration-foundation.md` 明确两种代办角色、授权所属用户与实际操作人的区别。

```bash
git add backend/app/services/permissions.py backend/app/services/registration_authorization.py backend/app/services/registration.py backend/tests/test_registration_authorization.py backend/tests/test_registration_worker.py backend/tests/test_registration_api.py docs/registration-foundation.md
git commit -m "feat: allow operators to delegate registration" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: 增加任务级注册邮箱确认与快照

**Files:**
- Create: `backend/alembic/versions/0011_registration_email_confirmation.py`
- Modify: `backend/app/models/registration.py`
- Modify: `backend/app/schemas/registration.py`
- Modify: `backend/app/services/registration.py`
- Modify: `backend/tests/conftest.py`
- Create: `backend/tests/test_registration_email_confirmation.py`
- Modify: `backend/tests/test_registration_service.py`
- Modify: `backend/tests/test_registration_api.py`
- Modify: `backend/tests/test_registration_repository.py`
- Modify: `backend/tests/test_registration_worker.py`
- Modify: `backend/tests/test_registration_handoff_api.py`
- Modify: `backend/tests/test_registration_schema.py`
- Modify: `backend/tests/test_schema_constraints.py`
- Modify: `docs/api/v0.1-openapi.json`（由生成脚本更新）

**Interfaces:**
- Consumes: `AuthorEmail`、`RegistrationTaskCreate`、`RegistrationService._create_task(...)`。
- Produces: `RegistrationTaskCreate.registration_email_id`、`confirm_registration_email`；任务字段 `registration_email_id`、`registration_email_snapshot`、`registration_email_confirmed_by`、`registration_email_confirmed_at`、`registration_email_hash`。

- [ ] **Step 1: 写迁移、邮箱确认和快照失败测试**

```python
def test_registration_email_confirmation_is_required(approved_input, registration_records):
    values = approved_input.model_dump()
    values.update({
        "registration_email_id": registration_records.registration_email.id,
        "confirm_registration_email": False,
    })

    with pytest.raises(ValidationError):
        RegistrationTaskCreate.model_validate(values)


def test_confirmed_email_is_frozen_without_changing_global_status(
    db_session, operator, approved_input, registration_records
):
    email = registration_records.registration_email
    email.verification_status = "unverified"
    email.authorization_status = "unconfirmed"
    db_session.commit()
    payload = approved_input.model_copy(
        update={"registration_email_id": email.id, "confirm_registration_email": True}
    )

    task = RegistrationService(db_session, operator, "email-confirm").create_task(payload)

    assert task.registration_email_id == email.id
    assert task.registration_email_snapshot == email.normalized_email
    assert task.registration_email_confirmed_by == operator.id
    assert task.registration_email_confirmed_at is not None
    assert len(task.registration_email_hash) == 64
    assert email.verification_status == "unverified"
    assert email.authorization_status == "unconfirmed"
```

邮箱归属和用途使用参数化测试覆盖：

```python
@pytest.mark.parametrize("problem", ["other_author", "institutional", "deleted"])
def test_registration_email_must_belong_to_author_and_have_registration_purpose(
    db_session, operator, approved_input, registration_records, problem
):
    email = registration_records.registration_email
    if problem == "other_author":
        email.author_id = registration_records.other_author.id
    elif problem == "institutional":
        email.purpose = "institutional"
    else:
        email.deleted_at = utc_now()
    db_session.commit()
    payload = approved_input.model_copy(update={"registration_email_id": email.id})

    with pytest.raises(AppError) as caught:
        RegistrationService(db_session, operator, "email-invalid").create_task(payload)

    assert (caught.value.status_code, caught.value.code) == (
        422, "REGISTRATION_EMAIL_INVALID"
    )


def test_idempotency_key_cannot_change_confirmed_email(
    db_session, operator, approved_input, registration_records
):
    service = RegistrationService(db_session, operator, "email-idempotency")
    service.create_task(approved_input)
    changed = approved_input.model_copy(
        update={"registration_email_id": registration_records.second_registration_email.id}
    )

    with pytest.raises(AppError) as caught:
        service.create_task(changed)

    assert caught.value.code == "IDEMPOTENCY_KEY_REUSED"
```

在 `registration_records` 夹具中创建 `registration_email`、`second_registration_email` 和 `other_author`，并让 `approved_input` 默认包含第一个邮箱 ID 与 `confirm_registration_email=True`。测试数据沿用项目现有的非真实占位值：

```python
registration_email = AuthorEmail(
    author_id=author.id,
    email="synthetic-registration-a",
    normalized_email="synthetic-registration-a",
    purpose="registration",
    verification_status="unverified",
    authorization_status="unconfirmed",
)
second_registration_email = AuthorEmail(
    author_id=author.id,
    email="synthetic-registration-b",
    normalized_email="synthetic-registration-b",
    purpose="registration",
    verification_status="verified",
    authorization_status="authorized",
)
```

同时在 `schemas/registration.py` 导入 `Literal`，避免运行时才出现名称错误。

- [ ] **Step 2: 运行测试并确认字段和迁移不存在**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email_confirmation.py -q`

Expected: FAIL，`RegistrationTaskCreate` 不接受新字段，迁移头不是 `0011`。

- [ ] **Step 3: 实现迁移、ORM 与输入契约**

```python
class RegistrationTaskCreate(InputModel):
    author_id: UUID
    publisher_id: UUID
    journal_id: UUID
    authorization_id: UUID
    registration_email_id: UUID
    confirm_registration_email: Literal[True]
    platform_code: str | None = Field(default=None, max_length=64)
    idempotency_key: str = Field(min_length=16, max_length=128)
```

迁移新增以下字段；升级前对既有任务填充空快照和空哈希不可接受，因此既有任务允许这些字段为 `NULL`，新任务由服务保证非空：

```python
registration_email_id: Mapped[str | None] = mapped_column(
    CHAR(36), ForeignKey("author_emails.id", ondelete="RESTRICT"), nullable=True
)
registration_email_snapshot: Mapped[str | None] = mapped_column(VARCHAR(254), nullable=True)
registration_email_confirmed_by: Mapped[str | None] = mapped_column(
    CHAR(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
)
registration_email_confirmed_at: Mapped[datetime | None] = mapped_column(
    DATETIME(fsp=6), nullable=True
)
registration_email_hash: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
```

为 `registration_email_id` 增加普通索引。既有任务保持旧严格加载语义，不自动视为已经确认。

- [ ] **Step 4: 在创建与幂等路径冻结邮箱证据**

新增服务方法：

```python
def _confirm_registration_email(self, payload: RegistrationTaskCreate) -> AuthorEmail:
    email = self.db.get(AuthorEmail, str(payload.registration_email_id))
    if (
        email is None
        or email.deleted_at is not None
        or email.author_id != str(payload.author_id)
        or email.purpose != "registration"
    ):
        raise AppError(422, "REGISTRATION_EMAIL_INVALID", "注册邮箱不属于该作者或用途无效")
    return email
```

`confirm_registration_email: Literal[True]` 由 Pydantic 强制要求。使用 `hashlib.sha256(email.normalized_email.encode("utf-8")).hexdigest()` 生成快照哈希，并将邮箱 ID、规范化快照、哈希、`self.user.id` 和 `utc_now()` 写入任务。`_matches_input` 必须比较 `str(payload.registration_email_id)` 与任务的 `registration_email_id`；快照哈希用于 Worker 校验冻结证据，不需要作为客户端字段重复提交。

- [ ] **Step 5: 验证迁移、API 与 OpenAPI**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_email_confirmation.py tests/test_registration_service.py tests/test_registration_api.py tests/test_openapi_generated.py -q`

Run: `PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py`

Expected: PASS；OpenAPI 请求契约包含两个必填字段，不返回邮箱快照或秘密。

- [ ] **Step 6: 提交本任务**

```bash
git add backend/alembic/versions/0011_registration_email_confirmation.py backend/app/models/registration.py backend/app/schemas/registration.py backend/app/services/registration.py backend/tests/conftest.py backend/tests/test_registration_email_confirmation.py backend/tests/test_registration_service.py backend/tests/test_registration_api.py backend/tests/test_registration_repository.py backend/tests/test_registration_worker.py backend/tests/test_registration_handoff_api.py backend/tests/test_registration_schema.py backend/tests/test_schema_constraints.py docs/api/v0.1-openapi.json
git commit -m "feat: confirm registration email per task" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Worker 使用冻结邮箱并保留旧任务严格语义

**Files:**
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/tests/test_registration_data.py`
- Modify: `backend/tests/test_registration_worker.py`
- Modify: `backend/tests/test_registration_email_confirmation.py`

**Interfaces:**
- Consumes: Task 2 的任务邮箱快照与确认字段。
- Produces: `RegistrationDataProvider.load(task, session)` 对新任务只读取冻结快照，不再动态选择其他邮箱。

- [ ] **Step 1: 写未验证快照可用、换邮箱不生效及旧任务回退测试**

```python
def test_provider_uses_confirmed_snapshot_even_after_author_email_changes(
    db_session, operator, approved_input, registration_records
):
    email = registration_records.registration_email
    email.verification_status = "unverified"
    email.authorization_status = "unconfirmed"
    db_session.commit()
    payload = approved_input.model_copy(
        update={"registration_email_id": email.id, "confirm_registration_email": True}
    )
    task = RegistrationService(db_session, operator, "snapshot").create_task(payload)
    email.normalized_email = "synthetic-changed-after-confirmation"
    email.email = "synthetic-changed-after-confirmation"
    db_session.commit()

    data = RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert data.login_name == task.registration_email_snapshot
    assert data.login_name != email.normalized_email
```

旧任务兼容测试放在 `test_registration_data.py`，直接使用该文件已有的 `build_task` 和 `FakeCredentialStore`：

```python
def test_legacy_task_still_requires_verified_authorized_email(db_session):
    task = build_task(db_session)
    task.registration_email_id = None
    db_session.query(AuthorEmail).delete()
    db_session.commit()

    with pytest.raises(RegistrationAutomationError) as caught:
        RegistrationDataProvider(store=FakeCredentialStore()).load(task, db_session)

    assert caught.value.code == "REGISTRATION_DATA_INCOMPLETE"
```

- [ ] **Step 2: 运行测试并确认动态邮箱选择导致失败**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_data.py tests/test_registration_email_confirmation.py -q`

Expected: FAIL，Provider 忽略任务快照并读取修改后的邮箱。

- [ ] **Step 3: 实现新任务快照路径和旧任务兼容路径**

```python
if task.registration_email_id is not None:
    if (
        not task.registration_email_snapshot
        or not task.registration_email_confirmed_by
        or not task.registration_email_confirmed_at
        or not task.registration_email_hash
    ):
        raise RegistrationAutomationError(
            "REGISTRATION_DATA_INCOMPLETE", "注册邮箱确认证据不完整"
        )
    login_name = task.registration_email_snapshot
else:
    login_name = self._load_legacy_verified_email(task, session)
```

将现有动态邮箱查询完整移动到 `_load_legacy_verified_email`，不要放宽旧任务的全局状态要求。新任务不得再通过作者邮箱表选择其他邮箱。

- [ ] **Step 4: 验证 Provider 与 Worker 重试行为**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_data.py tests/test_registration_worker.py tests/test_registration_email_confirmation.py -q`

Expected: PASS；重试读取相同快照，密码仍只存 Keychain。

- [ ] **Step 5: 提交本任务**

```bash
git add backend/app/automation/registration_data.py backend/tests/test_registration_data.py backend/tests/test_registration_worker.py backend/tests/test_registration_email_confirmation.py
git commit -m "feat: freeze registration email for workers" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: 前端选择注册邮箱并明确确认

**Files:**
- Modify: `frontend/src/api/registration.ts`
- Modify: `frontend/src/views/registration/RegistrationView.vue`
- Modify: `frontend/src/views/registration/RegistrationView.test.ts`
- Modify: `frontend/src/views/registration/RegistrationWithoutPlatform.test.ts`

**Interfaces:**
- Consumes: 现有 `listEmails(author_id)` 和 Task 2 API 字段。
- Produces: 创建请求中的 `registration_email_id` 与 `confirm_registration_email: true`。

- [ ] **Step 1: 写邮箱选择、确认必选及载荷失败测试**

```typescript
it('requires explicit confirmation for the selected registration email', async () => {
  const wrapper = mountView()
  await flushPromises()
  await selectSupportedTarget(wrapper)

  expect(wrapper.get('[data-test="registration-email"]').exists()).toBe(true)
  await wrapper.get('[data-test="registration-email"]').setValue('email-1')
  expect(wrapper.get('[data-test="create-registration-task"]').attributes('disabled')).toBeDefined()

  await wrapper.get('[data-test="confirm-registration-email"]').setValue(true)
  await wrapper.get('[data-test="create-registration-task"]').trigger('click')
  await flushPromises()

  const createCall = adapter.mock.calls.find(([config]) => (
    config.method === 'post' && config.url === '/registration/tasks'
  ))
  const payload = JSON.parse(String(createCall?.[0].data))
  expect(payload.registration_email_id).toBe('email-1')
  expect(payload.confirm_registration_email).toBe(true)
})
```

补充邮箱选项行为测试：

```typescript
it('does not silently choose between multiple registration emails', async () => {
  const defaultAdapter = adapter.getMockImplementation()!
  adapter.mockImplementation(async (config) => {
    if (config.url === '/authors/a1/emails') {
      return success(config, page([
        email,
        { ...email, id: 'email-2', email: 'synthetic-registration-b' },
      ]))
    }
    return defaultAdapter(config)
  })
  const wrapper = mountView()
  await flushPromises()
  await wrapper.get('[data-test="open-create-registration"]').trigger('click')
  await wrapper.get('[data-test="registration-author"]').setValue('a1')
  await flushPromises()

  expect((wrapper.get('[data-test="registration-email"]').element as HTMLSelectElement).value).toBe('')
})


it('does not offer institutional or communication emails for account registration', async () => {
  const defaultAdapter = adapter.getMockImplementation()!
  adapter.mockImplementation(async (config) => {
    if (config.url === '/authors/a1/emails') {
      return success(config, page([
        { ...email, purpose: 'institutional' },
        { ...email, id: 'email-2', purpose: 'communication' },
      ]))
    }
    return defaultAdapter(config)
  })
  const wrapper = mountView()
  await flushPromises()
  await wrapper.get('[data-test="open-create-registration"]').trigger('click')
  await wrapper.get('[data-test="registration-author"]').setValue('a1')
  await flushPromises()

  const options = wrapper.get('[data-test="registration-email"]').findAll('option')
  expect(options).toHaveLength(1)
  expect(wrapper.text()).toContain('请先添加注册邮箱')
})
```

第二个测试的邮箱夹具只包含 `institutional` 和 `communication` 用途，且需要覆盖默认 adapter 中与 `selectSupportedTarget` 无关的请求响应。

- [ ] **Step 2: 运行测试并确认当前表单缺少邮箱选择与确认**

Run: `npm --prefix frontend test -- src/views/registration/RegistrationView.test.ts src/views/registration/RegistrationWithoutPlatform.test.ts`

Expected: FAIL，找不到 `registration-email` 或确认复选框。

- [ ] **Step 3: 实现邮箱选项、确认状态和请求载荷**

```typescript
interface RegistrationTaskCreate {
  author_id: string
  publisher_id: string
  journal_id: string
  authorization_id: string
  registration_email_id: string
  confirm_registration_email: true
  platform_code?: string
  idempotency_key: string
}
```

组件新增：

```typescript
const emailItems = ref<EmailResponse[]>([])
const registrationEmailOptions = computed(() => emailItems.value.filter((item) => (
  item.purpose === 'registration'
)))
const emailConfirmed = ref(false)
```

`onAuthorChange` 将 `emailPage.items` 写入 `emailItems`。`target` 增加 `registration_email_id`。作者变化时清空邮箱选择和确认；用户从下拉框选择邮箱后才能勾选“我确认使用该邮箱注册”。`canCreate` 必须同时要求授权、邮箱 ID 和确认状态。提交时加入：

```typescript
const confirmedPayload = {
  author_id: target.author_id,
  publisher_id: target.publisher_id,
  journal_id: target.journal_id,
  authorization_id: target.authorization_id,
  registration_email_id: target.registration_email_id,
  confirm_registration_email: true as const,
  platform_code: selectedPortal.value?.platform_code,
}
```

邮箱选择或确认变化必须纳入幂等签名；失败后修改邮箱不得复用旧签名。

- [ ] **Step 4: 运行前端测试和构建**

Run: `npm --prefix frontend test`

Run: `npm --prefix frontend run build`

Expected: 全部 PASS；未确认不能创建，机构邮箱不会出现在注册邮箱选项中。

- [ ] **Step 5: 提交本任务**

```bash
git add frontend/src/api/registration.ts frontend/src/views/registration/RegistrationView.vue frontend/src/views/registration/RegistrationView.test.ts frontend/src/views/registration/RegistrationWithoutPlatform.test.ts
git commit -m "feat: select and confirm registration email" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: 定义 AI 结构化动作与本地策略引擎

**Files:**
- Create: `backend/app/automation/registration_actions.py`
- Create: `backend/app/automation/registration_policy.py`
- Create: `backend/tests/test_registration_policy.py`

**Interfaces:**
- Consumes: `RegistrationData`、`RegistrationAutomationError`。
- Produces: `RegistrationAction`、`RegistrationActionPolicy.validate(action, context)`；后续 AI 代理只能产生这些动作。

- [ ] **Step 1: 写脚本、任意值、外域和危险按钮拒绝测试**

```python
def test_policy_rejects_script_and_arbitrary_model_value():
    with pytest.raises(ValidationError):
        RegistrationAction.model_validate({
            "kind": "fill", "field_key": "given_name", "value": "injected"
        })


def test_policy_rejects_cross_origin_open():
    policy = RegistrationActionPolicy()
    with pytest.raises(RegistrationAutomationError) as caught:
        policy.validate(
            OpenAction(kind="open", url="https://outside.example/start"),
            ActionContext(allowed_hosts=("register.example",), filled_keys=frozenset()),
        )
    assert caught.value.code == "PLATFORM_DOMAIN_NOT_ALLOWED"


def test_policy_rejects_non_registration_final_actions():
    action = ClickAction(kind="click", labels=("Submit Manuscript",))
    with pytest.raises(RegistrationAutomationError) as caught:
        policy.validate(
            action,
            ActionContext(allowed_hosts=("register.example",), filled_keys=frozenset()),
        )
    assert caught.value.code == "AI_ACTION_NOT_ALLOWED"
```

异常模型输入和循环使用参数化测试：

```python
@pytest.mark.parametrize("payload", [
    {"kind": "open", "url": "javascript:alert(1)"},
    {"kind": "open", "url": "https://register.example/start", "script": "alert(1)"},
    {"kind": "fill", "field_key": "arbitrary", "labels": ["Name"]},
])
def test_action_schema_rejects_unsafe_or_unknown_fields(payload):
    with pytest.raises((ValidationError, RegistrationAutomationError)):
        action = RegistrationAction.model_validate(payload)
        RegistrationActionPolicy().validate(
            action, ActionContext(allowed_hosts=("register.example",), filled_keys=frozenset())
        )


def test_policy_rejects_step_limit_and_action_loop():
    policy = RegistrationActionPolicy()
    action = ClickAction(kind="click", labels=("Next",))
    with pytest.raises(RegistrationAutomationError, match="上限"):
        policy.validate(action, ActionContext(
            allowed_hosts=("register.example",), filled_keys=frozenset(), step_count=12
        ))
    with pytest.raises(RegistrationAutomationError, match="循环"):
        policy.validate(action, ActionContext(
            allowed_hosts=("register.example",), filled_keys=frozenset(),
            recent_actions=("click:Next", "click:Next", "click:Next"),
        ))
```

- [ ] **Step 2: 运行策略测试并确认模块不存在**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py -q`

Expected: FAIL，`registration_actions` 不存在。

- [ ] **Step 3: 实现严格动作模型**

```python
class OpenAction(InputModel):
    kind: Literal["open"]
    url: str = Field(max_length=2048)


class FillAction(InputModel):
    kind: Literal["fill"]
    field_key: Literal["given_name", "middle_name", "family_name", "login_name", "secret"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class ClickAction(InputModel):
    kind: Literal["click"]
    labels: tuple[str, ...] = Field(min_length=1, max_length=8)


class FinishAction(InputModel):
    kind: Literal["finish"]
    success_marker: str = Field(min_length=2, max_length=200)


class HandoffAction(InputModel):
    kind: Literal["handoff"]
    reason: Literal["DATA_INCOMPLETE", "FORM_CHANGED", "CAPTCHA", "MFA", "SUBMISSION_UNKNOWN"]


RegistrationAction = TypeAdapter(
    OpenAction | FillAction | ClickAction | FinishAction | HandoffAction
)
```

所有模型沿用 `InputModel` 的 `extra="forbid"`，因此模型不能传入 `value`、`script` 或选择器注入字段。

- [ ] **Step 4: 实现 URL、字段和按钮策略**

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class ActionContext:
    allowed_hosts: tuple[str, ...]
    filled_keys: frozenset[str]
    step_count: int = 0
    recent_actions: tuple[str, ...] = ()


class RegistrationActionPolicy:
    max_steps = 12

    def validate(self, action, context):
        if context.step_count >= self.max_steps:
            raise RegistrationAutomationError("AI_STEP_LIMIT", "AI 注册步骤超过上限")
        fingerprint = f"{action.kind}:{':'.join(getattr(action, 'labels', ()))}"
        recent = (*context.recent_actions[-2:], fingerprint)
        if len(recent) == 3 and len(set(recent)) == 1:
            raise RegistrationAutomationError("AI_ACTION_LOOP", "AI 注册动作循环")
        if isinstance(action, OpenAction):
            self._validate_https_host(action.url, context.allowed_hosts)
        if isinstance(action, ClickAction):
            self._validate_click_labels(action.labels)
        return action
```

`_validate_click_labels` 只允许导航按钮和 `Register`、`Create Account`、`Sign Up`；遇到 `Submit Manuscript`、`Delete`、`Purchase`、`Subscribe` 或无法归类的最终动作抛出 `AI_ACTION_NOT_ALLOWED`。策略只接受动作中的字段键，实际值由 Task 6 本地映射。

- [ ] **Step 5: 验证策略并提交**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_policy.py -q`

Expected: PASS。

```bash
git add backend/app/automation/registration_actions.py backend/app/automation/registration_policy.py backend/tests/test_registration_policy.py
git commit -m "feat: constrain AI registration actions" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: 接入脱敏 AI 浏览器代理与适配器自动接续

**Files:**
- Create: `backend/app/automation/registration_model.py`
- Create: `backend/app/automation/registration_ai.py`
- Modify: `backend/app/automation/registration_browser.py`
- Modify: `backend/app/automation/registration_executor.py`
- Modify: `backend/app/automation/registration_preflight.py`
- Modify: `backend/app/workers/run_registration_worker.py`
- Modify: `backend/app/core/config.py`
- Create: `backend/tests/test_registration_ai.py`
- Modify: `backend/tests/test_registration_safety_regressions.py`

**Interfaces:**
- Consumes: Task 5 动作与策略、现有 `RegistrationAdapter`、`VisibleRegistrationBrowser`。
- Produces: `RegistrationModelClient.propose(observation)`、`AIRegistrationAdapter.execute/resume`、执行器的 AI 自动接续。

- [ ] **Step 1: 写模型输入脱敏、值本地注入和异常结果禁止重放测试**

```python
class RecordingModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.observations = []

    def propose(self, observation):
        self.observations.append(observation)
        if not self.actions:
            return {"kind": "handoff", "reason": "FORM_CHANGED"}
        return self.actions.pop(0)


def test_ai_never_sends_secret_values_and_fills_from_local_snapshot():
    model = RecordingModel(actions=[
        {"kind": "fill", "field_key": "login_name", "labels": ["Email"]},
        {"kind": "fill", "field_key": "secret", "labels": ["Password"]},
        {"kind": "click", "labels": ["Register"]},
        {"kind": "finish", "success_marker": "Account created"},
    ])
    browser = SafetyBrowser(account_id="account-ai", success_markers={"Account created"})
    data = registration_data()

    result = AIRegistrationAdapter(model=model).execute(data, browser, lambda value: None)

    assert result.status == "REGISTERED"
    assert "synthetic-login" not in json.dumps(model.observations)
    assert "classified-secret" not in json.dumps(model.observations)
    assert browser.events.count("click") == 1
```

补充模型异常与外部动作测试：

```python
def test_ai_rejects_model_supplied_field_value():
    model = RecordingModel(actions=[
        {"kind": "fill", "field_key": "login_name", "labels": ["Email"], "value": "injected"}
    ])
    browser = SafetyBrowser()
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )
    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.events == []


def test_ai_unknown_result_never_clicks_twice():
    model = RecordingModel(actions=[
        {"kind": "click", "labels": ["Register"]},
        {"kind": "finish", "success_marker": "Account created"},
    ])
    browser = SafetyBrowser(account_id=None)
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )
    assert result.checkpoint["current_step"] == "HANDOFF_SUBMISSION_UNKNOWN"
    assert browser.submit_calls == 1


def test_ai_http_retryable_error_is_not_a_completed_registration():
    class RetryableModel:
        def propose(self, observation):
            raise RegistrationAutomationError("AI_RATE_LIMIT", "limited", retryable=True)

    with pytest.raises(RegistrationAutomationError) as caught:
        AIRegistrationAdapter(model=RetryableModel()).execute(
            registration_data(), SafetyBrowser(), lambda value: None
        )
    assert caught.value.retryable is True


def test_ai_invalid_json_does_not_execute_browser_action():
    class InvalidModel:
        def propose(self, observation):
            return {"kind": "invalid"}

    browser = SafetyBrowser()
    result = AIRegistrationAdapter(model=InvalidModel()).execute(
        registration_data(), browser, lambda value: None
    )
    assert result.status == "NEEDS_MANUAL_REVIEW"
    assert browser.events == []
```

CAPTCHA、MFA 和模型 HTTP 错误使用以下参数化测试：

```python
@pytest.mark.parametrize("challenge", ["CAPTCHA", "MFA"])
def test_ai_stops_before_model_call_on_browser_challenge(challenge):
    model = RecordingModel(actions=[])
    browser = SafetyBrowser()
    browser.intervene_on = challenge
    result = AIRegistrationAdapter(model=model).execute(
        registration_data(), browser, lambda value: None
    )
    assert result.checkpoint["current_step"] == f"HANDOFF_{challenge}"
    assert model.observations == []


@pytest.mark.parametrize("status", [429, 500])
def test_model_server_errors_are_retryable(status):
    client = RegistrationModelClient(http_client=FakeHttpClient(status=status))
    with pytest.raises(RegistrationAutomationError) as caught:
        client.propose({"controls": []})
    assert caught.value.retryable is True
```

`FakeHttpClient` 返回本地构造的 `httpx.Response(status_code=status, request=httpx.Request("POST", "https://model.invalid/chat/completions"))`；400 与无效 JSON 使用同一 fake 并断言 `retryable=False`，不访问真实模型。

- [ ] **Step 2: 运行 AI 测试并确认实现不存在**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py -q`

Expected: FAIL，`registration_ai` 不存在。

- [ ] **Step 3: 实现最小化页面观察和模型客户端**

`VisibleRegistrationBrowser.observe()` 只返回当前 HTTPS URL（移除 query/fragment）、控件标签、按钮文本、必填标记和错误摘要；不得返回输入值、Cookie、Storage 或完整 DOM。对页面文本使用当前任务已知的邮箱、姓名和秘密值做替换：

```python
def _redact(text: str, sensitive_values: tuple[str, ...]) -> str:
    redacted = text
    for value in sorted((item for item in sensitive_values if item), key=len, reverse=True):
        redacted = redacted.replace(value, "[REDACTED]")
    return redacted[:12000]
```

`RegistrationModelClient` 使用现有 `kimi_base_url`、`kimi_model` 和 `kimi_api_key`，调用 `/chat/completions`，要求 JSON 对象响应；仅发送 `observe()` 的结果和允许动作说明。HTTP 429／5xx 抛出可重试 `RegistrationAutomationError`，其他无效响应失败关闭。

- [ ] **Step 4: 实现 AI 动作循环和本地值映射**

```python
class AIRegistrationAdapter:
    def __init__(self, *, model, policy=None):
        self.model = model
        self.policy = policy or RegistrationActionPolicy()

    def execute(self, data, browser, checkpoint):
        values = {
            "given_name": data.profile["given_name"],
            "middle_name": data.profile.get("middle_name", ""),
            "family_name": data.profile["family_name"],
            "login_name": data.login_name,
            "secret": data.secret,
        }
        return self._run(data, browser, checkpoint, values)
```

每轮先校验动作，再执行 `browser.fill(action.labels, values[action.field_key])`。点击注册前先调用检查点写入 `last_external_action="SUBMITTING"` 和 `current_step="SUBMITTING_REGISTRATION"`，然后才能点击。`finish.success_marker` 必须是点击前未出现、点击后实际出现在页面中的文本；`browser.registration_account_id(success_marker)` 同时验证新成功标记和账号证据，防止模型伪造完成状态。无证据返回 `HANDOFF_SUBMISSION_UNKNOWN`，不得再次点击。测试用 `SafetyBrowser` 增加 `success_markers` 集合，并按同样规则返回账号证据。

- [ ] **Step 5: 在适配器缺失和可恢复页面变化时自动接续 AI**

执行器新增 `ai_adapter`：

```python
class RegistrationAutomationExecutor:
    def __init__(
        self,
        *,
        preflight,
        provider,
        adapters,
        browser_factory=VisibleRegistrationBrowser,
        url_checker=None,
        ai_adapter=None,
    ):
        self.preflight = preflight
        self.provider = provider
        self.adapters = adapters
        self.browser_factory = browser_factory
        self.url_checker = url_checker
        self.ai_adapter = ai_adapter
        self._handoffs = {}
```

`RegistrationPreflight.evaluate` 捕获 `ADAPTER_NOT_REGISTERED`，仅在 `AI_REGISTRATION_ENABLED=true` 时返回 AI 适配器，否则保持原人工原因。主适配器返回 `HANDOFF_FORM_CHANGED` 且尚未写入外部动作标记时，执行器在同一浏览器中调用 AI；遇到 CAPTCHA、MFA、`SUBMITTING` 或 `SUBMISSION_UNKNOWN` 时不得接续 AI。

配置新增：

```python
ai_registration_enabled: bool = False
ai_registration_max_steps: int = Field(default=12, ge=1, le=30)
ai_registration_timeout_seconds: int = Field(default=120, ge=1, le=600)
```

启动脚本在开关启用时构造模型客户端和 `AIRegistrationAdapter`；测试及默认部署保持关闭，验收后再对本地 Worker 显式启用。AI 动作循环使用 `time.monotonic()` 和 `ai_registration_timeout_seconds` 设置截止时间，超时返回人工接管且不得执行下一步；测试通过假时钟让时间从 0 跳到 121，断言浏览器动作次数为零。

- [ ] **Step 6: 验证 AI 安全回归和既有注册测试**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_ai.py tests/test_registration_policy.py tests/test_registration_safety_regressions.py tests/test_registration_worker.py -q`

Expected: PASS；秘密不进入模型输入，未知结果不重放，适配器缺失可自动进入 AI。

- [ ] **Step 7: 提交本任务**

```bash
git add backend/app/automation/registration_model.py backend/app/automation/registration_ai.py backend/app/automation/registration_browser.py backend/app/automation/registration_executor.py backend/app/automation/registration_preflight.py backend/app/workers/run_registration_worker.py backend/app/core/config.py backend/tests/test_registration_ai.py backend/tests/test_registration_safety_regressions.py
git commit -m "feat: add guarded AI registration automation" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: 增加出版社差异适配与全链路验收

**Files:**
- Modify: `backend/app/automation/registration_adapters.py`
- Modify: `backend/app/automation/registration_preflight.py`
- Modify: `backend/app/automation/registration_contracts.py`
- Modify: `backend/app/automation/registration_data.py`
- Modify: `backend/app/workers/run_registration_worker.py`
- Create: `backend/tests/test_registration_publisher_adapters.py`
- Modify: `backend/tests/test_registration_safety_regressions.py`
- Modify: `docs/registration-foundation.md`
- Modify: `docs/security.md`
- Modify: `.env.example`

**Interfaces:**
- Consumes: 现有 `LabelFormRegistrationAdapter`、Task 6 AI 接续。
- Produces: `RegistrationFieldMapping`、按 `publisher_code` 覆盖的注册器；`RegistrationData.publisher_code`。

- [ ] **Step 1: 写共享映射、出版社覆盖和 AI 接续失败测试**

```python
def test_publisher_mapping_overrides_shared_labels_without_duplicating_adapter():
    shared = RegistrationFieldMapping()
    elsevier = shared.with_overrides(register_labels=("Create account", "Register now"))

    assert shared.register_labels == ("Register", "Create Account")
    assert elsevier.register_labels == ("Create account", "Register now")
    assert elsevier.email_labels == shared.email_labels


def test_unknown_publisher_uses_shared_adapter_and_missing_adapter_uses_ai():
    registry = RegistrationAdapterRegistry()
    shared = LabelFormRegistrationAdapter()
    ai = object()
    registry.register("LABEL_FORM", "1.0.0", shared)

    assert registry.get("LABEL_FORM", "1.0.0", publisher_code="UNKNOWN") is shared
    assert registry.get_or_ai("UNKNOWN", "1.0.0", ai_adapter=ai) is ai
```

在 `test_registration_safety_regressions.py` 复用现有 `SafetyBrowser` 和 `registration_data()`，验证两个出版社的文案差异仍走同一外部动作保护：

```python
@pytest.mark.parametrize("button_label", ["Create account", "Register now"])
def test_publisher_label_override_preserves_single_submit_marker(button_label):
    mapping = RegistrationFieldMapping(
        register_labels=(button_label,),
    )
    browser = SafetyBrowser(account_id=f"account-{button_label}")
    checkpoints = []

    result = LabelFormRegistrationAdapter(mapping=mapping).execute(
        registration_data(), browser, checkpoints.append
    )

    assert result.status == "REGISTERED"
    assert browser.submit_calls == 1
    assert any(item.get("last_external_action") == "SUBMITTING" for item in checkpoints)
```

出版社配置只能覆盖标签和声明映射，不能绕过 URL、外部动作和结果核查。

- [ ] **Step 2: 运行出版社测试并确认映射接口不存在**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_publisher_adapters.py -q`

Expected: FAIL，`RegistrationFieldMapping` 不存在。

- [ ] **Step 3: 实现不可变字段映射与出版社覆盖**

```python
from dataclasses import replace


@dataclass(frozen=True)
class RegistrationFieldMapping:
    given_name_labels: tuple[str, ...] = ("First Name", "Given Name")
    family_name_labels: tuple[str, ...] = ("Last Name", "Family Name")
    email_labels: tuple[str, ...] = ("Email",)
    password_labels: tuple[str, ...] = ("Password",)
    confirm_password_labels: tuple[str, ...] = ("Confirm Password", "Password Confirmation")
    register_labels: tuple[str, ...] = ("Register", "Create Account")

    def with_overrides(self, **overrides) -> "RegistrationFieldMapping":
        return replace(self, **overrides)
```

`LabelFormRegistrationAdapter` 接收映射但保留原默认值。注册器增加统一回退入口：

```python
def get_or_ai(self, code, version, *, publisher_code=None, ai_adapter=None):
    try:
        return self.get(code, version, publisher_code=publisher_code)
    except RegistrationAutomationError as error:
        if error.code != "ADAPTER_NOT_REGISTERED" or ai_adapter is None:
            raise
        return ai_adapter
```

`RegistrationDataProvider` 从任务出版社读取 `registration_code` 并填入 `RegistrationData.publisher_code`；`RegistrationPreflight.evaluate(portal, publisher_code)` 先查 `(adapter_code, adapter_version, publisher_code)`，再回退共享 `(adapter_code, adapter_version)`，最后通过 `get_or_ai` 按 Task 6 规则回退 AI。

- [ ] **Step 4: 验证出版社、AI 回退及全部安全测试**

Run: `cd backend && ENVIRONMENT=test PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_registration_publisher_adapters.py tests/test_registration_ai.py tests/test_registration_safety_regressions.py -q`

Expected: PASS；共享适配器不重复，出版社差异不扩大动作权限。

- [ ] **Step 5: 更新运行配置、文档并执行全量验证**

`.env.example` 只加入非秘密配置：

```dotenv
AI_REGISTRATION_ENABLED=false
AI_REGISTRATION_MAX_STEPS=12
AI_REGISTRATION_TIMEOUT_SECONDS=120
```

文档说明两种代办角色、任务级邮箱确认、AI 自动接续、模型数据最小化、出版社映射和人工接管条件。明确默认关闭只是部署开关，启用后是“适配器优先、AI 自动接续”，不是适配器缺失就人工。

Run: `bash scripts/verify.sh`

Expected: 后端、前端、Newman、OpenAPI、覆盖率和生产构建全部通过。

- [ ] **Step 6: 提交本任务**

```bash
git add backend/app/automation/registration_adapters.py backend/app/automation/registration_preflight.py backend/app/automation/registration_contracts.py backend/app/automation/registration_data.py backend/app/workers/run_registration_worker.py backend/tests/test_registration_publisher_adapters.py backend/tests/test_registration_safety_regressions.py docs/registration-foundation.md docs/security.md .env.example
git commit -m "feat: add publisher-aware registration automation" -m "Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Follow-up Submission Slice

本计划完成后，另写 AI 投稿实施计划并复用以下已确定接口：

- `has_delegated_submission_role(db, user)`；
- 任务邮箱快照和确认证据；
- `RegistrationActionPolicy` 的动作校验模式；
- 适配器优先、AI 自动接续的 Worker 结构。

投稿计划必须基于 `2026-11-21-manuscript-submissions-design.md` 的轮次、冻结材料、独立 Worker 和最终确认状态机，增加机构／通讯邮箱选择、AI 填表上传及 `submission:confirm` 本人一次确认。由于本计划占用迁移 `0011`，后续投稿计划及其 `test_submission_schema_is_at_...` 断言必须从 `0012_submission_management` 开始，不能继续复用原计划中的 `0011`。不得把本注册计划的完成声称为投稿功能已经完成。
