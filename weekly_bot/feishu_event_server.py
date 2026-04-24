from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

try:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:
    Cipher = None
    algorithms = None
    modes = None
    default_backend = None


class FeishuEventServerError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeishuWebhookConfig:
    host: str
    port: int
    callback_path: str
    verification_token: str = ""
    encrypt_key: str = ""

    @property
    def normalized_callback_path(self) -> str:
        raw = (self.callback_path or "/").strip()
        if not raw.startswith("/"):
            raw = f"/{raw}"
        return raw.rstrip("/") or "/"


class FeishuWebhookServer:
    def __init__(
        self,
        config: FeishuWebhookConfig,
        *,
        on_event: Callable[[dict[str, Any]], None],
        logger: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.on_event = on_event
        self.logger = logger or (lambda _: None)
        self._httpd = ThreadingHTTPServer((self.config.host, self.config.port), self._build_handler())

    def serve_forever(self) -> None:
        self.logger(
            "Webhook 事件服务器已启动 | "
            f"http://{self.config.host}:{self.config.port}{self.config.normalized_callback_path}"
        )
        self._httpd.serve_forever()

    def shutdown(self) -> None:
        self._httpd.shutdown()

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                request_path = parsed.path.rstrip("/") or "/"
                if request_path != outer.config.normalized_callback_path:
                    outer._log_raw_request(
                        path=self.path,
                        headers=self.headers,
                        raw_body=b"",
                        note="路径不匹配",
                    )
                    self._send_json(HTTPStatus.NOT_FOUND, {"code": 404, "msg": "path not found"})
                    return

                raw_body = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                outer._log_raw_request(
                    path=self.path,
                    headers=self.headers,
                    raw_body=raw_body,
                    note="收到原始 webhook 请求",
                )
                try:
                    payload = json.loads(raw_body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": "invalid json body"})
                    return

                try:
                    decoded_payload = outer._decode_payload(payload)
                    outer._validate_token(decoded_payload)
                    if outer._is_url_verification(decoded_payload):
                        challenge = str(decoded_payload.get("challenge") or "")
                        self._send_json(HTTPStatus.OK, {"challenge": challenge})
                        return

                    outer.on_event(decoded_payload)
                    self._send_json(HTTPStatus.OK, {"code": 0, "msg": "ok"})
                except FeishuEventServerError as exc:
                    outer.logger(f"Webhook 请求校验失败: {exc}")
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": str(exc)})
                except Exception as exc:  # pragma: no cover
                    outer.logger(f"Webhook 请求处理失败: {exc}")
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"code": 500, "msg": str(exc)})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status.value)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

        return Handler

    def _decode_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "encrypt" not in payload:
            return payload
        encrypted = str(payload.get("encrypt") or "").strip()
        if not encrypted:
            raise FeishuEventServerError("收到加密事件，但 encrypt 字段为空")
        return self._decrypt_payload(encrypted)

    def _decrypt_payload(self, encrypted: str) -> dict[str, Any]:
        if not self.config.encrypt_key:
            raise FeishuEventServerError("收到加密事件，但未配置 FEISHU_BOT_ENCRYPT_KEY")
        if Cipher is None or algorithms is None or modes is None or default_backend is None:
            raise FeishuEventServerError("收到加密事件，但当前环境未安装 cryptography，无法解密")

        key_bytes = hashlib.sha256(self.config.encrypt_key.encode("utf-8")).digest()
        iv = key_bytes[:16]
        cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv), backend=default_backend())
        decryptor = cipher.decryptor()
        encrypted_bytes = base64.b64decode(encrypted)
        plaintext = decryptor.update(encrypted_bytes) + decryptor.finalize()
        pad_size = plaintext[-1]
        if pad_size <= 0 or pad_size > 16:
            raise FeishuEventServerError("加密事件解密失败，填充不合法")
        content = plaintext[:-pad_size].decode("utf-8")
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise FeishuEventServerError("加密事件解密成功，但 JSON 解析失败") from exc

    def _validate_token(self, payload: dict[str, Any]) -> None:
        expected = self.config.verification_token.strip()
        if not expected:
            return
        token = (
            str(payload.get("token") or "").strip()
            or str((payload.get("header") or {}).get("token") or "").strip()
        )
        if token != expected:
            raise FeishuEventServerError("Verification Token 校验失败")

    @staticmethod
    def _is_url_verification(payload: dict[str, Any]) -> bool:
        return str(payload.get("type") or "").strip() == "url_verification"

    def _log_raw_request(self, *, path: str, headers: Any, raw_body: bytes, note: str) -> None:
        try:
            body_text = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            body_text = repr(raw_body)
        header_lines = []
        for key, value in headers.items():
            header_lines.append(f"{key}: {value}")
        header_text = "\n".join(header_lines) if header_lines else "(no headers)"
        self.logger(
            f"{note}\n"
            f"- path: {path}\n"
            f"- headers:\n{header_text}\n"
            f"- raw_body:\n{body_text}"
        )
