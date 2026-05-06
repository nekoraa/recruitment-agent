from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Timer
from typing import Any
from urllib.parse import urlparse
import urllib.error
import urllib.request
import uuid

from feishu_api.auth import get_tenant_access_token
from feishu_api.config import (
    BOT_CALLBACK_PATH,
    BOT_ENCRYPT_KEY,
    BOT_SERVER_HOST,
    BOT_SERVER_PORT,
    BOT_VERIFICATION_TOKEN,
    DOWNLOAD_DIR,
    TALENT_API_BASE_URL,
    TALENT_API_KEY,
    TALENT_CALLBACK_IP,
    TALENT_CALLBACK_PATH,
    TALENT_CALLBACK_SERVER_HOST,
    TALENT_CALLBACK_SERVER_PORT,
    TALENT_UPLOAD_PATH,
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


IMAGE_CONTENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
}
RESUME_CALLBACK_TIMEOUT_SECONDS = 10 * 60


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


@dataclass(frozen=True)
class ResumeCallbackConfig:
    host: str
    port: int
    callback_path: str

    @property
    def normalized_callback_path(self) -> str:
        path = (self.callback_path or "/").strip()
        if not path.startswith("/"):
            path = f"/{path}"
        return path.rstrip("/") or "/"


class EventServerError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResumeUploadContext:
    message_id: str
    sender_name: str
    file_name: str
    saved_path: Path
    workflow_task_id: str = ""
    preview_task_id: str = ""
    candidate_id: str = ""


