import json
import sys
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from feishu_api.auth import get_tenant_access_token
from feishu_api.http_client import FeishuApiError, get_json, post_json


PAGE_SIZE = 50


def paged_get(path: str, token: str, query: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    base_query = dict(query or {})
    page_token = ""
    items: list[dict[str, Any]] = []

    while True:
        current_query = dict(base_query)
        if page_token:
            current_query["page_token"] = page_token
        current_query.setdefault("page_size", PAGE_SIZE)

        payload = get_json(path, token, current_query)
        data = payload.get("data", {})
        page_items = data.get("items", [])
        if isinstance(page_items, list):
            items.extend(page_items)

        if not data.get("has_more"):
            break
        page_token = data.get("page_token", "")
        if not page_token:
            break

    return items


def ensure_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def extract_scope_department_ids(payload: dict[str, Any]) -> list[str]:
    data = payload.get("data", {})
    candidates: list[str] = []

    for key in ("department_ids", "open_department_ids", "authed_department_ids"):
        for item in ensure_list(data.get(key)):
            if isinstance(item, str) and item:
                candidates.append(item)

    for key in ("departments", "authed_departments", "department_scope"):
        for item in ensure_list(data.get(key)):
            if isinstance(item, str) and item:
                candidates.append(item)
            if isinstance(item, dict):
                for field in ("department_id", "open_department_id", "id"):
                    value = item.get(field)
                    if isinstance(value, str) and value:
                        candidates.append(value)

    unique_ids: list[str] = []
    for department_id in candidates:
        if department_id not in unique_ids:
            unique_ids.append(department_id)
    return unique_ids


def get_scope_department_ids(token: str) -> list[str]:
    payload = get_json("/contact/v3/scopes", token)
    department_ids = extract_scope_department_ids(payload)
    return department_ids or ["0"]


def get_department_children(token: str, department_id: str) -> list[dict[str, Any]]:
    return paged_get(
        f"/contact/v3/departments/{department_id}/children",
        token,
        {
            "department_id_type": "open_department_id",
            "fetch_child": "false",
        },
    )


def get_department_users(token: str, department_id: str) -> list[dict[str, Any]]:
    return paged_get(
        "/contact/v3/users/find_by_department",
        token,
        {
            "department_id": department_id,
            "department_id_type": "open_department_id",
            "user_id_type": "open_id",
        },
    )


def get_user_detail(token: str, open_id: str) -> dict[str, Any]:
    payload = get_json(
        f"/contact/v3/users/{open_id}",
        token,
        {
            "user_id_type": "open_id",
            "department_id_type": "open_department_id",
        },
    )
    return payload.get("data", {}).get("user", {}) or {}


def normalize_name(record: dict[str, Any], fallback: str) -> str:
    for key in ("name", "display_name", "localized_name", "en_name", "nickname"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def normalize_text(value: str) -> str:
    return "".join(str(value).split()).strip().lower()


def walk_department_ids(token: str, root_department_ids: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered_department_ids: list[str] = []

    def visit(department_id: str) -> None:
        if not department_id or department_id in seen:
            return
        seen.add(department_id)
        ordered_department_ids.append(department_id)
        for child in get_department_children(token, department_id):
            child_id = child.get("department_id") or child.get("open_department_id")
            if child_id:
                visit(str(child_id))

    for root_department_id in root_department_ids:
        visit(root_department_id)
    return ordered_department_ids


def build_user_directory(token: str) -> list[dict[str, str]]:
    department_ids = walk_department_ids(token, get_scope_department_ids(token))
    users: list[dict[str, str]] = []
    seen_open_ids: set[str] = set()

    for department_id in department_ids:
        for user in get_department_users(token, department_id):
            open_id = str(user.get("open_id") or "").strip()
            if not open_id or open_id in seen_open_ids:
                continue
            seen_open_ids.add(open_id)
            merged_user = dict(user)
            merged_user.update(get_user_detail(token, open_id))
            users.append(
                {
                    "name": normalize_name(merged_user, ""),
                    "open_id": open_id,
                }
            )
    return users


def search_employee_by_name_via_directory(token: str, keyword: str) -> list[dict[str, str]]:
    payload = {
        "page_request": {
            "page_size": 10,
        },
        "query": keyword,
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

    employees = response.get("data", {}).get("employees", [])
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


def search_local_users(keyword: str, users: list[dict[str, str]]) -> list[dict[str, str]]:
    target = normalize_text(keyword)
    if not target:
        return []

    exact = [user for user in users if normalize_text(user.get("name", "")) == target]
    if exact:
        return exact

    fuzzy = [user for user in users if target in normalize_text(user.get("name", ""))]
    return fuzzy


def main() -> None:
    name = input("请输入姓名: ").strip()
    if not name:
        print("未输入姓名")
        return

    token = get_tenant_access_token()

    try:
        matches = search_employee_by_name_via_directory(token, name)
    except FeishuApiError:
        matches = search_local_users(name, build_user_directory(token))

    unique_open_ids = []
    for user in matches:
        open_id = str(user.get("open_id") or "").strip()
        if open_id and open_id not in unique_open_ids:
            unique_open_ids.append(open_id)

    if len(unique_open_ids) != 1:
        print("未找到该用户")
        return

    print(unique_open_ids[0])


if __name__ == "__main__":
    try:
        main()
    except FeishuApiError as exc:
        print(str(exc))
        if exc.payload:
            print(json.dumps(exc.payload, indent=4, ensure_ascii=False))
