# 注册邮箱自动验证（IMAP）设计

日期：2026-12-02
状态：待评审
父规格：`docs/superpowers/specs/2026-12-01-universal-registration-automation-design.md`

## 1. 目标与范围

让通用 AI 注册在提交后自动完成邮箱验证：AI 保持同一个浏览器会话，系统从用户显式授权的 IMAP 邮箱读取匹配邮件，提取验证链接或验证码，并在同一任务中继续，尽量做到无人值守。

本期只实现 IMAP；Microsoft Graph / Gmail API 预留接口，不在本期实现。

同时修复两个会阻塞通用路径的问题：

1. `RegistrationWorker._validate_prerequisites` 目前只接受白名单/适配器门户，会错误拒绝 `automation_mode=GENERIC_AI` 的任务。
2. 通用平台成功后不一定有 `[data-account-id]`；需要允许“成功页面 + 成功标记”作为 `REGISTERED` 证据。

## 2. 已确认决策

- IMAP 优先，凭据只存 macOS Keychain。
- 邮箱授权按注册邮箱自动匹配任务，不在创建表单里每次选择。
- 邮箱验证与注册执行在同一个 Worker 进程、同一个浏览器会话内完成；轮询期间通过 checkpoint 续租。
- 验证链接必须在受信域内打开；跨可注册域转人工审批。
- 验证码由本地定位并填写，不交给模型。
- 不保存邮件正文、完整链接、验证码；审计只记录 Message-ID 哈希、发件域和提取类型。
- CAPTCHA/MFA 仍人工；本期不做任何自动破解。

## 3. 数据模型与迁移 0014

### 3.1 新表 `registration_mailbox_authorizations`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | CHAR(36) | UUID |
| `author_id` | CHAR(36) | 外键 authors，RESTRICT |
| `provider` | VARCHAR(16) | 本期固定 `IMAP` |
| `mailbox_email` | VARCHAR(254) | 规范化邮箱 |
| `imap_host` | VARCHAR(255) | IMAP 主机 |
| `imap_port` | INT | 默认 993 |
| `use_tls` | BOOLEAN | 默认 true |
| `username` | VARCHAR(255) | IMAP 用户名 |
| `credential_ref` | VARCHAR(255) | Keychain 引用，不存密码 |
| `status` | VARCHAR(16) | `ACTIVE` / `REVOKED` |
| `created_by` | CHAR(36) | 外键 users |
| `created_at` / `updated_at` | DATETIME(6) | |
| `last_used_at` | DATETIME(6) NULL | |

唯一约束：`(author_id, mailbox_email, provider)`。同一邮箱只保留一条授权；撤销后更新状态，不新增重复行。

### 3.2 `registration_tasks` 新增

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `mailbox_authorization_id` | CHAR(36) NULL | 外键 `registration_mailbox_authorizations`，创建任务时自动匹配 |
| `email_message_hash` | CHAR(64) NULL | 已消费邮件的 Message-ID 哈希，防重复处理 |

迁移 0014 只做新增列/表，不改既有数据；`downgrade` 对称删除。

## 4. API

- `GET /api/v1/registration/mailbox-authorizations?author_id=...`
  - 返回安全元数据：id、author_id、provider、脱敏邮箱、host、port、use_tls、status、last_used_at。
  - 不返回密码、`credential_ref`、完整邮箱。
- `POST /api/v1/registration/mailbox-authorizations`
  - 请求：`author_id`、`mailbox_email`、`imap_host`、`imap_port`、`use_tls`、`username`、`password`。
  - 校验邮箱属于该作者的 `purpose=registration` 邮箱；规范化后匹配。
  - 使用 IMAP 做一次连接测试；成功后才写 Keychain 和数据库。
  - 密码只进 Keychain，引用写入 `credential_ref`。
  - 权限：`email:verification:read` + `credential:use`，并要求作者有效授权；写操作要求 CSRF。
- `DELETE /api/v1/registration/mailbox-authorizations/{id}`
  - 置 `REVOKED`，删除 Keychain 密码；保留审计。
