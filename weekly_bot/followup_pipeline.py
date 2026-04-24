from pathlib import Path
from typing import Any

from weekly_bot.ai_client import create_ai_client
from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.feishu_contacts import find_unique_open_id_by_name
from weekly_bot.feishu_messenger import send_interactive_card
from weekly_bot.followup_ai import analyze_report_quality
from weekly_bot.scoring import get_week_context, parse_record_date, record_belongs_to_week
from weekly_bot.settings import REPORT_APP_TOKEN, WEEKLY_OUTPUT_DIR
from weekly_bot.weekly_tools import list_report_tables


def _log(message: str) -> None:
    print(message, flush=True)


def _stream_log(chunk: str) -> None:
    print(chunk, end="", flush=True)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _has_meaningful_content(fields: dict[str, Any]) -> bool:
    if any(_text(fields.get(key)) for key in ("备注", "收获", "文件链接")):
        return True
    return _text(fields.get("是否参与")) == "否" and bool(_text(fields.get("备注")))


def _missing_required_fields(fields: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if _text(fields.get("是否参与")) != "否":
        if not parse_record_date(fields.get("日期")):
            missing.append("日期")
        if not _text(fields.get("收获")):
            missing.append("收获")
    return missing


def _needs_required_field_fix(records: list[dict[str, Any]]) -> bool:
    return any(_missing_required_fields(fields) for fields in records)


def _summarize_record(fields: dict[str, Any]) -> str:
    task = _text(fields.get("任务描述")) or "未填写任务"
    module = _text(fields.get("所属模块")) or "未填写模块"
    date_value = parse_record_date(fields.get("日期"))
    date_text = date_value.strftime("%Y/%m/%d") if date_value else "未填写日期"
    parts = [date_text, module, task]

    participate = _text(fields.get("是否参与"))
    if participate:
        parts.append(f"是否参与: {participate}")
    reward = _text(fields.get("收获"))
    if reward:
        parts.append(f"收获: {reward}")
    remark = _text(fields.get("备注"))
    if remark:
        parts.append(f"备注: {remark}")
    return " | ".join(parts)


def _build_missing_card(person_name: str, week_label: str) -> dict:
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red",
            "title": {"tag": "plain_text", "content": f"{week_label} 周报待补充"},
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**{person_name}**，系统检查到你本周的周报还没有形成有效填写。"
                        "\n请尽快补充本周实际完成的任务、具体日期、个人收获，以及未参与事项的原因说明。"
                    ),
                },
            },
            {"tag": "hr"},
            {
                "tag": "note",
                "elements": [
                    {"tag": "plain_text", "content": "关键要求：日期必填、收获必填、未参与需写原因。"},
                ],
            },
        ],
    }


def _build_improvement_card(person_name: str, week_label: str, analysis: dict[str, Any]) -> dict:
    headline = _text(analysis.get("headline")) or "周报需要修改"
    summary = _text(analysis.get("summary")) or "本周周报仍有关键内容缺失，建议尽快补充。"
    required_fixes = [str(item).strip() for item in analysis.get("_required_fix_suggestions", []) if str(item).strip()]
    suggestions = [str(item).strip() for item in analysis.get("suggestions", []) if str(item).strip()]

    merged_suggestions: list[str] = []
    for item in required_fixes + suggestions:
        if item and item not in merged_suggestions:
            merged_suggestions.append(item)

    suggestion_lines = "\n".join([f"- {item}" for item in merged_suggestions[:3]]) or "- 请补充完整本周周报。"

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": f"{week_label} 周报修改提醒"},
        },
        "elements": [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**{person_name}**｜**{headline}**\n{summary}",
                },
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**建议优先这样修改：**\n{suggestion_lines}",
                },
            },
            {"tag": "hr"},
            {
                "tag": "note",
                "elements": [
                    {"tag": "plain_text", "content": "关键要求：日期必填、收获必填、未参与需写原因。"},
                ],
            },
        ],
    }


def _build_report_link_block(report_url: str) -> dict | None:
    if not report_url:
        return None
    return {
        "tag": "div",
        "text": {
            "tag": "lark_md",
            "content": f"**周报链接**：[{report_url}]({report_url})",
        },
    }


def _build_missing_card_with_link(person_name: str, week_label: str, report_url: str) -> dict:
    card = _build_missing_card(person_name, week_label)
    elements = list(card.get("elements") or [])
    report_link_block = _build_report_link_block(report_url)
    if report_link_block:
        elements = elements[:-2] + [{"tag": "hr"}, report_link_block] + elements[-2:]
    card["elements"] = elements
    return card


def _build_improvement_card_with_link(person_name: str, week_label: str, analysis: dict[str, Any], report_url: str) -> dict:
    card = _build_improvement_card(person_name, week_label, analysis)
    elements = list(card.get("elements") or [])
    report_link_block = _build_report_link_block(report_url)
    if report_link_block:
        elements = elements[:-2] + [{"tag": "hr"}, report_link_block] + elements[-2:]
    card["elements"] = elements
    return card


