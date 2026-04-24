import sys
from datetime import datetime
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from feishu_api.auth import get_tenant_access_token
from feishu_api.http_client import FeishuApiError, get_json, post_json


REPORT_APP_TOKEN = "FefAb3YMJaq7cisTXEZcBy8qnwe"
TABLES = {
    "胡洪基": "tblXQQdHR5VFuO6u",
    "周文胜": "tbl82JP5w4bpQEIh",
}
WEEK_LABEL = "2026年第15周"


def ts(date_str: str) -> int:
    return int(datetime.strptime(date_str, "%Y-%m-%d").timestamp() * 1000)


def normalize(value):
    if isinstance(value, dict):
        return value.get("text") or value.get("name") or str(value)
    return str(value) if value is not None else ""


MOCK_DATA = {
    "胡洪基": [
        {
            "任务描述": "面试培训",
            "所属模块": "面试",
            "文件链接": {"text": "面试题整理文档", "link": "https://example.com/lsl-interview-notes"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-06"),
            "备注": "按计划完成模拟面试与复盘",
            "收获": "系统整理了自我介绍、转职理由、项目亮点三部分表达，补充了12个常见追问的回答框架。",
            "是否参与": "是",
        },
        {
            "任务描述": "日语培训",
            "所属模块": "日语",
            "文件链接": {"text": "日语听写记录", "link": "https://example.com/lsl-jp-week15"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-08"),
            "备注": "完成课堂练习和课后复习",
            "收获": "完成本周语法点复盘，能够独立复述课程例句，并记录了发音易错点与改进方法。",
            "是否参与": "是",
        },
        {
            "任务描述": "学习任务",
            "所属模块": "技术",
            "文件链接": {"text": "学习总结", "link": "https://example.com/lsl-tech-week15"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-10"),
            "备注": "完成一个模块并输出总结",
            "收获": "本周完成 Python 自动化模块学习，输出了接口调用、异常处理和表格写入的操作清单，后续可以直接复用到机器人项目。",
            "是否参与": "是",
        },
        {
            "任务描述": "简历优化",
            "所属模块": "面试",
            "文件链接": {"text": "简历修改记录", "link": "https://example.com/lsl-resume-week15"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-09"),
            "备注": "根据反馈修改项目经历和自我评价",
            "收获": "补强了项目成果的量化描述，并把日语能力说明放到了更显眼的位置。",
            "是否参与": "是",
        },
        {
            "任务描述": "自我介绍优化",
            "所属模块": "面试",
            "文件链接": {"text": "自我介绍稿", "link": "https://example.com/lsl-intro-week15"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-11"),
            "备注": "压缩到 1 分钟版本",
            "收获": "重新梳理了开场、转职动机和优势总结，表达更顺畅。",
            "是否参与": "是",
        },
        {
            "任务描述": "签证任务",
            "所属模块": "签证",
            "文件链接": {"text": "签证材料清单", "link": "https://example.com/lsl-visa-week15"},
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-12"),
            "备注": "完成清单核对并更新当前进度",
            "收获": "已确认缺失材料并整理提交顺序，明确了下一步补件安排。",
            "是否参与": "是",
        },
    ],
    "周文胜": [
        {
            "任务描述": "面试培训",
            "所属模块": "面试",
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-07"),
            "备注": "仅提交了简单说明。",
            "收获": "参加了培训。",
            "是否参与": "是",
        },
        {
            "任务描述": "日语培训",
            "所属模块": "日语",
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-11"),
            "收获": "学习了一点。",
            "是否参与": "是",
        },
        {
            "任务描述": "学习任务",
            "所属模块": "技术",
            "状态": WEEK_LABEL,
            "日期": ts("2026-04-10"),
            "备注": "没有展开写。",
            "收获": "看了一些内容。",
            "是否参与": "是",
        },
        {
            "任务描述": "简历优化",
            "所属模块": "面试",
            "状态": WEEK_LABEL,
            "备注": "本周未进行。",
            "是否参与": "否",
        },
        {
            "任务描述": "自我介绍优化",
            "所属模块": "面试",
            "状态": WEEK_LABEL,
            "备注": "本周未进行。",
            "是否参与": "否",
        },
        {
            "任务描述": "签证任务",
            "所属模块": "签证",
            "状态": WEEK_LABEL,
            "备注": "本周未进行。",
            "是否参与": "否",
        },
    ],
}


def get_field_map(token: str, table_id: str) -> dict[str, dict]:
    payload = get_json(
        f"/bitable/v1/apps/{REPORT_APP_TOKEN}/tables/{table_id}/fields",
        token,
        {"page_size": 200},
    )
    return {item["field_name"]: item for item in payload.get("data", {}).get("items", [])}


def adapt_value(value, field_meta: dict):
    ui_type = field_meta.get("ui_type")
    field_type = field_meta.get("type")

    if ui_type == "Url":
        if isinstance(value, dict):
            return value
        return {"text": str(value), "link": str(value)}

    if ui_type == "DateTime" or field_type == 5:
        if isinstance(value, (int, float)):
            return int(value)
        return value

    if ui_type == "Text" or field_type == 1:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000).strftime("%Y/%m/%d")
        if isinstance(value, dict):
            return value.get("text") or value.get("link") or str(value)
        return str(value)

    return value


def adapt_row(row: dict, field_map: dict[str, dict]) -> dict:
    adapted = {}
    for key, value in row.items():
        field_meta = field_map.get(key)
        if not field_meta:
            continue
        adapted[key] = adapt_value(value, field_meta)
    return adapted


def create_record_checked(token: str, table_id: str, row: dict) -> dict:
    payload = post_json(
        f"/bitable/v1/apps/{REPORT_APP_TOKEN}/tables/{table_id}/records",
        {"fields": row},
        token,
    )
    if payload.get("code") != 0:
        raise RuntimeError(f"新增失败: {payload}")
    return payload


def main() -> None:
    token = get_tenant_access_token()

    for person_name, table_id in TABLES.items():
        field_map = get_field_map(token, table_id)
        existing = get_json(
            f"/bitable/v1/apps/{REPORT_APP_TOKEN}/tables/{table_id}/records",
            token,
            {"page_size": 500},
        )
        existing_keys = set()
        for item in existing.get("data", {}).get("items", []):
            fields = item.get("fields", {})
            existing_keys.add((normalize(fields.get("状态")), normalize(fields.get("任务描述"))))

        created = 0
        for raw_row in MOCK_DATA[person_name]:
            row = adapt_row(raw_row, field_map)
            key = (normalize(row.get("状态")), normalize(row.get("任务描述")))
            if key in existing_keys:
                continue
            create_record_checked(token, table_id, row)
            created += 1
        print(f"{person_name}: 新增 {created} 条")


if __name__ == "__main__":
    try:
        main()
    except FeishuApiError as exc:
        print(str(exc))
        if exc.payload:
            print(exc.payload)
