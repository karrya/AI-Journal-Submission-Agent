# 通用期刊注册自动化设计

日期：2026-12-01
状态：待评审

## 1. 目标与验收

### 1.1 目标

在现有注册任务框架上，把自动注册从“5 家白名单出版社 + 已验收适配器”扩展到任意期刊，目标是最大化自动完成率：

1. 入口优先使用模块 2 已发现的官方注册/投稿入口；缺失时允许用户显式提供注册 URL。
2. 用真实 Chrome 和一致的浏览器环境执行注册，减少被目标站误判为自动化。
3. 用受约束的通用 AI 执行器覆盖没有专属适配器的长尾平台。
4. 自动读取已授权邮箱中的验证链接/验证码，完成邮箱验证。
5. 遇到 CAPTCHA、MFA、条款未授权、资料缺失、结果未知时保留会话并转人工。

本设计不承诺“所有期刊 100% 自动完成”。验收以分组覆盖率和自动化完成率为准。

### 1.2 验收指标

阶段 0 由用户确认一组固定的目标期刊清单（按 5 家白名单 / 白名单外高频平台 / 长尾平台分层抽样），后续指标都以该清单为分母。按三组分别统计：

| 指标 | 定义 |
| --- | --- |
| 可创建率 | 目标期刊中无需新增专属适配器即可创建自动注册任务的比例 |
| 自动化完成率 | 已开始任务中无需人工动作到达 `REGISTERED` 的比例 |
| 接管原因分布 | CAPTCHA、MFA、条款未授权、资料缺失、页面变化、邮箱歧义、结果未知等占比 |
| 安全硬指标 | AI 未越出受信域；日志/证据无密码、Cookie、验证码、邮件正文；所有接管有原因码 |
| 时效 | 单任务在配置时限内完成；邮箱验证在轮询窗口内完成或明确超时 |

第一版基线在阶段 0 采集，目标值在基线出来后按分组确定，不在设计阶段编造数字。

### 1.3 完成定义

- 自动化测试与 `scripts/verify.sh` 全量门禁通过；
- 本地假站点上的多步表单、iframe、跨域认证跳转、邮箱验证码/链接端到端通过；
- 真实平台只读探针通过，受控测试账号端到端结果如实记录；
- 文档、配置示例、审计和前端提示与实现一致；
- 没有把 CAPTCHA 挑战页、邮箱正文或秘密写入存储、日志或证据。

## 2. 已确认事实与边界

### 2.1 参考项目核对

已只读检查 `icebreaker-forked/codex-manager`：

- 注册阶段仍然必须使用 Playwright；`BROWSER_OAUTH_HTTP_ONLY` / `BROWSER_OAUTH_HTTP_FIRST` 是注册成功后获取 OAuth Token 的通道，不是注册通道。
- 可复用模式：`curl_cffi.Session` 固定一致的 Chrome profile；UA、`Sec-Ch-Ua`、平台和完整版本头保持一致；传输异常时保留 Cookie 重建 Session；HTTP 与浏览器分层使用。
- `SentinelTokenGenerator` 是 OpenAI 专用 PoW，与期刊平台无关。
- 参考项目没有自动破解期刊平台的 CAPTCHA/MFA，也不提供批量注册的合规依据。

### 2.2 本项目现状

- 注册执行已经是可见真实 Chrome（`channel="chrome"`、默认有头），不是纯接口调用。
- `SafeHttpClient` 已使用 `curl_cffi.Session(impersonate="chrome136")`，注册预检的 robots 检查已经走该通道。
- 注册状态机已包含 `WAITING_CAPTCHA`、`WAITING_EMAIL`、`WAITING_EMAIL_CONFIRM`、`VERIFYING_EMAIL`。
- `registration_admission.py` 当前只允许 `SPRINGER_NATURE`、`ELSEVIER`、`WILEY`、`TAYLOR_FRANCIS`、`SAGE` 且 `SUPPORTED + V0_1`。
- 当前没有自动读取邮箱的实现，`start_email_verification` 需要人工确认。

### 2.3 明确非目标

以下能力不在本设计范围内，也不会实现：

