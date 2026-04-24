from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.scoring import WeeklyContext, format_week_label, record_belongs_to_week, summarize_report_record
from weekly_bot.settings import (
    PEOPLE_STATUS_APP_TOKEN,
    PEOPLE_STATUS_TABLE_ID,
    PEOPLE_STATUS_VIEW_ID,
    REPORT_APP_TOKEN,
    SCORE_APP_TOKEN,
    SCORE_TEMPLATE_TABLE_ID,
    SKIP_REPORT_TABLES,
)

REQUIRED_REPORT_FIELDS = {"任务描述", "所属模块", "状态", "日期", "备注", "收获", "是否参与"}


def week_label_from_date(date_value: datetime) -> str:
    week_start = date_value - timedelta(days=date_value.weekday())
    iso_year, iso_week, _ = week_start.isocalendar()
    return f"{iso_year}年第{iso_week}周"


def parse_week_label(text: str) -> tuple[int, int] | None:
    match = re.search(r"(\d{4})\s*年\s*第\s*(\d{1,2})\s*周", text)
    if not match:
        return None
    year = int(match.group(1))
    week = int(match.group(2))
    return year, week


def normalize_week_label(text: str, *, fallback: str | None = None) -> str:
    parsed = parse_week_label(text)
    if not parsed:
        if fallback:
            return fallback
        return week_label_from_date(datetime.now())
    year, week = parsed
    return f"{year}年第{week}周"


def list_score_tables(feishu: FeishuBitableService | None = None) -> list[dict[str, Any]]:
    client = feishu or FeishuBitableService()
    tables = client.list_tables(SCORE_APP_TOKEN)
    results: list[dict[str, Any]] = []
    for table in tables:
        if str(table.get("table_id") or "").strip() == SCORE_TEMPLATE_TABLE_ID:
            continue
        name = str(table.get("name") or "").strip()
        if not name or name == "评分表模板":
            continue
        results.append(table)
    return results


def list_report_tables(feishu: FeishuBitableService | None = None) -> list[dict[str, Any]]:
    client = feishu or FeishuBitableService()
    tables = client.list_tables(REPORT_APP_TOKEN)
    results: list[dict[str, Any]] = []
    for table in tables:
        name = str(table.get("name") or "").strip()
        if not name:
            continue
        if name in SKIP_REPORT_TABLES:
            continue
        fields = client.list_fields(REPORT_APP_TOKEN, str(table.get("table_id") or ""))
        field_names = {str(item.get("field_name") or "").strip() for item in fields if item.get("field_name")}
        if not REQUIRED_REPORT_FIELDS.issubset(field_names):
            continue
        results.append(table)
    return results


def get_scores_for_week(
    week_label: str,
    *,
    feishu: FeishuBitableService | None = None,
) -> list[dict[str, Any]]:
    client = feishu or FeishuBitableService()
    normalized = normalize_week_label(week_label)
    results: list[dict[str, Any]] = []
    for table in list_score_tables(client):
        table_id = str(table.get("table_id") or "")
        name = str(table.get("name") or "").strip()
        records = client.list_records(SCORE_APP_TOKEN, table_id)
        fields = _find_week_record_fields(records, normalized)
        if not fields:
            results.append({"name": name, "week": normalized, "score": None, "grade": None, "advice": ""})
            continue
        results.append(
            {
                "name": name,
                "week": normalized,
                "score": fields.get("总分"),
                "grade": fields.get("等级"),
                "advice": fields.get("建议") or "",
            }
        )
    return results


def get_reports_for_week(
    week_label: str,
    *,
    feishu: FeishuBitableService | None = None,
) -> list[dict[str, Any]]:
    client = feishu or FeishuBitableService()
    normalized = normalize_week_label(week_label)
    context = _context_from_week_label(normalized)
    results: list[dict[str, Any]] = []
    for table in list_report_tables(client):
        table_id = str(table.get("table_id") or "")
        name = str(table.get("name") or "").strip()
        records = client.list_records(REPORT_APP_TOKEN, table_id)
        week_records: list[dict[str, Any]] = []
        summaries: list[str] = []
        for record in records:
            fields = record.get("fields", {}) or {}
            if record_belongs_to_week(fields, context):
                week_records.append(record)
                summaries.append(summarize_report_record(fields))
        results.append(
            {
                "name": name,
                "week": normalized,
                "record_count": len(week_records),
                "summaries": summaries,
            }
        )
    return results


def get_scores_for_week_range(
    start_week: str,
    end_week: str,
    *,
    feishu: FeishuBitableService | None = None,
) -> dict[str, list[dict[str, Any]]]:
    client = feishu or FeishuBitableService()
    start = parse_week_label(start_week)
    end = parse_week_label(end_week)
    if not start or not end:
        raise ValueError("周次格式错误，示例：2026年第15周")
    start_year, start_num = start
    end_year, end_num = end
    if (start_year, start_num) > (end_year, end_num):
        start_year, end_year = end_year, start_year
        start_num, end_num = end_num, start_num

    weeks: list[str] = []
    year, week = start_year, start_num
    while (year, week) <= (end_year, end_num):
        weeks.append(f"{year}年第{week}周")
        week += 1
        if week > 53:
            week = 1
            year += 1

    results: dict[str, list[dict[str, Any]]] = {}
    for week_label in weeks:
        results[week_label] = get_scores_for_week(week_label, feishu=client)
    return results