- 任务创建：
  - 不新增请求字段。
  - 创建任务时按 `author_id` + 注册邮箱快照查找 `ACTIVE` 授权；找到则写入 `mailbox_authorization_id`，否则为 NULL。
  - 任务响应增加 `mailbox_authorized: bool`，不暴露授权 ID 以外的凭据信息。
- 所有响应和审计不包含密码、`credential_ref`、邮件正文、验证码或完整链接。

## 5. IMAP 服务

### 5.1 客户端

- 使用标准库 `imaplib.IMAP4_SSL` + `email`，不新增第三方依赖。
- `select("INBOX", readonly=True)`，不把邮件标记为已读。
- 搜索当前任务开始时间之后的邮件，最多扫描 50 封。
- 连接、读取、解析均有超时；失败返回不可重试的配置错误，不吞掉。

### 5.2 匹配

邮件必须同时满足：

1. `To` 包含任务冻结的注册邮箱（大小写不敏感，规范化）。
2. `From` 的域名属于入口可注册域，或显式配置的发件域白名单。
3. 接收时间晚于任务 `started_at` 减 5 分钟。
4. 主题或正文包含验证关键词（verify、confirm、activate、registration、验证、激活）。
5. Message-ID 哈希不等于任务已记录的 `email_message_hash`。

`From` 显示名称不能作为可信依据；只使用真实地址域名。

### 5.3 提取

- 链接：收集正文/HTML 中的 HTTPS URL，必须通过 URL 安全策略且主机在受信域内；优先路径含 verify/confirm/activate/registration 的链接。
- 验证码：关键词附近匹配 4–8 位数字，必须唯一。
- 多个候选、短链接、无法确定最终域名：返回歧义，转人工，不猜测。

### 5.4 隐私

- 只读取匹配所需的邮件头、必要正文和提取结果。
- 不保存正文、附件、完整链接、验证码。
- 审计只记录 Message-ID 哈希、发件域、提取类型、时间和结果。
- 日志/API 不返回邮件内容。

## 6. 执行集成

### 6.1 触发

在 `AIRegistrationAdapter` 中，只有同时满足以下条件才触发邮箱验证：

- 已发生提交动作（`submitted=True`）；
- 当前观察的 `signals.email_verification` 为真，或页面出现“请查收邮件/验证邮箱”提示；
- 任务有有效 `mailbox_authorization_id`。

无授权时直接返回 `HANDOFF_EMAIL_NOT_AUTHORIZED`，不调用模型继续点击重发。

### 6.2 轮询与续租

- `current_step=VERIFYING_EMAIL` 写入检查点。
- 每 30 秒调用一次 checkpoint 回调续租；轮询间隔 5 秒，总超时默认 180 秒（可配置）。
- 取消、租约丢失、授权撤销：立即停止轮询，关闭浏览器，按现有 Worker 语义处理。

### 6.3 链接

- 在同一个浏览器上下文打开验证链接。
- 链接主机必须已受信；跨可注册域返回 `HANDOFF_TRUST_EXPANSION_REQUIRED`，不自动扩展。
- 打开后不立即判定成功；由 AI 继续观察页面，直到出现成功标记或需要人工。

### 6.4 验证码

- 本地在结构化观察中查找 label/placeholder 含 code/verification/otp/验证码 的输入框。
- 通过浏览器本地填入验证码，不把验证码发送给模型。
- 找不到唯一输入框时转人工，不盲填。

### 6.5 结果

- `VERIFIED`：继续 AI 循环。
- `EMAIL_TIMEOUT`：`HANDOFF_EMAIL_TIMEOUT`，保留浏览器，`last_external_action=SUBMITTING` 防重放。
- `EMAIL_AMBIGUOUS`：`HANDOFF_EMAIL_AMBIGUOUS`，同上。
- `EMAIL_NOT_AUTHORIZED`：`HANDOFF_EMAIL_NOT_AUTHORIZED`。
- 跨域：`HANDOFF_TRUST_EXPANSION_REQUIRED`。

