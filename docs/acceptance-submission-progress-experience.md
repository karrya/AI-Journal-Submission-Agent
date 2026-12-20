# 投稿入口与进度体验验收记录

日期：2026-12-20

## 范围与边界

本次覆盖投稿入口按相同规范化 URL 去重与优选、添加目标弹窗刷新期刊、最新任务响应投影、列表中文进度和详情六步状态展示。账号或完成注册只允许在同刊且规范化提交 URL 完全相同的入口间复用；同刊不同 URL 仍拒绝创建目标。

所有浏览器数据均为合成数据。浏览器脚本拦截全部 `/api/v1/**` 请求，未使用真实账号、真实期刊网站或真实凭据。**真实外部投稿未执行。**

本次没有新增数据库迁移，没有修改 Submission Worker 或平台适配器。实施阶段遵循不提交约束；用户后续明确选择本地合并并创建 PR，集成结果见文末记录。

## 自动化测试与合同

### 专项测试

- 后端投稿服务、API、账号准入、准备、确认、核查和 Worker 专项测试：退出码 `0`。
- 前端入口、进度、创建表单、列表、任务详情、状态表单和稿件详情共 7 个测试文件：`87 passed`。
- 新增入口工具测试：`6 passed`；新增进度纯函数测试：`30 passed`。
- 同刊不同 URL 的账号和注册授权测试均先复现 `DID NOT RAISE`，修复后通过。
- 人工 `accepted` 与最终提交 `SUBMISSION_UNKNOWN` 组件测试均先失败，接入共享映射后通过。
- `FINAL_SUBMIT_AUTHORIZED` 映射到“最终提交”，不会倒退到“自动准备”。

### 静态检查与 OpenAPI

- 本需求后端文件 Ruff：`All checks passed!`。
- 全量后端 mypy：`Success: no issues found in 155 source files`。
- `vue-tsc --noEmit`：退出码 `0`。
- `PYTHONPATH=backend .venv/bin/python scripts/export_openapi.py`：退出码 `0`。
- OpenAPI `openapi_spec_validator.validate_spec`：退出码 `0`。
- `SubmissionResponse.latest_task_status/latest_task_step` 均为可空字段，中文标题分别为“最新任务状态”和“最新任务步骤”。
- Newman：72 个请求、162 项断言，失败数均为 `0`。

### 全量后端

直接执行完整 pytest 和覆盖率门禁，退出码 `0`：

- `1785 passed in 308.54s`（审查修复后的最终全量运行）。
- 总体覆盖率 `88.67%`，高于 80% 下限。
- permissions `97.89%`、files `90.48%`、file_validation `93.23%`、storage `96.77%`、services `90.45%`、api `94.29%`，各专项下限均通过。

### 全量前端

- `npm --prefix frontend test`：45 个测试文件、`375 passed`。
- `npm --prefix frontend run test:coverage`：45 个测试文件、`375 passed`。
- 语句覆盖率 82.32%、分支 84.31%、函数 79.57%、行 85.8%。
- `npm --prefix frontend run build`：退出码 `0`，1796 个模块完成转换，Vite 构建成功。

## 独立审查与修复

独立代码审查未发现 Critical 问题，提出 3 个 Important，均已先写失败测试再修复：

1. 初始 `/journals` 请求可能覆盖较新的弹窗刷新。新增延迟初始请求、先完成弹窗刷新再释放旧请求的测试；初始加载现在只有捕获的期刊序列仍有效时才写入选项。
2. `RECONCILED_SUBMITTED` 和 `RECONCILED_NOT_SUBMITTED` 缺少中文映射。纯函数、列表和详情共 6 个测试先失败后通过；已提交核查显示完成，未提交核查作为已解决结果停留在最终提交，不回退到自动准备。
3. 未知步骤和矛盾状态组合被猜测。新增未知步骤、`SUCCEEDED/CLAIMED`、错误确认组合和核查状态冲突等测试；现在进入“状态待核查”，并保留原始步骤码用于诊断。

修复后重新运行全量后端 1785 项、全量前端 375 项测试、覆盖率、类型检查和生产构建，均通过；最终浏览器验收也重新通过。

