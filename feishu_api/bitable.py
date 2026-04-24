from feishu_api.config import APP_TOKEN, TABLE_ID, has_table_id
from feishu_api.http_client import get_json, post_json


def get_app(token: str) -> dict:
    return get_json(f"/bitable/v1/apps/{APP_TOKEN}", token)


def list_tables(token: str, page_size: int = 100) -> dict:
    return get_json(
        f"/bitable/v1/apps/{APP_TOKEN}/tables",
        token,
        {"page_size": page_size},
    )


def list_records(token: str, page_size: int = 20) -> dict:
    if not has_table_id():
        raise RuntimeError("未设置 FEISHU_TABLE_ID，无法读取记录。")

    return list_records_by_table_id(token, TABLE_ID, page_size=page_size)


def list_records_by_table_id(token: str, table_id: str, page_size: int = 20) -> dict:
    return get_json(
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records",
        token,
        {"page_size": page_size},
    )


def create_record_by_table_id(token: str, table_id: str, fields: dict | None = None) -> dict:
    return post_json(
        f"/bitable/v1/apps/{APP_TOKEN}/tables/{table_id}/records",
        {"fields": fields or {}},
        token,
    )
