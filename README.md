# AI-Journal-Submission-Agent

本地 V0.1 学术投稿工作区，采用 FastAPI、Vue 3、MySQL 8、服务端会话、作者范围授权、不可变稿件快照、经校验的文件存储、操作审计和加密备份。作者信息集中维护中英文姓名、单位、简介、主注册邮箱和加密的投稿平台注册密码，支持本地 DOC/DOCX 解析与原子保存。稿件工作台支持安全压缩包导入、元数据审核及 DOCX/PDF 生成。系统支持多期刊投稿管理，以及默认关闭的 Editorial Manager 和通用 AI 投稿自动化；真实最终提交始终需要用户现场单独确认，模拟链路通过不代表真实平台验收完成。

## 本地开发

选定的本地安装方案使用 **Homebrew MySQL**，而非 Docker。将 `.env.example` 复制为 `.env`，填写仅供本地使用的值，并在执行迁移和创建管理员之前运行一次 MySQL 初始化。初始化过程会提示输入 MySQL 管理密码，并生成应用、迁移、测试账号及 CSRF（跨站请求伪造）密钥；绝不要求使用默认管理员密码。

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
python3.13 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
.venv/bin/python scripts/bootstrap_mysql.py
```

完成受保护的 `.env` 配置后，使用专用迁移账号 `asa_migrate@127.0.0.1` 对应的 `ALEMBIC_DATABASE_URL` 连续运行两次迁移，以证明第二次调用不会执行任何操作。不要使用应用账号或测试账号迁移开发库：

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent/backend"
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m alembic upgrade head
cd ..
.venv/bin/python scripts/create_admin.py
```

`create_admin.py` 读取初始密码时不会回显，并要求首次登录时修改密码。不要将初始化或管理员创建纳入日常启动流程。

使用 macOS launchd 启动后端、期刊识别 Worker、注册 Worker、稿件 Worker 和投稿 Worker，再在独立终端启动前端：

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
bash scripts/dev_services.sh start
bash scripts/dev_services.sh status
```

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
bash scripts/dev_frontend.sh
```

网络识别的 Provider、Kimi、Chromium 和证据配置见[自动化期刊网络识别](docs/network-discovery.md)。注册阶段一的表、权限、任务恢复和验收边界见[注册基础与阶段一验收](docs/registration-foundation.md)。非 Editorial Manager 注册仍只进行准入复核并转入人工复核；Editorial Manager 使用独立的显式版本化页面合同。

## 投稿自动化运行边界

`SUBMISSION_EM_AUTOMATION_ENABLED` 默认是 `false`。`SUBMISSION_AI_AUTOMATION_ENABLED` 也是默认 `false`，独立控制 `UNIVERSAL_AI` 投稿；启用通用 AI 还必须配置投稿模型。只有目标期刊、入口和材料均经过核验，且用户另行明确授权后，才可在本地 `.env` 中为真实运行开启。`SUBMISSION_AUTOMATION_ALLOW_LOOPBACK` 只允许测试环境使用；生产或开发环境开启会拒绝启动。`SUBMISSION_WORKER_POLL_INTERVAL` 默认 2 秒，`SUBMISSION_WORKER_MAX_CONCURRENCY` 默认 1、最大 4，`SUBMISSION_KEYCHAIN_SERVICE` 默认 `academic-submission-agent`。