def week_label_from_text(text: str) -> str:
    parsed = parse_week_label(text)
    if parsed:
        year, week = parsed
        return f"{year}年第{week}周"
    return week_label_from_date(datetime.now())


def query_people_status(
    *,
    feishu: FeishuBitableService | None = None,
    available_only: bool = False,
    skills: list[str] | None = None,
    name_keyword: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    client = feishu or FeishuBitableService()
    records = client.list_records(PEOPLE_STATUS_APP_TOKEN, PEOPLE_STATUS_TABLE_ID)
    normalized_skills = [item.strip().lower() for item in (skills or []) if str(item).strip()]
    normalized_keyword = name_keyword.strip().lower()
    limit = max(1, min(int(limit or 50), 100))

    matched: list[dict[str, Any]] = []
    for item in records:
        fields = item.get("fields", {}) or {}
        row = _build_people_status_row(fields)
        if available_only and not row["is_available"]:
            continue
        if normalized_skills:
            row_skills = {value.lower() for value in row["skills"]}
            if not all(skill in row_skills for skill in normalized_skills):
                continue
        if normalized_keyword and normalized_keyword not in row["name"].lower():
            continue
        matched.append(row)
        if len(matched) >= limit:
            break

    table_url = client.build_table_url(PEOPLE_STATUS_APP_TOKEN, PEOPLE_STATUS_TABLE_ID, PEOPLE_STATUS_VIEW_ID or None)
    summary = {
        "total_records": len(records),
        "matched_records": len(matched),
        "available_records": len([item for item in matched if item["is_available"]]),
        "filters": {
            "available_only": available_only,
            "skills": normalized_skills,
            "name_keyword": normalized_keyword,
            "limit": limit,
        },
    }
    return {"summary": summary, "rows": matched, "table_url": table_url}


def _context_from_week_label(week_label: str) -> WeeklyContext:
    parsed = parse_week_label(week_label)
    if not parsed:
        now = datetime.now()
        return WeeklyContext(
            now=now,
            current_week_start=now.date() - timedelta(days=now.weekday()),
            current_week_end=now.date() - timedelta(days=now.weekday()) + timedelta(days=6),
            next_week_start=now.date() - timedelta(days=now.weekday()) + timedelta(days=7),
            current_week_label=week_label_from_date(now),
            next_week_label=week_label_from_date(now + timedelta(days=7)),
        )
    year, week = parsed
    week_start = datetime.fromisocalendar(year, week, 1).date()
    week_end = week_start + timedelta(days=6)
    next_week_start = week_start + timedelta(days=7)
    return WeeklyContext(
        now=datetime.now(),
        current_week_start=week_start,
        current_week_end=week_end,
        next_week_start=next_week_start,
        current_week_label=week_label,
        next_week_label=format_week_label(next_week_start),
    )


def _find_week_record_fields(records: list[dict[str, Any]], week_label: str) -> dict[str, Any] | None:
    for item in records:
        fields = item.get("fields", {}) or {}
        if str(fields.get("周次") or "").strip() == week_label:
            return fields
    return None


def _build_people_status_row(fields: dict[str, Any]) -> dict[str, Any]:
    name = _first_non_empty(fields, ["名称", "姓名", "Name", "name"])
    availability = _first_non_empty(fields, ["是否可用", "可用状态", "状态", "Availability"])
    skills = _field_values(fields, ["技术栈", "技能", "Skills", "skill"])
    proactivity = _first_non_empty(fields, ["积极性", "主动性", "Proactivity"])
    capability = _first_non_empty(fields, ["技能能力", "能力", "Capability"])
    note = _first_non_empty(fields, ["备注", "说明", "Note", "note"])

    availability_lower = availability.lower()
    is_available = ("可安排" in availability) or ("available" in availability_lower)

    return {
        "name": name,
        "availability": availability,
        "is_available": is_available,
        "skills": skills,
        "proactivity": proactivity,
        "capability": capability,
        "note": note,
    }


def _first_non_empty(fields: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        if key in fields:
            value = _normalize_field_value(fields.get(key))
            if value:
                return value
    return ""


def _field_values(fields: dict[str, Any], keys: list[str]) -> list[str]:
    for key in keys:
        if key in fields:
            return _normalize_list_field(fields.get(key))
    return []


def _normalize_field_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value).strip()
    if isinstance(value, list):
        values = _normalize_list_field(value)
        return ", ".join(values).strip()
    if isinstance(value, dict):
        for candidate in ("text", "name", "value"):
            text = str(value.get(candidate) or "").strip()
            if text:
                return text
        return ""
    return str(value).strip()


def _normalize_list_field(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.replace("，", ",").replace("、", ",")
        return [item.strip() for item in text.split(",") if item.strip()]
    if isinstance(value, list):
        items: list[str] = []
        for element in value:
            text = _normalize_field_value(element)
            if not text:
                continue
            parts = [part.strip() for part in text.replace("，", ",").replace("、", ",").split(",")]
            items.extend([part for part in parts if part])
        return items
    text = _normalize_field_value(value)
    return [text] if text else []
