import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from weekly_bot.ai_client import create_ai_client
from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.feishu_contacts import find_unique_open_id_by_name
from weekly_bot.feishu_messenger import send_interactive_card, send_text_message
from weekly_bot.manager_summary_ai import summarize_training_week
from weekly_bot.settings import (
    ADMIN_RECEIVE_ID,
    SCORE_APP_TOKEN,
    SCORE_TEMPLATE_TABLE_ID,
    WEEKLY_OUTPUT_DIR,
    WEEKLY_SUMMARY_RECEIVER_NAMES,
)


def _log(message: str) -> None:
    print(message, flush=True)


def _stream_log(chunk: str) -> None:
    print(chunk, end="", flush=True)


def _normalize_name(value: Any) -> str:
    return str(value or "").replace("\u3000", " ").strip()


def _week_context(now: datetime | None = None) -> tuple[str, datetime, datetime]:
    current = now or datetime.now()
    week_start = current - timedelta(days=current.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()
    return f"{iso_year}年第{iso_week}周", week_start, week_end


def _find_current_week_score_record(records: list[dict[str, Any]], week_label: str) -> dict[str, Any] | None:
    for item in records:
        fields = item.get("fields", {})
        if str(fields.get("周次") or "").strip() == week_label:
            return fields
    return None


def _score_value_from_text(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _status_for_person(score_value: float | None) -> str:
    if score_value is None:
        return "未评分"
    if score_value >= 90:
        return "积极"
    if score_value >= 80:
        return "稳定"
    return "需关注"


def _build_people_snapshots(feishu: FeishuBitableService, week_label: str) -> list[dict[str, Any]]:
    score_tables = feishu.list_tables(SCORE_APP_TOKEN)

    score_table_map: dict[str, dict[str, Any]] = {}
    for table in score_tables:
        table_id = str(table.get("table_id") or "").strip()
        name = _normalize_name(table.get("name"))
        if not name or table_id == SCORE_TEMPLATE_TABLE_ID or name == "评分表模板":
            continue
        score_table_map[name] = table

    people: list[dict[str, Any]] = []
    for name in sorted(score_table_map):
        score_fields: dict[str, Any] | None = None
        score_table = score_table_map.get(name)
        if score_table:
            score_records = feishu.list_records(SCORE_APP_TOKEN, str(score_table["table_id"]))
            score_fields = _find_current_week_score_record(score_records, week_label)

        score_text = str((score_fields or {}).get("总分") or "未评分").strip()
        grade_text = str((score_fields or {}).get("等级") or "待定").strip()
        advice_text = str((score_fields or {}).get("建议") or "").strip()
        score_value = _score_value_from_text(score_text)

        people.append(
            {
                "name": name,
                "score": score_text,
                "score_value": score_value,
                "grade": grade_text,
                "status": _status_for_person(score_value),
                "score_advice": advice_text[:300],
            }
        )

    return people


def _build_metrics(people: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [item for item in people if item["score_value"] is not None]
    excellent = [item for item in scored if item["score_value"] >= 90]
    attention = [item for item in scored if item["score_value"] < 80]
    unscored = [item for item in people if item["score_value"] is None]
    avg_score = round(sum(item["score_value"] for item in scored) / len(scored), 1) if scored else None
    return {
        "total_people": len(people),
        "scored_people": len(scored),
        "unscored_people": len(unscored),
        "excellent_people": len(excellent),
        "attention_people": len(attention),
        "average_score": avg_score,
    }


def _coerce_people_for_card(payload_people: list[dict[str, Any]], people: list[dict[str, Any]]) -> list[dict[str, str]]:
    payload_map = {str(item.get("name") or "").strip(): item for item in payload_people if item.get("name")}
    rows: list[dict[str, str]] = []
    for person in people:
        merged = payload_map.get(person["name"], {})
        rows.append(
            {
                "name": person["name"],
                "score": str(merged.get("score") or person["score"]),
                "grade": str(merged.get("grade") or person["grade"]),
                "status": str(merged.get("status") or person["status"]),
                "note": str(merged.get("note") or "").strip(),
            }
        )
    return rows


def _bullet_lines(items: list[str], fallback: str) -> str:
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    if not cleaned:
        return f"- {fallback}"
    return "\n".join(f"- {item}" for item in cleaned)


def _metric_panel(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    avg_score = metrics["average_score"] if metrics["average_score"] is not None else "暂无"
    return [
        {
            "tag": "column_set",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "elements": [{"tag": "markdown", "content": f"**总人数**\n{metrics['total_people']}"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "elements": [{"tag": "markdown", "content": f"**已评分**\n{metrics['scored_people']}"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "elements": [{"tag": "markdown", "content": f"**未评分**\n{metrics['unscored_people']}"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 1,
                    "elements": [{"tag": "markdown", "content": f"**平均分**\n{avg_score}"}],
                },
            ],
        }
    ]


def _score_table_elements(people: list[dict[str, str]]) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {"tag": "lark_md", "content": "**评分表**"},
        },
        {
            "tag": "column_set",
            "columns": [
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 2,
                    "elements": [{"tag": "markdown", "content": "**姓名**"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 3,
                    "elements": [{"tag": "markdown", "content": "**总分**"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 2,
                    "elements": [{"tag": "markdown", "content": "**等级**"}],
                },
                {
                    "tag": "column",
                    "width": "weighted",
                    "weight": 2,
                    "elements": [{"tag": "markdown", "content": "**状态**"}],
                },
            ],
        },
    ]

    if not people:
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": "暂无评分数据"}]})
        return elements

    for item in people:
        elements.append(
            {
                "tag": "column_set",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 2,
                        "elements": [{"tag": "markdown", "content": item["name"] or "-"}],
                    },
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 3,
                        "elements": [{"tag": "markdown", "content": item["score"] or "-"}],
                    },
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 2,
                        "elements": [{"tag": "markdown", "content": item["grade"] or "-"}],
                    },
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 2,
                        "elements": [{"tag": "markdown", "content": item["status"] or "-"}],
                    },
                ],
            }
        )
        if item.get("note"):
            elements.append(
                {
                    "tag": "note",
                    "elements": [{"tag": "plain_text", "content": f"{item['name']}：{item['note']}"}],
                }
            )

    return elements


def _build_summary_card(week_label: str, payload: dict[str, Any], metrics: dict[str, Any], people: list[dict[str, Any]]) -> dict[str, Any]:
    title = str(payload.get("headline") or f"{week_label}培训周总结").strip()
    summary = str(payload.get("summary") or "本周已完成培训情况汇总。").strip()
    overall_status = str(payload.get("overall_status") or "稳定").strip()
    people_rows = _coerce_people_for_card(payload.get("people") or [], people)

    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**总体判断**：{summary}\n**整体状态**：{overall_status}",
            },
        },
        {"tag": "hr"},
        *_metric_panel(metrics),
        {"tag": "hr"},
        *_score_table_elements(people_rows),
        {"tag": "hr"},
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": "**本周亮点**\n" + _bullet_lines(payload.get("highlights") or [], "暂无突出亮点"),
            },
        },
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": "**风险与关注点**\n" + _bullet_lines(payload.get("risks") or [], "暂无明显风险"),
            },
        },
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": "**管理建议**\n" + _bullet_lines(payload.get("manager_actions") or [], "暂无额外建议"),
            },
        },
    ]

    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "template": "turquoise",
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": elements,
    }