def _write_output(summary_lines: list[str], week_label: str) -> Path:
    WEEKLY_OUTPUT_DIR.mkdir(exist_ok=True)
    safe_name = week_label.replace("年第", "_").replace("周", "week")
    path = WEEKLY_OUTPUT_DIR / f"{safe_name}_followup.txt"
    path.write_text("\n".join(summary_lines), encoding="utf-8")
    return path


def run_weekly_followup() -> Path:
    context = get_week_context()
    feishu = FeishuBitableService()
    ai_client = create_ai_client()

    _log(f"执行时间: {context.now.strftime('%Y-%m-%d %H:%M:%S')}")
    _log(f"检查周次: {context.current_week_label}")
    _log("开始读取周报表...")

    active_report_tables = list_report_tables(feishu)

    summary_lines = [
        f"执行时间: {context.now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"检查周次: {context.current_week_label}",
        "",
    ]

    for index, table in enumerate(active_report_tables, start=1):
        person_name = _text(table.get("name"))
        table_id = _text(table.get("table_id"))
        report_url = feishu.get_table_url(REPORT_APP_TOKEN, table_id)
        _log("")
        _log(f"========== [{index}/{len(active_report_tables)}] 开始处理 {person_name} ==========")

        all_records = feishu.list_records(REPORT_APP_TOKEN, table_id)
        current_week_items = [item.get("fields", {}) for item in all_records if item.get("fields") and record_belongs_to_week(item.get("fields", {}), context)]
        meaningful_records = [fields for fields in current_week_items if _has_meaningful_content(fields)]

        _log(f"本周记录总数: {len(current_week_items)}")
        _log(f"有效填写记录数: {len(meaningful_records)}")
        for fields in current_week_items:
            _log(f"  - {_summarize_record(fields)}")

        open_id = find_unique_open_id_by_name(person_name)
        if not open_id:
            _log(f"未能通过员工搜索接口为 {person_name} 确认唯一 open_id，本次不发送消息。")
            summary_lines.append(f"{person_name}: 未确认唯一 open_id，未发送消息")
            if report_url:
                summary_lines.append(f"周报链接: {report_url}")
            summary_lines.append("")
            continue

        _log(f"已匹配 open_id: {open_id}")

        if not meaningful_records:
            _log("判断结果: 本周周报未完成有效填写，准备发送建议消息")
            send_interactive_card(open_id, _build_missing_card_with_link(person_name, context.current_week_label, report_url))
            _log("消息发送完成")
            summary_lines.append(f"{person_name}: 缺少有效周报，已发送卡片提醒")
            if report_url:
                summary_lines.append(f"周报链接: {report_url}")
            summary_lines.append("")
            continue

        _log("开始调用 AI 分析本周周报质量...")
        analysis = analyze_report_quality(
            ai_client,
            person_name=person_name,
            week_label=context.current_week_label,
            records=meaningful_records,
            stream_callback=_stream_log,
        )
        print("", flush=True)
        if analysis.get("_reasoning_content"):
            _log(f"AI 思考过程: {analysis['_reasoning_content']}")

        status = _text(analysis.get("status")).lower()
        headline = _text(analysis.get("headline"))
        summary = _text(analysis.get("summary"))

        if _needs_required_field_fix(meaningful_records):
            status = "need_improvement"
            if not headline:
                headline = "关键字段缺失"
            if not summary:
                summary = "本周周报缺少关键必填项，未达到可接受标准。"
            required_fix_suggestions: list[str] = []
            for fields in meaningful_records:
                task_name = _text(fields.get("任务描述")) or "该条记录"
                missing_fields = _missing_required_fields(fields)
                if "日期" in missing_fields:
                    required_fix_suggestions.append(f"请为“{task_name}”补写具体日期。")
                if "收获" in missing_fields:
                    required_fix_suggestions.append(f"请为“{task_name}”补写本次学习或任务收获。")
            analysis["_required_fix_suggestions"] = required_fix_suggestions

        if summary:
            _log(f"AI 总结: {summary}")

        if status == "need_improvement":
            _log("判断结果: 需要修改，准备发送建议消息")
            send_interactive_card(
                open_id,
                _build_improvement_card_with_link(person_name, context.current_week_label, analysis, report_url),
            )
            _log("消息发送完成")
            summary_lines.append(f"{person_name}: 周报已写，但需要修改，已发送卡片建议")
            if report_url:
                summary_lines.append(f"周报链接: {report_url}")
            if summary:
                summary_lines.append(summary)
            summary_lines.append("")
        else:
            _log("判断结果: 周报质量可接受，本次不发送消息")
            summary_lines.append(f"{person_name}: 周报质量可接受，未发送消息")
            if report_url:
                summary_lines.append(f"周报链接: {report_url}")
            if summary:
                summary_lines.append(summary)
            summary_lines.append("")

        _log(f"========== 完成 {person_name} ==========")

    output_path = _write_output(summary_lines, context.current_week_label)
    _log("")
    _log(f"全部处理完成，汇总文件: {output_path}")
    return output_path
