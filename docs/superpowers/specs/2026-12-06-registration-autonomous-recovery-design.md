# 注册表单自动化与无弹窗人工验证设计

日期：2026-12-06
状态：待书面评审
父规格：
- `docs/superpowers/specs/2026-12-01-universal-registration-automation-design.md`
- `docs/superpowers/specs/2026-12-02-registration-email-verification-design.md`

## 1. 目标

在现有“确定性适配器优先、受约束 Kimi AI 兜底、可见 Chrome、IMAP 邮箱验证”架构上，开发第一版高自动完成率注册流程：

1. 普通注册表单尽量自动填写、选择和提交，页面标签或结构变化时由 AI 接续。
2. 邮件 OTP、分段验证码和验证链接自动处理。
3. 图片验证、滑块、CAPTCHA、登录或 MFA 出现时，直接把当前浏览器页面切到前台等待用户操作，不弹“请人工处理”窗口。
4. 验证挑战消失后自动继续，不要求用户再点击“继续执行”。
5. 提交后恢复只能进行安全的验证与结果核查，不能重复注册。
6. 修复提交后恢复停在 `PENDING`、结果未知和重试耗尽无法正常核查的现有断点。

本设计不承诺任意网站、任意表单都能自动完成。无法唯一识别字段、浏览器现场丢失或提交结果无法确认时，仍进入受控人工核查。

## 2. 已确认决策与边界

- 保留现有浏览器通道，不引入 `codex-manager` 的 OpenAI 专用 HTTP 注册、Sentinel、代理或指纹规避逻辑。
- 参考 `codex-manager` 的分阶段状态记录、邮件轮询、Message-ID/旧验证码去重、分段 OTP 和有限局部重试。
- 普通表单自动执行；模型只返回白名单动作，秘密值仍由本地注入。
- CAPTCHA、图片验证、滑块、登录和 MFA 不由 AI 求解，不自动点击挑战控件。
- 挑战等待采用无弹窗模式：浏览器直接置前，后台轮询，挑战消失后自动继续。
- 邮箱 OTP 和验证链接仍自动完成，不因“登录/MFA 可人工介入”而关闭已有邮箱自动化。
- 不自动扩展受信域，不绕过 robots，不在缺少明确授权时自动同意条款。
- 第一版不持久化 Cookie 或个人浏览器 profile。Worker 重启后不恢复原浏览器现场，也不重新提交注册。
- 第一版继续使用 IMAP，不新增 Graph、Gmail、临时邮箱或邮箱池。

## 3. 总体流程

```text
任务创建与授权预检
  → 打开官方注册入口
  → 确定性表单填写
  → 页面变化时由受约束 AI 接续
  → 提交注册
  → 观察页面
       ├─ 普通后续表单（最终注册提交前）：继续自动填写
       ├─ 邮箱验证：自动收信、打开链接或填写 OTP
       ├─ CAPTCHA/图片/滑块/登录/MFA：浏览器置前并无弹窗等待
       │      └─ 挑战消失：自动回到当前流程
       └─ 成功证据：REGISTERED
  → 无法安全确认：NEEDS_MANUAL_REVIEW 或 SUBMISSION_UNKNOWN
```

提交前的页面停滞可以有限恢复；提交后的流程只允许等待、观察、邮箱验证和最多两次明确的“验证/继续”操作。不得重新打开注册入口重新填写，不得再次点击注册按钮。

## 4. 数据模型与检查点

### 4.1 迁移 0015

`registration_tasks` 新增：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `automation_checkpoint` | JSON NULL | 非敏感自动化检查点；既有任务默认为 NULL |

既有 `current_step`、`last_external_action`、`browser_handoff_id`、`email_message_hash` 和 `external_evidence_ref` 继续作为可查询投影，不删除、不回填秘密数据。

### 4.2 检查点结构

检查点使用 `schema_version=1`，只允许以下内部字段：

- `phase`：`FORM`、`SUBMITTED`、`EMAIL_VERIFIED`、`COMPLETED`。
- `submitted_at`：首次提交前的 UTC ISO 时间，用于邮件新鲜度判断。
- `email_verified`：邮箱验证动作是否已完成；不代表账号注册已成功。
- `processed_message_hashes`：有界 Message-ID 哈希列表。
- `used_code_hashes`：有界 OTP 指纹列表；使用任务 Keychain 秘密作为键的 HMAC-SHA256，不保存 OTP 明文，也不使用可暴力枚举的无盐哈希。
- `pre_submit_recovery_count`：提交前局部恢复次数，最大 2。
- `post_submit_continue_count`：提交后验证/继续点击次数，最大 2。