两个 Minor 延期：前后端对空 query/fragment 分隔符及空显式端口的规范化差异；最新任务投影的逐条查询和完整行读取性能优化。延期项不影响本次已验证的授权边界和常规页面规模，后续可单独统一规则并做批量查询优化。

## 标准一键验证的未解决阻断

执行 `bash scripts/verify.sh` 的实际退出码为 `1`，因此**不能宣称标准一键验证通过**。脚本在首个全量 Ruff 阶段停止，报告上一轮自动注册工作线中的 7 个既有错误：

- `backend/app/automation/registration_browser.py:45-57` 的 7 个 `E402 Module level import not at top of file`。

本需求未修改该文件。为遵守不越界修改其他工作线的约束，本轮没有修复这些错误，而是独立执行并记录了上述 Ruff（本需求文件）、mypy、全量后端、OpenAPI、Newman、全量前端和构建检查。后续仍需由自动注册工作线修复这些 E402，再重新运行标准 `bash scripts/verify.sh`。

## 真实浏览器合成验收

执行：

```bash
node .superpowers/sdd/2026-12-20-submission-progress-experience/browser-submission-progress.mjs
```

最终退出码 `0`，`/tmp/submission-progress-browser/result.json` 状态为 `passed`。Vite 使用独立 `127.0.0.1:5174`，脚本只清理自己启动的进程；未重启或新增 Uvicorn。

验证场景：

1. 列表展示无任务业务状态、自动准备、等待最终确认和投稿结果待核查。
2. 打开添加目标弹窗后出现合成新增期刊；相同 URL 只保留 supported 入口，不同大小写路径及不同查询参数不合并。
3. 六步详情在人工确认阶段显示当前步，桌面步骤条横跨内容宽度。
4. 最终提交未知结果停在“最终提交”，投稿完成未开始，不显示成功。
5. 390×844 移动视口无横向溢出，步骤具有“已完成”“未开始”“投稿结果待核查”等文字，不只依赖颜色。
6. `RECONCILED_SUBMITTED` 显示中文核查结果和完成态。
7. `RECONCILED_NOT_SUBMITTED` 显示中文已解决结果并停留在最终提交，未显示仍在准备或结果未知。
8. 无任务的人工 `accepted` 不渲染自动化六步，明确显示人工登记说明。

浏览器复核曾发现桌面步骤条仅占内容宽度约 31.9%。加入宽度断言后先复现失败，再将 `.workflow-steps` 设置为 `grid-column: 1 / -1`；最终浏览器全部断言通过。首轮原生 `<option>` 的可见性等待改为 `attached`，属于验收脚本选择器修正，不是产品代码变更。

截图已逐张实际查看：

- `/tmp/submission-progress-browser/submission-list-desktop.png`
- `/tmp/submission-progress-browser/submission-create-desktop.png`
- `/tmp/submission-progress-browser/submission-waiting-desktop.png`
- `/tmp/submission-progress-browser/submission-unknown-desktop.png`
- `/tmp/submission-progress-browser/submission-unknown-mobile.png`
- `/tmp/submission-progress-browser/submission-reconciled-desktop.png`
- `/tmp/submission-progress-browser/submission-not-submitted-desktop.png`
- `/tmp/submission-progress-browser/submission-manual-accepted-desktop.png`

浏览器证据只证明真实 Vue 交互和合成状态投影；后端、数据库和合同行为由上述后端测试与 Newman 单独证明。

## 集成记录

- 功能提交：`1a9b339 feat: clarify submission portals and progress`。
- 本地 `main` 已 fast-forward 到该提交，其他工作线的未提交改动未纳入功能提交。
- 合并后主工作区再次验证：后端 `1785 passed in 277.51s`，前端 45 个文件、`375 passed`，生产构建通过。
- PR：[karrya/AI-Journal-Submission-Agent#4](https://github.com/karrya/AI-Journal-Submission-Agent/pull/4)，目标分支 `main`，源分支 `feat/submission-progress-experience`。
- 临时隔离工作树的 Ruff 和 mypy 通过；其全量 pytest 受共享测试库已经处于其他工作线 `0026` 的迁移状态影响，未作为通过证据。未修改共享测试库或测试防护。
