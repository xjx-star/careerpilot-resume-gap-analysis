# 数据契约

本文档记录当前已实现的 Document/Requirement/Evidence/ActionPlanItem/Task/Event 数据契约。当前 API 的精确字段以 `/openapi.json` 和 `src/careerpilot/models.py` 为准。

当前文档记录额外包括 `size_bytes` 和 `char_count`。岗位抽取结果为 `JobRequirements`；其中每条要求尚无独立 `id`，通过所属报告的 `job_document_id` 追溯文档，保存前验证 `source_quote` 是原文片段。当前差距分析以 `GapItem` 保存证据判断和行动建议；异步分析使用 `TaskRecord` 和 `TaskEvent` 保存任务状态、阶段检查点与追加事件。

当前报告包含 `id`、`job_document_id`、`role_title`、`summary`、`requirement_count`、`created_at`、`mode` 和 `model_name`；详情另包含 `analysis`。`mode` 为 `mock/live/unknown`，旧记录迁移为 `unknown`，不推测模型来源；mock 的 `model_name` 为 null。

差距报告包含 `id`、`job_report_id`、`resume_document_id`、`role_title`、`summary`、`item_count`、`created_at`、`mode`、`model_name` 和 `contract_version`；详情另包含 `analysis`。`contract_version=1` 表示历史旧规则报告，`contract_version=2` 表示当前严格契约。后台任务生成的报告还带有任务幂等标识，同一个任务恢复时复用已经保存的阶段结果，不重复创建报告。每个 `GapItem` 包含 `status`、岗位原文 `requirement_quote`、可为空的简历原文 `evidence_quote`、判断说明和 `next_action`。`action_plan` 是四个 `ActionPlanItem`，每项包含周次、目标、步骤、产出物、验收标准和关联差距名称。保存前会验证两类引用分别存在于岗位分析和简历原文中。

任务包含 `job_document_id`、`resume_document_id`、`mode`、`status`、`current_step`、`step_index`、`attempts`、`checkpoint`、`result_gap_report_id`、`error_type`、`error_message`、`started_at` 和 `deadline_at`。任务事件包含单调递增的 `sequence`、`event_type` 和 JSON `payload`。取消和超时都是阶段边界上的协作式操作，不强行中断正在进行的模型 HTTP 请求。

## 1. Document

```json
{
  "id": "doc_001",
  "kind": "resume",
  "source_name": "resume_sample.md",
  "mime_type": "text/markdown",
  "content": "原始文本内容",
  "created_at": "2026-09-19T00:00:00Z"
}
```

`kind` 允许的值：`resume`、`job_description`、`learning_note`、`project_note`。

## 2. Requirement

```json
{
  "id": "req_001",
  "category": "backend",
  "name": "Python",
  "description": "能够使用 Python 开发后端服务",
  "importance": "must_have",
  "source_document_id": "doc_002",
  "source_quote": "熟悉 Python 和 FastAPI",
  "confidence": 0.92
}
```

`importance` 允许的值：`must_have`、`preferred`、`unknown`。

## 3. Evidence

```json
{
  "id": "evidence_001",
  "requirement_id": "req_001",
  "status": "supported",
  "source_document_id": "doc_001",
  "source_quote": "使用 FastAPI 完成课程项目后端",
  "reason": "简历中出现了与岗位要求直接相关的项目经历"
}
```

`status` 允许的值：`supported`、`partial`、`missing`、`unknown`。

禁止使用 `missing` 推导“用户一定不会”。

## 4. ActionPlanItem

```json
{
  "week": 1,
  "title": "完成一个带测试的 FastAPI 项目",
  "goal": "用项目验证后端能力",
  "steps": ["实现接口", "补充测试"],
  "deliverable": "一个可运行的 API 和测试报告",
  "acceptance_criteria": "至少 5 个接口测试通过",
  "related_gap_names": ["Python"]
}
```

用户可以在开始简历匹配前通过 `PUT /reports/{id}/requirements` 确认或编辑岗位要求；服务端只接受仍然存在于上传岗位原文中的 `source_quote`。一旦该岗位报告已经有差距报告或正在被任务使用，编辑会返回冲突，避免新要求与旧差距报告不一致。

## 5. Task

