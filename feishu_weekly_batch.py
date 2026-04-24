import json
from datetime import date, datetime, timedelta
from pathlib import Path

from feishu_api.auth import get_tenant_access_token
from feishu_api.config import APP_TOKEN, BASE_DIR, require_base_env

try:
    import lark_oapi as lark
    from lark_oapi.api.bitable.v1 import (
        AppTableRecord,
        CreateAppTableRecordRequest,
        CreateAppTableRecordResponse,
        ListAppTableRecordRequest,
        ListAppTableRecordResponse,
        ListAppTableRequest,
        ListAppTableResponse,
    )
except ImportError as exc:
    raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc


SUMMARY_DIR = BASE_DIR / "weekly_reports"
SKIP_TABLE_NAMES = {"示例"}


def create_client() -> lark.Client:
    return (
        lark.Client.builder()
        .enable_set_token(True)
        .log_level(lark.LogLevel.INFO)
        .build()
    )


def create_request_option(tenant_access_token: str) -> lark.RequestOption:
    return (
        lark.RequestOption.builder()
        .tenant_access_token(tenant_access_token)
        .build()
    )


def list_tables(client: lark.Client, option: lark.RequestOption) -> list[dict]:
    request: ListAppTableRequest = (
        ListAppTableRequest.builder()
        .app_token(APP_TOKEN)
        .page_size(100)
        .build()
    )
    response: ListAppTableResponse = client.bitable.v1.app_table.list(request, option)

    if not response.success():
        raise RuntimeError(
            f"获取数据表列表失败: code={response.code}, msg={response.msg}, "
            f"log_id={response.get_log_id()}, resp={response.raw.content}"
        )

    payload = json.loads(response.raw.content)
    return payload.get("data", {}).get("items", [])


def list_records(client: lark.Client, option: lark.RequestOption, table_id: str) -> list[dict]:
    request: ListAppTableRecordRequest = (
        ListAppTableRecordRequest.builder()
        .app_token(APP_TOKEN)
        .table_id(table_id)
        .page_size(500)
        .build()
    )
    response: ListAppTableRecordResponse = client.bitable.v1.app_table_record.list(request, option)

    if not response.success():
        raise RuntimeError(
            f"获取记录失败: code={response.code}, msg={response.msg}, "
            f"log_id={response.get_log_id()}, resp={response.raw.content}"
        )

    payload = json.loads(response.raw.content)
    return payload.get("data", {}).get("items", [])


def create_record(client: lark.Client, option: lark.RequestOption, table_id: str, fields: dict) -> dict:
    request: CreateAppTableRecordRequest = (
        CreateAppTableRecordRequest.builder()
        .app_token(APP_TOKEN)
        .table_id(table_id)
        .request_body(
            AppTableRecord.builder()
            .fields(fields)
            .build()
        )
        .build()
    )
    response: CreateAppTableRecordResponse = client.bitable.v1.app_table_record.create(request, option)

    if not response.success():
        raise RuntimeError(
            f"创建记录失败: code={response.code}, msg={response.msg}, "
            f"log_id={response.get_log_id()}, resp={response.raw.content}"
        )

    return json.loads(response.raw.content)


def get_current_week_start(now: datetime | None = None) -> date:
    current = now or datetime.now()
    return current.date() - timedelta(days=current.weekday())


def format_week_label(day: date) -> str:
    iso_year, iso_week, _ = day.isocalendar()
    return f"{iso_year}年第{iso_week}周"


def parse_record_date(value) -> date | None:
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


def record_belongs_to_week(fields: dict, week_label: str, week_start: date, week_end: date) -> bool:
    status = str(fields.get("状态", "")).strip()
    if status == week_label:
        return True

    record_date = parse_record_date(fields.get("日期"))
    if record_date and week_start <= record_date <= week_end:
        return True

    return False


def summarize_record(fields: dict) -> str:
    task_desc = fields.get("任务描述", "") or "未填写任务"
    module_name = fields.get("所属模块", "") or "未填写模块"
    remark = fields.get("备注", "") or ""
    record_date = parse_record_date(fields.get("日期"))
    date_text = record_date.strftime("%Y/%m/%d") if record_date else "未填写日期"

    summary = f"{date_text} | {module_name} | {task_desc}"
    if remark:
        summary += f" | 备注: {remark}"
    return summary


def build_next_week_template(next_week_start: date) -> list[dict]:
    week_label = format_week_label(next_week_start)
    return [
        {
            "任务描述": "面试培训",
            "所属模块": "面试",
            "状态": week_label,
        },
        {
            "任务描述": "日语培训",
            "所属模块": "日语",
            "状态": week_label,
        },
    ]


def template_already_exists(records: list[dict], week_label: str, task_name: str) -> bool:
    for item in records:
        fields = item.get("fields", {})
        if not fields:
            continue
        if fields.get("状态") == week_label and fields.get("任务描述") == task_name:
            return True
    return False


def save_report(report_lines: list[str], week_label: str) -> Path:
    SUMMARY_DIR.mkdir(exist_ok=True)
    safe_name = week_label.replace("年", "_").replace("第", "").replace("周", "week")
    report_path = SUMMARY_DIR / f"{safe_name}_summary.txt"
    report_path.write_text("\n".join(report_lines), encoding="utf-8")
    return report_path


def main() -> None:
    require_base_env()

    now = datetime.now()
    current_week_start = get_current_week_start(now)
    current_week_end = current_week_start + timedelta(days=6)
    next_week_start = current_week_start + timedelta(days=7)
    current_week_label = format_week_label(current_week_start)
    next_week_label = format_week_label(next_week_start)

    print(f"当前时间: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"汇总周次: {current_week_label}")
    print(f"创建周次: {next_week_label}")

    tenant_access_token = get_tenant_access_token()
    client = create_client()
    option = create_request_option(tenant_access_token)

    tables = list_tables(client, option)
    target_tables = [item for item in tables if item.get("name") not in SKIP_TABLE_NAMES]

    report_lines = [
        f"{current_week_label} 工作汇总",
        f"生成时间: {now.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]

    created_total = 0
    for table in target_tables:
        name = table["name"]
        table_id = table["table_id"]
        records = list_records(client, option, table_id)

        week_records = []
        for item in records:
            fields = item.get("fields", {})
            if not fields:
                continue
            if record_belongs_to_week(fields, current_week_label, current_week_start, current_week_end):
                week_records.append(fields)

        report_lines.append(f"{name}:")
        if week_records:
            for fields in week_records:
                report_lines.append(f"- {summarize_record(fields)}")
        else:
            report_lines.append("- 本周无记录")
        report_lines.append("")

        template_records = build_next_week_template(next_week_start)
        for fields in template_records:
            task_name = fields["任务描述"]
            if template_already_exists(records, next_week_label, task_name):
                print(f"跳过 {name} - {task_name}，下周模板已存在。")
                continue

            create_record(client, option, table_id, fields)
            created_total += 1
            print(f"已为 {name} 创建 {next_week_label} - {task_name}")

    report_path = save_report(report_lines, current_week_label)
    print(f"\n本周汇总已保存到: {report_path}")
    print("\n汇总内容:")
    print("\n".join(report_lines))
    print(f"\n共创建 {created_total} 条下周模板记录。")


if __name__ == "__main__":
    main()