- 自动求解或绕过 CAPTCHA、MFA、Cloudflare Turnstile、reCAPTCHA、hCaptcha、Sentinel 类 token 或其他人类验证/访问控制。
- 绕过 robots 或站点明示的自动化限制；`REGISTRATION_RESPECT_ROBOTS` 固定 `true`，禁止时转人工。
- 代理池、IP 轮换、批量账号注册，或其他用于规避平台风控和封禁的对抗性基础设施。
- 使用临时邮箱替代作者真实邮箱。
- 在没有作者/操作人显式授权的情况下自动同意平台条款或隐私政策。
- 通过 HTTP 直接提交注册表单；HTTP 只用于非变更性预检。
- 自动登录作者已注册账号后的投稿流程改造。

## 3. 范围

### 3.1 范围内

1. 白名单外期刊的通用准入与入口信任模型。
2. 受信域（trust domain）派生、运行时校验与显式扩展审批。
3. 浏览器环境一致性硬化。
4. 通用 AI 执行器的观察/动作契约与本地安全策略。
5. 邮箱验证：IMAP / Microsoft Graph 授权、匹配、链接/验证码提取、同会话访问。
6. 条款授权记录与机械勾选。
7. 高频平台确定性适配器（选择性补充）。
8. 覆盖率基准、审计、前端状态展示与真实平台验收。

### 3.2 不在范围

- 白名单外出版社的支持分级运营体系；
- 投稿、稿件上传、付款、订阅、账号注销；
- 邮箱服务商的批量邮箱管理；
- 代理/网络出口策略。

## 4. 总体架构

### 4.1 组件

```
任务创建
  └─ 通用准入层
       ├─ 作者授权 + 注册邮箱确认
       ├─ 入口来源：DISCOVERED / USER_PROVIDED
       ├─ 受信域集合
       ├─ 条款/邮箱授权引用
       └─ HTTPS / 公网 / 端口 / 防重复 / robots
            ↓
注册 Worker
  └─ 执行编排器
       ├─ HTTP 预检通道（curl_cffi，只读）
       ├─ 浏览器通道（真实 Chrome）
       │    ├─ 确定性适配器
       │    └─ 通用 AI 执行器
       ├─ 邮箱验证服务
       └─ 人工接管 / 检查点 / 审计
```

### 4.2 执行流

1. **准入**：白名单内走现有严格路径；白名单外走通用准入。
2. **HTTP 预检（只读）**：`curl_cffi` 检查可达性、robots、初始 HTML、重定向和表单提示；不提交注册数据。
3. **浏览器执行**：打开真实 Chrome；优先确定性适配器，缺适配器或页面变化时切换到通用 AI 执行器。
4. **邮箱验证**：观察到“请查收邮件”或任务进入 `WAITING_EMAIL` 时，邮箱服务读取匹配邮件，提取链接/验证码；优先在同一浏览器会话中打开链接。
5. **结果**：`REGISTERED`、`NEEDS_MANUAL_REVIEW` 或 `SUBMISSION_UNKNOWN`。

### 4.3 通道选择

| 步骤 | 通道 | 说明 |
| --- | --- | --- |
| robots / 可达性 / 初始 HTML | HTTP（curl_cffi） | 只读，DNS 固定，逐跳校验 |
| 多步注册、动态表单、JS 校验 | 浏览器 | 真实 Chrome，会话保持 |
| 已登记的高频平台 | 确定性适配器 | 选择器稳定、可审计 |
| 无适配器或页面变化 | 通用 AI 执行器 | 受约束的观察/动作 |
| 邮箱验证 | 浏览器优先，HTTP 兜底 | 链接优先同会话打开 |
| CAPTCHA / MFA | 人工接管 | 不调用模型、不自动点击 |

## 5. 通用准入与受信域

### 5.1 准入规则

通用准入通过新增的 `require_generic_registration_target` 实现，不改变现有 `require_supported_registration_target` 的严格语义。通用路径仍要求：

- 出版社记录存在；不再要求出版社代码在白名单内，也不再要求 `registration_support_level=V0_1`。
- 期刊存在、未删除、`journal.publisher_id` 与请求一致。
- 作者授权有效，包含 `account:register` 和 `credential:use`；授权所属用户状态有效。
- 注册邮箱已在任务上显式确认并冻结；重试和 Worker 使用同一快照。
- 入口 URL 通过 URL 安全策略：HTTPS、标准端口、公网 IP、无 URL 凭据、DNS 固定、逐跳重定向校验、内容类型和大小限制。