class RecruitmentAttachmentBot:
    def __init__(self, download_dir: Path) -> None:
        self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._upload_contexts: dict[str, ResumeUploadContext] = {}
        self._upload_contexts_lock = Lock()

    def handle_event(self, payload: dict[str, Any]) -> None:
        event_type = str((payload.get("header") or {}).get("event_type") or payload.get("type") or "").strip()
        if event_type != "im.message.receive_v1":
            return

        event = payload.get("event") or {}
        sender = event.get("sender") or {}
        if str(sender.get("sender_type") or "").strip().lower() == "app":
            return

        sender_name = extract_sender_name(event)
        message = event.get("message") or {}
        message_type = str(message.get("message_type") or "").strip().lower()
        message_id = str(message.get("message_id") or "").strip()
        if not message_id:
            return

        raw_content = str(message.get("content") or "").strip()
        if not raw_content:
            log_event("忽略", sender_name, message_type or "unknown", "消息内容为空")
            return

        try:
            content = json.loads(raw_content)
        except json.JSONDecodeError:
            log_event("忽略", sender_name, message_type or "unknown", "消息内容不是合法 JSON")
            return

        if message_type == "text":
            self._reply_text_message(message_id, sender_name, content)
            return
        if message_type == "file":
            self._save_file_message(message_id, sender_name, content)
            return
        if message_type == "image":
            self._save_image_message(message_id, sender_name, content)
            return
        log_event("忽略", sender_name, message_type or "unknown", "当前类型不处理")

    def _reply_text_message(self, message_id: str, sender_name: str, content: dict[str, Any]) -> None:
        text = str(content.get("text") or "").strip()
        if not text:
            log_event("忽略", sender_name, "text", "文本为空")
            return

        log_event("收到", sender_name, "text", text)
        reply_text_message(message_id=message_id, text=text)
        log_reply(sender_name, text)

    def _save_file_message(self, message_id: str, sender_name: str, content: dict[str, Any]) -> None:
        file_key = str(content.get("file_key") or "").strip()
        original_name = str(content.get("file_name") or "").strip()
        suffix = Path(original_name).suffix.lower()
        if not file_key or suffix not in {".pdf", ".doc", ".docx"}:
            log_event("忽略", sender_name, "file", f"不支持的文件: {original_name or '<unknown>'}")
            return

        log_event("收到", sender_name, "file", original_name or "<unknown>")
        data, _ = download_message_resource(message_id=message_id, file_key=file_key, resource_type="file")
        saved_path = build_save_path(self.download_dir, original_name, suffix, message_id)
        saved_path.write_bytes(data)

        try:
            upload_response = upload_resume_to_talent(saved_path)
        except Exception as exc:
            reply_text = f"文件 {original_name} 已保存，但上传人才库失败：{exc}"
            reply_text_message(message_id=message_id, text=reply_text)
            log_saved(sender_name, saved_path.name)
            log_reply(sender_name, reply_text)
            return

        if is_truthy(upload_response.get("accepted")):
            context = self._remember_upload_context(message_id, sender_name, original_name, saved_path, upload_response)
            reply_text = build_upload_accepted_message(original_name, upload_response)
            log_upload_context(context)
        else:
            reply_text = f"文件 {original_name} 已保存，但人才库未受理：{short_text(json.dumps(upload_response, ensure_ascii=False), 160)}"

        reply_text_message(message_id=message_id, text=reply_text)
        log_saved(sender_name, saved_path.name)
        log_reply(sender_name, reply_text)

    def _remember_upload_context(
        self,
        message_id: str,
        sender_name: str,
        file_name: str,
        saved_path: Path,
        upload_response: dict[str, Any],
    ) -> ResumeUploadContext:
        context = ResumeUploadContext(
            message_id=message_id,
            sender_name=sender_name,
            file_name=file_name,
            saved_path=saved_path,
            workflow_task_id=str(upload_response.get("workflow_task_id") or "").strip(),
            preview_task_id=str(upload_response.get("preview_task_id") or "").strip(),
            candidate_id=str(upload_response.get("candidate_id") or "").strip(),
        )
        keys = build_upload_context_keys(context)
        with self._upload_contexts_lock:
            for key in keys:
                self._upload_contexts[key] = context
        timeout = Timer(RESUME_CALLBACK_TIMEOUT_SECONDS, self._forget_upload_context, args=(context,))
        timeout.daemon = True
        timeout.start()
        return context

    def handle_resume_callback(self, payload: dict[str, Any]) -> None:
        context = self._pop_upload_context(payload)
        if context is None:
            print(f"[{now_text()}] 回调 | 未匹配到上传任务 | 内容:{short_text(json.dumps(payload, ensure_ascii=False), 240)}", flush=True)
            return

        reply_text = build_resume_callback_message(context, payload)
        reply_text_message(message_id=context.message_id, text=reply_text)
        log_reply(context.sender_name, reply_text)

    def _pop_upload_context(self, payload: dict[str, Any]) -> ResumeUploadContext | None:
        keys = build_callback_lookup_keys(payload)
        with self._upload_contexts_lock:
            for key in keys:
                context = self._upload_contexts.get(key)
                if context is not None:
                    self._remove_upload_context_locked(context)
                    return context
        return None

    def _forget_upload_context(self, context: ResumeUploadContext) -> None:
        with self._upload_contexts_lock:
            removed = self._remove_upload_context_locked(context)
        if removed:
            print(
                f"[{now_text()}] 回调 | 10分钟未收到结果，放弃等待 | "
                f"文件:{short_text(context.file_name)} | workflow:{context.workflow_task_id or '-'}",
                flush=True,
            )

    def _remove_upload_context_locked(self, context: ResumeUploadContext) -> bool:
        removed = False
        for key in build_upload_context_keys(context):
            if self._upload_contexts.get(key) == context:
                self._upload_contexts.pop(key, None)
                removed = True
        return removed

    def _save_image_message(self, message_id: str, sender_name: str, content: dict[str, Any]) -> None:
        image_key = str(content.get("image_key") or "").strip()
        if not image_key:
            log_event("忽略", sender_name, "image", "缺少 image_key")
            return

        data, headers = download_message_resource(message_id=message_id, file_key=image_key, resource_type="image")
        suffix = infer_image_suffix(headers)
        if suffix not in {".jpg", ".png"}:
            log_event("忽略", sender_name, "image", f"不支持的图片类型: {headers.get('content-type', '<unknown>')}")
            return

        original_name = extract_filename_from_headers(headers) or f"{message_id}{suffix}"
        log_event("收到", sender_name, "image", original_name)
        saved_path = build_save_path(self.download_dir, original_name, suffix, message_id)
        saved_path.write_bytes(data)

        reply_text = f"文件 {original_name} 已经接收"
        reply_text_message(message_id=message_id, text=reply_text)
        log_saved(sender_name, saved_path.name)
        log_reply(sender_name, reply_text)


def download_message_resource(message_id: str, file_key: str, resource_type: str) -> tuple[bytes, dict[str, str]]:
    token = get_tenant_access_token()
    return get_bytes(
        f"/im/v1/messages/{message_id}/resources/{file_key}",
        token,
        query={"type": resource_type},
    )


def upload_resume_to_talent(file_path: Path) -> dict[str, Any]:
    upload_path = TALENT_UPLOAD_PATH if TALENT_UPLOAD_PATH.startswith("/") else f"/{TALENT_UPLOAD_PATH}"
    url = f"{TALENT_API_BASE_URL}{upload_path}"
    body, content_type = build_multipart_body(
        fields={"callback_ip": TALENT_CALLBACK_IP},
        file_field="resume_file",
        file_path=file_path,
    )
    headers = {
        "Accept": "application/json",
        "Content-Type": content_type,
        "Authorization": f"Bearer {TALENT_API_KEY}",
        "X-API-Key": TALENT_API_KEY,
        "apikey": TALENT_API_KEY,
    }
    request = urllib.request.Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {short_text(raw, 240)}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(str(exc.reason)) from exc

    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"接口返回不是 JSON：{short_text(raw, 240)}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"接口返回结构不是对象：{short_text(raw, 240)}")
    return data