列表长度和字符串长度必须有上限，超出后保留最新必要项。禁止把密码、邮箱正文、完整验证链接、Cookie、localStorage、截图、DOM 或 OTP 明文写入 JSON。

### 4.3 持久化与加载

- `RegistrationWorker.save_checkpoint` 在同一所有权校验和更新中合并允许列表内的 JSON 字段，同时更新既有投影字段和租约。
- 最终 `REGISTERED`、`NEEDS_MANUAL_REVIEW`、`SUBMISSION_UNKNOWN` 和失败结果也保存相应的非敏感检查点，避免最后一步丢失。
- `RegistrationDataProvider.load` 将 `automation_checkpoint` 与既有投影合成 `RegistrationData.checkpoint`，其类型扩展为允许布尔、列表等非敏感值。
- `AIRegistrationAdapter` 的 `submitted`、`email_verified` 和局部计数从检查点恢复，不再每次运行都重置为初始值。
- 新任务没有检查点时行为与当前一致。

## 5. 组件设计

### 5.1 提交后完成器

新增 `backend/app/automation/registration_completion.py`，提供确定性适配器与 AI 共用的提交后协调逻辑：

1. 恢复 `submitted` 和 `email_verified` 状态。
2. 在每次模型调用或本地动作前检测人工挑战。
3. 页面要求邮箱验证且尚未完成时，调用 `EmailVerificationService`。
4. 验证后继续观察，不直接把邮箱验证当作注册成功。
5. 接受 `[data-account-id]` 或现有“提交后新出现的成功标记”证据。
6. 仅对唯一、明确且非危险的“验证/确认/继续”按钮执行有限点击。
7. 无证据、证据冲突或需要其他动作时返回 `SUBMISSION_UNKNOWN`/`HANDOFF_SUBMISSION_UNKNOWN`，不自动重放注册。

`LabelFormRegistrationAdapter` 提交后也进入该完成器，因此严格适配器路径不再因“需要验证邮箱”直接变成结果未知。

`AIRegistrationAdapter` 复用同一完成器处理邮箱和挑战；对普通后续表单仍可使用现有白名单 AI 动作。提交后的模型动作若超出完成器许可范围，本地策略直接拒绝。

### 5.2 执行器恢复

`RegistrationAutomationExecutor` 保持同一浏览器上下文和 handoff 映射，并补充：

- 从持久化检查点恢复浏览器业务阶段，而不是仅依赖进程内 `browser.stage`。
- 对存在有效 handoff 的已提交任务调用 `resume`，不执行 `open(data.portal_url)`。
- AI 接续严格适配器时保留同一检查点和浏览器。
- 浏览器会话丢失时返回 `HANDOFF_SESSION_EXPIRED`，不得通过重新打开注册页规避。

### 5.3 Worker 安全认领

当前 Worker 同时存在两个阻断：认领条件排除所有 `SUBMITTING` 任务，`execute_claimed` 又直接丢弃带提交标记的任务。两处必须一起修改，并有防重放测试。

只有同时满足以下条件的已提交任务可以重新认领：

- 经现有 `POST .../resume` 显式恢复；
- `task_status=PENDING` 且 `current_step=RESUMING`；
- `browser_handoff_id` 非空；
- `last_external_action=SUBMITTING`；
- 持久化检查点表明其处于可恢复的提交后阶段。

`SUBMISSION_UNKNOWN`、没有 handoff、检查点不完整或浏览器现场已丢失的任务不可自动认领。普通新任务和提交前 handoff 的现有行为不变。认领后 `current_step` 会变为 `CLAIMED`，因此 `execute_claimed` 必须根据 handoff 与持久化检查点重新判定恢复资格，不能只检查认领后的步骤名。

租约过期且带提交标记的任务仍恢复为 `SUBMISSION_UNKNOWN`，不得利用新恢复路径自动重放。

## 6. 无弹窗人工验证等待器

新增内部组件 `RegistrationChallengeWaiter`，由确定性适配器、AI 和提交后完成器共用。

### 6.1 触发与置前

`VisibleRegistrationBrowser` 增加：

