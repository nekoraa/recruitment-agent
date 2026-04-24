from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from weekly_bot.rubric import (
    LINK_REQUIRED_FIELDS,
    OPTIONAL_PARTICIPATION_FIELDS,
    SCORE_ITEMS,
    STRICT_PARTICIPATION_FIELDS,
    grade_for_score,
)


@dataclass
class WeeklyContext:
    now: datetime
    current_week_start: date
    current_week_end: date
    next_week_start: date
    current_week_label: str
    next_week_label: str


def get_week_context(now: datetime | None = None) -> WeeklyContext:
    current = now or datetime.now()
    current_week_start = current.date() - timedelta(days=current.weekday())
    current_week_end = current_week_start + timedelta(days=6)
    next_week_start = current_week_start + timedelta(days=7)
    current_week_label = format_week_label(current_week_start)
    next_week_label = format_week_label(next_week_start)
    return WeeklyContext(
        now=current,
        current_week_start=current_week_start,
        current_week_end=current_week_end,
        next_week_start=next_week_start,
        current_week_label=current_week_label,
        next_week_label=next_week_label,
    )


def format_week_label(day: date) -> str:
    iso_year, iso_week, _ = day.isocalendar()
    return f"{iso_year}年第{iso_week}周"


def parse_record_date(value: Any) -> date | None:
    if value in (None, "", {}):
        return None

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000).date()

    if isinstance(value, str):
        for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                continue

    return None


def record_belongs_to_week(fields: dict[str, Any], context: WeeklyContext) -> bool:
    status = _text(fields.get("状态"))
    if status == context.current_week_label:
        return True

    record_date = parse_record_date(fields.get("日期"))
    if record_date and context.current_week_start <= record_date <= context.current_week_end:
        return True

    return False


