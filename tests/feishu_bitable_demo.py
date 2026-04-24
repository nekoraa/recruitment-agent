import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from feishu_api.auth import get_tenant_access_token
from feishu_api.config import APP_TOKEN, require_base_env

try:
    import lark_oapi as lark
    from lark_oapi.api.bitable.v1 import (
        AppTableRecord,
        CreateAppTableRecordRequest,
        CreateAppTableRecordResponse,
        GetAppRequest,
        GetAppResponse,
        ListAppTableRecordRequest,
        ListAppTableRecordResponse,
        ListAppTableRequest,
        ListAppTableResponse,
    )
except ImportError as exc:
    raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc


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


def get_app(client: lark.Client, option: lark.RequestOption) -> dict:
    request: GetAppRequest = GetAppRequest.builder().app_token(APP_TOKEN).build()
    response: GetAppResponse = client.bitable.v1.app.get(request, option)

    if not response.success():
        raise RuntimeError(
            f"获取多维表格应用失败: code={response.code}, msg={response.msg}, "
            f"log_id={response.get_log_id()}, resp={response.raw.content}"
        )

    return json.loads(response.raw.content)


def list_tables(client: lark.Client, option: lark.RequestOption) -> dict:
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

    return json.loads(response.raw.content)


def list_records(client: lark.Client, option: lark.RequestOption, table_id: str) -> dict:
    request: ListAppTableRecordRequest = (
        ListAppTableRecordRequest.builder()
        .app_token(APP_TOKEN)
        .table_id(table_id)
        .page_size(100)
        .build()
    )
    response: ListAppTableRecordResponse = client.bitable.v1.app_table_record.list(request, option)

    if not response.success():
        raise RuntimeError(
            f"获取记录失败: code={response.code}, msg={response.msg}, "
            f"log_id={response.get_log_id()}, resp={response.raw.content}"
        )

    return json.loads(response.raw.content)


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


def choose_table(items: list[dict]) -> dict | None:
    print("\n可用人员/数据表：")
    for item in items:
        print(f"- {item['name']} ({item['table_id']})")

    user_input = input("\n请输入要查看的人名或 table_id，直接回车则结束: ").strip()
    if not user_input:
        return None

    for item in items:
        if item["name"] == user_input or item["table_id"] == user_input:
            return item

    for item in items:
        if user_input in item["name"]:
            return item

    raise RuntimeError(f"未找到名称或 table_id 匹配的表: {user_input}")


def print_records(records_data: dict) -> None:
    items = records_data.get("data", {}).get("items", [])
    if not items:
        print("当前表没有记录。")
        return

    print("\n记录列表：")
    visible_index = 0
    for item in items:
        fields = item.get("fields", {})
        if not fields:
            continue

        visible_index += 1
        print(f"{visible_index}.")
        for key, value in fields.items():
            print(f"   {key}: {value}")

    if visible_index == 0:
        print("当前表里的记录都是空记录。")


def should_create_week_template() -> bool:
    user_input = input("\n是否创建本周模板记录？输入 y 创建，其他任意键跳过: ").strip().lower()
    return user_input == "y"


def parse_week_start(raw: str) -> date:
    value = raw.strip()
    if value:
        for fmt in ("%Y/%m/%d", "%Y-%m-%d"):
            try:
                chosen = datetime.strptime(value, fmt).date()
                return chosen - timedelta(days=chosen.weekday())
            except ValueError:
                continue
        raise RuntimeError("日期格式不正确，请使用 YYYY/MM/DD 或 YYYY-MM-DD。")

    today = date.today()
    return today - timedelta(days=today.weekday())


def format_week_label(day: date) -> str:
    iso_year, iso_week, _ = day.isocalendar()
    return f"{iso_year}年第{iso_week}周"


def date_to_unix_millis(day: date) -> int:
    local_midnight = datetime.combine(day, time.min)
    return int(local_midnight.timestamp() * 1000)


def build_week_template_records(week_start: date) -> list[dict]:
    week_label = format_week_label(week_start)
    week_end = week_start + timedelta(days=6)
    return [
        {
            "任务描述": "面试培训",
            "所属模块": "面试",
            "日期": date_to_unix_millis(week_start),
            "状态": week_label,
        },
        {
            "任务描述": "日语培训",
            "所属模块": "日语",
            "日期": date_to_unix_millis(week_end),
            "状态": week_label,
        },
    ]


def create_week_template(client: lark.Client, option: lark.RequestOption, table_id: str) -> None:
    date_input = input("请输入本周任意一天日期，留空默认本周: ").strip()
    week_start = parse_week_start(date_input)
    records = build_week_template_records(week_start)

    print("\n准备创建以下模板记录：")
    print(json.dumps(records, indent=4, ensure_ascii=False))

    for fields in records:
        created = create_record(client, option, table_id, fields)
        print(json.dumps(created, indent=4, ensure_ascii=False))

    print("\n模板记录创建成功。")


def main() -> None:
    require_base_env()

    tenant_access_token = get_tenant_access_token()
    print("tenant_access_token 获取成功。")

    client = create_client()
    option = create_request_option(tenant_access_token)

    app_data = get_app(client, option)
    print("获取多维表格应用成功:")
    print(json.dumps(app_data, indent=4, ensure_ascii=False))

    tables_data = list_tables(client, option)
    print("获取数据表列表成功:")
    print(json.dumps(tables_data, indent=4, ensure_ascii=False))

    items = tables_data.get("data", {}).get("items", [])
    if not items:
        print("当前多维表格下没有可用数据表。")
        return

    selected = choose_table(items)
    if not selected:
        print("未选择数据表，程序结束。")
        return

    records_data = list_records(client, option, selected["table_id"])
    print(f"\n已选择: {selected['name']} ({selected['table_id']})")
    print("获取记录成功:")
    print(json.dumps(records_data, indent=4, ensure_ascii=False))
    print_records(records_data)

    if not should_create_week_template():
        print("\n未创建模板记录。")
        return

    create_week_template(client, option, selected["table_id"])


if __name__ == "__main__":
    main()