- `bring_to_front()`：调用当前 Playwright Page 的 `bring_to_front`。
- 更完整的挑战检测：除正文关键词外，识别常见 CAPTCHA/reCAPTCHA/hCaptcha/Turnstile iframe 或 widget，以及明确的登录/MFA 页面信号。
- 登录信号必须结合页面标题、表单和 URL 判断，不能因注册页存在“Sign in”链接就误判。

命中挑战后：

1. 在调用模型前停止自动动作。
2. 保存 `WAITING_CAPTCHA`、`WAITING_LOGIN` 或 `WAITING_MFA` 检查点。
3. 将当前页面切到前台。
4. 进入轮询等待，不返回触发前端自动弹窗的 handoff。

### 6.2 等待与自动继续

- 默认每 2 秒重新观察一次，配置项为 `REGISTRATION_CHALLENGE_POLL_SECONDS`。
- 每 30 秒通过安全检查点续租；取消、授权失效、租约丢失和浏览器关闭立即终止等待并按现有语义处理。
- 默认等待上限 1800 秒，配置项为 `REGISTRATION_CHALLENGE_TIMEOUT_SECONDS`。
- 挑战消失后恢复到持久化的提交前或提交后阶段，自动继续；AI 总超时时钟扣除人工等待时间。
- 超时后保留浏览器并进入对应 handoff，但前端不自动弹出 CAPTCHA/登录/MFA 人工处理窗口；用户仍可从任务行打开现有恢复入口。
- 等待期间不刷新、不点击、不填写、不调用模型，不重复提交。

## 7. 邮箱 OTP 与链接增强

### 7.1 匹配与候选选择

- 注册邮箱与 `To` 地址规范化后精确匹配，不再使用子串包含。
- 发件域继续受现有受信域约束。
- 以检查点 `submitted_at` 为优先时间锚点；没有提交时间时才兼容使用任务开始时间，并保留 5 分钟时钟偏差。
- 邮件按接收时间倒序处理，优先最新且未消费的邮件。
- 跳过已处理 Message-ID 和已使用 OTP 的 HMAC 指纹。
- 单封匹配邮件无法提取时继续检查其他匹配邮件；只有全部候选仍无法得到唯一安全结果时才返回歧义。

### 7.2 链接提取

- 同时解析纯文本和 HTML 中实际链接。
- 优先路径或链接文本含 verify/confirm/activate/registration/验证/激活语义的 HTTPS 链接。
- 排除 unsubscribe、preference、privacy、terms、logo、tracking 等明显非验证链接。
- 最终 URL 仍须通过受信域和浏览器 URL 安全策略；不得自动批准新域。
- 打开链接后继续观察，不立即判定账号已注册。

### 7.3 普通与分段 OTP

- 本地识别唯一验证码输入框，支持 4–8 位数字。
- 支持共享明确分组标签或 `autocomplete=one-time-code` 的分段输入框，按顺序逐位填写。
- 结构化观察只增加定位所需的非敏感属性，如 `maxlength`、`autocomplete` 和输入模式；不读取或发送输入值。
- OTP 不进入模型 observation、日志、数据库或审计。
- 填写后先等待页面自动提交；若仍需按钮，只点击唯一且明确的“验证/确认/继续”按钮。
- 输入框或按钮不唯一时返回 `EMAIL_AMBIGUOUS`，不盲填、不尝试多个验证码。

### 7.4 轮询与错误

- 将 `REGISTRATION_EMAIL_POLL_SECONDS` 从配置传入实际 `verify` 调用。
- 临时 IMAP 网络错误采用有限退避重试，并继续续租。
- 授权撤销、凭据缺失和明确认证失败立即返回 `EMAIL_NOT_AUTHORIZED` 或 `EMAIL_CONFIG_ERROR`，不做无效重试。
- 只有在浏览器动作成功后才把邮件/验证码标记为已消费；异常恢复时允许安全重读同一验证产物。

## 8. 局部重试与结果保护

- 提交前页面停滞或点击未产生变化时，最多恢复两次；可使用重新观察或有界刷新。
- 一旦发生注册提交，禁止自动刷新，因为浏览器可能重放 POST。
- 提交后只允许等待、只读观察和完成器允许的验证/继续动作。
- AI 连续返回非法动作时最多进行两次纠错；非法动作不执行。仍失败则保留现场并返回明确原因。
- 可重试模型/传输错误沿用 Worker 指数退避；提交标记存在时不适用普通整任务重试。
- 注册成功必须始终有账号 ID、成功页面证据或人工证据；OTP 填写成功、链接打开成功和按钮点击本身都不是充分证据。