def summarize_report_record(fields: dict[str, Any]) -> str:
    task_desc = _text(fields.get("任务描述")) or "未填写任务"
    module_name = _text(fields.get("所属模块")) or "未填写模块"
    reward = _text(fields.get("收获"))
    remark = _text(fields.get("备注"))
    participation = _text(fields.get("是否参与"))
    file_link = _text(fields.get("文件链接"))
    record_date = parse_record_date(fields.get("日期"))
    date_text = record_date.strftime("%Y/%m/%d") if record_date else "未填写日期"

    parts = [date_text, module_name, task_desc]
    if participation:
        parts.append(f"是否参与: {participation}")
    if file_link:
        parts.append("已附文件链接")
    if reward:
        parts.append(f"收获: {reward}")
    if remark:
        parts.append(f"备注: {remark}")
    return " | ".join(parts)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _records_for_item(field_name: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [record for record in records if _text(record.get("任务描述")) == field_name]


def _has_reason(record: dict[str, Any]) -> bool:
    return bool(_text(record.get("备注")))


def _is_participating(record: dict[str, Any]) -> bool:
    value = _text(record.get("是否参与"))
    return value not in {"否", "不参与"}


def _all_records_not_participating(records: list[dict[str, Any]]) -> bool:
    if not records:
        return False
    return all(not _is_participating(record) for record in records)


def _fallback_min_score(score: float, max_score: int, applicable: bool, reason: str) -> float:
    if not applicable or score > 0:
        return score

    reason_text = reason.strip()
    if not reason_text:
        return score

    negative_keywords = ["未提交", "空白", "敷衍", "无关", "缺失", "没有内容", "零分"]
    if any(word in reason_text for word in negative_keywords):
        return 0.0

    return round(max_score * 0.6, 1)


def _apply_participation_rule(
    field_name: str,
    applicable: bool,
    score: float,
    reason: str,
    records: list[dict[str, Any]],
) -> tuple[bool, float, str]:
    item_records = _records_for_item(field_name, records)
    if not item_records:
        return applicable, score, reason

    not_participating_records = [record for record in item_records if not _is_participating(record)]
    if not not_participating_records:
        return applicable, score, reason

    if field_name in STRICT_PARTICIPATION_FIELDS:
        if any(_has_reason(record) for record in not_participating_records):
            return (
                False,
                0.0,
                "本周该课程项未参与，且已在备注中说明原因，按不适用处理。",
            )
        return (
            True,
            0.0,
            "是否参与填写为“否”但备注未说明原因，按规则记 0 分。",
        )

    if field_name in OPTIONAL_PARTICIPATION_FIELDS:
        return (
            False,
            0.0,
            "本周该非课程项未参与或本周无该任务，按不适用处理。",
        )

    return applicable, score, reason


def _apply_link_rule(
    field_name: str,
    applicable: bool,
    score: float,
    reason: str,
    records: list[dict[str, Any]],
    max_score: int,
) -> tuple[bool, float, str]:
    if field_name not in LINK_REQUIRED_FIELDS:
        return applicable, score, reason

    item_records = _records_for_item(field_name, records)
    participating_records = [record for record in item_records if _is_participating(record)]
    if not participating_records:
        return applicable, score, reason

    has_link = any(_text(record.get("文件链接")) for record in participating_records)
    if has_link:
        return applicable, score, reason

    capped_score = min(score, round(max_score * 0.6, 1))
    suffix = "参与了该项任务，但未提供文件链接，按规则降分处理。"
    merged_reason = f"{reason} {suffix}".strip() if reason else suffix
    return True, capped_score, merged_reason


def normalize_ai_result(
    ai_result: dict[str, Any],
    report_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_items = ai_result.get("items") or {}
    normalized_items: dict[str, dict[str, Any]] = {}
    total_a = 0.0
    total_b = 0.0
    report_records = report_records or []
    all_not_participating = _all_records_not_participating(report_records)

    for rubric_item in SCORE_ITEMS:
        payload = raw_items.get(rubric_item.field_name) or {}
        applicable = bool(payload.get("applicable", False))
        reason = _text(payload.get("reason"))
        try:
            score = float(payload.get("score", 0))
        except (TypeError, ValueError):
            score = 0.0

        if all_not_participating:
            applicable = True
            score = 0.0
            reason = "本周所有周报模板都仍为未参与，整周按 0 分处理。"
        else:
            applicable, score, reason = _apply_participation_rule(
                rubric_item.field_name,
                applicable,
                score,
                reason,
                report_records,
            )
            applicable, score, reason = _apply_link_rule(
                rubric_item.field_name,
                applicable,
                score,
                reason,
                report_records,
                rubric_item.max_score,
            )

        score = _fallback_min_score(score, rubric_item.max_score, applicable, reason)
        score = max(0.0, min(score, float(rubric_item.max_score)))

        if applicable:
            total_a += score
            total_b += rubric_item.max_score

        normalized_items[rubric_item.field_name] = {
            "applicable": applicable,
            "score": score,
            "max_score": rubric_item.max_score,
            "reason": reason or "未提供说明。",
        }

    provisional = None if total_b == 0 else round(90 * total_a / total_b, 1)
    return {
        "summary": _text(ai_result.get("summary")) or "AI 未提供总结",
        "suggestion": _text(ai_result.get("suggestion")) or "AI 未提供建议",
        "items": normalized_items,
        "A": round(total_a, 1),
        "B": round(total_b, 1),
        "provisional_score": provisional,
        "grade": grade_for_score(provisional),
    }


def build_score_record_fields(week_label: str, normalized_result: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {"周次": week_label}

    for field_name, payload in normalized_result["items"].items():
        if payload["applicable"]:
            fields[field_name] = f"{payload['score']:.1f}/{payload['max_score']} | {payload['reason']}"
        else:
            fields[field_name] = f"N/A | {payload['reason']}"

    provisional = normalized_result["provisional_score"]
    if provisional is None:
        total_text = "N/A（本周无有效考核项，待人工确认加减分）"
    else:
        total_text = f"{provisional:.1f}（未计人工加分/扣分）"

    fields["其它加分事项"] = "待人工填写"
    fields["扣分事项"] = "待人工填写"
    fields["总分"] = total_text
    fields["等级"] = normalized_result["grade"]
    fields["建议"] = (
        f"总结：{normalized_result['summary']}\n"
        f"建议：{normalized_result['suggestion']}\n"
        f"A={normalized_result['A']:.1f}, B={normalized_result['B']:.1f}"
    )
    return fields


def build_next_week_report_template(week_label: str) -> list[dict[str, Any]]:
    return [
        {
            "任务描述": "面试培训",
            "所属模块": "面试",
            "状态": week_label,
            "是否参与": "否",
        },
        {
            "任务描述": "日语培训",
            "所属模块": "日语",
            "状态": week_label,
            "是否参与": "否",
        },
        {
            "任务描述": "学习任务",
            "所属模块": "技术",
            "状态": week_label,
            "是否参与": "否",
        },
        {
            "任务描述": "简历优化",
            "所属模块": "面试",
            "状态": week_label,
            "是否参与": "否",
        },
        {
            "任务描述": "自我介绍优化",
            "所属模块": "面试",
            "状态": week_label,
            "是否参与": "否",
        },
        {
            "任务描述": "签证任务",
            "所属模块": "签证",
            "状态": week_label,
            "是否参与": "否",
        },
    ]
