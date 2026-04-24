from pathlib import Path
from typing import Any

from weekly_bot.ai_client import create_ai_client, evaluate_weekly_report
from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.feishu_messenger import send_text_message
from weekly_bot.scoring import (
    build_next_week_report_template,
    build_score_record_fields,
    get_week_context,
    normalize_ai_result,
    record_belongs_to_week,
    summarize_report_record,
)
from weekly_bot.settings import (
    ADMIN_RECEIVE_ID,
    REPORT_APP_TOKEN,
    SCORE_APP_TOKEN,
    SCORE_TEMPLATE_TABLE_ID,
    WEEKLY_OUTPUT_DIR,
)
from weekly_bot.weekly_tools import list_report_tables


def _normalize_name(value: Any) -> str:
    return str(value or "").replace("\u3000", " ").strip()


def _find_table_by_name(tables: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    normalized = _normalize_name(name)
    return next((table for table in tables if _normalize_name(table.get("name")) == normalized), None)


def _find_record_for_upsert(records: list[dict[str, Any]], week_label: str) -> str | None:
    empty_record_id = None
    for item in records:
        fields = item.get("fields", {})
        if not fields and not empty_record_id:
            empty_record_id = item["record_id"]
        if fields.get("周次") == week_label:
            return item["record_id"]
    return empty_record_id


def _report_template_exists(records: list[dict[str, Any]], week_label: str, task_name: str) -> bool:
    for item in records:
        fields = item.get("fields", {})
        if fields.get("状态") == week_label and fields.get("任务描述") == task_name:
            return True
    return False


def _write_summary(summary_lines: list[str], week_label: str) -> Path:
    WEEKLY_OUTPUT_DIR.mkdir(exist_ok=True)
    safe_name = week_label.replace("年第", "_").replace("周", "week")
    target = WEEKLY_OUTPUT_DIR / f"{safe_name}_review.txt"
    target.write_text("\n".join(summary_lines), encoding="utf-8")
    return target


def _log(message: str) -> None:
    print(message, flush=True)


def _stream_log(chunk: str) -> None:
    print(chunk, end="", flush=True)


def _filter_fields_by_existing(template_fields: dict[str, Any], existing_field_names: set[str]) -> dict[str, Any]:
    return {key: value for key, value in template_fields.items() if key in existing_field_names}


def _notify_admin(text: str) -> None:
    if not ADMIN_RECEIVE_ID:
        return
    try:
        send_text_message(ADMIN_RECEIVE_ID, text)
    except Exception as exc:
        _log(f"管理员消息发送失败: {exc}")


def _notify_admin_error(person_name: str, stage: str, exc: Exception) -> None:
    _notify_admin(
        "\n".join(
            [
                "周报评分流程异常",
                f"人员: {person_name}",
                f"阶段: {stage}",
                f"错误: {exc}",
            ]
        )
    )


def _notify_admin_score(person_name: str, normalized: dict[str, Any]) -> None:
    _notify_admin(
        "\n".join(
            [
                "周报评分结果",
                f"人员: {person_name}",
                f"基础得分A: {normalized['A']}",
                f"基础标准分B: {normalized['B']}",
                f"基础结果: {normalized['provisional_score']}",
                f"等级: {normalized['grade']}",
                f"总结: {normalized['summary']}",
                f"建议: {normalized['suggestion']}",
            ]
        )
    )


def run_weekly_review() -> Path:
    context = get_week_context()
    feishu = FeishuBitableService()
    ai_client = create_ai_client()

    _log(f"执行时间: {context.now.strftime('%Y-%m-%d %H:%M:%S')}")
    _log(f"本周周次: {context.current_week_label}")
    _log(f"下周周次: {context.next_week_label}")
    _log("开始读取飞书数据表...")

    report_tables = list_report_tables(feishu)
    score_tables = feishu.list_tables(SCORE_APP_TOKEN)
    score_table_map = {}
    for table in score_tables:
        if not table.get("name"):
            continue
        if str(table.get("table_id", "")).strip() == SCORE_TEMPLATE_TABLE_ID:
            continue
        normalized_name = _normalize_name(table.get("name"))
        if normalized_name == "评分表模板":
            continue
        score_table_map[normalized_name] = table
    active_report_tables = report_tables

    _log(f"周报表人数: {len(active_report_tables)}")
    _log(f"评分表人数: {len(score_table_map)}")

    summary_lines = [
        f"执行时间: {context.now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"本周周次: {context.current_week_label}",
        f"下周周次: {context.next_week_label}",
        "",
        "评分表匹配结果:",
    ]

    for report_table in active_report_tables:
        person_name = _normalize_name(report_table["name"])
        if person_name in score_table_map:
            summary_lines.append(f"- {person_name}: 已匹配评分表")
        else:
            summary_lines.append(f"- {person_name}: 未找到同名评分表，将按模板自动创建")
    summary_lines.append("")

    for index, report_table in enumerate(active_report_tables, start=1):
        person_name = _normalize_name(report_table["name"])
        report_table_id = str(report_table["table_id"])
        _log("")
        _log(f"========== [{index}/{len(active_report_tables)}] 开始处理 {person_name} ==========")
        _log(f"周报表 ID: {report_table_id}")

        try:
            score_table = score_table_map.get(person_name)
            if not score_table:
                _log("评分表不存在，按模板创建...")
                created = feishu.create_table_from_template(
                    app_token=SCORE_APP_TOKEN,
                    template_table_id=SCORE_TEMPLATE_TABLE_ID,
                    table_name=person_name,
                )
                score_table_id = str(created["data"]["table_id"])
                score_table = {"name": person_name, "table_id": score_table_id}
                score_table_map[person_name] = score_table
                _log(f"评分表已创建: {score_table_id}")
                _notify_admin(f"{person_name}: 评分表不存在，已按模板自动创建。")
            else:
                score_table_id = str(score_table["table_id"])
                _log(f"已匹配评分表: {score_table_id}")

            all_report_records = feishu.list_records(REPORT_APP_TOKEN, report_table_id)
            _log(f"已读取 {len(all_report_records)} 条周报记录")

            current_week_records = []
            for item in all_report_records:
                fields = item.get("fields", {})
                if fields and record_belongs_to_week(fields, context):
                    current_week_records.append(fields)

            _log(f"筛出本周记录 {len(current_week_records)} 条")
            for fields in current_week_records:
                _log(f"  - {summarize_report_record(fields)}")

            summary_lines.append(f"{person_name}:")
            if current_week_records:
                for fields in current_week_records:
                    summary_lines.append(f"- {summarize_report_record(fields)}")
            else:
                summary_lines.append("- 本周无有效周报记录")
            summary_lines.append("")

            _log("开始调用 AI 评分...")
            ai_result = evaluate_weekly_report(
                ai_client,
                person_name=person_name,
                week_label=context.current_week_label,
                report_records=current_week_records,
                stream_callback=_stream_log,
            )
            print("", flush=True)
            _log("AI 原始输出完成。")
            if ai_result.get("_reasoning_content"):
                _log("AI 完整思考过程:")
                _log(ai_result["_reasoning_content"])
            if ai_result.get("analysis_steps"):
                _log("AI 可见分析过程:")
                for step in ai_result["analysis_steps"]:
                    _log(f"  - {step}")

            normalized = normalize_ai_result(ai_result, current_week_records)
            _log("AI 结构化评分结果:")
            for field_name, payload in normalized["items"].items():
                _log(
                    f"  - {field_name}: applicable={payload['applicable']}, "
                    f"score={payload['score']}/{payload['max_score']}, reason={payload['reason']}"
                )
            _log(
                f"基础分汇总: A={normalized['A']}, B={normalized['B']}, "
                f"基础结果={normalized['provisional_score']}, 等级={normalized['grade']}"
            )
            _notify_admin_score(person_name, normalized)

            score_fields = build_score_record_fields(context.current_week_label, normalized)
            score_records = feishu.list_records(SCORE_APP_TOKEN, score_table_id)
            upsert_record_id = _find_record_for_upsert(score_records, context.current_week_label)
            if upsert_record_id:
                _log(f"更新评分记录: {upsert_record_id}")
                feishu.update_record(SCORE_APP_TOKEN, score_table_id, upsert_record_id, score_fields)
            else:
                _log("创建新的评分记录")
                feishu.create_record(SCORE_APP_TOKEN, score_table_id, score_fields)

            _log(f"确保周报状态字段包含下周选项: {context.next_week_label}")
            feishu.ensure_single_select_option(
                app_token=REPORT_APP_TOKEN,
                table_id=report_table_id,
                field_name="状态",
                option_name=context.next_week_label,
            )

            next_week_template = build_next_week_report_template(context.next_week_label)
            report_field_names = {
                item.get("field_name")
                for item in feishu.list_fields(REPORT_APP_TOKEN, report_table_id)
                if item.get("field_name")
            }
            _log("开始创建下周周报模板...")
            for item in next_week_template:
                task_name = str(item["任务描述"])
                if _report_template_exists(all_report_records, context.next_week_label, task_name):
                    _log(f"  - 跳过 {task_name}，模板已存在")
                    continue
                filtered_item = _filter_fields_by_existing(item, report_field_names)
                missing_fields = sorted(set(item.keys()) - set(filtered_item.keys()))
                if missing_fields:
                    _log(f"  - {task_name} 跳过不存在字段: {', '.join(missing_fields)}")
                feishu.create_record(REPORT_APP_TOKEN, report_table_id, filtered_item)
                _log(f"  - 已创建 {task_name}")

            _log(f"========== 完成 {person_name} ==========")
        except Exception as exc:
            _log(f"{person_name} 处理失败: {exc}")
            _notify_admin_error(person_name, "周报评分主流程", exc)
            summary_lines.append(f"{person_name}: 处理失败 - {exc}")
            summary_lines.append("")
            _log(f"========== 跳过 {person_name}，继续处理下一人 ==========")

    output_path = _write_summary(summary_lines, context.current_week_label)
    _log("")
    _log(f"全部处理完成，汇总文件: {output_path}")
    return output_path