def build_multipart_body(fields: dict[str, str], file_field: str, file_path: Path) -> tuple[bytes, str]:
    boundary = f"----codex-resume-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        if not value:
            continue
        chunks.extend(
            [
                f"--{boundary}\r\n".encode("utf-8"),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"),
                str(value).encode("utf-8"),
                b"\r\n",
            ]
        )

    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    chunks.extend(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'.encode("utf-8"),
            f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"),
            file_path.read_bytes(),
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def build_upload_accepted_message(file_name: str, response: dict[str, Any]) -> str:
    workflow_task_id = response.get("workflow_task_id")
    preview_task_id = response.get("preview_task_id")
    candidate_id = response.get("candidate_id")
    return (
        f"文件 {file_name} 已上传人才库并进入后台处理。\n"
        f"workflow_task_id: {workflow_task_id}\n"
        f"preview_task_id: {preview_task_id}\n"
        f"candidate_id: {candidate_id}\n"
        "预判、正式入库和评分完成后会继续通知。"
    )


def build_resume_callback_message(context: ResumeUploadContext, payload: dict[str, Any]) -> str:
    status = extract_first_value(payload, ("workflow_task_status", "status", "state", "result_status")) or "completed"
    success_value = extract_first_value(payload, ("success", "accepted", "ok"))
    success_text = ""
    if success_value is not None:
        success_text = "成功" if is_truthy(success_value) else "失败"
    error_text = extract_first_value(payload, ("error", "error_message", "message", "msg", "detail"))
    lines = [
        f"文件 {context.file_name} 的人才库处理已回调。",
        f"workflow_task_id: {context.workflow_task_id or '-'}",
        f"状态: {status}",
    ]
    if success_text:
        lines.append(f"结果: {success_text}")
    if error_text:
        lines.append(f"说明: {short_text(str(error_text), 180)}")
    return "\n".join(lines)


def build_upload_context_keys(context: ResumeUploadContext) -> list[str]:
    pairs = (
        ("workflow_task_id", context.workflow_task_id),
        ("preview_task_id", context.preview_task_id),
        ("candidate_id", context.candidate_id),
    )
    return [f"{name}:{value}" for name, value in pairs if value]


def build_callback_lookup_keys(payload: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    values = flatten_payload_values(payload)
    for field_name in ("workflow_task_id", "preview_task_id", "candidate_id"):
        for value in values.get(field_name, []):
            text = str(value).strip()
            if text:
                keys.append(f"{field_name}:{text}")
    return keys


def flatten_payload_values(payload: Any) -> dict[str, list[Any]]:
    values: dict[str, list[Any]] = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            values.setdefault(str(key), []).append(value)
            child_values = flatten_payload_values(value)
            for child_key, child_items in child_values.items():
                values.setdefault(child_key, []).extend(child_items)
    elif isinstance(payload, list):
        for item in payload:
            child_values = flatten_payload_values(item)
            for child_key, child_items in child_values.items():
                values.setdefault(child_key, []).extend(child_items)
    return values


def extract_first_value(payload: dict[str, Any], keys: tuple[str, ...]) -> Any:
    values = flatten_payload_values(payload)
    for key in keys:
        for value in values.get(key, []):
            if value not in (None, ""):
                return value
    return None


def is_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "ok", "success", "accepted"}
    return bool(value)


def log_upload_context(context: ResumeUploadContext) -> None:
    print(
        f"[{now_text()}] 上传 | 人:{context.sender_name} | 文件:{short_text(context.file_name)} | "
        f"workflow:{context.workflow_task_id or '-'}",
        flush=True,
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


def now_text() -> str:
    return datetime.now().strftime("%H:%M:%S")


def short_text(text: str, limit: int = 80) -> str:
    normalized = " ".join(str(text).split())
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: limit - 3]}..."


def extract_sender_name(event: dict[str, Any]) -> str:
    sender = event.get("sender") or {}
    sender_id = sender.get("sender_id") or {}
    sender_name = str(sender.get("name") or "").strip()
    if sender_name:
        return sender_name
    for key in ("open_id", "user_id", "union_id"):
        value = str(sender_id.get(key) or "").strip()
        if value:
            return value
    return "unknown"


