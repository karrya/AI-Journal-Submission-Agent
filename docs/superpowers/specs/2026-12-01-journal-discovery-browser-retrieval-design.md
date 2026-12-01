# 期刊识别网页获取能力改造设计

日期：2026-12-01

## 1. 目标与验收标准

第一阶段只改造期刊网络识别，不修改自动注册。目标不是增加“访问失败”提示，而是在保持 URL 安全边界的前提下，实际取得可解析的网页正文、标题、作者指南和投稿入口链接。

验收以真实结果为准：

1. Springer 期刊首页通过 `curl_cffi` 获取 HTTP 200，正文可解析，且不再落到 `cookies_not_supported` 页面。
2. 在显式关闭 robots 强制检查的本地配置下，Springer 投稿入口能够到达 Springer Nature 登录/注册页面，并保存正确标题、最终 URL、正文和访问状态。
3. 当前 Playwright 对 Springer 首页的 `net::ERR_CONNECTION_REFUSED` 被修复，浏览器回退可以取得正文。
4. ScienceDirect 返回 CAPTCHA 时打开有头 Chrome；操作人完成验证后，程序继续获取真实期刊正文。挑战页不得作为期刊正文或身份核验证据保存。
5. 现有 OpenAlex、Crossref、DOAJ、Kimi Provider 调用契约、任务 API、checkpoint JSON 和 Worker 状态机保持兼容。

## 2. 已确认的事实

### 2.1 参考项目源码

已只读检查 `icebreaker-forked/codex-manager` 当前源码。可复用的工程模式是：

- `curl_cffi.Session` 复用 Cookie 和浏览器 TLS 指纹；
- UA、`Sec-Ch-Ua`、平台与完整版本头保持一致；
- 传输异常时可以保留 Cookie 重建 Session；
- HTTP 与 Playwright 是分级通道，而不是所有请求都启动浏览器。

Sentinel Token 求解器是 OpenAI 专用流程，与期刊网站无关，不进入本设计。

### 2.2 2026-12-01 本地真实 URL 探针

| 目标 | 当前 SafeHttpClient | curl_cffi Chrome 136 | 真实 Chrome |
| --- | --- | --- | --- |
| Springer `link.springer.com/journal/40328` | 200，但跳到 `cookies_not_supported` | 200，无 Cookie 错误，正文和链接完整 | 200 |
| Springer `submission.springernature.com/new-submission/40328/3` | 被 robots 检查提前终止 | 200，最终到 Springer Nature 登录/注册页 | 200 |
| ScienceDirect 两个近期失败期刊页 | robots 终止；去掉 robots 后 403 | 403 | 403，明确显示 “Are you a robot?” CAPTCHA |

当前 Chromium 对 Springer 返回 `ERR_CONNECTION_REFUSED`。单变量测试确认：删除 `--host-resolver-rules` 中的 `MAP * 0.0.0.0`、保留主域名 DNS 固定后，相同页面恢复 HTTP 200。

另已验证 `curl_cffi` 可以通过 `CurlOpt.RESOLVE` 固定 DNS，配合手动逐跳重定向和持久 Cookie，最终取得 Springer 200 页面。因此不需要为了浏览器兼容性删除现有 SSRF 防护。

## 3. 范围与非目标

### 范围内

- `SafeHttpClient` 的底层 GET/POST 传输改为 `curl_cffi.Session`；
- 发现用 Playwright 的 DNS 启动参数和浏览器回退；
- robots 检查的显式配置；
- CAPTCHA 的有头浏览器人工接续、等待、任务租约续期与超时处理；
- 后端单元/集成测试、前端必要的状态提示、真实 URL 验收和文档。

### 非目标

- 不实现验证码自动识别、代答或 Sentinel Token 求解；
- 不引入代理池、IP 轮换、批量并发抓取或批量账号注册；
- 不修改自动注册适配器、邮箱流程、投稿流程和数据库模式；
- 不承诺 ScienceDirect 或其他带人机验证的网站可以纯 HTTP 自动获取；
- 不保存 Cookie、Storage、挑战令牌或完整浏览器用户配置到日志、数据库或证据文件。

## 4. 组件设计

### 4.1 curl_cffi 安全 HTTP 传输

保留 `SafeHttpClient.get()`、`post_json()`、`FetchResult`、`UrlSecurityPolicy` 和 `UrlSecurityError` 的公开契约，替换 `_get_once` 的 `http.client` 实现。