投稿 Worker 的独立启动命令如下，日常使用优先通过 `scripts/dev_services.sh` 管理，不要另起重复进程：

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent/backend"
../.venv/bin/python -m app.workers.run_submission_worker
```

启动时按任务类型检查 Keychain、入口支持状态和域名边界；旧 EM 任务另检查适配器版本，通用 AI 任务检查模型配置。操作人必须具备目标作者的 `submission:read`、`submission:manage`、`submission:prepare`、`submission:confirm` 和 `credential:use` 等相应授权。期刊账号密码只写入 macOS Keychain；接口只返回脱敏登录名，浏览器会话使用独立密钥加密保存，可撤销。

通用 AI 主流程只需在稿件详情选择目标期刊并点击“AI 开始投递”：系统自动创建或复用投稿轮次，使用当前版本、作者和文件生成不可变材料清单；多入口或多账号时才要求消歧。AI 负责登录、草稿、元数据、作者、上传和 Review 回读，未知必填事实、特殊声明和身份挑战转本机人工处理。CAPTCHA、MFA 和邮箱验证必须在 **Worker 主机** 接管，不能通过远程网页接管，也不能绕过挑战。旧 Editorial Manager 任务仍保留原页面合同和准备入口。待验证账号会先关联注册任务，注册完成后只恢复原投稿任务。材料到达 `awaiting_confirmation` 后，用户核对作者、文件 SHA-256、声明和截图，再单独签发并消费一次性最终确认。最终动作标记后的异常只能进入结果核查，不能普通重试；核查可登记已提交或未提交并附受控证据。存在活动或待核查任务时不能归档稿件。

真实站点验收严格按[Editorial Manager 真实验收清单](docs/runbooks/editorial-manager-live-validation.md)或[通用 AI 投稿真实验收清单](docs/runbooks/universal-ai-submission-live-validation.md)执行。自动化测试只使用本地模拟站点、合成数据和 fake Keychain，不访问真实期刊网站，也不代表真实平台验收完成。

后端监听 `127.0.0.1:8000`；前端地址为 `http://127.0.0.1:5173`。默认 `ALLOWED_ORIGINS` 同时信任 `http://localhost:5173` 及 Vite 端口被占用时的 `127.0.0.1:5174`、`localhost:5174`，因此可在文档所列地址正常登录并执行受 CSRF 保护的密码修改。Vite 的 `/api` 代理保留浏览器源，并将请求转发至后端。健康检查地址为 `http://127.0.0.1:8000/api/v1/health`。

使用以下命令运行全部后端、接口契约、前端、覆盖率、OpenAPI/Newman 和生产构建检查：

```bash
cd "/Users/didi/PycharmProjects/AI Journal Submission Agent"
bash scripts/verify.sh
```

验证仅会对预置的独立 `academic_submission_agent_test` MySQL 数据库执行破坏性操作，并使用隔离的临时文件存储。对于非测试数据库、非回环数据库目标及正式存储，验证会拒绝执行。**切勿让 `TEST_DATABASE_URL` 指向开发库或任何真实用户数据。** 本阶段测试使用模拟执行器，不进行真实注册、邮箱访问、验证链接访问或外部提交。

## 运维与发布证据

- [稿件压缩包与文档流水线设计](docs/superpowers/specs/2026-12-06-manuscript-document-pipeline-design.md)：安全拆分、元数据审核、11 类文档（含 Title Page、Anonymous、Declaration）、DOCX/PDF 版本和 Worker 边界。
- [注册基础与阶段一验收](docs/registration-foundation.md)：模块 2/3 表关系、显式授权、入口准入、Worker 恢复、确认防重放、启动和完整验收。
- [自动化期刊网络识别](docs/network-discovery.md)：独立 Worker、开放数据、Kimi 搜索、官网与投稿入口证据、浏览器降级及安全边界。
- [运维手册](docs/operations.md)：准确的 Homebrew 配置、初始化及凭据失步恢复、迁移、启动、测试、OpenAPI/Postman、存储核对、age 密钥、加密备份、隔离恢复和未知提交恢复。
- [安全说明与矩阵](docs/security.md)：信任边界、角色行为、密钥处理、可执行安全检查及剩余限制。
- [V0.1 验收记录](docs/acceptance-v0.1.md)：注明日期的全新安装、持久化/重启、真实浏览器、备份/恢复、测试/覆盖率及未解决限制的证据。
- [备份格式与恢复防护](backups/README.md)：归档内容、排除的会话、SQL 校验及可重复的 BACKUP-01 验证。

`docker-compose.yml` 为可选配置，仅定义使用私有命名卷且不发布端口的 MySQL 8，因此不会与 Homebrew MySQL 冲突。如选择使用该配置，须显式设置 `MYSQL_ROOT_PASSWORD`；不要让两套安装使用同一数据目录。文档所述且经过验收测试的运行时为 Homebrew `mysql@8.0`。
