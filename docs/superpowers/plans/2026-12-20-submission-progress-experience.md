# 投稿入口与进度体验 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 消除重复投稿入口、刷新可选期刊，并用一致且不会夸大事实的中文进度展示最新投稿任务。

**Architecture:** 保留现有 `Submission` 和 `SubmissionTask` 状态机，只在响应中投影最新任务状态。前端通过两个无副作用工具分别处理入口规范化/优选和任务进度解释，列表与详情复用同一结果；同 URL 授权由后端独立复核。

**Tech Stack:** Python 3.13、FastAPI、Pydantic 2、SQLAlchemy 2、MySQL 8、pytest、Vue 3、TypeScript、Vitest。

**Spec:** `docs/superpowers/specs/2026-12-20-submission-progress-experience-design.md`

## Global Constraints

- 不新增或修改投稿业务状态机、任务状态机、Worker、平台适配器和确认令牌流程。
- 不扩展 ScholarOne、SNAPP、OJS 等平台的真实自动投稿能力。
- 不执行真实外部注册、登录或最终提交；浏览器验收只使用合成数据。
- 不新增数据库表、列或迁移，不改变历史任务和状态历史。
- 不引入 WebSocket；继续沿用现有任务轮询和业务接口。
- 保留工作区中作者档案、自动注册和稿件文档的未提交改动，不做无关重构。
- 不主动创建 Git 提交或推送；每个任务以相关测试和定向 diff 审查收尾。
- 后端命令从 `backend/` 运行并使用 `../.venv/bin/python`；前端命令从仓库根目录运行。
- 上一轮已写入的实现先由表征测试验证；不得为了制造 RED 故意破坏正确代码。只有尚未满足规格的测试必须证明 RED 后再修复。

## Review Focus

- 同刊不同 URL 的账号或注册任务：必须拒绝授权，由 Task 2 的账号和注册两个后端测试锁定。
- `/Submit` 与 `/submit`、不同查询参数：必须保持为不同入口，由 Task 3 的规范化参数测试锁定。
- 无任务但业务状态为 `accepted`：不得显示自动化六步完成，由 Task 4 的纯函数和组件测试锁定。
- 最终提交后的 `FAILED/SUBMISSION_UNKNOWN`：必须停在最终提交并提示核查，由 Task 4 的异常测试锁定。
- 较早发出的期刊刷新较晚返回：不得覆盖新列表；刷新失败不得清空旧列表，由 Task 3 的竞态测试锁定。

---

### Task 1: 验证最新任务响应投影

**Files:**
- Modify: `backend/app/schemas/submissions.py`
- Modify: `backend/app/services/submissions.py:136-205`
- Modify: `frontend/src/api/submissions.ts:10-34`
- Test: `backend/tests/test_submission_service.py`
- Test: `backend/tests/test_submissions_api.py:41-69`

**Interfaces:**
- Produces: `SubmissionResponse.latest_task_status: str | None` 和 `latest_task_step: str | None`。
- Produces: 前端 `Submission.latest_task_status?: SubmissionTaskStatus | null`、`latest_task_step?: string | null`。
- Ordering: `SubmissionTask.created_at DESC, SubmissionTask.id DESC`；无任务时两字段均为 `None`。
- Consumes: 既有 `SubmissionService.create_for_manuscript()`、`get()` 和 `list()`，不新增路由。

- [ ] **Step 1: 添加无任务与稳定排序表征测试**

在 `test_submissions_api.py::test_create_and_transition_submission` 的创建响应断言后加入：

```python
assert body["latest_task_status"] is None
assert body["latest_task_step"] is None
```

在 `test_submission_service.py` 导入 `SubmissionTask`、`ManuscriptVersion`，新增测试。使用既有 `verified_submission_accounts[0]`，三个任务均为终态以避免活动任务唯一约束；两个任务共享时间戳以验证 ID 次序：