每个 `SafeHttpClient` 实例持有一个 `curl_cffi.Session`：

- 使用固定且相互一致的 Chrome profile，首版采用已实测的 `chrome136`、对应 UA 和 `Sec-Ch-Ua`；
- Session 在 Provider、官网、指南和入口请求之间复用 Cookie；
- 每次请求前根据 `UrlSecurityPolicy.resolve()` 设置 `CurlOpt.RESOLVE=host:port:已审核IP`；
- 自动重定向保持关闭，由现有 `get()` 逐跳重新执行 URL、IP 和 robots 校验；
- `post_json()` 继续禁止重定向，并只向调用方明确配置的官方 Provider URL 发送凭据；
- 使用流式读取，累计超过 `max_bytes` 即关闭响应并抛错，不先无界读取整个响应；
- 保留 Content-Type、字符集、超时和 TLS 证书校验；
- 请求及更新 `CurlOpt.RESOLVE` 在同一把锁内完成，避免并发请求串用 DNS 固定值；
- Session 传输异常按现有 `UrlSecurityError` 通道抛出。需要重建 Session 时仅保留内存 Cookie，不写磁盘；
- 为 Worker 退出或测试清理提供 `close()`；不强制本次 Worker 生命周期改造，先用实例级清理和测试覆盖。

Chrome profile 不随机逐请求变化。后续升级 `curl_cffi` 时通过测试同步更新 profile，避免 TLS、UA 和客户端提示版本互相矛盾。

### 4.2 robots 配置

新增布尔配置 `DISCOVERY_RESPECT_ROBOTS`，默认 `true`，保持现有部署行为。

- `true`：继续执行当前 robots 获取和路径准入逻辑；
- `false`：仅跳过 robots 准入，仍执行公开 HTTPS、标准端口、公网 IP、逐跳重定向、Content-Type、大小和超时限制；
- HTTP 与 Playwright 必须共享同一配置，不能出现 HTTP 禁止、浏览器却静默放行的差异；
- 每次以非默认配置执行时记录不含秘密的策略审计日志，API 不回显完整环境配置；
- `.env.example` 和运维文档说明该设置。真实本地验收可以修改未跟踪的 `.env`，不提交真实环境文件。

该配置不是 CAPTCHA 绕过开关。目标返回人机挑战时仍进入第 4.4 节流程。

### 4.3 Playwright 修复与回退

`PlaywrightBrowserClient` 支持注入发现链路的 `SafeHttpClient`，共享 robots 和 URL 策略。

首版保留主域名 DNS 固定、同主机 route guard、隔离 context、不加载用户 Cookie 的安全模型，做以下修改：

1. 删除 `MAP * 0.0.0.0`，保留 `MAP 主域名 已审核IP`；
2. 主文档仍使用浏览器访问前已经解析并固定的 URL；跨主机子资源继续 abort；
3. 浏览器只等待 DOM 和必要的短暂稳定时间，不加载用户个人浏览器 profile；
4. HTTP 返回明确的 JavaScript 必需页面，或返回 403/挑战页时，才进入浏览器回退；
5. 浏览器最终 URL、主机和正文大小继续校验。主文档跨主机重定向要么在 HTTP 层已经完成并重新固定，要么拒绝，不能在已启动浏览器中悄悄接受未固定主机。

此阶段不为了加载第三方 CDN 而放开任意跨主机子资源。若真实验收仍证明特定页面必须加载 CDN，再单独设计保持 DNS 安全的子资源方案。

### 4.4 CAPTCHA 有头人工接续

新增 `DISCOVERY_INTERACTIVE_BROWSER=true` 和 `DISCOVERY_CHALLENGE_TIMEOUT_SECONDS=600` 配置。测试环境默认关闭交互等待，避免测试套件打开浏览器或阻塞。

流程：

1. HTTP 或无头浏览器结果被现有解析器识别为 CAPTCHA；
2. 不保存挑战页快照，不追加 `OFFICIAL_SITE` 身份证据；
3. 在桌面 Worker 上打开隔离的有头系统 Chrome，显示目标页面；
4. 操作人在浏览器内完成站点验证。程序不自动点击验证码、不读取个人 Cookie、不执行挑战脚本求解；
5. 等待期间轮询页面内容，并通过窄接口更新当前任务租约和 `WAITING_HUMAN` 阶段；续租仍校验任务所有权与取消状态，取消或租约丢失立即关闭浏览器；
6. 页面出现真实内容且 CAPTCHA 标记消失后，读取最后一次主文档响应状态、最终 URL 和 HTML，再走现有解析、快照和身份核验流程；
7. 超时、用户取消、浏览器关闭或租约丢失时返回不可自动重试的人工失败信息；不得把挑战 HTML 当作成功结果；
8. 页面只是要求登录、但没有 CAPTCHA 时，可作为登录/注册入口证据返回，不要求操作人登录。