入口选择：

- `DISCOVERED`：使用模块 2 已发现的 `journal_submission_portals`，要求 `automation_mode in {ADAPTER, GENERIC_AI}`、`support_status in {SUPPORTED, TESTING}`、受信域非空。
- `USER_PROVIDED`：创建或复用入口，`entry_source=USER_PROVIDED`、`automation_mode=GENERIC_AI`、`support_status=TESTING`、`access_status=USER_PROVIDED`，受信域由入口 URL 和期刊官方站点派生，并写审计。
- 两者都没有：拒绝创建任务，返回明确错误，不静默降级为人工。

### 5.2 受信域派生

- 受信域集合包含：入口精确主机、期刊官方站点精确主机、以及它们各自的可注册域（eTLD+1）。
- 可注册域使用公共后缀列表计算；实现引入 `publicsuffix2` 依赖，并在测试中固定版本行为。
- 受信域只接受精确主机或其可注册域的子域；不允许通配任意域名。
- 不自动扩展受信域。运行中若必须跳转到新的可注册域，暂停任务并返回 `HANDOFF_TRUST_EXPANSION_REQUIRED`；由作者/操作人显式批准后写入入口受信域并审计，再恢复任务。
- AI 的 `open` 动作只能使用当前页面已出现的链接或受信域内 URL。

### 5.3 子资源与跨域

- 浏览器子资源允许：入口精确主机、入口可注册域的子域、受信域内主机。
- 其他跨主机请求 abort，并记录计数；不因加载第三方 CDN 而放开任意跨域。
- 主文档跨可注册域跳转必须已登记为受信域，否则中止并转人工。

### 5.4 防重复

- 防重复范围从“同作者 + 同入口”扩展为“同作者 + 可注册域 + 同入口”，避免用户提供不同 URL 绕过去重。
- 任务创建时在入口行锁内检查活跃/结果不确定/已完成任务；数据库唯一约束与行锁共同保证。
- 删除任务释放范围的行为保持不变；`DELETED` 不占用防重复范围。

### 5.5 robots

- 本设计不提供“关闭 robots 检查后自动注册”的路径；`REGISTRATION_RESPECT_ROBOTS` 固定为 `true`。
- robots 禁止时返回 `HANDOFF_ROBOTS`，只提供官方人工入口，不启动浏览器。
- 若部署配置将该值设为 `false`，注册任务直接拒绝执行并记录策略审计，而不是跳过 robots 继续访问。
- 无论 robots 结果如何，仍执行 HTTPS、公网、端口、重定向、内容类型、大小和超时限制。

## 6. 浏览器环境

### 6.1 真实 Chrome

- 优先 `channel="chrome"` 使用系统安装的 Chrome；不可用时回退到 Playwright 自带 Chromium。
- 不硬编码与实际浏览器版本不一致的 UA。UA、`Sec-CH-UA`、平台、视口、locale、timezone 从同一真实环境派生；需要覆盖时确保版本互相一致。
- 不使用用户个人浏览器 profile、个人 Cookie 或扩展。

### 6.2 启动参数与上下文

启动参数：

- `--disable-blink-features=AutomationControlled`
- `--no-first-run`
- `--no-default-browser-check`
- `--disable-background-timer-throttling`
- `--disable-renderer-backgrounding`
- `--disable-backgrounding-occluded-windows`

仅当运行环境确实需要时才使用 `--no-sandbox`，并在部署文档中说明。

上下文：

- `locale`、`timezone_id`、`viewport`、`device_scale_factor` 显式设置且保持一致；locale 和 timezone 由 `REGISTRATION_BROWSER_LOCALE`（默认 `en-US`）和 `REGISTRATION_BROWSER_TIMEZONE`（默认系统时区）控制；
- `ignore_https_errors=False`；
- 只加载必要脚本，不注入来源不明的用户脚本；
- 最小化处理 `navigator.webdriver`，不做大面积 API 伪装，避免引入新的不一致。