```python
def test_response_projects_latest_task_with_deterministic_order(
    db_session, operator, submission_records, grant_factory,
    verified_submission_accounts,
):
    grant_submission_permissions(
        grant_factory, user=operator, author=submission_records.author
    )
    service = SubmissionService(db_session, operator, "request-latest-task")
    created = service.create_for_manuscript(
        submission_records.manuscript.id, submission_payload(submission_records)
    )
    assert created.latest_task_status is None
    assert created.latest_task_step is None

    version = ManuscriptVersion(
        manuscript_id=submission_records.manuscript.id,
        version_number=1,
        label="Frozen",
        metadata_snapshot={"title": "Frozen", "authors": []},
    )
    db_session.add(version)
    db_session.flush()
    common = {
        "submission_id": created.id,
        "manuscript_version_id": version.id,
        "journal_account_id": verified_submission_accounts[0].id,
        "portal_id": submission_records.portal.id,
        "adapter_code": "EDITORIAL_MANAGER",
        "adapter_version": "1.0.0",
        "metadata_snapshot": {},
        "authors_snapshot": [],
        "declarations": {},
        "payload_hash": "a" * 64,
        "request_hash": "b" * 64,
    }
    older = datetime(2026, 12, 20, 8, 0, tzinfo=UTC)
    tied = older + timedelta(hours=1)
    db_session.add_all([
        SubmissionTask(
            id="ffffffff-ffff-ffff-ffff-ffffffffffff", created_at=older,
            task_status="FAILED", current_step="FAILED",
            idempotency_key=f"older-{uuid4()}", **common,
        ),
        SubmissionTask(
            id="00000000-0000-0000-0000-000000000001", created_at=tied,
            task_status="FAILED", current_step="FAILED",
            idempotency_key=f"tied-low-{uuid4()}", **common,
        ),
        SubmissionTask(
            id="00000000-0000-0000-0000-000000000002", created_at=tied,
            task_status="SUCCEEDED", current_step="SUBMITTED",
            idempotency_key=f"tied-high-{uuid4()}", **common,
        ),
    ])
    db_session.commit()

    detail = service.get(created.id)
    listed = service.list(
        submission_records.manuscript.id, page=1, page_size=20, status=None
    )
    assert detail.latest_task_status == "SUCCEEDED"
    assert detail.latest_task_step == "SUBMITTED"
    assert listed.items[0].latest_task_status == "SUCCEEDED"
    assert listed.items[0].latest_task_step == "SUBMITTED"
```

- [ ] **Step 2: 运行表征测试并记录继承实现结果**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_submission_service.py::test_response_projects_latest_task_with_deterministic_order tests/test_submissions_api.py::test_create_and_transition_submission -q`

Expected: 当前继承实现若已满足合同则两项 PASS，作为防回归表征测试；若失败，保留失败输出并按下一步的既定实现修复，不修改断言来迎合错误行为。

- [ ] **Step 3: 仅在表征测试暴露缺口时使用既定投影**

后端响应字段保持以下精确实现，不增加额外工作流字段：

```python
latest_task = self.db.scalar(
    select(SubmissionTask)
    .where(SubmissionTask.submission_id == submission.id)
    .order_by(SubmissionTask.created_at.desc(), SubmissionTask.id.desc())
    .limit(1)
)
values.update(
    latest_task_status=latest_task.task_status if latest_task else None,
    latest_task_step=latest_task.current_step if latest_task else None,
)
```

Schema 两个字段均默认为 `None`，前端类型与本任务 Interfaces 完全一致；不修改请求 Schema。

- [ ] **Step 4: 运行投稿服务与 API 回归**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_submission_service.py tests/test_submissions_api.py -q`

Expected: 全部通过；创建、详情、列表的完整响应相等断言保持有效。

- [ ] **Step 5: 定向审查**

Run: `git diff -- backend/app/schemas/submissions.py backend/app/services/submissions.py frontend/src/api/submissions.ts backend/tests/test_submission_service.py backend/tests/test_submissions_api.py`

Expected: 只有最新任务只读投影及测试，无状态机或 Worker 改动，不提交。

### Task 2: 将账号和注册等价范围收窄到同 URL

**Files:**
- Modify: `backend/app/repositories/submissions.py:1-160`
- Test: `backend/tests/test_submission_account_create_gate.py`

**Interfaces:**
- Consumes: `JournalSubmissionPortal.final_url/original_url`、`JournalAccount.portal_id`、`RegistrationTask.portal_id`。
- Produces: 模块内 `_normalized_endpoint(value: str | None) -> str | None` 和 `_equivalent_portal_ids(portal) -> list[str]` 私有助手。
- Behavior: 无效或缺失 URL 只允许原 `portal_id`；有效 URL 只允许同刊且规范化 URL 相同的入口。

- [ ] **Step 1: 将 sibling 测试改为同 URL，并添加不同 URL 拒绝测试**

在测试文件增加 `JournalSubmissionPortal` 到顶部导入，并添加构造助手：

```python
def add_sibling_portal(db_session, records, final_url):
    source = records.portal
    sibling = JournalSubmissionPortal(
        journal_id=records.journal.id,
        original_url=final_url,
        final_url=final_url,
        redirect_chain=[],
        verification_status="VERIFIED",
        access_status="ACCESSIBLE",
        platform_code=source.platform_code,
        confidence=1.0,
        evidence_summary=[],
        normalized_host=source.normalized_host,
        adapter_code=source.adapter_code,
        adapter_name=source.adapter_name,
        adapter_version=source.adapter_version,
        adapter_support_status=source.adapter_support_status,
        adapter_allowed_domains=list(source.adapter_allowed_domains or []),
        adapter_capability_config={},
        support_status=source.support_status,
    )
    db_session.add(sibling)
    db_session.commit()
    return sibling
```

把当前 `test_registration_on_sibling_portal_of_same_journal_authorizes_target` 中的内联构造替换为：

```python
sibling = add_sibling_portal(
    db_session, submission_records, "HTTPS://EDITORIALMANAGER.example/submit/"
)
```

保留其注册任务和 `result.status == "planned"` 断言，并将测试名改为 `test_registration_on_equivalent_url_authorizes_target`。

