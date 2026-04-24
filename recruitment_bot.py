from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from feishu_api.auth import get_tenant_access_token
from feishu_api.config import (
    BOT_CALLBACK_PATH,
    BOT_ENCRYPT_KEY,
    BOT_SERVER_HOST,
    BOT_SERVER_PORT,
    BOT_VERIFICATION_TOKEN,
    DOWNLOAD_DIR,
    require_base_env,
)
from feishu_api.http_client import get_bytes, post_json_with_headers

try:
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:
    Cipher = None
    algorithms = None
    modes = None
    default_backend = None


ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".jpg", ".png"}
IMAGE_CONTENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
}


@dataclass(frozen=True)
class WebhookConfig:
    host: str
    port: int
    callback_path: str
    verification_token: str = ""
    encrypt_key: str = ""

    @property
    def normalized_callback_path(self) -> str:
        path = (self.callback_path or "/").strip()
        if not path.startswith("/"):
            path = f"/{path}"
        return path.rstrip("/") or "/"


class EventServerError(RuntimeError):
    pass


class RecruitmentAttachmentBot:
    def __init__(self, download_dir: Path) -> None:
        self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)

    def handle_event(self, payload: dict[str, Any]) -> None:
        event_type = str((payload.get("header") or {}).get("event_type") or payload.get("type") or "").strip()
        if event_type != "im.message.receive_v1":
            return

        event = payload.get("event") or {}
        sender = event.get("sender") or {}
        sender_type = str(sender.get("sender_type") or "").strip().lower()
        if sender_type == "app":
            return

        message = event.get("message") or {}
        message_type = str(message.get("message_type") or "").strip().lower()
        message_id = str(message.get("message_id") or "").strip()
        if not message_id:
            return

        raw_content = str(message.get("content") or "").strip()
        if not raw_content:
            print(f"Skip message {message_id}: empty content", flush=True)
            return

        try:
            content = json.loads(raw_content)
        except json.JSONDecodeError:
            print(f"Skip message {message_id}: invalid JSON content", flush=True)
            return

        if message_type == "text":
            self._reply_text_message(message_id, content)
            return
        if message_type == "file":
            self._save_file_message(message_id, content)
            return
        if message_type == "image":
            self._save_image_message(message_id, content)

    def _reply_text_message(self, message_id: str, content: dict[str, Any]) -> None:
        text = str(content.get("text") or "").strip()
        if not text:
            print(f"Skip text message {message_id}: empty text", flush=True)
            return
        reply_text_message(message_id=message_id, text=text)
        print(f"Replied text -> {text}", flush=True)

    def _save_file_message(self, message_id: str, content: dict[str, Any]) -> None:
        file_key = str(content.get("file_key") or "").strip()
        original_name = str(content.get("file_name") or "").strip()
        suffix = Path(original_name).suffix.lower()
        if not file_key or suffix not in {".pdf", ".doc", ".docx"}:
            print(f"Skip file message {message_id}: unsupported file {original_name or '<unknown>'}", flush=True)
            return

        data, _ = download_message_resource(message_id=message_id, file_key=file_key, resource_type="file")
        saved_path = build_save_path(self.download_dir, original_name, suffix, message_id)
        saved_path.write_bytes(data)
        reply_text_message(message_id=message_id, text=f"文件 {original_name} 已经接收")
        print(f"Saved file -> {saved_path}", flush=True)

    def _save_image_message(self, message_id: str, content: dict[str, Any]) -> None:
        image_key = str(content.get("image_key") or "").strip()
        if not image_key:
            print(f"Skip image message {message_id}: missing image_key", flush=True)
            return

        data, headers = download_message_resource(message_id=message_id, file_key=image_key, resource_type="image")
        suffix = infer_image_suffix(headers)
        if suffix not in {".jpg", ".png"}:
            print(
                f"Skip image message {message_id}: unsupported content-type {headers.get('content-type', '<unknown>')}",
                flush=True,
            )
            return

        original_name = extract_filename_from_headers(headers) or f"{message_id}{suffix}"
        saved_path = build_save_path(self.download_dir, original_name, suffix, message_id)
        saved_path.write_bytes(data)
        reply_text_message(message_id=message_id, text=f"文件 {original_name} 已经接收")
        print(f"Saved image -> {saved_path}", flush=True)


def download_message_resource(message_id: str, file_key: str, resource_type: str) -> tuple[bytes, dict[str, str]]:
    token = get_tenant_access_token()
    return get_bytes(
        f"/im/v1/messages/{message_id}/resources/{file_key}",
        token,
        query={"type": resource_type},
    )


def reply_text_message(message_id: str, text: str) -> None:
    token = get_tenant_access_token()
    payload = {
        "content": json.dumps({"text": text}, ensure_ascii=False),
        "msg_type": "text",
    }
    response = post_json_with_headers(
        f"/im/v1/messages/{message_id}/reply",
        payload,
        token=token,
        headers={"Content-Type": "application/json"},
    )
    if response.get("code") != 0:
        raise RuntimeError(
            "Failed to reply text message: "
            f"code={response.get('code')}, msg={response.get('msg')}, payload={json.dumps(response, ensure_ascii=False)}"
        )