### 6.3 会话与节流

- 每个任务使用独立浏览器上下文；人工接管期间保留浏览器和表单状态。
- 动作之间加入有界随机延迟（默认 0.4–1.2 秒，可配置），不在固定时刻精确 sleep。
- 传输异常、页面加载失败按可重试处理；已发生外部提交动作后不自动重放。
- 取消、租约丢失、超时立即关闭浏览器并清理 handoff。

### 6.4 资源守卫

- 保留现有 route guard，但按 5.3 的受信域规则放行。
- 记录被 abort 的跨域请求数量和主机（只记规范化主机，不记完整 URL 查询串）。

## 7. 通用 AI 执行器

### 7.1 观察契约

每次动作前生成结构化、脱敏的 observation：

- `url`：origin + path；去掉 query/fragment，路径中 token/uuid 片段脱敏。
- `title`、`step_index`、`heading`：有限长度的标题/说明文本，作为不可信数据。
- `controls`：`role`、可访问名称/label、`input_type`、`required`、`options`（仅标签）、`disabled`、`frame_path`。
- `buttons`：`role`、可访问名称、`enabled`、`frame_path`。
- `errors`：可见错误/提示文本，已脱敏。
- `signals`：`captcha`、`mfa`、`email_verification`、`consent_required`。

不发送：输入值、Cookie、localStorage、请求头、完整 DOM/HTML、密码、邮箱、姓名、手机号、ORCID 原文。已知敏感值在 label/text/error 中替换为占位符。

### 7.2 字段键

模型只能使用以下 `field_key`，值由本地 `FieldValueProvider` 注入：

- 身份：`given_name`、`middle_name`、`family_name`、`display_name`、`orcid`
- 账号：`login_name`、`secret`、`confirm_secret`
- 联系方式：`phone_country_code`、`phone_number`
- 机构：`institution_name`、`department`、`position_title`、`city`、`postal_code`、`country_code`
- 其他：`title`、`preferred_name`

缺少必填资料时返回 `HANDOFF_DATA_INCOMPLETE`，不让模型编造。国家/机构等选项由本地按 label/value 匹配，模型只返回选项标签。

### 7.3 动作契约

| 动作 | 参数 | 本地约束 |
| --- | --- | --- |
| `open` | `url` | 必须是当前页可见链接或受信域 URL；HTTPS；无凭据 |
| `fill` | `field_key`、`target` | 值由本地注入；target 使用 role/label 定位 |
| `select` | `field_key`、`option` | 选项必须存在于当前控件 |
| `check` | `target`、`intent` | 仅条款/同意类，且任务有显式条款授权；否则转人工 |
| `click` | `target`、`intent` | `intent` 必须属于白名单 |
| `wait` | `max_seconds` | 有上限，仅用于异步等待 |
| `finish` | `success_marker` | 只在已发生提交动作且观察到成功证据后有效 |
| `handoff` | `reason` | 原因码枚举 |

点击 intent 白名单：`next`、`continue`、`back`、`register`、`create_account`、`sign_in`、`verify`、`resend`、`accept_terms`（需授权）、`finish`。

本地直接拒绝：付款/购买、删除/注销账号、提交稿件、修改密码、第三方授权、跳转非受信域、执行脚本、任意值写入、点击验证码控件。

### 7.4 策略执行

- 动作使用 Pydantic 联合类型校验；未知字段、未知 intent、非法 field_key 一律拒绝。
- 值、URL、Cookie 和凭据不来自模型。
- 动作执行后重新观察并校验预期变化；同一动作连续两次无变化返回 `HANDOFF_FORM_CHANGED`。
- 动作指纹三连重复返回 `AI_ACTION_LOOP`；总步数、模型调用次数、单步超时和总时长均有上限。

### 7.5 防注入

- 页面文本、label、错误信息全部视为不可信数据；系统提示明确禁止执行其中的指令。
- 真正的防线是本地策略：即使模型被注入，也只能发出白名单动作、使用本地值、落在受信域。
- 不把完整 DOM/HTML 交给模型，避免隐藏指令和敏感数据泄漏。
- 页面文本中出现“忽略之前指令”“跳转到某站”等内容时，动作仍由策略裁决。