def is_feishu_payload(payload: dict[str, Any]) -> bool:
    if "encrypt" in payload or "challenge" in payload:
        return True
    if str(payload.get("type") or "").strip() == "url_verification":
        return True
    header = payload.get("header")
    if isinstance(header, dict) and header.get("event_type"):
        return True
    event = payload.get("event")
    return isinstance(event, dict) and "message" in event


def log_event(action: str, sender_name: str, message_type: str, detail: str) -> None:
    print(f"[{now_text()}] {action} | 人:{sender_name} | 类型:{message_type} | 内容:{short_text(detail)}", flush=True)


def log_saved(sender_name: str, file_name: str) -> None:
    print(f"[{now_text()}] 保存 | 人:{sender_name} | 文件:{short_text(file_name)}", flush=True)


def log_reply(sender_name: str, reply_text: str) -> None:
    print(f"[{now_text()}] 回复 | 人:{sender_name} | 内容:{short_text(reply_text)}", flush=True)


class FeishuWebhookServer:
    def __init__(self, config: WebhookConfig, bot: RecruitmentAttachmentBot) -> None:
        self.config = config
        self.bot = bot
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="feishu-worker")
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
                    payload = json.loads(raw_body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": "invalid json body"})
                    return

                try:
                    decoded_payload = decode_payload(payload, outer.config.encrypt_key)
                    validate_token(decoded_payload, outer.config.verification_token)
                    if str(decoded_payload.get("type") or "").strip() == "url_verification":
                        print(f"[{now_text()}] 校验 | URL verification", flush=True)
                        self._send_json(HTTPStatus.OK, {"challenge": str(decoded_payload.get("challenge") or "")})
                        return

                    outer._executor.submit(outer._handle_event_async, decoded_payload)
                    self._send_json(HTTPStatus.OK, {"code": 0, "msg": "ok"})
                except EventServerError as exc:
                    print(f"[{now_text()}] 异常 | {exc}", flush=True)
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": str(exc)})
                except Exception as exc:
                    print(f"[{now_text()}] 异常 | {exc}", flush=True)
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

    def _handle_event_async(self, payload: dict[str, Any]) -> None:
        try:
            self.bot.handle_event(payload)
        except Exception as exc:
            print(f"[{now_text()}] 异常 | 后台处理失败: {exc}", flush=True)


class ResumeCallbackServer:
    def __init__(self, config: ResumeCallbackConfig, bot: RecruitmentAttachmentBot) -> None:
        self.config = config
        self.bot = bot
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="resume-callback")
        self._httpd = ThreadingHTTPServer((config.host, config.port), self._build_handler())

    def serve_forever(self) -> None:
        print(
            f"Resume callback server started at "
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
                    payload = json.loads(raw_body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"code": 400, "msg": "invalid json body"})
                    return

                outer._executor.submit(outer._handle_resume_callback_async, payload)
                self._send_json(HTTPStatus.OK, {"code": 0, "msg": "ok"})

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

    def _handle_resume_callback_async(self, payload: dict[str, Any]) -> None:
        try:
            self.bot.handle_resume_callback(payload)
        except Exception as exc:
            print(f"[{now_text()}] 异常 | 人才库回调处理失败: {exc}", flush=True)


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
    parser.add_argument("--resume-callback-host", default=TALENT_CALLBACK_SERVER_HOST)
    parser.add_argument("--resume-callback-port", default=TALENT_CALLBACK_SERVER_PORT, type=int)
    parser.add_argument("--resume-callback-path", default=TALENT_CALLBACK_PATH)
    return parser.parse_args()


def main() -> None:
    require_base_env()
    args = parse_args()
    download_dir = Path(args.download_dir).resolve()
    bot = RecruitmentAttachmentBot(download_dir=download_dir)
    feishu_server = FeishuWebhookServer(
        WebhookConfig(
            host=args.host,
            port=args.port,
            callback_path=args.path,
            verification_token=BOT_VERIFICATION_TOKEN,
            encrypt_key=BOT_ENCRYPT_KEY,
        ),
        bot,
    )
    resume_callback_server = ResumeCallbackServer(
        ResumeCallbackConfig(
            host=args.resume_callback_host,
            port=args.resume_callback_port,
            callback_path=args.resume_callback_path,
        ),
        bot,
    )

    print("Allowed extensions: pdf, doc, docx, jpg, png", flush=True)
    print(f"Download directory: {download_dir}", flush=True)
    callback_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="resume-callback-server")
    callback_thread.submit(resume_callback_server.serve_forever)
    feishu_server.serve_forever()


if __name__ == "__main__":
    main()
