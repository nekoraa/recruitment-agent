from pathlib import Path
from typing import Any

from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.scoring import build_next_week_report_template, get_week_context
from weekly_bot.settings import REPORT_APP_TOKEN, WEEKLY_OUTPUT_DIR
from weekly_bot.weekly_tools import list_report_tables


def _log(message: str) -> None:
    print(message, flush=True)


def _normalize_name(value: Any) -> str:
    return str(value or "").replace("\u3000", " ").strip()


def _report_template_exists(records: list[dict[str, Any]], week_label: str, task_name: str) -> bool:
    for item in records:
        fields = item.get("fields", {}) or {}
        if fields.get("状态") == week_label and fields.get("任务描述") == task_name:
            return True
    return False


def _filter_fields_by_existing(template_fields: dict[str, Any], existing_field_names: set[str]) -> dict[str, Any]:
    return {key: value for key, value in template_fields.items() if key in existing_field_names}


def _write_output(summary_lines: list[str], week_label: str) -> Path:
    WEEKLY_OUTPUT_DIR.mkdir(exist_ok=True)
    safe_name = week_label.replace("年第", "_").replace("周", "week")
    path = WEEKLY_OUTPUT_DIR / f"{safe_name}_template_seed.txt"
    path.write_text("\n".join(summary_lines), encoding="utf-8")
    return path


def create_current_week_report_templates() -> Path:
    context = get_week_context()
    feishu = FeishuBitableService()
    active_report_tables = list_report_tables(feishu)
    template_rows = build_next_week_report_template(context.current_week_label)

    summary_lines = [
        f"执行时间: {context.now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"模板周次: {context.current_week_label}",
        "",
    ]

    for index, report_table in enumerate(active_report_tables, start=1):
        person_name = _normalize_name(report_table.get("name"))
        table_id = str(report_table.get("table_id") or "").strip()
        _log(f"[{index}/{len(active_report_tables)}] 处理 {person_name}")

        feishu.ensure_single_select_option(
            app_token=REPORT_APP_TOKEN,
            table_id=table_id,
            field_name="状态",
            option_name=context.current_week_label,
        )

        existing_records = feishu.list_records(REPORT_APP_TOKEN, table_id)
        report_field_names = {
            item.get("field_name")
            for item in feishu.list_fields(REPORT_APP_TOKEN, table_id)
            if item.get("field_name")
        }

        created_count = 0
        skipped_count = 0
        for row in template_rows:
            task_name = str(row.get("任务描述") or "")
            if _report_template_exists(existing_records, context.current_week_label, task_name):
                skipped_count += 1
                continue
            filtered_row = _filter_fields_by_existing(row, report_field_names)
            feishu.create_record(REPORT_APP_TOKEN, table_id, filtered_row)
            created_count += 1

        report_url = feishu.get_table_url(REPORT_APP_TOKEN, table_id)
        summary_lines.append(
            f"{person_name}: 新建 {created_count} 条，跳过 {skipped_count} 条，周报链接: {report_url}"
        )

    output_path = _write_output(summary_lines, context.current_week_label)
    _log(f"已完成，汇总文件: {output_path}")
    return output_path