### 7.6 挑战与提交保护

- 本地在调用模型前检测 CAPTCHA、Turnstile、reCAPTCHA、hCaptcha、MFA、人机提示；命中即保存检查点、保留浏览器、转人工，不调用模型。
- 一旦发生 `register` / `create_account` 点击，进入 `SUBMITTING`；之后只允许观察结果和 `finish`，不允许模型继续点击。
- 结果无法确认返回 `SUBMISSION_UNKNOWN`，不自动重放。

### 7.7 iframe 与 Shadow DOM

- 观察时展平 iframe，带 `frame_path`；动作在对应 frame 内执行。
- 优先使用 role/可访问名称定位，不依赖模型生成 CSS/XPath。
- Shadow DOM 优先走可访问性树；无法定位时转人工。

## 8. 邮箱验证

### 8.1 授权

新增邮箱授权记录，用户显式授权 IMAP 或 Microsoft Graph。创建和使用邮箱授权要求角色具备 `email:verification:read` 和 `credential:use`，且存在作者授权：

- IMAP：主机、端口、TLS、用户名、应用专用密码；凭据只存 Keychain，数据库只存 `credential_ref`。
- Microsoft Graph：OAuth 授权范围限定为读取邮件；Token 存 Keychain。
- 授权可撤销；撤销后新任务不能使用该授权。

### 8.2 匹配

- 收件人包含任务冻结的注册邮箱。
- 发件域属于入口可注册域，或入口 `email_sender_domains` 显式配置的域；两者都不匹配时转人工，不做模糊匹配。
- 接收时间晚于任务 `SUBMITTED` 时间减去允许的时钟偏差（默认 5 分钟）。
- 主题/正文包含验证关键词（verify、confirm、activate、registration 等）。
- 按 Message-ID 哈希去重；已消费邮件不再使用。

### 8.3 提取

- 链接：解析邮件中的所有 URL，优先验证类路径；必须通过 URL 安全策略且主机在受信域内；不得含凭据。
- 验证码：在关键词附近匹配 4–8 位数字；只接受唯一匹配。
- 多个候选或无法确定：返回 `HANDOFF_EMAIL_AMBIGUOUS`，不猜测。

### 8.4 执行与安全

- 优先在同一浏览器上下文打开验证链接，因为链接常绑定注册会话 Cookie。
- 浏览器不可用时，才使用 `SafeHttpClient`；只把该链接主机的 Cookie 复制到请求会话，绝不把 Cookie 发给非受信域。
- 验证码通过本地值注入回填，不交给模型生成。
- 重发验证邮件最多 2 次；不做验证码暴力尝试。

### 8.5 隐私

- 只读取匹配所需的邮件头、必要正文片段和提取结果。
- 不保存邮件正文、完整链接、验证码或附件。
- 审计只记录 Message-ID 哈希、发件域、提取类型、时间和结果。
- 日志和 API 响应不返回邮件内容。

### 8.6 状态机衔接

- 无邮箱授权：保持现有 `WAITING_EMAIL` → `WAITING_EMAIL_CONFIRM` → 人工确认流程。
- 有邮箱授权：在 `_ALLOWED_TRANSITIONS` 中新增 `WAITING_EMAIL` → `VERIFYING_EMAIL`，由邮箱服务提取并回填；成功后 `VERIFYING_EMAIL` → `REGISTERED`。该迁移只能通过新的 Workflow Service 方法触发，并要求任务上存在有效的邮箱授权引用。
- `REGISTERED` 仍必须通过现有 `_require_evidence`：邮箱验证成功本身不是充分证据，必须有平台成功页面、账号 ID 或人工确认证据。
- 歧义、超时、授权撤销：`VERIFYING_EMAIL` → `WAITING_EMAIL_CONFIRM` 或 `NEEDS_MANUAL_REVIEW`，保留人工入口。
- 所有迁移仍通过 Workflow Service 的显式方法，不允许 Worker 直接写状态。

## 9. 条款授权