## 9. 前端与人工核查

- `WAITING_CAPTCHA`、`WAITING_LOGIN`、`WAITING_MFA` 只显示非模态任务状态，不自动弹人工处理窗口。
- 无弹窗等待由浏览器直接置前完成，前端不额外打开新的注册标签页。
- CAPTCHA/登录/MFA 超时后的 handoff 也不自动弹窗；用户可从任务行主动打开恢复入口。
- 修复 `SUBMISSION_UNKNOWN` 的后端 handoff 查询和前端入口，使现有 `manual-confirm` 能真正使用。
- 修复 `RETRY_LIMIT_MANUAL_REVIEW` 无法打开人工核查的问题。
- 补齐 AI 超时、邮箱未授权/超时/歧义/配置错误、条款和跨域等原因文案。
- 真正结果不明或浏览器现场丢失时仍保留人工证据和恢复界面，不伪造自动成功。

## 10. 配置

新增：

- `REGISTRATION_CHALLENGE_POLL_SECONDS`：默认 2 秒。
- `REGISTRATION_CHALLENGE_TIMEOUT_SECONDS`：默认 1800 秒。

接通既有：

- `REGISTRATION_EMAIL_POLL_SECONDS`：默认 5 秒，实际传给邮箱轮询。

AI、通用注册、邮箱和 robots 开关语义保持不变；不为了演示默认开启外部注册或邮箱读取。

## 11. 测试与验收

### 11.1 后端单元与集成测试

- 迁移 0015 新增 JSON 列，既有任务兼容，upgrade/downgrade 对称。
- 检查点允许列表、长度上限和秘密拒绝；保存、最终写入及重新加载一致。
- 提交后 AI/适配器恢复不会重新打开入口、重填表单或再次点击注册。
- Worker 只认领满足全部条件的显式恢复任务；`SUBMISSION_UNKNOWN`、丢失 handoff 和租约过期任务不会自动重放。
- 普通表单、标签变化、下拉框、iframe 和缺失资料保持现有安全行为。
- CAPTCHA 图片/widget、登录和 MFA 出现时模型调用次数不增加，浏览器置前并进入等待。
- 模拟挑战消失后自动继续；取消、租约丢失、浏览器关闭和超时均有明确结果。
- 邮箱精确收件人、发件域、提交时间窗、最新邮件优先、Message-ID/OTP 去重。
- 普通 OTP、分段 OTP、自动提交、唯一验证按钮、歧义输入和受信链接。
- 临时 IMAP 故障退避、授权撤销、轮询配置接线和续租。
- 本地假站点完成“填表 → 提交 → 人工挑战 → 自动继续 → 邮箱验证 → 注册证据”端到端。

### 11.2 前端测试

- 等待人工挑战时不弹窗、不新开注册页。
- 挑战超时后可从任务行主动打开恢复入口。
- `SUBMISSION_UNKNOWN` 和重试耗尽可打开人工核查并提交证据。
- 新增原因文案和既有创建、取消、删除、授权流程不回归。

### 11.3 验证范围

- 浏览器使用 Playwright 本地假站点或 `route.fulfill`，邮件使用 fake IMAP，不访问真实第三方账号。
- 运行相关后端、前端测试及项目既有验证门禁，并如实记录结果。
- 没有用户提供的目标 URL、受控账号和明确授权前，不执行真实出版社注册，也不宣称真实平台验收通过。

## 12. 非目标

- 自动求解或绕过 CAPTCHA、图片验证、滑块、登录限制、MFA 或平台风控。
- 隐藏自动化指纹、代理池、IP 轮换、打码平台或批量注册。
- 新增 HTTP 注册通道、Graph/Gmail/临时邮箱或邮箱池。
- 自动跨域批准、自动 robots 放行或未授权条款同意。
- 跨 Worker 重启恢复浏览器 Cookie 现场。
- 投稿、稿件上传、支付、订阅、账号删除或密码修改。

## 13. 完成定义

- 普通表单和邮箱验证在本地端到端场景中自动完成。
- 验证/登录挑战直接置前并无弹窗等待，挑战消失后自动继续。
- 提交后恢复和异常路径不会重复注册或永久停在 `PENDING`。
- 结果未知和重试耗尽具有可用的人工核查入口。
- 检查点、日志、审计和 API 不新增秘密泄漏。
- 自动化测试通过；真实平台未执行时明确标注未验收。