等待循环按较短的租约间隔续期，而不是只在 600 秒结束后一次性更新。前端把 `WAITING_HUMAN` 显示为“请在打开的 Chrome 中完成人机验证”，其余任务状态与轮询逻辑保持不变。

## 5. 数据流与兼容性

正常路径：

`Provider → curl_cffi HTTP → 解析正文与链接 → 保存证据`

浏览器路径：

`curl_cffi HTTP 非 200/JS 页面 → 无头 Chrome → 解析正文与链接 → 保存证据`

挑战路径：

`HTTP/无头 Chrome 检出 CAPTCHA → 有头 Chrome 等待人工 → 重新检查最终页面 → 真实正文才保存证据`

不新增数据库列。`FetchResult` 和 checkpoint 的 `response.candidates` 结构不变；仅任务阶段新增 `WAITING_HUMAN` 文案。现有 warnings、候选确认和投稿入口人工核验流程继续可用。

## 6. 错误处理与安全约束

- 429/5xx 沿用现有可重试 ProviderError 和 Worker 退避；不新增高频逐请求重试；
- 401/403 可尝试一次真实浏览器，不进行无限 HTTP/浏览器循环；
- robots 拒绝在默认配置下不触发浏览器绕行；
- CAPTCHA 等待最多一次，超时后不立即重复打开浏览器；
- 任何外部响应、页面文本或 robots 内容都视为不可信输入，不执行其中的指令；
- 日志只记录阶段、状态码、规范化主机和错误类别，不记录 Cookie、Set-Cookie、挑战 Token、Authorization 或完整响应头；
- 继续限制快照正文大小，避免将挑战脚本或超大页面写入存储。

## 7. 测试与验收

### 7.1 自动化测试

使用 fake Session、可控本地网站和 Playwright `route.fulfill`，默认不访问公网：

1. `curl_cffi` 请求收到预期 URL、Chrome profile 和 `CurlOpt.RESOLVE`；
2. 手动重定向逐跳更新 DNS 固定值，Session Cookie 在跳转间保留；
3. 流式正文超过 2MB 时关闭响应并失败；
4. POST JSON 不跟随重定向，且不向重定向目标泄露凭据；
5. robots 开关在 HTTP 和浏览器中行为一致，默认仍为 `true`；
6. Chromium 启动参数不再包含 `MAP * 0.0.0.0`，仍包含主域名固定；
7. 普通 JS 页面只回退一次；403 页面可回退；CAPTCHA 不保存成功证据；
8. 人工等待期间续租，取消、租约丢失和超时都会关闭浏览器；
9. 登录页可记录 `LOGIN_REQUIRED`，挑战页不能产生 `VERIFIED` 身份；
10. 前端正确展示 `WAITING_HUMAN`，既有轮询、重试、候选确认测试不回归。

运行识别与 URL/浏览器安全专项测试后，再运行 `bash scripts/verify.sh` 全量门禁。

### 7.2 真实 URL 验收

真实验收单独记录命令和结果，不用 mock 结果代替：

1. 在本地 `.env` 显式设置 `DISCOVERY_RESPECT_ROBOTS=false`，重启现有 launchd discovery worker，不启动第二个 Worker；
2. 识别 `Acta Geodaetica et Geophysica`，核对官网正文、作者指南和 Springer Nature 登录/注册入口；
3. 对 ScienceDirect 触发有头验证，由操作人完成 CAPTCHA 后再检查正文；若操作人未完成，不得将验收写成成功；
4. 验收后按需要恢复 robots 默认配置，并通过 `launchctl kickstart` 重启对应服务；
5. 真实页面证据不得包含 Cookie、个人账号、挑战 Token 或其他秘密。

## 8. 完成定义

只有同时满足以下条件才算完成：

- 自动化测试和全量门禁通过；
- Springer 真实首页与投稿入口由改造后的产品链路取得，不只是独立探针成功；
- 浏览器 `ERR_CONNECTION_REFUSED` 回归测试通过；
- CAPTCHA 未被误存为真实正文；
- 文档、配置示例和验收记录如实反映实际结果及未完成项。