## 7. 通用平台成功证据

`browser.registration_account_id()` 依赖 `[data-account-id]`，通用平台通常没有。新增本地 `registration_evidence(success_marker)`：

1. 优先返回 `[data-account-id]`。
2. 否则，若成功标记在提交后的页面可见，且提交前不可见，返回
   `success-page:<sha256(sanitized_url + "|" + success_marker)>`。
3. 否则返回 None，转 `HANDOFF_SUBMISSION_UNKNOWN`。

AI 适配器的 `finish` 使用该证据；不把页面正文或链接写入证据。

## 8. Worker 修复

`RegistrationWorker._validate_prerequisites` 和 `_revalidate_claimed` 复用同一分支：

- `portal.access_status == "MANUAL_REVIEW"`：保持现有 `require_manual_registration_target`。
- `portal.automation_mode == "GENERIC_AI"`：调用 `require_generic_registration_target`。
- 其他：保持现有 `require_supported_registration_target`。

不改变严格适配器路径。

## 9. 前端

- 创建表单增加可选“注册入口 URL”：
  - 仅 HTTPS，拒绝 query/fragment；
  - 非空时发送 `entry_url` + `entry_source=USER_PROVIDED`，不发送 `platform_code`；
  - 纳入幂等签名。
- “注册邮箱”旁增加“配置自动验证”按钮，弹窗：
  - 选择该作者的注册邮箱；
  - IMAP host、port、TLS、用户名、应用专用密码；
  - 保存前测试连接；成功显示“已授权自动验证”；
  - 可撤销。
- 任务详情增加只读展示：执行通道、受信域、是否已授权邮箱、当前邮箱验证状态。
- 所有表单不显示、不导出密码或完整邮箱。

## 10. 配置与运维

- `REGISTRATION_GENERIC_AI_ENABLED`（默认 false）
- `REGISTRATION_MAILBOX_ENABLED`（默认 false）
- `REGISTRATION_EMAIL_POLL_SECONDS`（默认 5）
- `REGISTRATION_EMAIL_TIMEOUT_SECONDS`（默认 180）
- `REGISTRATION_IMAP_TIMEOUT_SECONDS`（默认 15）

启用后通过 launchd `kickstart` 重启 backend 和 registration worker；不启动第二个 uvicorn。

## 11. 测试与验收

- 迁移 0014：新表/列存在，`alembic check` 无待执行操作，downgrade 对称。
- API：授权创建/撤销、邮箱归属校验、IMAP 连接失败、响应不含密码/`credential_ref`。
- IMAP 匹配：To/From/时间/关键词/Message-ID 去重；歧义与超时。
- 链接安全：受信域通过、跨域拒绝、非 HTTPS 拒绝。
- 验证码：唯一匹配填入；多候选转人工。
- 执行：轮询期间续租、取消/租约丢失关闭浏览器、成功后继续、超时保留浏览器且 `last_external_action=SUBMITTING`。
- Worker：通用门户通过 `_validate_prerequisites`，严格路径不回归。
- 证据：`data-account-id` 优先；成功页面标记生成哈希证据；提交前已存在的标记不算成功。
- 前端：入口 URL payload、IMAP 授权弹窗、类型与既有测试不回归。
- 全量 `scripts/verify.sh` 通过。

## 12. 非目标

- Microsoft Graph / Gmail API OAuth（本期只留接口）。
- CAPTCHA、MFA、Turnstile、Sentinel 自动求解或绕过。
- 代理池、IP 轮换、批量注册。
- 保存邮件正文、附件或完整验证链接。
- 自动同意条款（仍由作者显式授权）。

## 13. 完成定义

- 自动化测试与全量门禁通过；
- 本地 IMAP 测试邮箱上完成“注册 → 收信 → 提取 → 同会话验证”端到端；
- Worker 不再错误拒绝通用门户；
- 通用平台成功页面可作为 `REGISTERED` 证据；
- 文档、配置示例、前端提示与实现一致。