```json
{
  "id": "task_001",
  "status": "running",
  "current_step": "extract_requirements",
  "step_index": 1,
  "attempts": 1,
  "checkpoint": {
    "completed_step": "parse_documents",
    "artifact_ids": ["artifact_001"]
  },
  "created_at": "2026-09-19T00:00:00Z",
  "updated_at": "2026-09-19T00:01:00Z"
}
```

`status` 允许的值：`queued`、`running`、`paused`、`succeeded`、`failed`、`cancelled`。

## 6. Event

```json
{
  "event_id": "evt_001",
  "task_id": "task_001",
  "sequence": 3,
  "type": "tool_finished",
  "payload": {
    "tool_name": "read_document",
    "duration_ms": 120,
    "success": true
  },
  "created_at": "2026-09-19T00:01:00Z"
}
```

事件追加后不修改历史内容。需要纠正时，追加一条新的更正事件。

## 7. 强制不变量

1. 每条 `Requirement` 必须能追溯到一个来源文档。
2. 每条 `supported` 的 `Evidence` 必须有原文片段。
3. 没有证据时不得生成 `supported`。
4. `partial` 也必须有简历原文证据；`missing` 必须使用 `null` 证据。
4. `action_plan` 必须包含第 1 至第 4 周各一项；`Task` 进入 `succeeded` 前必须存在最终报告。
5. 每个检查点必须对应至少一个已完成步骤。
6. 用户文档内容不能覆盖系统级安全规则。

删除接口分为两级：`DELETE /gap-reports/{id}` 只删除分析结果并保留源文件；`DELETE /gap-reports/{id}/data` 会在没有运行中任务时删除该分析，并清理未被其他分析或任务引用的岗位/简历源数据。任务历史不会被连带删除，任务历史已经引用的差距报告也不会被删除，共享源文件会保留，运行中的任务会返回 `409`。

## 8. 预设岗位画像

`GET /roles` 返回三个稳定目录项及 `scope=实习`、近 60 天有效样本数、发布日期未知的数量、企业数、最近成功更新时间、可用状态、不可用原因和上次刷新警告。`POST /role-reports` 只接收预设 `role_id` 和 `mode`；其余字段由服务端拒绝。画像不可用或过期返回 `409`，未识别岗位 ID 返回 `422`。岗位目录数据受登录保护。

来源配置只保存在本地运行目录。采集/导入前需要启用来源、记录许可依据，并分别确认自动采集（或导入）以及原句保存/展示权限。采集默认关闭。职位 API 响应只在内存中用于解析；SQLite 中只保存去掉联系方式后、匹配技能或必要上下文的短原句，不保存完整招聘描述。每条记录同时保存来源 ID、原职位 ID、规范链接、企业、职位名、招聘层级、发布时间和采集时间；未知发布时间为空。指纹只保存为哈希值，用于去重。

画像按来源 ID + 原职位 ID、规范链接、同企业文本指纹去重；不同企业的相同要求不会相互去重。`role_profile_versions` 保存样本数、企业数、规则生成的要求和引用快照；`role_profile_jobs` 固定版本中的职位元数据，`role_profile_skills` 保存技能计数和稳定 skill ID，`role_profile_evidence` 保存逐字原句及日期范围，`role_profile_current` 只指向最新通过门槛的版本。刷新不足或失败写入独立尝试记录，并继续保留最后一个有效版本。超过 30 天未成功更新时 API 暂停新建分析。

技能计数为每条职位最多一次，并分别给出职位数/有效职位数、企业数、明确要求、优先项、明确可选项、任选其一组合以及仅在公司介绍中出现的数量。未知日期单独呈现，不进入窗口分母。此规则聚合不产生概率或模型置信度；综合重要性仍用 `unknown`。

每次角色选择创建独立的 `job_description` 快照和规则生成岗位报告，并保留 `role_id`、`profile_version_id`、`generation_method=role_rules_v1` 和 `user_edited`。画像报告中的 `source_quote` 必须同时属于该画像的对应技能引用和快照。确认接口若修改要求名称，会通过稳定 skill ID 保留统计关联；每份报告的修改互相隔离，不改变共享画像。岗位模式的简历差距任务固定用 Mock，保存方式标记，不调用模型 API。

招聘证据字段包含 `company`、`title`、`source_url`、`published_at`、`kind`、`relation`、`quote` 与 `included_in_window`。`kind` 说明上下文是明确要求、优先项、可选项、未知或公司介绍；`relation=alternative` 表示原文将多个技能写为任选其一的组合，组合不会拆成多个必备项。