新增两个失败测试，分别使用 `add_account()` 和 `add_registration()`：

```python
def test_verified_account_on_different_same_journal_url_does_not_authorize(
    db_session, operator, submission_records, grant_factory
):
    grant(operator, submission_records, grant_factory)
    sibling = add_sibling_portal(
        db_session, submission_records, "https://editorialmanager.example/other"
    )
    add_account(db_session, submission_records, portal=sibling)
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-other-url-account").create_for_manuscript(
            submission_records.manuscript.id, create_payload(submission_records)
        )
    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"


def test_registration_on_different_same_journal_url_does_not_authorize(
    db_session, operator, submission_records, grant_factory
):
    authorization = grant(operator, submission_records, grant_factory)
    sibling = add_sibling_portal(
        db_session, submission_records, "https://editorialmanager.example/other"
    )
    add_registration(
        db_session, submission_records, authorization, portal=sibling
    )
    with pytest.raises(AppError) as caught:
        SubmissionService(db_session, operator, "create-other-url-registration").create_for_manuscript(
            submission_records.manuscript.id, create_payload(submission_records)
        )
    assert caught.value.code == "SUBMISSION_ACCOUNT_NOT_REGISTERED"
```

`add_registration()` 当前按“是否原入口”选择第二期刊，会把 sibling 错配到其他期刊。在测试文件导入 `Journal`、`Publisher`，并将记录构造前的期刊/出版社选择替换为：

```python
journal = db_session.get(Journal, portal.journal_id)
assert journal is not None
publisher = db_session.get(Publisher, journal.publisher_id)
assert publisher is not None
```

后续 `RegistrationTask` 继续使用 `journal_id=journal.id`、`publisher_id=publisher.id`。这样原入口、同刊 sibling 和第二期刊入口都按外键事实构造测试数据。

