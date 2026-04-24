import json

from feishu_api.config import APP_ID, APP_SECRET
from feishu_api.http_client import post_json


def get_tenant_access_token() -> str:
    payload = {
        "app_id": APP_ID,
        "app_secret": APP_SECRET,
    }
    data = post_json("/auth/v3/tenant_access_token/internal", payload)
    if data.get("code") != 0:
        raise RuntimeError(
            "Failed to get tenant_access_token: "
            f"code={data.get('code')}, msg={data.get('msg')}, data={json.dumps(data, ensure_ascii=False)}"
        )

    token = str(data.get("tenant_access_token") or "").strip()
    if not token:
        raise RuntimeError(f"tenant_access_token missing in response: {json.dumps(data, ensure_ascii=False)}")
    return token