def infer_image_suffix(headers: dict[str, str]) -> str:
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type in IMAGE_CONTENT_TYPES:
        return IMAGE_CONTENT_TYPES[content_type]

    file_name = extract_filename_from_headers(headers)
    return Path(file_name).suffix.lower() if file_name else ""


def extract_filename_from_headers(headers: dict[str, str]) -> str:
    disposition = headers.get("content-disposition", "")
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disposition, flags=re.IGNORECASE)
    if not match:
        return ""
    return match.group(1).strip()


def build_save_path(download_dir: Path, original_name: str, suffix: str, message_id: str) -> Path:
    file_name = (original_name or "").strip()
    if not file_name:
        file_name = f"{message_id}{suffix}"
    safe_name = Path(file_name).name
    stem = Path(safe_name).stem or message_id
    final_suffix = Path(safe_name).suffix or suffix
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return download_dir / f"{stem}-{timestamp}{final_suffix}"


class FeishuWebhookServer:
    def __init__(self, config: WebhookConfig, bot: RecruitmentAttachmentBot) -> None:
        self.config = config
        self.bot = bot
        self._httpd = ThreadingHTTPServer((config.host, config.port), self._build_handler())

    def serve_forever(self) -> None:
        print(
            f"Feishu webhook server started at "
            f"http://{self.config.host}:{self.config.port}{self.config.normalized_callback_path}",
            flush=True,
        )
        self._httpd.serve_forever()

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                path = (urlparse(self.path).path or "/").rstrip("/") or "/"
                if path != outer.config.normalized_callback_path:
                    self._send_json(HTTPStatus.NOT_FOUND, {"code": 404, "msg": "path not found"})
                    return

                raw_body = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                try:
                    raw_text = raw_body.decode("utf-8") or "{}"
                    print(f"Received raw JSON: {raw_text}", flush=True)
                    payload = json.loads(raw_text)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": "invalid json body"})
                    return

                try:
                    decoded_payload = decode_payload(payload, outer.config.encrypt_key)
                    if decoded_payload is not payload:
                        print(
                            "Decoded event JSON: "
                            f"{json.dumps(decoded_payload, ensure_ascii=False, separators=(',', ':'))}",
                            flush=True,
                        )
                    validate_token(decoded_payload, outer.config.verification_token)
                    if str(decoded_payload.get("type") or "").strip() == "url_verification":
                        self._send_json(HTTPStatus.OK, {"challenge": str(decoded_payload.get("challenge") or "")})
                        return

                    outer.bot.handle_event(decoded_payload)
                    self._send_json(HTTPStatus.OK, {"code": 0, "msg": "ok"})
                except EventServerError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": str(exc)})
                except Exception as exc:
                    print(f"Webhook handling failed: {exc}", flush=True)
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"code": 500, "msg": str(exc)})

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status.value)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def decode_payload(payload: dict[str, Any], encrypt_key: str) -> dict[str, Any]:
    encrypted = str(payload.get("encrypt") or "").strip()
    if not encrypted:
        return payload
    if not encrypt_key:
        raise EventServerError("Received encrypted event but FEISHU_BOT_ENCRYPT_KEY is empty")
    if Cipher is None or algorithms is None or modes is None or default_backend is None:
        raise EventServerError("Received encrypted event but cryptography is not installed")

    key_bytes = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    iv = key_bytes[:16]
    cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv), backend=default_backend())
    decryptor = cipher.decryptor()
    encrypted_bytes = base64.b64decode(encrypted)
    plaintext = decryptor.update(encrypted_bytes) + decryptor.finalize()
    pad_size = plaintext[-1]
    if pad_size <= 0 or pad_size > 16:
        raise EventServerError("Invalid encrypted payload padding")
    try:
        return json.loads(plaintext[:-pad_size].decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise EventServerError("Decrypted payload is not valid JSON") from exc


def validate_token(payload: dict[str, Any], verification_token: str) -> None:
    expected = verification_token.strip()
    if not expected:
        return
    token = str(payload.get("token") or (payload.get("header") or {}).get("token") or "").strip()
    if token != expected:
        raise EventServerError("Verification token mismatch")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Feishu recruitment attachment bot")
    parser.add_argument("--host", default=BOT_SERVER_HOST)
    parser.add_argument("--port", default=BOT_SERVER_PORT, type=int)
    parser.add_argument("--path", default=BOT_CALLBACK_PATH)
    parser.add_argument("--download-dir", default=str(DOWNLOAD_DIR))
    return parser.parse_args()


def main() -> None:
    require_base_env()
    args = parse_args()
    download_dir = Path(args.download_dir).resolve()
    bot = RecruitmentAttachmentBot(download_dir=download_dir)
    server = FeishuWebhookServer(
        WebhookConfig(
            host=args.host,
            port=args.port,
            callback_path=args.path,
            verification_token=BOT_VERIFICATION_TOKEN,
            encrypt_key=BOT_ENCRYPT_KEY,
        ),
        bot,
    )

    print("Allowed extensions: pdf, doc, docx, jpg, png", flush=True)
    print(f"Download directory: {download_dir}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
