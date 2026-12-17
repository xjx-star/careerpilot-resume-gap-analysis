# CareerPilot

面向计算机学生的校招岗位与能力差距分析 Agent。

CareerPilot 的最终目标是让用户上传简历、岗位描述、课程笔记或项目说明，生成：

- 结构化岗位要求
- 简历中的真实证据
- 已掌握能力、能力缺口和不确定项
- 带来源的学习与项目行动计划

## 项目目标

本项目用于练习从 AI Demo 到可用产品的完整过程：

1. 先用固定 Workflow 完成最小闭环；
2. 再加入受边界约束的工具调用和长运行任务；
3. 用事件日志、检查点、评测集和失败注入验证可靠性；
4. 最后形成可以演示、部署和写进简历的工程作品。

## 当前状态

已实现：TXT/Markdown/文字型 PDF 上传、岗位要求抽取与用户确认编辑、简历与岗位的证据对比、结构化四周行动计划、SQLite 文档与报告历史，以及本地账号注册、登录、会话和退出。岗位报告和差距报告都记录 `mock/live` 模式和模型名，保存前校验来源引用确实出现在对应原文中。分析页也提供预设实习岗位模式：简历加 Java 后端、Web 前端或 AI Agent 应用岗位；画像按招聘样本规则聚合，建立不可变版本，报告保留职位证据和版本关系。该流程只运行 Mock，不调用模型 API。

应用页面：`/` 为产品首页，`/login` 为登录页，`/register` 为开放的本地账号注册页，`/forgot-password` 为未接邮件服务的找回流程原型，`/workspace` 为登录后工作台，`/analyze` 为能力分析页，`/documents-view` 为文档中心，`/reports-view` 为报告中心。可以持续创建多个账号，用户名和邮箱必须唯一；密码使用 PBKDF2 哈希，登录会话使用 HttpOnly Cookie。当前所有账号共用同一个本地 SQLite 工作区，登录提供访问门槛，但还没有按账号隔离简历、岗位文件、报告和任务。网页动态文本与 Markdown 报告导出会隐藏指定个人姓名及相邻联系方式，数据库里的原始文件和分析引用保持不变。

待实现：更细粒度的重试策略和分布式 Worker；尚未找到同时满足中国实习岗位覆盖、自动采集与原句保存/展示许可的已核验来源，因此新安装没有可用岗位画像。未发布的岗位会显示样本不足原因，不会用演示职位或模拟市场数据填充。当前已经有本地后台任务、阶段检查点、事件记录、协作式取消、任务幂等恢复和服务重启后的未完成任务恢复。

新环境可复制项目根目录中的 .env.example 为 .env 并填写模型配置；API 启动和 CLI 使用同一配置读取逻辑，环境变量优先于 .env。修改 .env 后要重启 API 服务。公网部署时可设置 ALLOW_LIVE_MODE=false，让页面只提供不消耗 API 的 Mock 模式。

## 约束

- 不做自动投递、支付和多人协作。本次迭代增加独立的岗位数据采集命令，但默认关闭；只访问用户配置且许可经过核验的公开来源，不绕过登录、验证码、拒绝访问或速率限制。分析请求只读本地画像快照。
- 第一版不引入多 Agent、LangChain、Redis 或向量数据库。
- 不执行用户文档中的任意 Shell 命令。
- 不把 API Key、真实简历或其他隐私资料提交到 Git。
- 所有无法从输入材料确认的内容必须标记为“未知”或“不确定”，不能编造。

## 目录

```text
.
├── data/samples/       # 匿名样例，不放真实个人资料
├── docs/               # PRD、数据契约、验收标准和设计决策
├── src/careerpilot/    # 应用代码和网页静态资源
├── tests/              # 自动化测试
├── .env.example        # 环境变量模板，不包含真实密钥
└── pyproject.toml      # Python 项目配置
```

## 本地启动方式

在项目根目录的 PowerShell 中运行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m uvicorn careerpilot.app:app --app-dir src --host 127.0.0.1 --port 8000
```

打开 http://127.0.0.1:8000/。可以创建新的本地账号或登录已有账号，然后进入工作台。服务启动后若修改 .env，需要停止并重新启动服务。

岗位数据采集 CLI 需要 Python 能导入 `careerpilot` 包。如果命令提示 `No module named careerpilot`，在项目根目录运行一次本地可编辑安装：

```powershell
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

该命令不安装或更新第三方依赖；其他全新环境需先按 `pyproject.toml` 安装项目依赖。

在其他机器上，需要先安装 Python 3.11 或更高版本，并运行 `python -m venv .venv` 创建隔离环境。

## 第 1 周演示

使用匿名样例运行 mock 模式：

```powershell
.\.venv\Scripts\python.exe -m careerpilot --file data/samples/jd_backend_sample.md --mode mock
```

真实调用使用本地 `.env` 中的 `MODEL_API_KEY`、`MODEL_NAME` 和 `MODEL_BASE_URL`。
当前项目选用 `MODEL_NAME=deepseek-v4-pro` 和 `MODEL_BASE_URL=https://api.deepseek.com`。