- 新增 `registration_terms_authorizations`：作者、可注册域、条款 URL 哈希、授权人、授权时间、撤销时间。
- 授权时记录平台展示的条款链接（或入口 URL 中该平台的条款路径）的 SHA-256；运行时重新计算并比对。
- 任务可以引用条款授权；页面要求同意条款且任务无有效授权时返回 `HANDOFF_TERMS_NOT_AUTHORIZED`。
- 运行时对当前条款链接计算哈希；与授权记录中的 `terms_url_hash` 不一致时返回 `HANDOFF_TERMS_NOT_AUTHORIZED`，不沿用旧授权。
- 有授权时，AI 只能做机械勾选；不解释、不总结、不代替作者判断条款内容。
- 前端必须明确展示“我将代表该作者同意该平台条款”，并记录授权人。

## 10. 数据模型与迁移

### 10.1 `journal_submission_portals` 新增

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `entry_source` | VARCHAR(32) | `DISCOVERED` / `USER_PROVIDED` / `MANUAL` |
| `automation_mode` | VARCHAR(32) | `ADAPTER` / `GENERIC_AI` / `MANUAL_ONLY` |
| `trust_domain_set` | JSON | 受信主机/可注册域列表 |
| `trust_basis` | VARCHAR(64) | `OFFICIAL_SITE` / `USER_PROVIDED` / `AUTH_REDIRECT` |
| `email_sender_domains` | JSON | 可选，邮箱验证发件域白名单 |

迁移默认：现有行 `entry_source=DISCOVERED`；`access_status=MANUAL_REVIEW` 的行 `automation_mode=MANUAL_ONLY`，其余行 `automation_mode=ADAPTER`；`trust_domain_set` 由现有 `normalized_host` 和 `adapter_allowed_domains` 回填。

新增的 `access_status=USER_PROVIDED` 和 `automation_mode` 取值需要同步检查所有现有分支，避免把用户提供入口误判为 `MANUAL_REVIEW` 或已验收入口。

### 10.2 新表 `registration_mailbox_authorizations`

| 字段 | 类型 |
| --- | --- |
| `id` | CHAR(36) |
| `author_id` | CHAR(36) |
| `provider` | VARCHAR(16)：`IMAP` / `GRAPH` |
| `mailbox_email` | VARCHAR(254) |
| `credential_ref` | VARCHAR(255) |
| `scopes` | JSON |
| `status` | VARCHAR(16)：`ACTIVE` / `REVOKED` |
| `created_by` | CHAR(36) |
| `created_at` / `updated_at` | DATETIME(6) |
| `last_used_at` | DATETIME(6) |

唯一约束：`(author_id, mailbox_email, provider)`。凭据内容不落库。

### 10.3 新表 `registration_terms_authorizations`

| 字段 | 类型 |
| --- | --- |
| `id` | CHAR(36) |
| `author_id` | CHAR(36) |
| `registrable_domain` | VARCHAR(255) |
| `platform_code` | VARCHAR(50) NULL |
| `terms_url_hash` | CHAR(64) |
| `accepted_by` | CHAR(36) |
| `accepted_at` | DATETIME(6) |
| `revoked_at` | DATETIME(6) NULL |

有效授权唯一约束：同一作者 + 可注册域只能有一条未撤销记录。

### 10.4 `registration_tasks` 新增

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `entry_source` | VARCHAR(32) | 任务创建时的入口来源 |
| `trust_domain_set` | JSON | 创建时快照 |
| `channel_mode` | VARCHAR(32) | `ADAPTER` / `GENERIC_AI` |
| `mailbox_authorization_id` | CHAR(36) NULL | 邮箱授权引用 |
| `terms_authorization_id` | CHAR(36) NULL | 条款授权引用 |
| `channel_plan` | JSON | HTTP 预检结果、通道选择原因 |

### 10.5 审计事件

`operation_logs` 白名单新增：

- `REGISTRATION_TRUST_EXPANSION`
- `REGISTRATION_ROBOTS_DECISION`
- `REGISTRATION_MAILBOX_READ`（Message-ID 哈希、发件域、提取类型）
- `REGISTRATION_AI_ACTION`（动作类型、字段键、目标标签）
- `REGISTRATION_TERMS_AUTHORIZED` / `REGISTRATION_MAILBOX_AUTHORIZED`

