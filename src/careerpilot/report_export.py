"""Render a saved gap report as a portable Markdown artifact."""

from __future__ import annotations

from .models import GapAnalysis


def render_gap_report_markdown(record: dict) -> str:
    # Normalize historical reports saved before ActionPlanItem was introduced.
    analysis = GapAnalysis.model_validate(record["analysis"]).model_dump(mode="json")
    supported = sum(item["status"] == "supported" for item in analysis["items"])
    lines = [
        f"# {analysis['role_title']}：简历差距分析",
        "",
        f"> 生成模式：{record.get('mode', 'unknown')} | 模型：{record.get('model_name') or 'mock'}",
        "",
        "## 总结",
        "",
        analysis["summary"],
        "",
        f"已有直接证据：{supported}/{len(analysis['items'])} 项。",
        "",
        "## 逐项判断",
        "",
    ]
    suggestions = record.get("role_suggestions") or []
    if suggestions:
        lines.extend(
            [
                "## 招聘样本岗位参考与简历优化建议",
                "",
                "> 基于招聘样本的岗位参考，不代表某家公司的面试要求。技能频率只表示样本提及情况，不代表录取概率或统一硬性要求。",
                f"> 岗位画像生成方式：{record.get('profile_generation_method') or '规则聚合'}；画像版本：{record.get('profile_version_id') or '未知'}；有效样本：{record.get('profile_sample_count') or 0} 条。",
                f"> 用户是否编辑岗位要求：{'是（仅影响本报告）' if record.get('profile_user_edited') else '否'}。",
                "",
            ]
        )
        for index, raw in enumerate(suggestions, 1):
            item = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else raw
            lines.extend(
                [
                    f"### 建议 {index}：{item['requirement_name']}",
                    "",
                    f"- 样本依据：{item['sample_basis']}",
                    f"- 简历证据：{item['resume_evidence']}",
                    f"- 建议位置：{item['suggested_location']}",
                    f"- 建议：{item['suggestion']}",
                    f"- 验证方式：{item['verification']}",
                    "- 来源：",
                ]
            )
            for source in item.get("sources", []):
                lines.append(
                    f"  - [{source['company']} · {source['title']} · {source.get('published_at') or '日期未知'}]({source['source_url']})：{source['quote']}"
                )
            lines.append("")
    for item in analysis["items"]:
        lines.extend(
            [
                f"### {item['requirement_name']} · {item['status']}",
                "",
                f"- 岗位要求：{item['requirement_quote']}",
                f"- 简历证据：{item['evidence_quote'] or '未找到直接证据'}",
                f"- 判断：{item['assessment']}",
                f"- 下一步：{item['next_action']}",
                "",
            ]
        )
    lines.extend(["## 四周行动计划", ""])
    for action in analysis["action_plan"]:
        lines.extend(
            [
                f"### 第 {action['week']} 周：{action['title']}",
                "",
                f"- 目标：{action['goal']}",
                f"- 步骤：{'；'.join(action['steps'])}",
                f"- 产出物：{action['deliverable']}",
                f"- 验收标准：{action['acceptance_criteria']}",
                f"- 关联差距：{'、'.join(action['related_gap_names'])}",
                "",
            ]
        )
    lines.append("")
    return "\n".join(lines)