```powershell
.\.venv\Scripts\python.exe -m careerpilot --file data/samples/jd_backend_sample.md --mode live
```

如果暂时没有 API Key，可以使用 `--mode auto`：程序会明确提示并降级到 mock；需要真实模型时请使用 `--mode live`，避免把 mock 结果误认为真实调用。

mock 模式只用于验证数据结构和程序流程，不代表模型效果评测。

## 第 2 周 API

启动本地 API：

```powershell
.\.venv\Scripts\python.exe -m uvicorn careerpilot.app:app --host 127.0.0.1 --port 8000 --reload
```

启动后，日常使用只需打开 [CareerPilot 网页界面](http://127.0.0.1:8000/)。`/docs` 是供开发者查看和手动调用后端 API 的交互式文档，不是普通用户的产品页面；课程原型演示优先展示网页首页、分析页、文档中心和报告中心。当前服务支持多个本地账号，但账号共用一个数据空间，尚未实现按账号隔离。默认只监听本机地址；网页只调用本地 API，不接触模型密钥。

主要接口：

- `GET /health`：健康检查；
- `POST /documents`：上传 TXT、Markdown 或 PDF；
- `GET /documents`：查看文档历史；
- `GET /documents/{id}`：查看已解析文档；
- `DELETE /documents/{id}`：仅删除没有被报告或任务引用的文档；
- `POST /reports`：基于岗位文档生成报告，默认使用 mock；
- `GET /roles`：查看固定岗位目录及最近一次画像的可用状态、样本量和更新时间；
- `POST /role-reports`：为已发布且未过期的预设岗位快照创建独立岗位报告，仅接受目录中的稳定 `role_id`，只支持 Mock；
- `GET /reports`：查看报告历史；
- `GET /reports/{id}`：查看完整岗位报告；
- `PUT /reports/{id}/requirements`：确认或编辑岗位要求后保存；
- `POST /gap-reports`：基于岗位报告和简历生成证据差距报告；
- `GET /gap-reports`：查看差距报告历史；
- `GET /gap-reports/{id}`：查看完整差距报告；
- `GET /gap-reports/{id}/export`：下载 Markdown 格式差距报告；
- `DELETE /gap-reports/{id}`：删除一份差距报告，保留源文件和岗位抽取记录。
- `DELETE /gap-reports/{id}/data`：删除差距报告，并清理未被其他分析或任务引用的源数据；任务历史不会被连带删除，运行中任务会阻止操作。
- `POST /tasks`：异步执行完整的岗位到差距分析流程；
- `GET /tasks?active_only=true`：查看仍在排队或运行中的任务，供网页刷新后恢复；
- `GET /tasks/{id}`：查看任务状态和检查点；
- `GET /tasks/{id}/events`：查看任务阶段事件；
- `POST /tasks/{id}/cancel`：请求在当前阶段结束后取消任务。
- `POST /tasks/{id}/retry`：从最近检查点重新排队失败任务。

### 无 JD 预设岗位模式

该模式面向实习生，只允许目录中的三个岗位名称，不提供自由输入。每个岗位画像至少需要近 60 天 10 条独立职位、3 家企业；未知发布日期单列，未达门槛时不发布。此门槛仅用于试运行，不能说明市场代表性。网页分析只读本地已发布快照，按规则生成要求，再沿用确认步骤、异步 Mock 任务、报告历史和 Markdown 导出。

目前没有已发布的真实岗位画像。Lever 的官方 Postings API 文档允许第三方采集已发布职位，并返回职位 ID、名称、类别、创建时间、纯文本描述和原始职位链接；但没有明确许可本项目长期保存并在聚合分析报告中展示招聘原句。已核验配置因此保持关闭，自动采集与导入都不会请求网络。拉勾和猎聘的协议禁止未经许可的自动访问/抓取。数据源审查和本次实测详情见 [无 JD 岗位分析开发报告](docs/无JD岗位分析_开发报告_2026-12-17.md)。

只有在取得所用来源的自动采集和原句保存/展示许可后，才应修改来源策略。可从 `docs/role_sources.example.json` 复制配置到 `runtime/role_sources.json`，并按所获许可填写来源主机、路径和权限说明；示例中的 Lever 源默认 `enabled=false`、`excerpt_display_allowed=false`。本地 JSONL 导入也必须在来源配置中明确允许导入及原句展示，不能用该开关规避来源协议。

更新真实授权数据的命令：

```powershell
.\.venv\Scripts\python.exe -m careerpilot.role_collector collect --role-id java_backend_intern
.\.venv\Scripts\python.exe -m careerpilot.role_collector collect --all
```

本地 JSONL 导入（文件只放有权保存的职位信息）：

```powershell
$postingsPath = Join-Path $env:USERPROFILE 'approved-jobs\postings.jsonl'
.\.venv\Scripts\python.exe -m careerpilot.role_collector import $postingsPath --all --sources runtime\role_sources.json
```

Windows 任务计划程序示例（每日凌晨 3 点运行；创建后可在任务计划程序中禁用或删除）：

```powershell
$projectPath = (Resolve-Path '.').Path
$pythonPath = Join-Path $projectPath '.venv\Scripts\python.exe'
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument '-m careerpilot.role_collector collect --all' -WorkingDirectory $projectPath
$trigger = New-ScheduledTaskTrigger -Daily -At 3:00AM
Register-ScheduledTask -TaskName 'CareerPilotRoleRefresh' -Action $action -Trigger $trigger -Description 'Refresh authorized local role profile snapshots'
```

调度任务只运行本地 Python 命令。数据源未启用或权限字段未齐时，采集器会停止且不发出 HTTP 请求；访问被拒绝、限流、超时或返回过大时会停止，不尝试伪装浏览器或绕过限制。每次刷新失败或样本不足时保留上一个有效画像；画像 30 天未成功更新会暂停新分析。

体验步骤：

1. 展开 `POST /documents`，点击 Try it out，选择 `kind=job_description`，上传 `data/samples/jd_backend_sample.md`，执行后复制返回的 `id`。
2. 在 `POST /reports` 中填写下面的 JSON；`mock` 用于演示，改为 `live` 会将该岗位文本发送给已配置的模型服务并产生 API 用量。
3. 通过 `GET /reports` 和 `GET /reports/{id}` 查看岗位分析结果。
4. 上传 `data/samples/resume_sample.md`，选择 `kind=resume`；在 `POST /gap-reports` 填入岗位报告 ID 和简历文档 ID，先用 `mock` 查看完整链路，再用 `live` 进行真实模型分析。
5. 通过 `GET /gap-reports` 和 `GET /gap-reports/{id}` 查看差距、证据和行动计划。文件数据库在重启服务后仍保留数据。

网页端现在先提取岗位要求，用户可以在“确认岗位要求”区域修改、增加或删除要求；已有差距报告或正在运行的任务会锁定岗位要求，避免产生不一致历史。确认后通过带 `job_report_id` 的 `POST /tasks` 进入简历匹配。结果页会分别展示总证据数、必需能力证据数和待确认项，避免不同重要程度的要求被简单等权计算。任务接口会立即返回任务 ID；随后轮询 `GET /tasks/{id}`，或读取 `/events` 查看 `extract_requirements` 和 `analyze_gap` 两个阶段。任务在阶段边界检查取消信号；API 重启后会从 SQLite 中重新提交 `queued/running` 任务，网页刷新后也会通过 `GET /tasks?active_only=true` 恢复观察，并在阶段结果已经保存时复用结果。上传后如果岗位抽取失败，网页会尝试清理没有被引用的文档。网页端还提供历史报告、删除、阶段日志、取消、失败重试和 Markdown 报告导出入口；选择文件后会显示文件名和大小。

契约评测还包含 4 个手工标注案例、12 条状态判断，用于回归 supported/partial/missing/unknown 的语义；它们与 30 个匿名岗位案例一样不消耗真实 API。

契约评测：运行 `.\.venv\Scripts\python.exe scripts\evaluate_contract.py`，可在不消耗 API 的情况下检查 30 个匿名岗位案例的结构化输出、岗位引用支持率、简历证据引用支持率、四周行动计划完整率和状态分布。任务执行最多允许 2 个阶段，同一个任务不会被重复 Worker 并发执行。

```json
{"job_document_id": "填写上传响应中的id", "mode": "mock"}
```

默认数据库位于 `runtime/careerpilot.db`。相对的 `DATABASE_URL` 以项目根目录为基准，不随终端当前路径变化。数据库只保存解析文本和结果，不保存上传原文件。

输入限制：单文件最多 5 MiB，文字型 PDF 最多 100 页，解析后最多 200,000 字符；岗位描述另限制为 30,000 字符。扫描型 PDF 尚无 OCR，加密 PDF 不支持，都会返回明确错误。

错误响应：超限返回 413；无效文档、岗位或简历输入返回 422；记录不存在返回 404；模型未配置或数据库不可用返回 503；模型调用或返回结果校验失败返回 502。失败的分析不会保存为成功报告。旧报告新增的来源字段为 `unknown`，不推测其生成模式。

## 文档入口

- [项目 PRD](docs/PRD.md)
- [数据契约](docs/DATA_CONTRACT.md)
- [验收标准](docs/ACCEPTANCE.md)
- [设计决策](docs/DECISIONS.md)
- [3 分钟演示脚本](docs/DEMO_SCRIPT.md)
- [发布前检查清单](docs/RELEASE_CHECKLIST.md)
- [公网部署说明](docs/DEPLOYMENT.md)

真实 HTTP 异步任务冒烟测试：运行 `scripts\smoke_task.py`；加上 `--live` 会使用当前 `.env` 验证真实模型任务链路。