审计不记录值、Cookie、验证码、完整链接或邮件正文。

## 11. API 与前端

### 11.1 API

- `GET /api/v1/registration/publishers` 与期刊目录：返回所有可用出版社/期刊，并标注 `registration_support_status` 与是否具备通用自动化入口；不再只返回 V0.1 白名单。
- `POST /api/v1/registration/tasks`
  - 保持必填：`author_id`、`publisher_id`、`journal_id`、`authorization_id`、`registration_email_id`。
  - 新增可选：`entry_url`、`entry_source`、`mailbox_authorization_id`、`terms_authorization_id`。
  - 未提供 `entry_url` 时优先使用模块 2 已发现入口；都没有则拒绝创建。
- 新增：
  - `GET/POST /api/v1/registration/mailbox-authorizations`
  - `DELETE /api/v1/registration/mailbox-authorizations/{id}`
  - `GET/POST /api/v1/registration/terms-authorizations`
  - `DELETE /api/v1/registration/terms-authorizations/{id}`
- `POST /api/v1/registration/tasks/{task_id}/resume`：允许在因缺邮箱/条款授权接管后补齐再恢复。
- 任务响应增加：`entry_source`、`channel_mode`、`trust_domain_set`、邮箱验证状态、当前接管原因。
- 权限沿用 `account:register`、`email:verification:read`、`credential:use`；管理员/操作员代办仍要求作者授权。
- 所有新增路由要求登录会话；写操作要求 CSRF；OpenAPI 契约确定性更新。

### 11.2 前端

- 创建任务：无已核验入口时允许填写注册 URL，展示派生出的受信域和风险提示；选择邮箱授权；条款未授权时提前提示。
- 任务详情：展示通道决策、步骤时间线、邮箱验证状态、受信域、接管原因。
- 接管弹窗：CAPTCHA/MFA 提示“在打开的 Chrome 中完成验证”；缺授权提供补齐入口；受信域扩展请求展示目标域并要求确认。
- 邮箱授权表单：IMAP/Graph 字段、测试连接、撤销；密码只提交一次，不显示明文。
- 条款授权：明确展示平台域和授权含义。

## 12. 安全与审计

- URL：HTTPS、标准端口、公网 IP、无凭据、DNS 固定、逐跳重定向校验、内容类型/大小/超时限制。
- 浏览器：独立上下文、受信域 route guard、无个人 profile、无扩展。
- 秘密：密码、Token、Cookie、邮箱正文、验证码不写入数据库、日志、证据、前端响应。
- 邮箱：最小读取、按 Message-ID 去重、只存哈希和提取类型。
- 代理：仅支持部署方显式配置的单一出站代理 `REGISTRATION_PROXY_URL`；不提供代理池或 IP 轮换。
- 频率：按作者和可注册域限速；不做批量并发注册。
- 多租户：任务、邮箱授权、条款授权均按作者授权边界查询；管理员/操作员代办不混淆授权所属用户与操作人。
- 审计：追加式 `operation_logs`，只写白名单摘要。

## 13. 错误处理与恢复

### 13.1 可重试

- 传输异常、5xx、租约丢失、临时浏览器错误、页面加载超时。
- 指数退避 + 有界抖动；耗尽后进入 `NEEDS_MANUAL_REVIEW`。

### 13.2 不可重试

- 域名不受信、robots 禁止、资料缺失、CAPTCHA/MFA、条款未授权、邮箱歧义、受信域扩展未批准。
- 已发生外部提交动作后结果未知：进入 `SUBMISSION_UNKNOWN`，先人工核对平台状态，不自动重放。

### 13.3 人工接管

- 保留浏览器、检查点、handoff ID；恢复复用原任务和幂等键。
- 接管原因码：`HANDOFF_CAPTCHA`、`HANDOFF_MFA`、`HANDOFF_ROBOTS`、`HANDOFF_DATA_INCOMPLETE`、`HANDOFF_FORM_CHANGED`、`HANDOFF_TERMS_NOT_AUTHORIZED`、`HANDOFF_EMAIL_AMBIGUOUS`、`HANDOFF_TRUST_EXPANSION_REQUIRED`、`HANDOFF_SUBMISSION_UNKNOWN`。

