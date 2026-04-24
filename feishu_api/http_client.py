import json
import urllib.error
import urllib.parse
import urllib.request

from feishu_api.config import BASE_URL


class FeishuApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        code: int | None = None,
        payload: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.payload = payload or {}


def _parse_http_error(exc: urllib.error.HTTPError) -> FeishuApiError:
    raw = exc.read().decode("utf-8", errors="replace")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return FeishuApiError(f"HTTP {exc.code}: {raw}", http_status=exc.code)

    code = payload.get("code")
    msg = payload.get("msg", "请求失败")
    error = payload.get("error", {})
    permission_violations = error.get("permission_violations", [])

    if permission_violations:
        scopes = [item.get("subject") for item in permission_violations if item.get("subject")]
        unique_scopes = ", ".join(dict.fromkeys(scopes))
        detail = [
            "飞书应用缺少接口权限，请先到飞书开放平台为应用开通权限。",
            f"缺少权限: {unique_scopes}",
        ]
        if error.get("log_id"):
            detail.append(f"log_id: {error['log_id']}")
        if msg:
            detail.append(f"接口返回: {msg}")
        raise FeishuApiError(
            "\n".join(detail),
            http_status=exc.code,
            code=code,
            payload=payload,
        )

    raise FeishuApiError(
        f"HTTP {exc.code}, code={code}, msg={msg}",
        http_status=exc.code,
        code=code,
        payload=payload,
    )


def post_json(path: str, payload: dict, token: str | None = None) -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(
        url=f"{BASE_URL}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _parse_http_error(exc) from exc


def get_json(path: str, token: str, query: dict | None = None) -> dict:
    url = f"{BASE_URL}{path}"
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"

    request = urllib.request.Request(
        url=url,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="GET",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise _parse_http_error(exc) from exc
