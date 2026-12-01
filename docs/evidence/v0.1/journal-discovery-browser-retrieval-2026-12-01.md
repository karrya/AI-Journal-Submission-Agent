# 期刊识别浏览器抓取验收记录

日期：2026-12-01

## 自动化验证

- 期刊发现专项：60 项测试通过，覆盖 DNS 固定、禁用环境代理、手动重定向、Session 复用、流式大小限制、robots 开关、403 无头优先回退、Cloudflare 挑战识别、CAPTCHA 零证据、人工等待续租、取消和租约丢失。
- `bash scripts/verify.sh`：退出码 0；Ruff、mypy、后端测试、前端 32 个测试文件共 235 项测试及生产构建全部通过。
- 真实 `PlaywrightBrowserClient` 无头 Chrome 请求 Springer `link.springer.com/journal/40328`：HTTP 200，标题为 `Home | Acta Geodaetica et Geophysica | Springer Nature Link`，提取 109 个链接，无 `ERR_CONNECTION_REFUSED`，未进入 Cookie 错误页。

## ScienceDirect 真实任务

- 任务 ID：`7ce344ff-891c-45c7-bf42-61d5db98d83a`。
- 输入：`Accident Analysis and Prevention`，ISSN `0001-4575`，官网 `https://www.sciencedirect.com/journal/accident-analysis-and-prevention`。
- 任务状态：`SUCCEEDED`；最终一轮未出现 robots 报错，最终三个新快照均为 HTTP 200 真实页面，未检测到 CAPTCHA、Cloudflare 错误或其他人机挑战文本。
- 最终一轮通过产品 Worker 链路取得期刊首页、作者指南、Elsevier 投稿入口 `https://submit.elsevier.com/AAAP`，作者指南标题包含 ISSN `0001-4575`。
- 中间探针曾遇到 403 CAPTCHA、Cloudflare 错误页和一次间歇性无头浏览器异常。独立审查随后补上 `trust_env=False`、首次回退强制无头、人工接续续租，以及 `CLOUDFLARE_ERROR_` 挑战识别；最终一轮三个页面均为 200。早期 403 挑战快照作为历史数据保留，未擅自删除；最终一轮没有新增挑战快照。
- 未完成自动建档：同 ISSN 的既有期刊使用 `and`，官方页面使用 `&`，现有身份冲突保护返回 `CONFLICT`。本次未自动覆盖或人工确认该冲突；它不属于 robots/反爬失败。

## Springer 真实任务

- 任务 ID：`8659098f-bf70-4a70-8648-8caa36840d32`。
- 输入：`Acta Geodaetica et Geophysica`，官网 `https://link.springer.com/journal/40328`。
- 任务状态：`SUCCEEDED`；期刊建档为 `VERIFIED`，期刊 ID `34d9a080-8c34-4efe-a314-f46682c88f02`。
- 官网和 Submission Guidelines 均为 HTTP 200，未进入 `cookies_not_supported` 页面。
- 投稿入口经真实逐跳重定向到达 Springer Nature 账号登录/注册页，HTTP 200，页面标题为 `Springer Nature account - log in or register`。
- 降级警告：OpenAlex 返回 HTTP 429；Kimi Coding 返回一次无效 JSON。这些警告未被隐藏，也未阻止官网独立核验。

## 配置与未覆盖项

- 本地未跟踪 `.env` 保留 `DISCOVERY_RESPECT_ROBOTS=false`、`DISCOVERY_INTERACTIVE_BROWSER=true`、`DISCOVERY_CHALLENGE_TIMEOUT_SECONDS=600`，避免恢复默认后立即重现 ScienceDirect robots 拒绝。
- 仅通过 `launchctl kickstart -k` 重启既有 `com.academic-submission-agent.worker`；未启动第二个后端或 Worker。验收后 Worker 正常，端口 8000 仍只有一个后端监听进程。
- ScienceDirect 中间探针实际出现过 CAPTCHA/Cloudflare 页面，但最终运行未进入有头人工等待，因此不宣称完成过真实人工验证。有头等待、续租、超时、取消和租约丢失由自动化测试覆盖。