## 14. 测试与验收

### 14.1 自动化测试

- 准入：白名单/通用两条分支、入口来源、受信域派生、robots 拒绝、防重复键。
- 策略：外部域、脚本、任意值、付款/删除/投稿点击、未授权条款勾选全部拒绝。
- 脱敏：observation、日志、审计、错误响应不含密码/邮箱/姓名/手机/ORCID。
- 注入：页面文本含恶意指令时动作仍被策略拒绝。
- 集成：本地多步站点、iframe、跨域认证跳转、验证码/链接邮箱。
- 回归：现有注册测试套件 + `scripts/verify.sh` 全量门禁。

### 14.2 真实平台验收

- 只读探针：2–3 个公开注册页，记录状态码、重定向、JS/挑战信号；不创建账号。
- 受控端到端：1 个平台、1 个测试账号、用户显式授权；没有测试账号就不把该项写成通过。
- 邮箱验证：受控测试邮箱，记录匹配与提取结果，不保存正文。
- 结果按三组统计覆盖率，不用单次成功代表整体。

### 14.3 固定测试环境

- 后端测试要求 `ENVIRONMENT=test`、回环 `TEST_DATABASE_URL`、固定测试库名；禁止指向开发库。
- 浏览器测试使用 Playwright `route.fulfill` 和本地站点，默认不访问公网。
- 邮件测试使用 fake provider，不连接真实邮箱。

## 15. 分期与开关

| 阶段 | 内容 | 门禁 |
| --- | --- | --- |
| 0 | 基线统计、只读探针、指标埋点 | 不改变注册行为 |
| 1 | 浏览器硬化、observation/action 契约、通用准入 | 本地假站点 + 现有测试全绿 |
| 2 | 通用 AI 执行器、1–2 个确定性适配器 | 假站点多步端到端 |
| 3 | 邮箱验证（IMAP/Graph） | 受控邮箱端到端 |
| 4 | 真实平台验收、覆盖率扩展 | 显式测试账号/授权 |

开关：

- `REGISTRATION_GENERIC_AI_ENABLED`（默认 `false`）：关闭时拒绝创建 `GENERIC_AI` 任务，严格适配器路径不受影响。
- `REGISTRATION_MAILBOX_ENABLED`（默认 `false`）：关闭时邮箱授权仍可保存，但自动读取不启用，任务走人工确认。
- `REGISTRATION_RESPECT_ROBOTS`（固定 `true`）：设置为 `false` 时任务拒绝执行，不提供跳过 robots 的路径。
- `REGISTRATION_TRUST_EXPANSION_REQUIRES_APPROVAL`（默认 `true`）：新可注册域必须人工批准后才能加入受信域。

现有 `AI_REGISTRATION_ENABLED` 继续控制白名单内“缺适配器时 AI 接续”；`REGISTRATION_GENERIC_AI_ENABLED` 控制白名单外通用通道，两者独立，避免一个开关同时改变两条路径的行为。

每阶段可独立回滚；迁移不删除既有数据。

## 16. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 目标站页面频繁变化 | 适配器 + AI 兜底 + 检查点 + 人工接管 |
| 跨域认证流程复杂 | 受信域显式审批、同会话执行、失败转人工 |
| 模型误操作 | 本地动作策略、字段键枚举、提交保护、步数/时间上限 |
| 邮箱服务商差异 | IMAP/Graph 双实现、fake provider 测试、超时转人工 |
| 隐私泄漏 | 最小读取、脱敏、不存正文、审计哈希 |
| 被误判为自动化 | 真实 Chrome 环境一致性、拟人节流；不实现挑战绕过 |
| 法律/平台条款风险 | 作者条款授权、robots 固定遵守、不批量注册、不绕过访问控制 |

## 17. 结论

本设计把“所有期刊都能自动过”落实为可度量的覆盖率和自动化完成率：用通用准入扩大入口范围，用真实浏览器环境和受约束 AI 执行器提高正常流程成功率，用邮箱验证补齐最后一环，用受信域、审计和人工接管守住安全边界。CAPTCHA/MFA/访问控制绕过、robots 绕过、代理池/批量注册不在范围内。
