import json

from feishu_api.config import APP_ID, APP_SECRET, USER_ACCESS_TOKEN
from feishu_api.http_client import post_json


def get_tenant_access_token() -> str:
    payload = {
        "app_id": APP_ID,
        "app_secret": APP_SECRET,
    }
    data = post_json("/auth/v3/tenant_access_token/internal", payload)

    if data.get("code") != 0:
        raise RuntimeError(
            "获取 tenant_access_token 失败: "
            f"code={data.get('code')}, msg={data.get('msg')}, "
            f"data={json.dumps(data, ensure_ascii=False)}"
        )

    token = data.get("tenant_access_token")
    if not token:
        raise RuntimeError(f"响应里没有 tenant_access_token: {json.dumps(data, ensure_ascii=False)}")

    return token


def get_user_access_token() -> str:
    token = USER_ACCESS_TOKEN.strip()
    if not token:
        raise RuntimeError("未配置 FEISHU_USER_ACCESS_TOKEN")
    return token


def get_bitable_access_token() -> tuple[str, str]:
    if USER_ACCESS_TOKEN.strip():
        return "user", get_user_access_token()
    return "tenant", get_tenant_access_token()