- [ ] **Step 2: 运行测试证明不同 URL 当前被错误放行**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_submission_account_create_gate.py -q`

Expected: 两个 `different_same_journal_url` 测试 FAIL，实际错误为未抛出 `SUBMISSION_ACCOUNT_NOT_REGISTERED`；同 URL 测试可以 PASS。

- [ ] **Step 3: 实现窄规范化和等价入口查询**

在 repository 使用 `urllib.parse.urlsplit/urlunsplit`，拒绝非 HTTP/HTTPS、缺主机、用户信息及非法端口；只小写协议和主机、去路径末尾 `/`，保留路径大小写、query 和 fragment：

```python
def _normalized_endpoint(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parts = urlsplit(value.strip())
        if (
            parts.scheme.lower() not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            return None
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        port = parts.port
    except ValueError:
        return None
    authority = host if port is None else f"{host}:{port}"
    return urlunsplit((
        parts.scheme.lower(), authority, parts.path.rstrip("/"),
        parts.query, parts.fragment,
    ))
```

在 `SubmissionRepository` 内读取同刊入口并过滤：

```python
def _equivalent_portal_ids(self, portal) -> list[str]:
    endpoint = _normalized_endpoint(portal.final_url or portal.original_url)
    if endpoint is None:
        return [portal.id]
    candidates = self.db.scalars(
        select(JournalSubmissionPortal).where(
            JournalSubmissionPortal.journal_id == portal.journal_id
        )
    ).all()
    return [
        candidate.id for candidate in candidates
        if _normalized_endpoint(candidate.final_url or candidate.original_url) == endpoint
    ]
```

`has_verified_account()` 的账号查询和 `has_completed_registration()` 的注册查询都使用 `portal_id.in_(self._equivalent_portal_ids(portal))`。删除 `RegistrationTask.journal_id == portal.journal_id` 的放行分支及不再需要的 `or_` 导入。

- [ ] **Step 4: 运行准入与投稿回归**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_submission_account_create_gate.py tests/test_submission_account_verification.py tests/test_submission_preparation.py -q`

Expected: 全部通过；同 URL 可复用，不同 URL、其他作者、未验证账号仍被拒绝。

- [ ] **Step 5: 定向审查**

Run: `git diff -- backend/app/repositories/submissions.py backend/tests/test_submission_account_create_gate.py`

Expected: 无按期刊宽泛借权，无 URL 路径小写化，无数据库迁移，不提交。

### Task 3: 完成入口去重和期刊刷新体验

**Files:**
- Create: `frontend/src/utils/submissionPortals.ts`
- Create: `frontend/src/utils/submissionPortals.test.ts`
- Modify: `frontend/src/components/SubmissionCreateForm.vue:30-55`
- Modify: `frontend/src/views/manuscripts/ManuscriptDetailView.vue:115-330,468-505`
- Test: `frontend/src/components/SubmissionCreateForm.test.ts`
- Test: `frontend/src/views/manuscripts/ManuscriptDetailView.test.ts`

**Interfaces:**
- Produces: `normalizeSubmissionEndpoint(portal: Pick<SubmissionPortal, 'id' | 'final_url' | 'original_url'>): string`。
- Produces: `selectSubmissionPortals(portals: SubmissionPortal[]): SubmissionPortal[]`，输入不变，输出同 URL 优选后的稳定数组。
- Consumes: 既有 `getSubmissionPortals()`、`listJournals()` 和 `fetchAllPages()`。
- Behavior: `ManuscriptDetailView` 打开弹窗时刷新；只有最新序列可修改状态，失败保留旧数组。

- [ ] **Step 1: 添加 URL 边界、优选和竞态失败测试**

新建 `submissionPortals.test.ts`，导入 `SubmissionPortal` 类型和两个工具函数，先定义完整工厂：

```ts
function portal(overrides: Partial<SubmissionPortal> = {}): SubmissionPortal {
  return {
    id: 'portal-1', journal_id: 'journal-1',
    original_url: 'https://journal.example/submit',
    final_url: 'https://journal.example/submit', redirect_chain: [],
    verification_status: 'VERIFIED', access_status: 'ACCESSIBLE',
    platform_code: 'EDITORIAL_MANAGER', adapter_code: 'EDITORIAL_MANAGER',
    adapter_name: 'Editorial Manager', adapter_version: '1.0.0',
    adapter_support_status: 'SUPPORTED',
    adapter_allowed_domains: ['journal.example'],
    adapter_last_verified_at: null, support_status: 'SUPPORTED',
    confidence: 1, evidence_summary: [], ...overrides,
  }
}
```

再覆盖以下精确断言：

```ts
it.each([
  ['HTTPS://JOURNAL.example/submit/', 'https://journal.example/submit'],
  ['https://journal.example/Submit?mode=New', 'https://journal.example/Submit?mode=New'],
  ['https://journal.example/submit?mode=A', 'https://journal.example/submit?mode=A'],
])('normalizes only scheme, host and trailing path slash', (value, expected) => {
  expect(normalizeSubmissionEndpoint(portal({ final_url: value }))).toBe(expected)
})

it('does not merge case-sensitive paths or different queries', () => {
  const items = [
    portal({ id: 'upper', final_url: 'https://journal.example/Submit' }),
    portal({ id: 'lower', final_url: 'https://journal.example/submit' }),
    portal({ id: 'query', final_url: 'https://journal.example/submit?mode=new' }),
  ]
  expect(selectSubmissionPortals(items).map((item) => item.id)).toEqual([
    'upper', 'lower', 'query',
  ])
})

it('prefers supported, then verified, then known platform and keeps ties stable', () => {
  const items = [
    portal({ id: 'verified-manual', verification_status: 'VERIFIED', support_status: 'MANUAL_ONLY', adapter_support_status: 'UNSUPPORTED' }),
    portal({ id: 'supported', verification_status: 'UNVERIFIED', support_status: 'SUPPORTED', adapter_support_status: 'SUPPORTED' }),
  ]
  expect(selectSubmissionPortals(items).map((item) => item.id)).toEqual(['supported'])
  expect(selectSubmissionPortals([items[0], { ...items[0], id: 'tie' }])[0].id).toBe('verified-manual')
})
```

无效 URL 使用独立断言，防止不同坏记录合并：

```ts
expect(normalizeSubmissionEndpoint(portal({ id: 'broken', final_url: 'not a URL' })))
  .toBe('portal:broken')
```

在 `ManuscriptDetailView.test.ts` 增加以下两个测试，沿用文件已有 `mountDetail()`、`success()`、`journals` 和 `flushPromises()`：

```ts
it('ignores a stale journal refresh and keeps the newest options', async () => {
  const baseAdapter = adapter.getMockImplementation()!
  const fresh = { ...journals[0], id: 'journal-fresh', name: 'Fresh Journal' }
  const stale = { ...journals[0], id: 'journal-stale', name: 'Stale Journal' }
  let calls = 0
  let staleConfig: InternalAxiosRequestConfig | undefined
  let resolveStale: ((response: AxiosResponse) => void) | undefined
  adapter.mockImplementation((config) => {
    if (config.method === 'get' && config.url === '/journals') {
      calls += 1
      if (calls === 2) {
        staleConfig = config
        return new Promise<AxiosResponse>((resolve) => { resolveStale = resolve })
      }
      if (calls === 3) {
        return Promise.resolve(success(config, {
          items: [...journals, fresh], page: 1, page_size: 100, total: journals.length + 1,
        }))
      }
    }
    return baseAdapter(config)
  })
  const wrapper = mountDetail()
  await flushPromises()
  await wrapper.get('[data-test="add-submission"]').trigger('click')
  await wrapper.get('[data-test="submission-create-form"] button[type="button"]').trigger('click')
  await wrapper.get('[data-test="add-submission"]').trigger('click')
  await flushPromises()
  resolveStale?.(success(staleConfig!, {
    items: [stale], page: 1, page_size: 100, total: 1,
  }))
  await flushPromises()
  expect(wrapper.find('option[value="journal-fresh"]').exists()).toBe(true)
  expect(wrapper.find('option[value="journal-stale"]').exists()).toBe(false)
})

it('keeps previous journal options when a dialog refresh fails', async () => {
  const baseAdapter = adapter.getMockImplementation()!
  let calls = 0
  adapter.mockImplementation(async (config) => {
    if (config.method === 'get' && config.url === '/journals') {
      calls += 1
      if (calls === 2) throw new Error('synthetic offline')
    }
    return baseAdapter(config)
  })
  const wrapper = mountDetail()
  await flushPromises()
  await wrapper.get('[data-test="add-submission"]').trigger('click')
  await flushPromises()
  expect(wrapper.find(`option[value="${journals[0].id}"]`).exists()).toBe(true)
  expect(wrapper.text()).toContain('无法加载期刊列表')
})
```

- [ ] **Step 2: 运行测试证明 URL 与优先级缺口**

Run: `npm --prefix frontend run test -- --run src/utils/submissionPortals.test.ts src/components/SubmissionCreateForm.test.ts src/views/manuscripts/ManuscriptDetailView.test.ts`

Expected: 新工具不存在导致初始 FAIL；工具建立后，路径小写化和“verified 优先于 supported”必须分别由当前实现复现 FAIL。期刊刷新继承代码若已通过竞态测试则作为表征测试保留。

- [ ] **Step 3: 实现稳定、窄规则的入口工具**

`submissionPortals.ts` 使用正则拆分原始字符串，序列化时不调用 `URL.toString()`，避免额外 dot-segment、默认端口或 query 归一化；`URL` 仅用于校验：

```ts
const ENDPOINT = /^(https?):\/\/([^\/?#]+)([^?#]*)(\?[^#]*)?(#.*)?$/i

export function normalizeSubmissionEndpoint(
  portal: Pick<SubmissionPortal, 'id' | 'final_url' | 'original_url'>,
): string {
  const value = (portal.final_url || portal.original_url || '').trim()
  const match = ENDPOINT.exec(value)
  try {
    const parsed = new URL(value)
    if (
      !match || !['http:', 'https:'].includes(parsed.protocol)
      || parsed.username || parsed.password
    ) return `portal:${portal.id}`
  } catch {
    return `portal:${portal.id}`
  }
  const [, scheme, authority, path, query = '', fragment = ''] = match
  return `${scheme.toLowerCase()}://${authority.toLowerCase()}${path.replace(/\/+$/, '')}${query}${fragment}`
}
```

`selectSubmissionPortals()` 使用 `Map`，按 `[入口和适配器均 SUPPORTED, VERIFIED, 平台非 UNKNOWN]` 字典序比较；仅在候选严格更优时替换，平分保留第一条，不修改输入数组。`SubmissionCreateForm` 删除本地 `portalScore/selectablePortals`，计算属性直接返回 `selectSubmissionPortals(portals.value)`。

- [ ] **Step 4: 验证并保留期刊刷新实现**

确认 `openSubmissionCreate()` 调用 `void refreshJournalOptions()`，刷新函数使用 `++journalRefreshSequence`，`catch` 不清空 `journalOptions`，`finally` 只清除最新序列的 loading。若新竞态测试失败，只调整序列检查和错误赋值，不重写整个稿件加载流程。

Run: `npm --prefix frontend run test -- --run src/utils/submissionPortals.test.ts src/components/SubmissionCreateForm.test.ts src/views/manuscripts/ManuscriptDetailView.test.ts`

Expected: 全部通过；原入口加载、空入口和提交合同测试不回归。

- [ ] **Step 5: 运行类型检查并审查**

Run: `npm --prefix frontend exec vue-tsc -- --noEmit`

Run: `git diff -- frontend/src/utils/submissionPortals.ts frontend/src/components/SubmissionCreateForm.vue frontend/src/views/manuscripts/ManuscriptDetailView.vue frontend/src/components/SubmissionCreateForm.test.ts frontend/src/views/manuscripts/ManuscriptDetailView.test.ts`

Expected: 无 TypeScript 错误；URL 规则与后端一致，无无关稿件逻辑改动，不提交。

### Task 4: 用共享映射实现列表和六步详情

**Files:**
- Create: `frontend/src/utils/submissionProgress.ts`
- Create: `frontend/src/utils/submissionProgress.test.ts`
- Modify: `frontend/src/utils/display.ts`
- Modify: `frontend/src/components/SubmissionList.vue`
- Modify: `frontend/src/components/SubmissionTaskDetail.vue`
- Test: `frontend/src/components/SubmissionList.test.ts`
- Test: `frontend/src/components/SubmissionAutomation.test.ts`

**Interfaces:**
- Produces: `deriveSubmissionProgress(businessStatus: string, task: SubmissionProgressTask | null): SubmissionProgress`。
- `SubmissionProgressTask = { task_status: string | null; current_step: string | null }`。
- `SubmissionProgress = { mode: 'automation' | 'business' | 'inconsistent'; activeIndex: number | null; completed: boolean; attention: boolean; summary: string; workerStatusText: string; currentStepText: string }`。
- Consumes: `SUBMISSION_STATUS_LABELS`、`SUBMISSION_TASK_STATUS_LABELS`、`SUBMISSION_TASK_STEP_LABELS`。
- UI: `activeIndex` 为 0–5；`completed=true` 时全部完成；`mode !== 'automation'` 时详情隐藏自动化步骤条。

- [ ] **Step 1: 为所有进度分支添加纯函数失败测试**

新建 `submissionProgress.test.ts`，使用以下输入表锁定核心映射，并额外覆盖 `PENDING`、`CANCELLED`、未知 task status、无任务 `planned/cancelled/preparing`：

```ts
it.each([
  { business: 'preparing', task: { task_status: 'PROCESSING', current_step: 'CLAIMED' }, index: 2, mode: 'automation', attention: false },
  { business: 'preparing', task: { task_status: 'NEEDS_MANUAL_ACTION', current_step: 'ACCOUNT_LOGIN_FAILED' }, index: 2, mode: 'automation', attention: true },
  { business: 'awaiting_confirmation', task: { task_status: 'NEEDS_SUBMISSION_CONFIRMATION', current_step: 'AWAITING_FINAL_SUBMIT_CONFIRMATION' }, index: 3, mode: 'automation', attention: false },
  { business: 'awaiting_confirmation', task: { task_status: 'PENDING', current_step: 'FINAL_SUBMIT_AUTHORIZED' }, index: 4, mode: 'automation', attention: false },
  { business: 'preparing', task: { task_status: 'PROCESSING', current_step: 'FINAL_SUBMIT_STARTED' }, index: 4, mode: 'automation', attention: false },
  { business: 'submission_unknown', task: { task_status: 'FAILED', current_step: 'SUBMISSION_UNKNOWN' }, index: 4, mode: 'automation', attention: true },
  { business: 'submitted', task: { task_status: 'SUCCEEDED', current_step: 'SUBMITTED' }, index: 5, mode: 'automation', completed: true, attention: false },
])('maps real task state without advancing past evidence', ({ business, task, index, mode, ...expected }) => {
  expect(deriveSubmissionProgress(business, task)).toMatchObject({
    activeIndex: index, mode, completed: false, attention: false, ...expected,
  })
})

it.each(['submitted', 'under_review', 'revision_requested', 'accepted', 'rejected', 'withdrawn'])(
  'does not invent automation for manual business status %s', (business) => {
    expect(deriveSubmissionProgress(business, null)).toMatchObject({
      mode: 'business', activeIndex: null, completed: false,
    })
  },
)

it('prioritizes unknown outcome over a contradictory success status', () => {
  expect(deriveSubmissionProgress(
    'submission_unknown', { task_status: 'SUCCEEDED', current_step: 'SUBMITTED' },
  )).toMatchObject({ activeIndex: 4, completed: false, attention: true })
})
```

组件测试增加以下两个完整场景；现有等待确认测试保持步骤 3 为 `current`，列表继续断言中文进度并在无任务时回退业务状态：

```ts
it('does not render automation completion for a manually accepted submission', async () => {
  adapter.mockImplementation(async (config) => {
    if (config.url === '/submissions/submission-1/tasks/latest') return success(config, null)
    if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
    if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
    if (config.url === '/submissions/submission-1') {
      return success(config, { ...submission, status: 'accepted' })
    }
    throw new Error(`Unexpected request: ${config.method} ${config.url}`)
  })
  const wrapper = mount(SubmissionTaskDetail, {
    props: { submission: { ...submission, status: 'accepted' } },
  })
  await flushPromises()
  expect(wrapper.find('[data-test="submission-workflow"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('人工登记')
})

it('keeps an unknown final outcome at final submit instead of completed', async () => {
  adapter.mockImplementation(async (config) => {
    if (config.url === '/submissions/submission-1/tasks/latest') {
      return success(config, task({ task_status: 'FAILED', current_step: 'SUBMISSION_UNKNOWN' }))
    }
    if (config.url === '/submissions/submission-1/history') return success(config, { items: [] })
    if (config.url === '/submissions/submission-1/evidence') return success(config, { items: [] })
    if (config.url === '/submissions/submission-1') {
      return success(config, { ...submission, status: 'submission_unknown' })
    }
    throw new Error(`Unexpected request: ${config.method} ${config.url}`)
  })
  const wrapper = mount(SubmissionTaskDetail, {
    props: { submission: { ...submission, status: 'submission_unknown' } },
  })
  await flushPromises()
  expect(wrapper.get('[data-test="submission-step-4"]').classes()).toContain('unknown')
  expect(wrapper.get('[data-test="submission-step-5"]').classes()).not.toContain('complete')
  expect(wrapper.text()).toContain('投稿结果待核查')
})
```

- [ ] **Step 2: 运行测试证明当前详情会伪造完成态**

Run: `npm --prefix frontend run test -- --run src/utils/submissionProgress.test.ts src/components/SubmissionList.test.ts src/components/SubmissionAutomation.test.ts`

Expected: 新工具缺失导致 FAIL；工具接入前，当前人工 `accepted` 组件测试因六步全部 `complete` 而 FAIL，未知结果测试因错误成功推断而 FAIL。

- [ ] **Step 3: 实现纯函数并接入两个组件**

在 `display.ts` 的任务步骤标签中补充 `FINAL_SUBMIT_AUTHORIZED: '最终提交已授权'`。`submissionProgress.ts` 按以下完整结构实现，禁止从业务成功状态反推任务成功：

```ts
import {
  displayText, SUBMISSION_STATUS_LABELS,
  SUBMISSION_TASK_STATUS_LABELS, SUBMISSION_TASK_STEP_LABELS,
} from './display'

export interface SubmissionProgressTask {
  task_status: string | null
  current_step: string | null
}
export interface SubmissionProgress {
  mode: 'automation' | 'business' | 'inconsistent'
  activeIndex: number | null
  completed: boolean
  attention: boolean
  summary: string
  workerStatusText: string
  currentStepText: string
}

const MANUAL_BUSINESS = new Set([
  'submitted', 'under_review', 'revision_requested',
  'accepted', 'rejected', 'withdrawn', 'cancelled',
])
const KNOWN_TASKS = new Set([
  'PENDING', 'PROCESSING', 'NEEDS_MANUAL_ACTION',
  'NEEDS_SUBMISSION_CONFIRMATION', 'SUCCEEDED', 'FAILED', 'CANCELLED',
])
type Overrides = Partial<Pick<SubmissionProgress, 'completed' | 'attention' | 'summary'>>

function progressFor(
  mode: SubmissionProgress['mode'], activeIndex: number | null,
  businessStatus: string, task: SubmissionProgressTask | null,
  overrides: Overrides = {},
): SubmissionProgress {
  const workerStatusText = task
    ? displayText(SUBMISSION_TASK_STATUS_LABELS, task.task_status ?? '')
    : '尚未创建自动化任务'
  const currentStepText = task?.current_step
    ? displayText(SUBMISSION_TASK_STEP_LABELS, task.current_step)
    : '—'
  const summary = !task
    ? displayText(SUBMISSION_STATUS_LABELS, businessStatus)
    : currentStepText !== '—' && currentStepText !== workerStatusText
      ? `${workerStatusText} · ${currentStepText}`
      : workerStatusText
  return {
    mode, activeIndex, completed: false, attention: false,
    summary, workerStatusText, currentStepText, ...overrides,
  }
}

function inconsistentProgress(
  businessStatus: string, task: SubmissionProgressTask | null,
): SubmissionProgress {
  const code = task ? task.task_status || '未知' : businessStatus || '未知'
  return progressFor('inconsistent', null, businessStatus, task, {
    summary: `状态待核查（${code}）`,
  })
}

export function deriveSubmissionProgress(
  businessStatus: string, task: SubmissionProgressTask | null,
): SubmissionProgress {
  if (!task) {
    if (businessStatus === 'planned') {
      return progressFor('automation', 0, businessStatus, task)
    }
    if (MANUAL_BUSINESS.has(businessStatus)) {
      return progressFor('business', null, businessStatus, task)
    }
    return inconsistentProgress(businessStatus, task)
  }
  const status = task.task_status ?? ''
  const step = task.current_step ?? ''
  if (
    businessStatus === 'submission_unknown' || step === 'SUBMISSION_UNKNOWN'
    || (step === 'FINAL_SUBMIT_STARTED' && !['PENDING', 'PROCESSING'].includes(status))
  ) {
    return progressFor('automation', 4, businessStatus, task, {
      attention: true, summary: '投稿结果待核查',
    })
  }
  if (!KNOWN_TASKS.has(status)) return inconsistentProgress(businessStatus, task)
  if (status === 'SUCCEEDED') {
    return progressFor('automation', 5, businessStatus, task, { completed: true })
  }
  if (step === 'SUBMITTED') return inconsistentProgress(businessStatus, task)
  if (step === 'FINAL_SUBMIT_AUTHORIZED') {
    if (['PENDING', 'PROCESSING'].includes(status)) {
      return progressFor('automation', 4, businessStatus, task)
    }
    if (['FAILED', 'CANCELLED', 'NEEDS_MANUAL_ACTION'].includes(status)) {
      return progressFor('automation', 4, businessStatus, task, { attention: true })
    }
    return inconsistentProgress(businessStatus, task)
  }
  if (status === 'NEEDS_MANUAL_ACTION') {
    return progressFor('automation', 2, businessStatus, task, { attention: true })
  }
  if (status === 'NEEDS_SUBMISSION_CONFIRMATION') {
    return progressFor('automation', 3, businessStatus, task)
  }
  if (status === 'FAILED' || status === 'CANCELLED') {
    return progressFor('automation', 2, businessStatus, task, { attention: true })
  }
  if (step === 'FINAL_SUBMIT_STARTED') {
    return progressFor('automation', 4, businessStatus, task)
  }
  return progressFor('automation', 2, businessStatus, task)
}
```

`SubmissionList` 在任一最新任务字段存在时组成任务输入，两个字段均为 `null/undefined` 时传 `null`，进度列读取 `progress.summary`。`SubmissionTaskDetail` 删除 `COMPLETED_BUSINESS` 和本地状态推断，直接以 `business.status`、`task` 调用共享函数；步骤状态只根据 `mode/completed/activeIndex/attention` 计算。`mode === 'business'` 显示人工登记或已取消说明，`mode === 'inconsistent'` 显示状态待核查警告。

- [ ] **Step 4: 运行进度及自动化动作回归**

Run: `npm --prefix frontend run test -- --run src/utils/submissionProgress.test.ts src/components/SubmissionList.test.ts src/components/SubmissionAutomation.test.ts src/components/SubmissionStatusForm.test.ts`

Expected: 全部通过；最终确认、取消、重试、人工恢复、核查和轮询测试不回归。

- [ ] **Step 5: 类型检查与定向审查**

Run: `npm --prefix frontend exec vue-tsc -- --noEmit`

Run: `git diff -- frontend/src/utils/submissionProgress.ts frontend/src/utils/display.ts frontend/src/components/SubmissionList.vue frontend/src/components/SubmissionTaskDetail.vue frontend/src/utils/submissionProgress.test.ts frontend/src/components/SubmissionList.test.ts frontend/src/components/SubmissionAutomation.test.ts`

Expected: 无业务状态写回、无 API 动作条件扩散、无人工投稿伪成功，不提交。

### Task 5: 合同、完整验证与合成浏览器验收

**Files:**
- Regenerate: `docs/api/v0.1-openapi.json`
- Create: `docs/acceptance-submission-progress-experience.md`
- Modify only for reproducible regressions: Tasks 1–4 files

**Interfaces:**
- Consumes: Tasks 1–4 的响应合同、入口工具和进度映射。
- Produces: 可复核的命令结果和本地合成浏览器证据，不产生外部投稿证据。

- [ ] **Step 1: 重新生成并校验 OpenAPI**

Run: `PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py`

Run: `.venv/bin/python -c 'import json; from pathlib import Path; from openapi_spec_validator import validate_spec; validate_spec(json.loads(Path("docs/api/v0.1-openapi.json").read_text()))'`

Expected: 退出码 0；`SubmissionResponse` 含两个可空字段，快照无手工编辑。

- [ ] **Step 2: 运行全部相关专项测试**

Run: `cd backend && ../.venv/bin/python -m pytest tests/test_submission_service.py tests/test_submissions_api.py tests/test_submission_account_create_gate.py tests/test_submission_account_verification.py tests/test_submission_preparation.py tests/test_submission_confirmation.py tests/test_submission_reconciliation.py tests/test_submission_worker.py -q`

Run: `npm --prefix frontend run test -- --run src/utils/submissionPortals.test.ts src/utils/submissionProgress.test.ts src/components/SubmissionCreateForm.test.ts src/components/SubmissionList.test.ts src/components/SubmissionAutomation.test.ts src/components/SubmissionStatusForm.test.ts src/views/manuscripts/ManuscriptDetailView.test.ts`

Expected: 全部通过；任何失败均回到所属任务复现和修复，不跳过。

- [ ] **Step 3: 执行完整项目验证**

Run: `bash scripts/verify.sh`

Expected: 退出码 0，最后一行为 `所有验证检查均已通过。`；记录后端/前端实际测试数量、覆盖率和构建结果。若失败，报告真实输出并修复，不把专项通过冒充完整通过。

- [ ] **Step 4: 使用项目运行技能进行合成浏览器验收**

调用 `run-ai-journal-submission-agent`，复用本地前端和既有 launchd 后端；若后端代码需重载，只执行：

```bash
launchctl kickstart -k gui/$(id -u)/com.academic-submission-agent.backend
```

随后检查 8000 健康接口及监听进程数量，不启动第二个 Uvicorn。浏览器使用合成 API 数据覆盖：

- 同 URL 去重、不同路径/查询保留、新增期刊刷新。
- 列表无任务、准备中、等待确认和待核查进度。
- 详情六步等待确认、最终提交失败待核查、人工 `accepted` 无自动化完成态。
- 桌面与 390px 移动视口无横向溢出，步骤状态不仅依赖颜色。

不得点击真实外部最终提交。截图和结果保存到临时验收目录并实际查看。

- [ ] **Step 5: 写入真实验收记录并最终审查**

在 `docs/acceptance-submission-progress-experience.md` 记录实际命令、退出码、测试数量、合成浏览器场景和截图路径；明确写入“真实外部投稿未执行”。未执行或失败的项目不得写成通过。

Run: `git status --short`

Run: `git diff --check`

Run: `git diff --stat`

Expected: 本计划文件和规格保持未提交；作者档案、自动注册和稿件文档的既有改动仍在；本需求没有新增迁移、Worker 修改或 Git 提交。