def _resolve_receivers() -> tuple[list[str], list[str]]:
    receive_ids: list[str] = []
    unresolved_names: list[str] = []

    if ADMIN_RECEIVE_ID:
        receive_ids.append(ADMIN_RECEIVE_ID)

    for name in WEEKLY_SUMMARY_RECEIVER_NAMES:
        open_id = find_unique_open_id_by_name(name)
        if not open_id:
            unresolved_names.append(name)
            continue
        if open_id not in receive_ids:
            receive_ids.append(open_id)

    return receive_ids, unresolved_names


def resolve_summary_receivers(
    *,
    admin_receive_id: str | None = None,
    receiver_names: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    receive_ids: list[str] = []
    unresolved_names: list[str] = []

    if admin_receive_id:
        receive_ids.append(admin_receive_id)

    effective_names = receiver_names if receiver_names is not None else WEEKLY_SUMMARY_RECEIVER_NAMES
    for name in effective_names:
        open_id = find_unique_open_id_by_name(name)
        if not open_id:
            unresolved_names.append(name)
            continue
        if open_id not in receive_ids:
            receive_ids.append(open_id)

    return receive_ids, unresolved_names


def _write_output_file(
    week_label: str,
    metrics: dict[str, Any],
    payload: dict[str, Any],
    people: list[dict[str, Any]],
    unresolved: list[str],
) -> Path:
    WEEKLY_OUTPUT_DIR.mkdir(exist_ok=True)
    safe_name = week_label.replace("年第", "_").replace("周", "week")
    target = WEEKLY_OUTPUT_DIR / f"{safe_name}_manager_summary.txt"

    lines = [
        f"周次: {week_label}",
        f"标题: {payload.get('headline', '')}",
        f"整体总结: {payload.get('summary', '')}",
        f"整体状态: {payload.get('overall_status', '')}",
        f"总人数: {metrics['total_people']}",
        f"已评分: {metrics['scored_people']}",
        f"未评分: {metrics['unscored_people']}",
        f"平均分: {metrics['average_score']}",
        "",
        "评分表:",
    ]
    for item in _coerce_people_for_card(payload.get("people") or [], people):
        lines.append(f"- {item['name']} | {item['score']} | {item['grade']} | {item['status']} | {item['note']}")
    lines.extend(
        [
            "",
            "本周亮点:",
            *[f"- {item}" for item in payload.get("highlights", [])],
            "",
            "风险与关注点:",
            *[f"- {item}" for item in payload.get("risks", [])],
            "",
            "管理建议:",
            *[f"- {item}" for item in payload.get("manager_actions", [])],
        ]
    )
    if unresolved:
        lines.extend(["", "未解析到 open_id 的收件人:"])
        lines.extend(f"- {name}" for name in unresolved)

    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def run_manager_weekly_summary(
    *,
    admin_receive_id: str | None = None,
    receiver_names: list[str] | None = None,
) -> Path:
    week_label, _week_start, _week_end = _week_context()
    feishu = FeishuBitableService()
    ai_client = create_ai_client()

    _log(f"执行周次: {week_label}")
    _log("开始读取评分表...")
    people = _build_people_snapshots(feishu, week_label)
    metrics = _build_metrics(people)

    _log(f"共汇总 {metrics['total_people']} 人，已评分 {metrics['scored_people']} 人，未评分 {metrics['unscored_people']} 人")
    for item in people:
        _log(f"- {item['name']} | {item['score']} | {item['grade']} | {item['status']}")

    _log("开始调用 AI 生成管理周总结...")
    payload = summarize_training_week(
        ai_client,
        week_label=week_label,
        people=people,
        metrics=metrics,
        stream_callback=_stream_log,
    )
    print("", flush=True)
    if payload.get("_reasoning_content"):
        _log("AI 思考过程:")
        _log(payload["_reasoning_content"])

    card = _build_summary_card(week_label, payload, metrics, people)
    receive_ids, unresolved_names = resolve_summary_receivers(
        admin_receive_id=admin_receive_id if admin_receive_id is not None else ADMIN_RECEIVE_ID,
        receiver_names=receiver_names,
    )

    if unresolved_names and ADMIN_RECEIVE_ID:
        send_text_message(
            ADMIN_RECEIVE_ID,
            "周总结收件人有以下名字未解析到 open_id：\n" + "\n".join(f"- {name}" for name in unresolved_names),
        )

    if not receive_ids:
        raise RuntimeError("未找到可发送周总结的接收人，请检查 FEISHU_TEST_RECEIVE_ID 或 WEEKLY_SUMMARY_RECEIVER_NAMES")

    _log(f"开始发送周总结卡片，接收人数量: {len(receive_ids)}")
    for receive_id in receive_ids:
        send_interactive_card(receive_id, card)
        _log(f"已发送给: {receive_id}")

    output_path = _write_output_file(week_label, metrics, payload, people, unresolved_names)
    _log(f"周总结已写入: {output_path}")
    return output_path
