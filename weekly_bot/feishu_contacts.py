from typing import Any

from feishu_api.auth import get_tenant_access_token
from feishu_api.http_client import FeishuApiError, post_json


def search_employees_by_name(name: str) -> list[dict[str, str]]:
    token = get_tenant_access_token()
    payload = {
        "page_request": {
            "page_size": 10,
        },
        "query": name,
        "required_fields": [
            "base_info.employee_id",
            "base_info.name.name",
        ],
    }
    response = post_json(
        "/directory/v1/employees/search?department_id_type=open_department_id&employee_id_type=open_id",
        payload,
        token,
    )

    employees = response.get("data", {}).get("employees", []) or []
    results: list[dict[str, str]] = []
    for item in employees:
        base_info = item.get("base_info", {}) or {}
        name_block = ((base_info.get("name") or {}).get("name") or {})
        results.append(
            {
                "name": str(name_block.get("default_value") or "").strip(),
                "open_id": str(base_info.get("employee_id") or "").strip(),
            }
        )
    return results


def find_unique_open_id_by_name(name: str) -> str | None:
    try:
        matches = search_employees_by_name(name)
    except FeishuApiError:
        return None

    unique_open_ids: list[str] = []
    for item in matches:
        open_id = str(item.get("open_id") or "").strip()
        if open_id and open_id not in unique_open_ids:
            unique_open_ids.append(open_id)

    if len(unique_open_ids) != 1:
        return None
    return unique_open_ids[0]
