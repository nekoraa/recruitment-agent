import argparse
import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time as clock_time, timedelta, timezone
from queue import Queue, Empty
import io
import contextlib
from pathlib import Path
from typing import Any

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from feishu_api.config import APP_ID, APP_SECRET, require_base_env
from weekly_bot.admin_state import AdminStateStore
from weekly_bot.ai_client import create_ai_client
from weekly_bot.feishu_bitable import FeishuBitableService
from weekly_bot.feishu_contacts import find_unique_open_id_by_name
from weekly_bot.feishu_event_server import FeishuWebhookConfig, FeishuWebhookServer
from weekly_bot.feishu_messenger import reply_text_message, send_interactive_card, send_text_message
from weekly_bot.followup_pipeline import run_weekly_followup
from weekly_bot.manager_summary_pipeline import _build_metrics, _build_people_snapshots, run_manager_weekly_summary
from weekly_bot.pipeline import run_weekly_review
from weekly_bot.report_template_pipeline import create_current_week_report_templates
from weekly_bot.scoring import get_week_context
from weekly_bot.settings import (
    ADMIN_RECEIVE_ID,
    FEISHU_BOT_CALLBACK_PATH,
    FEISHU_BOT_ENCRYPT_KEY,
    FEISHU_BOT_SERVER_HOST,
    FEISHU_BOT_SERVER_PORT,
    FEISHU_BOT_VERIFICATION_TOKEN,
    FEISHU_EVENT_SUBSCRIPTION_MODE,
    PERMISSION_DENIED_TEXT,
    REPORT_APP_TOKEN,
    SCORE_APP_TOKEN,
    SUPER_BOT_TRIGGER_PREFIX,
    SUPER_ADMIN_LOG_VERBOSE,
    WEEKLY_OUTPUT_DIR,
    WEEKLY_DATA_DIR,
    require_weekly_env,
)
from weekly_bot.super_admin_ai import analyze_management_snapshot, decide_next_action, generate_natural_reply, parse_admin_command
from weekly_bot.weekly_tools import (
    query_people_status,
    get_scores_for_week,
    get_scores_for_week_range,
    get_reports_for_week,
    normalize_week_label,
    week_label_from_text,
)

lark = None


class SuperAdminBot:
    def __init__(self) -> None:
        require_base_env()
        require_weekly_env()
        self.state = AdminStateStore()
        self.state.ensure_initialized()
        self.ai_client = create_ai_client()

        self.executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="super-admin-bot")
        self._run_lock = threading.Lock()

        self._busy_lock = threading.Lock()
        self._busy_users: set[str] = set()

        self._chat_history: dict[str, str] = {}
        self._chat_updated: dict[str, datetime] = {}
        self._chat_lock = threading.Lock()
        self._history_limit = 900_000
        self._history_dir = WEEKLY_DATA_DIR / "chat_history"
        self._history_dir.mkdir(parents=True, exist_ok=True)

        self._seen_lock = threading.Lock()
        self._seen_messages: dict[str, datetime] = {}
        self._seen_ttl = timedelta(minutes=10)

        self._permission_cache_lock = threading.Lock()
        self._permission_cache_open_ids: set[str] = set()
        self._permission_cache_unresolved: list[str] = []
        self._permission_cache_updated: datetime | None = None
        self._permission_cache_ttl = timedelta(minutes=5)
        self._permission_cache_signature: str | None = None
        self._permission_last_check: dict[str, datetime] = {}
        self._permission_check_ttl = timedelta(minutes=10)
        self._permission_signature: str | None = None

        self._task_lock = threading.Lock()
        self._task_running: set[str] = set()
        self._task_last_week: dict[str, str] = {}
        self._task_last_time: dict[str, datetime] = {}
        self._pending_confirm: dict[str, dict[str, Any]] = {}
        self._confirm_lock = threading.Lock()

        self._async_loop = asyncio.new_event_loop()
        self._async_thread = threading.Thread(target=self._run_async_loop, daemon=True)
        self._background_started = False

        self._log_verbose = SUPER_ADMIN_LOG_VERBOSE
        self._thinking_state = threading.local()
        self._log_queue: Queue[str] = Queue()
        self._logger_thread = threading.Thread(target=self._log_worker, daemon=True)

        try:
            self._timezone = ZoneInfo("Asia/Shanghai")
        except ZoneInfoNotFoundError:
            self._timezone = datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))

        self._scheduler_thread = threading.Thread(target=self._schedule_loop, daemon=True)

    def start(self, subscription_mode: str = "longconn") -> None:
        mode = (subscription_mode or "longconn").strip().lower()
        self._ensure_background_services_started()
        self._log_startup_snapshot(mode)
        if mode == "webhook":
            self._start_webhook_server()
            return
        if mode == "longconn":
            self._start_long_connection()
            return
        raise RuntimeError(f"不支持的事件订阅方式: {subscription_mode}")

    def _ensure_background_services_started(self) -> None:
        if self._background_started:
            return
        self._async_thread.start()
        self._scheduler_thread.start()
        self._logger_thread.start()
        self._background_started = True

    def _log_startup_snapshot(self, mode: str) -> None:
        snapshot = self.state.snapshot()
        self._log("超级管理机器人已启动")
        self._log(f"事件订阅方式: {mode}")
        self._log(f"触发前缀: {SUPER_BOT_TRIGGER_PREFIX}")
        self._log(f"当前权限人: {snapshot.allowed_user_names or '未配置'}")
        self._log(f"当前周总结接收人: {snapshot.summary_receiver_names or '未配置'}")

    def _start_long_connection(self) -> None:
        lark_module = self._get_lark_module()
        event_handler = (
            lark_module.EventDispatcherHandler.builder("", "", lark_module.LogLevel.INFO)
            .register_p2_im_message_receive_v1(self._handle_message)
            .build()
        )
        client = lark_module.ws.Client(
            APP_ID,
            APP_SECRET,
            log_level=lark_module.LogLevel.INFO,
            event_handler=event_handler,
        )
        self._log("保持此窗口运行，飞书事件会通过长连接推送到当前进程。")
        client.start()

    def _start_webhook_server(self) -> None:
        config = FeishuWebhookConfig(
            host=FEISHU_BOT_SERVER_HOST,
            port=FEISHU_BOT_SERVER_PORT,
            callback_path=FEISHU_BOT_CALLBACK_PATH,
            verification_token=FEISHU_BOT_VERIFICATION_TOKEN,
            encrypt_key=FEISHU_BOT_ENCRYPT_KEY,
        )
        self._log(
            "保持此窗口运行，并将飞书事件订阅地址配置为: "
            f"http://<你的公网地址>:{config.port}{config.normalized_callback_path}"
        )
        server = FeishuWebhookServer(config, on_event=self.handle_webhook_event, logger=self._log)
        server.serve_forever()

    def _get_lark_module(self):
        global lark
        if lark is not None:
            return lark
        try:
            import lark_oapi as lark_module
        except ImportError as exc:
            raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc
        lark = lark_module
        return lark

    def _handle_message(self, data: Any) -> None:
        normalized = self._normalize_message_event(data)
        self._dispatch_message_event(normalized, source="longconn")

    def handle_webhook_event(self, payload: dict[str, Any]) -> None:
        normalized = self._normalize_message_event(payload)
        self._dispatch_message_event(normalized, source="webhook")

    def _dispatch_message_event(self, normalized: dict[str, str], *, source: str) -> None:
        handler_start = datetime.now(self._timezone)
        if not normalized:
            self._log_handler_elapsed(handler_start, "event 为空")
            return

        sender_type = normalized.get("sender_type", "")
        if sender_type == "app":
            self._log_handler_elapsed(handler_start, "忽略机器人自身消息")
            return

        sender_open_id = normalized.get("sender_open_id", "")
        message_type = normalized.get("message_type", "")
        if not message_type:
            self._log_handler_elapsed(handler_start, "message 为空")
            return
        if message_type != "text":
            self._log_handler_elapsed(handler_start, "非文本消息")
            return

        message_id = normalized.get("message_id", "")
        event_id = normalized.get("event_id", "")
        text = normalized.get("text", "")

        start_ts = datetime.now(self._timezone)
        self._log(f"收到超级管理消息事件 | source={source} | ts={start_ts.strftime('%Y-%m-%d %H:%M:%S')}")
        self._log(f"- sender_open_id: {sender_open_id or 'unknown'}")
        self._log(f"- message_id: {message_id or 'missing'}")
        self._log(f"- text: {text or '<empty>'}")

        if not text or not message_id:
            self._log_handler_elapsed(handler_start, "缺少文本或 message_id")
            return

        # 先快速把事件交给后台处理，避免阻塞触发 3 秒超时重推
        dedupe_key = event_id or message_id
        self._submit_async(self._async_process(text, sender_open_id, message_id, dedupe_key, start_ts))
        self._log_handler_elapsed(handler_start, "已提交异步处理（快速返回）")

    def _normalize_message_event(self, data: Any) -> dict[str, str]:
        if isinstance(data, dict):
            event = data.get("event") or {}
            message = event.get("message") or {}
            sender = event.get("sender") or {}
            sender_id = sender.get("sender_id") or {}
            return {
                "sender_type": str(sender.get("sender_type") or "").strip().lower(),
                "sender_open_id": str(sender_id.get("open_id") or sender_id.get("user_id") or "").strip(),
                "message_type": str(message.get("message_type") or "").strip().lower(),
                "message_id": str(message.get("message_id") or "").strip(),
                "event_id": str((data.get("header") or {}).get("event_id") or data.get("uuid") or "").strip(),
                "text": self._extract_text_content(data),
            }

        event = getattr(data, "event", None)
        if not event:
            return {}
        sender = getattr(event, "sender", None)
        sender_id_block = getattr(sender, "sender_id", None)
        message = getattr(event, "message", None)
        return {
            "sender_type": str(getattr(sender, "sender_type", "") or "").strip().lower(),
            "sender_open_id": str(
                getattr(sender_id_block, "open_id", "") or getattr(sender_id_block, "user_id", "") or ""
            ).strip(),
            "message_type": str(getattr(message, "message_type", "") or "").strip().lower() if message else "",
            "message_id": str(getattr(message, "message_id", "") or "").strip() if message else "",
            "event_id": str(getattr(event, "event_id", "") or getattr(event, "uuid", "") or "").strip(),
            "text": self._extract_text_content(data),
        }

    def _extract_text_content(self, data: Any) -> str:
        if isinstance(data, dict):
            message = ((data.get("event") or {}).get("message") or {})
            raw_content = message.get("content", "")
        else:
            event = getattr(data, "event", None)
            message = getattr(event, "message", None) if event else None
            raw_content = getattr(message, "content", "") if message else ""
        if not raw_content:
            return ""
        try:
            payload = json.loads(raw_content)
        except json.JSONDecodeError:
            return str(raw_content).strip()
        if isinstance(payload, dict):
            return str(payload.get("text") or "").strip()
        return ""
    def _resolve_allowed_open_ids(self, *, force: bool = False) -> tuple[set[str], list[str]]:
        cached = None if force else self._resolve_allowed_open_ids_cached()
        if cached is not None:
            return cached
        snapshot = self.state.snapshot()
        resolved: set[str] = set()
        unresolved: list[str] = []
        for name in snapshot.allowed_user_names:
            open_id = find_unique_open_id_by_name(name)
            if not open_id:
                unresolved.append(name)
                continue
            resolved.add(open_id)
        signature = self._permission_signature_from_snapshot(snapshot)
        with self._permission_cache_lock:
            self._permission_cache_open_ids = resolved
            self._permission_cache_unresolved = unresolved
            self._permission_cache_updated = datetime.now(self._timezone)
            self._permission_cache_signature = signature
        return resolved, unresolved

    def _resolve_allowed_open_ids_cached(self, *, allow_stale: bool = False) -> tuple[set[str], list[str]] | None:
        current_signature = self._permission_signature_from_snapshot(self.state.snapshot())
        with self._permission_cache_lock:
            if not self._permission_cache_updated:
                return None
            if self._permission_cache_signature != current_signature:
                return None
            if not allow_stale and datetime.now(self._timezone) - self._permission_cache_updated > self._permission_cache_ttl:
                return None
            return set(self._permission_cache_open_ids), list(self._permission_cache_unresolved)

    def _permission_signature_from_snapshot(self, snapshot) -> str:
        names = [str(name or "").strip() for name in snapshot.allowed_user_names]
        return "|".join(sorted(names))

    def _invalidate_permission_cache(self) -> None:
        with self._permission_cache_lock:
            self._permission_cache_open_ids = set()
            self._permission_cache_unresolved = []
            self._permission_cache_updated = None
            self._permission_cache_signature = None
        self._permission_last_check.clear()

    def _is_allowed(self, sender_open_id: str) -> bool:
        snapshot = self.state.snapshot()
        signature = self._permission_signature_from_snapshot(snapshot)
        if self._permission_signature != signature:
            self._permission_signature = signature
            self._invalidate_permission_cache()

        now = datetime.now(self._timezone)
        last_check = self._permission_last_check.get(sender_open_id)
        if last_check and now - last_check <= self._permission_check_ttl:
            allowed_open_ids, _ = self._resolve_allowed_open_ids()
            return not allowed_open_ids or sender_open_id in allowed_open_ids

        cached = self._resolve_allowed_open_ids_cached(allow_stale=True)
        if cached is not None:
            allowed_open_ids, _ = cached
            if now - (self._permission_cache_updated or now) > self._permission_cache_ttl:
                self._refresh_permission_cache_async()
        else:
            allowed_open_ids, _ = self._resolve_allowed_open_ids(force=True)
        self._permission_last_check[sender_open_id] = now
        return not allowed_open_ids or sender_open_id in allowed_open_ids

    def _refresh_permission_cache_async(self) -> None:
        try:
            self.executor.submit(self._resolve_allowed_open_ids, force=True)
        except Exception:
            return

    def _resolve_command(self, text: str, raw_text: str) -> dict[str, Any]:
        deterministic = self._parse_command_locally(text)
        if deterministic:
            return deterministic
        self._mark_thinking()
        return parse_admin_command(
            self.ai_client,
            trigger_prefix=SUPER_BOT_TRIGGER_PREFIX,
            user_text=raw_text.strip() or text.strip(),
            stream_callback=self._stream_log,
        )

    def _parse_command_locally(self, text: str) -> dict[str, Any] | None:
        clean = str(text or "").strip()
        if not clean or clean in {"帮助", "help", "菜单"}:
            return {"action": "help", "target_name": "", "reason": "本地命中帮助指令"}
        mapping = {
            "状态": "status",
            "系统状态": "status",
            "生成本周周报模板": "seed_current_week_templates",
            "执行周评分": "run_review",
            "执行周提醒": "run_followup",
            "执行周总结": "run_summary",
            "执行全流程": "run_all",
            "管理分析": "analyze",
            "查询评分": "query_scores",
            "查询评分区间": "query_scores_range",
            "查看权限": "list_permissions",
            "查看周总结接收人": "list_summary_receivers",
        }
        if clean in mapping:
            return {"action": mapping[clean], "target_name": "", "reason": "本地命中固定指令"}

        if clean.startswith("添加权限 "):
            return {"action": "add_permission", "target_name": clean.split(" ", 1)[1].strip(), "reason": "本地命中权限新增"}
        if clean.startswith("移除权限 "):
            return {"action": "remove_permission", "target_name": clean.split(" ", 1)[1].strip(), "reason": "本地命中权限移除"}
        if clean.startswith("查询评分 "):
            return {"action": "query_scores", "target_name": clean.split(" ", 1)[1].strip(), "reason": "本地命中评分查询"}
        if clean.startswith("查询评分区间 "):
            return {"action": "query_scores_range", "target_name": clean.split(" ", 1)[1].strip(), "reason": "本地命中评分区间查询"}
        if clean.startswith("添加周总结接收人 "):
            return {
                "action": "add_summary_receiver",
                "target_name": clean.split(" ", 1)[1].strip(),
                "reason": "本地命中周总结接收人新增",
            }
        if clean.startswith("移除周总结接收人 "):
            return {
                "action": "remove_summary_receiver",
                "target_name": clean.split(" ", 1)[1].strip(),
                "reason": "本地命中周总结接收人移除",
            }
        return None

    def _send_instant_response(self, action: str, receive_id: str) -> None:
        if action == "help":
            send_interactive_card(receive_id, self._help_card())
            return
        if action == "status":
            send_interactive_card(receive_id, self._status_card())
            return
        if action == "list_permissions":
            send_interactive_card(receive_id, self._permissions_card())
            return
        if action == "list_summary_receivers":
            send_interactive_card(receive_id, self._summary_receivers_card())
            return

    def _process_message(
        self,
        text: str,
        receive_id: str,
        message_id: str,
        dedupe_key: str,
        received_at: datetime,
    ) -> None:
        try:
            if self._is_duplicate_message(dedupe_key):
                self._log("跳过原因: 重复事件")
                return
            if not self._is_allowed(receive_id):
                self._log("跳过原因: 发送人不在权限名单")
                reply_text_message(message_id=message_id, text=PERMISSION_DENIED_TEXT, reply_in_thread=False)
                return

            if not self._mark_busy(receive_id):
                reply_text_message(message_id=message_id, text="我正在生成回复中，请稍后再发一条消息。", reply_in_thread=False)
                return

            self._append_history(receive_id, f"用户: {text}")
            reply_text_message(message_id=message_id, text="收到，我先分析一下，马上回复你。", reply_in_thread=False)
            ack_ms = self._elapsed_ms(received_at)
            self._log(f"- 已发送确认回复 | 耗时={ack_ms}ms")

            command_text = text.strip()
            if SUPER_BOT_TRIGGER_PREFIX and command_text.startswith(SUPER_BOT_TRIGGER_PREFIX):
                command_text = command_text[len(SUPER_BOT_TRIGGER_PREFIX) :].strip()

            if self._handle_confirmation(receive_id, command_text, message_id):
                return

            command = self._resolve_command(command_text, raw_text=text)
            action = str(command.get("action") or "help").strip()
            target_name = str(command.get("target_name") or "").strip()
            reason = str(command.get("reason") or "").strip()

            self._log(f"- 解析动作: {action}")
            if target_name:
                self._log(f"- 目标姓名: {target_name}")
            if reason:
                self._log(f"- 解析说明: {reason}")

            if action in {"help", "status", "list_permissions", "list_summary_receivers"}:
                if action == "help" and not self._is_explicit_help(text):
                    reply_text, trace_lines, trace_streamed = self._run_agent_workflow(text, receive_id)
                    send_interactive_card(receive_id, self._ai_reply_card(reply_text))
                    if trace_lines and not trace_streamed:
                        self._send_trace_text(receive_id, trace_lines)
                    self._append_history(receive_id, f"机器人: {reply_text}")
                    return
                self._send_instant_response(action, receive_id)
                self._append_history(receive_id, "机器人: 已返回菜单或状态。")
                return

            if self._requires_confirmation(action):
                self._request_confirmation(receive_id, message_id, action, target_name)
                return

            reply_text_message(
                message_id=message_id,
                text=f"我理解你的意思了：{self._action_label(action, target_name)}。我开始处理。",
                reply_in_thread=False,
            )
            self._execute_action(action, target_name, receive_id)
            self._append_history(receive_id, f"机器人: 已执行 {self._action_label(action, target_name)}。")
        finally:
            self._mark_idle(receive_id)
    def _execute_action(self, action: str, target_name: str, receive_id: str) -> tuple[str, str]:
        if not self._acquire_task_slot(action, receive_id):
            return "任务冲突", ""
        try:
            result_title = ""
            result_log = ""
            if action == "add_permission":
                self._execute_add_permission(target_name, receive_id)
                result_title = "权限人已添加"
            elif action == "remove_permission":
                self._execute_remove_permission(target_name, receive_id)
                result_title = "权限人已移除"
            elif action == "add_summary_receiver":
                self._execute_add_summary_receiver(target_name, receive_id)
                result_title = "周总结接收人已添加"
            elif action == "remove_summary_receiver":
                self._execute_remove_summary_receiver(target_name, receive_id)
                result_title = "周总结接收人已移除"
            elif action == "seed_current_week_templates":
                output, log_text = self._run_with_capture(create_current_week_report_templates)
                self._mark_task_done("seed_current_week_templates")
                self._send_action_result(receive_id, "本周周报模板生成完成", output, log_text)
                result_title, result_log = "本周周报模板生成完成", log_text
            elif action == "run_review":
                if not self._has_task_done("run_followup"):
                    send_interactive_card(
                        receive_id,
                        self._result_card("无法执行周评分", ["本周周提醒尚未完成，请先执行周提醒。"]),
                    )
                    return "无法执行周评分", "本周周提醒尚未完成"
                output, log_text = self._run_with_capture(run_weekly_review)
                self._mark_task_done("run_review")
                self._send_action_result(receive_id, "周评分执行完成", output, log_text)
                result_title, result_log = "周评分执行完成", log_text
            elif action == "run_followup":
                output, log_text = self._run_with_capture(run_weekly_followup)
                self._mark_task_done("run_followup")
                self._send_action_result(receive_id, "周提醒执行完成", output, log_text)
                result_title, result_log = "周提醒执行完成", log_text
            elif action == "query_scores":
                week_label = normalize_week_label(target_name or "")
                rows = get_scores_for_week(week_label)
                send_interactive_card(receive_id, self._scores_card(week_label, rows))
                result_title = "评分查询完成"
            elif action == "query_scores_range":
                week_text = target_name or ""
                parts = week_text.replace("～", "-").split("-", 1)
                if len(parts) == 2:
                    start_week = week_label_from_text(parts[0])
                    end_week = week_label_from_text(parts[1])
                else:
                    start_week = week_label_from_text(week_text)
                    end_week = start_week
                range_results = get_scores_for_week_range(start_week, end_week)
                send_interactive_card(receive_id, self._scores_range_card(start_week, end_week, range_results))
                result_title = "评分区间查询完成"
            elif action == "run_summary":
                if not self._has_task_done("run_followup"):
                    send_interactive_card(
                        receive_id,
                        self._result_card("无法执行周总结", ["本周周提醒尚未完成，请先执行周提醒。"]),
                    )
                    return "无法执行周总结", "本周周提醒尚未完成"
                if not self._has_task_done("run_review"):
                    send_interactive_card(
                        receive_id,
                        self._result_card("无法执行周总结", ["本周评分未完成，请先执行周评分。"]),
                    )
                    return "无法执行周总结", "本周评分未完成"
                if not self._review_cooldown_ready(minutes=10):
                    send_interactive_card(
                        receive_id,
                        self._result_card("无法执行周总结", ["周评分完成后需等待 10 分钟再执行周总结。"]),
                    )
                    return "无法执行周总结", "需等待 10 分钟冷却"
                receivers = self.state.snapshot().summary_receiver_names
                output, log_text = self._run_with_capture(
                    lambda: run_manager_weekly_summary(
                        admin_receive_id=ADMIN_RECEIVE_ID,
                        receiver_names=receivers,
                    )
                )
                self._mark_task_done("run_summary")
                self._send_action_result(
                    receive_id,
                    "管理周总结执行完成",
                    output,
                    log_text,
                    extra_lines=[f"接收人名单：{', '.join(receivers) or '未配置'}"],
                )
                result_title, result_log = "管理周总结执行完成", log_text
            elif action == "run_all":
                if not self._has_task_done("run_followup"):
                    followup_output, followup_log = self._run_with_capture(run_weekly_followup)
                    self._mark_task_done("run_followup")
                else:
                    followup_output, followup_log = "本周周提醒已执行", ""
                review_output, review_log = self._run_with_capture(run_weekly_review)
                self._mark_task_done("run_review")
                if not self._review_cooldown_ready(minutes=10):
                    time.sleep(600)
                receivers = self.state.snapshot().summary_receiver_names
                summary_output, summary_log = self._run_with_capture(
                    lambda: run_manager_weekly_summary(
                        admin_receive_id=ADMIN_RECEIVE_ID,
                        receiver_names=receivers,
                    )
                )
                self._mark_task_done("run_summary")
                self._send_action_result(
                    receive_id,
                    "全流程执行完成",
                    summary_output,
                    "\n".join(filter(None, [followup_log, review_log, summary_log])),
                    extra_lines=[
                        f"周提醒：{followup_output}",
                        f"周评分：{review_output}",
                        f"周总结：{summary_output}",
                    ],
                )
                result_title, result_log = "全流程执行完成", "\n".join(filter(None, [followup_log, review_log, summary_log]))
            elif action == "analyze":
                if not self._has_task_done("run_review"):
                    send_interactive_card(
                        receive_id,
                        self._result_card("无法执行管理分析", ["本周评分未完成，请先执行周评分。"]),
                    )
                    return "无法执行管理分析", "本周评分未完成"
                send_interactive_card(receive_id, self._analyze_card())
                result_title = "管理分析完成"
            else:
                send_interactive_card(receive_id, self._help_card("未识别到明确动作，已返回帮助菜单。"))
                result_title = "已返回帮助菜单"
            return result_title or "执行完成", result_log
        except Exception as exc:
            send_interactive_card(receive_id, self._error_card(action, exc))
            return "执行失败", str(exc)
        finally:
            self._release_task_slot(action)

    def _requires_confirmation(self, action: str) -> bool:
        return action in {"seed_current_week_templates", "run_review", "run_followup", "run_summary", "run_all", "analyze"}

    def _run_with_capture(self, func) -> tuple[str, str]:
        buffer = io.StringIO()
        result = None
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            result = func()
        return str(result), buffer.getvalue().strip()

    def _send_action_result(
        self,
        receive_id: str,
        title: str,
        output: str,
        log_text: str,
        extra_lines: list[str] | None = None,
    ) -> None:
        lines = [f"输出文件：{output}"] if output else []
        if extra_lines:
            lines.extend(extra_lines)
        send_interactive_card(receive_id, self._result_card(title, lines))
        if log_text:
            snippet = self._shorten_text(log_text, 2000)
            send_interactive_card(receive_id, self._trace_card(["执行日志:"] + snippet.splitlines()))

    def _request_confirmation(self, receive_id: str, message_id: str, action: str, target_name: str) -> None:
        label = self._action_label(action, target_name)
        with self._confirm_lock:
            self._pending_confirm[receive_id] = {
                "action": action,
                "target_name": target_name,
                "created_at": datetime.now(self._timezone),
            }
        reply_text_message(
            message_id=message_id,
            text=f"你确认要执行【{label}】吗？回复“确认”或“是”继续，回复“取消”停止。",
            reply_in_thread=False,
        )

    def _handle_confirmation(self, receive_id: str, text: str, message_id: str) -> bool:
        normalized = str(text or "").strip()
        if not normalized:
            return False
        with self._confirm_lock:
            pending = self._pending_confirm.get(receive_id)
        if not pending:
            return False
        if normalized in {"取消", "否", "不用", "no", "n"}:
            with self._confirm_lock:
                self._pending_confirm.pop(receive_id, None)
            reply_text_message(message_id=message_id, text="好的，我先不执行。需要时再告诉我。", reply_in_thread=False)
            return True
        if normalized not in {"确认", "是", "好的", "ok", "yes", "y"}:
            reply_text_message(
                message_id=message_id,
                text="正在等待你的确认。回复“确认”继续，或回复“取消”终止。",
                reply_in_thread=False,
            )
            return True
        with self._confirm_lock:
            self._pending_confirm.pop(receive_id, None)
        action = str(pending.get("action") or "help")
        target_name = str(pending.get("target_name") or "")
        reply_text_message(
            message_id=message_id,
            text=f"收到确认，我现在开始执行：{self._action_label(action, target_name)}。",
            reply_in_thread=False,
        )
        self._execute_action(action, target_name, receive_id)
        self._append_history(receive_id, f"机器人: 已执行 {self._action_label(action, target_name)}。")
        return True

    def _execute_add_permission(self, name: str, receive_id: str) -> None:
        open_id = find_unique_open_id_by_name(name)
        if not open_id:
            send_interactive_card(receive_id, self._result_card("添加权限失败", [f"未能唯一解析姓名：{name}"]))
            return
        snapshot = self.state.add_allowed_user(name)
        self._invalidate_permission_cache()
        send_interactive_card(
            receive_id,
            self._result_card(
                "权限人已添加",
                [f"姓名：{name}", f"open_id：{open_id}", f"当前权限人：{', '.join(snapshot.allowed_user_names)}"],
            ),
        )

    def _execute_remove_permission(self, name: str, receive_id: str) -> None:
        snapshot = self.state.remove_allowed_user(name)
        self._invalidate_permission_cache()
        send_interactive_card(
            receive_id,
            self._result_card("权限人已移除", [f"姓名：{name}", f"当前权限人：{', '.join(snapshot.allowed_user_names) or '无'}"]),
        )

    def _execute_add_summary_receiver(self, name: str, receive_id: str) -> None:
        open_id = find_unique_open_id_by_name(name)
        if not open_id:
            send_interactive_card(receive_id, self._result_card("添加周总结接收人失败", [f"未能唯一解析姓名：{name}"]))
            return
        snapshot = self.state.add_summary_receiver(name)
        send_interactive_card(
            receive_id,
            self._result_card(
                "周总结接收人已添加",
                [f"姓名：{name}", f"open_id：{open_id}", f"当前接收人：{', '.join(snapshot.summary_receiver_names)}"],
            ),
        )

    def _execute_remove_summary_receiver(self, name: str, receive_id: str) -> None:
        snapshot = self.state.remove_summary_receiver(name)
        send_interactive_card(
            receive_id,
            self._result_card(
                "周总结接收人已移除",
                [f"姓名：{name}", f"当前接收人：{', '.join(snapshot.summary_receiver_names) or '无'}"],
            ),
        )

    def _analyze_card(self) -> dict[str, Any]:
        context = get_week_context()
        people = _build_people_snapshots(FeishuBitableService(), context.current_week_label)
        metrics = _build_metrics(people)
        snapshot = {
            "current_week": context.current_week_label,
            "report_app_token": REPORT_APP_TOKEN,
            "score_app_token": SCORE_APP_TOKEN,
            "metrics": metrics,
            "people": people,
            "latest_output_files": self._latest_output_files(),
        }
        self._mark_thinking()
        payload = analyze_management_snapshot(self.ai_client, snapshot=snapshot, stream_callback=self._stream_log)
        # 思考过程不直接输出，避免刷屏
        return {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": "blue",
                "title": {"tag": "plain_text", "content": str(payload.get("headline") or "管理分析")},
            },
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": str(payload.get("summary") or "暂无结论")}},
                {"tag": "hr"},
                {"tag": "div", "text": {"tag": "lark_md", "content": "**风险点**\n" + self._bullet_text(payload.get("risks") or [], "暂无明显风险")}},
                {"tag": "div", "text": {"tag": "lark_md", "content": "**建议动作**\n" + self._bullet_text(payload.get("actions") or [], "暂无额外动作")}},
                {"tag": "div", "text": {"tag": "lark_md", "content": "**重点关注人员**\n" + self._bullet_text(payload.get("focus_people") or [], "暂无")}},
            ],
        }

    def _latest_output_files(self) -> list[str]:
        if not WEEKLY_OUTPUT_DIR.exists():
            return []
        files = sorted(WEEKLY_OUTPUT_DIR.glob("*.txt"), key=lambda item: item.stat().st_mtime, reverse=True)
        return [file.name for file in files[:5]]

    def _help_card(self, extra_note: str = "") -> dict[str, Any]:
        lines = [
            f"前缀：`{SUPER_BOT_TRIGGER_PREFIX}`",
            "支持自然语言指令，无需固定命令。",
            "可用命令：",
            "帮助",
            "状态",
            "执行周评分",
            "执行周提醒",
            "执行周总结",
            "执行全流程",
            "管理分析",
            "查询评分 2026年第15周",
            "查询评分区间 2026年第15周-2026年第18周",
            "查看权限",
            "添加权限 张三",
            "移除权限 张三",
            "查看周总结接收人",
            "添加周总结接收人 张三",
            "移除周总结接收人 张三",
        ]
        if extra_note:
            lines.insert(0, extra_note)
        return self._result_card("超级管理机器人菜单", lines)

    def _status_card(self) -> dict[str, Any]:
        snapshot = self.state.snapshot()
        allowed_open_ids, unresolved = self._resolve_allowed_open_ids()
        context = get_week_context()
        return self._result_card(
            "系统状态",
            [
                f"当前周次：{context.current_week_label}",
                f"下周周次：{context.next_week_label}",
                f"权限人数：{len(snapshot.allowed_user_names)}",
                f"已解析权限 open_id 数：{len(allowed_open_ids)}",
                f"周总结接收人数：{len(snapshot.summary_receiver_names)}",
                f"权限解析失败姓名：{', '.join(unresolved) or '无'}",
                f"调度状态：{self._schedule_status_text()}",
            ],
        )

    def _permissions_card(self) -> dict[str, Any]:
        snapshot = self.state.snapshot()
        return self._result_card("权限名单", snapshot.allowed_user_names or ["当前没有配置权限人"])

    def _summary_receivers_card(self) -> dict[str, Any]:
        snapshot = self.state.snapshot()
        return self._result_card("周总结接收人", snapshot.summary_receiver_names or ["当前没有配置周总结接收人"])

    def _scores_card(self, week_label: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"**周次**：{week_label}"},
            },
            {"tag": "hr"},
        ]
        if not rows:
            elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": "暂无评分数据"}]})
        else:
            for item in rows:
                elements.append(
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": (
                                f"**{item['name']}** | 总分: {item['score'] or '未评分'} | "
                                f"等级: {item['grade'] or '-'}\n建议: {item['advice'] or '-'}"
                            ),
                        },
                    }
                )
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "turquoise", "title": {"tag": "plain_text", "content": "周评分查询结果"}},
            "elements": elements,
        }

    def _scores_range_card(
        self,
        start_week: str,
        end_week: str,
        results: dict[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        elements: list[dict[str, Any]] = [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"**查询区间**：{start_week} - {end_week}"},
            },
            {"tag": "hr"},
        ]
        if not results:
            elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": "暂无评分数据"}]})
        else:
            for week_label, rows in results.items():
                elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"**{week_label}**"}})
                if not rows:
                    elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": "暂无评分数据"}]})
                    continue
                for item in rows:
                    elements.append(
                        {
                            "tag": "div",
                            "text": {
                                "tag": "lark_md",
                                "content": (
                                    f"{item['name']} | 总分: {item['score'] or '未评分'} | "
                                    f"等级: {item['grade'] or '-'}"
                                ),
                            },
                        }
                    )
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "turquoise", "title": {"tag": "plain_text", "content": "周评分区间查询"}},
            "elements": elements,
        }

    def _result_card(self, title: str, lines: list[str]) -> dict[str, Any]:
        body = "\n".join(f"- {line}" for line in lines if str(line).strip()) or "- 无"
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "turquoise", "title": {"tag": "plain_text", "content": title}},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content": body}}],
        }

    def _ai_reply_card(self, reply_text: str) -> dict[str, Any]:
        elements: list[dict[str, Any]] = [
            {"tag": "div", "text": {"tag": "lark_md", "content": reply_text or "我在。"}},
        ]
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "blue", "title": {"tag": "plain_text", "content": "智能助手回复"}},
            "elements": elements,
        }

    def _send_trace_text(self, receive_id: str, trace_lines: list[str]) -> None:
        if not receive_id or not trace_lines:
            return
        lines = ["执行轨迹:"] + [f"- {line}" for line in trace_lines]
        for line in lines:
            send_interactive_card(receive_id, self._trace_card([line]))

    def _send_trace_line_stream(self, receive_id: str, line: str, header_sent: bool) -> bool:
        if not receive_id:
            return header_sent
        if not header_sent:
            send_interactive_card(receive_id, self._trace_card(["执行轨迹:"]))
            header_sent = True
        send_interactive_card(receive_id, self._trace_card([f"- {line}"]))
        return header_sent

    def _trace_card(self, lines: list[str]) -> dict[str, Any]:
        content = "\n".join(lines)
        return {
            "config": {"wide_screen_mode": True},
            "elements": [
                {
                    "tag": "note",
                    "elements": [
                        {
                            "tag": "plain_text",
                            "content": content,
                        }
                    ],
                }
            ],
        }

    def _error_card(self, action: str, exc: Exception) -> dict[str, Any]:
        return {
            "config": {"wide_screen_mode": True},
            "header": {"template": "red", "title": {"tag": "plain_text", "content": "执行失败"}},
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": f"**动作**：{self._action_label(action, '')}\n**错误**：{exc}",
                    },
                }
            ],
        }

    def _action_label(self, action: str, target_name: str) -> str:
        labels = {
            "seed_current_week_templates": "生成本周周报模板",
            "run_review": "执行周评分",
            "run_followup": "执行周提醒",
            "run_summary": "执行周总结",
            "run_all": "执行全流程",
            "analyze": "管理分析",
            "query_scores": "查询评分",
            "query_scores_range": "查询评分区间",
            "query_people_status": "查询人员状态",
            "add_permission": f"添加权限 {target_name}".strip(),
            "remove_permission": f"移除权限 {target_name}".strip(),
            "add_summary_receiver": f"添加周总结接收人 {target_name}".strip(),
            "remove_summary_receiver": f"移除周总结接收人 {target_name}".strip(),
        }
        return labels.get(action, action)

    def _bullet_text(self, items: list[Any], fallback: str) -> str:
        cleaned = [str(item).strip() for item in items if str(item).strip()]
        if not cleaned:
            return f"- {fallback}"
        return "\n".join(f"- {item}" for item in cleaned)

    def _shorten_text(self, text: str, limit: int = 600) -> str:
        value = str(text or "").strip()
        if len(value) <= limit:
            return value
        return value[:limit] + "..."

    def _log(self, message: str) -> None:
        if not self._log_verbose:
            return
        ts = datetime.now(self._timezone).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        self._log_queue.put(f"[{ts}] {message}")

    def _log_worker(self) -> None:
        while True:
            try:
                line = self._log_queue.get(timeout=0.5)
            except Empty:
                continue
            print(line, flush=True)

    def _elapsed_ms(self, start_ts: datetime) -> int:
        delta = datetime.now(self._timezone) - start_ts
        return int(delta.total_seconds() * 1000)

    def _log_handler_elapsed(self, start_ts: datetime, note: str) -> None:
        elapsed = self._elapsed_ms(start_ts)
        self._log(f"- handler结束 | 耗时={elapsed}ms | 说明: {note}")
        if elapsed >= 2500:
            self._log("警告: handler 接近/超过 3 秒，可能触发长连接超时重推。")

    def _mark_thinking(self) -> None:
        if not self._log_verbose:
            return
        self._thinking_state.active = True
        self._thinking_state.emitted = False

    def _stream_log(self, chunk: str) -> None:
        if not self._log_verbose:
            return
        if getattr(self._thinking_state, "active", False) and not getattr(self._thinking_state, "emitted", False):
            self._log("正在思考...")
            self._thinking_state.emitted = True

    def _run_agent_workflow(self, user_text: str, receive_id: str) -> tuple[str, list[str], bool]:
        tools = [
            {"name": "get_current_week", "description": "获取本周周次，便于推断上周/下周等表达"},
            {"name": "get_current_time", "description": "获取当前时间，用于判断时间或记录日志"},
            {
                "name": "help",
                "description": "获取超级管理机器人菜单，包含所有可用命令说明",
            },
            {
                "name": "status",
                "description": "查看系统状态，包括周次、权限配置、调度执行状态",
            },
            {
                "name": "seed_current_week_templates",
                "description": "生成本周周报模板：为所有人的周报表补齐本周默认模板，并返回周报链接",
            },
            {
                "name": "run_review",
                "description": "执行周评分流程：读取周报、评分、写入评分表、创建下周模板",
            },
            {
                "name": "run_followup",
                "description": "执行周提醒流程：检查周报质量并发送提醒",
            },
            {
                "name": "run_summary",
                "description": "执行周总结流程：生成管理周总结并发送到接收人",
            },
            {
                "name": "run_all",
                "description": "执行完整流程：周提醒 -> 周评分 -> 周总结",
            },
            {
                "name": "analyze",
                "description": "管理分析：基于评分与周报情况生成风险点和建议",
            },
            {
                "name": "query_scores",
                "description": "查询指定周次评分（简版）",
                "args": {"week_label": "2026年第15周"},
            },
            {
                "name": "query_scores_detail",
                "description": "查询指定周次评分详情（含分数、等级、建议）",
                "args": {"week_label": "2026年第15周"},
            },
            {
                "name": "query_scores_range",
                "description": "查询周次区间评分",
                "args": {"start_week": "2026年第15周", "end_week": "2026年第18周"},
            },
            {
                "name": "query_reports",
                "description": "查询指定周次周报概况（提交数/未提交）",
                "args": {"week_label": "2026年第15周"},
            },
            {
                "name": "query_reports_detail",
                "description": "查询指定周次周报详情（每人条目与摘要）",
                "args": {"week_label": "2026年第15周"},
            },
            {
                "name": "query_people_status",
                "description": (
                    "查询人员状态表，支持按可安排状态、技术栈、姓名关键字筛选。"
                    "处理类似“哪些人可安排任务”“我要 Java 技术栈的人”"
                ),
                "args": {
                    "available_only": True,
                    "skills": ["java"],
                    "name_keyword": "",
                    "limit": 20,
                },
            },
            {"name": "list_permissions", "description": "查看权限人名单"},
            {"name": "add_permission", "description": "添加权限人", "args": {"name": "张三"}},
            {"name": "remove_permission", "description": "移除权限人", "args": {"name": "张三"}},
            {"name": "list_summary_receivers", "description": "查看周总结接收人"},
            {"name": "add_summary_receiver", "description": "添加周总结接收人", "args": {"name": "张三"}},
            {"name": "remove_summary_receiver", "description": "移除周总结接收人", "args": {"name": "张三"}},
        ]
        trace_lines: list[str] = []
        header_sent = False
        history = self._get_history(receive_id)
        context = ""

        last_tool = ""
        repeat_count = 0
        for step in range(1, 21):
            self._mark_thinking()
            decision = decide_next_action(
                self.ai_client,
                user_text=user_text + ("\n" + context if context else ""),
                history=history,
                tool_list=tools,
            )
            action = str(decision.get("action") or "respond").strip()
            if action == "respond":
                message = str(decision.get("message") or "").strip()
                trace_lines.append(f"步骤{step}: 决定直接回复")
                header_sent = self._send_trace_line_stream(receive_id, f"步骤{step}: 决定直接回复", header_sent)
                return (
                    message or "我在。你可以告诉我需要哪类数据，比如查询周评分、周总结或系统状态。",
                    trace_lines,
                    header_sent,
                )

            tool_name = str(decision.get("tool_name") or "").strip()
            tool_args = decision.get("tool_args") or {}
            if tool_name == last_tool:
                repeat_count += 1
            else:
                repeat_count = 0
            last_tool = tool_name
            if repeat_count >= 2:
                trace_lines.append("检测到工具重复调用，直接给出答复。")
                header_sent = self._send_trace_line_stream(receive_id, "检测到工具重复调用，直接给出答复。", header_sent)
                return ("我已经查到评分信息了。需要我按姓名列出分数和等级吗？", trace_lines, header_sent)
            trace_lines.append(f"步骤{step}: 决定调用工具 {tool_name}")
            header_sent = self._send_trace_line_stream(receive_id, f"步骤{step}: 决定调用工具 {tool_name}", header_sent)
            tool_result = self._run_tool(tool_name, tool_args, receive_id)
            trace_lines.append(f"调用工具: {tool_name} | 参数: {tool_args} | 结果: {tool_result['summary']}")
            header_sent = self._send_trace_line_stream(
                receive_id,
                f"调用工具: {tool_name} | 参数: {tool_args} | 结果: {tool_result['summary']}",
                header_sent,
            )
            context = f"工具结果: {tool_result['summary']}"
            if tool_result.get("detail"):
                context += f"\n详情: {tool_result['detail']}"

        trace_lines.append("已达到最大思考步数，直接给出答复。")
        header_sent = self._send_trace_line_stream(receive_id, "已达到最大思考步数，直接给出答复。", header_sent)
        return ("我已经取到相关数据了，你还需要我继续做哪些分析？", trace_lines, header_sent)

    def _run_tool(self, tool_name: str, tool_args: dict[str, Any], receive_id: str) -> dict[str, Any]:
        if tool_name == "get_current_week":
            week_label = get_week_context().current_week_label
            return {"summary": f"本周周次是 {week_label}"}
        if tool_name == "get_current_time":
            now = datetime.now(self._timezone)
            return {"summary": f"当前时间是 {now.strftime('%Y-%m-%d %H:%M:%S')} ({self._timezone})"}
        if tool_name == "help":
            send_interactive_card(receive_id, self._help_card())
            return {"summary": "已返回帮助菜单", "detail": "帮助菜单已发送"}
        if tool_name == "status":
            send_interactive_card(receive_id, self._status_card())
            return {"summary": "已返回系统状态", "detail": "系统状态卡片已发送"}
        if tool_name == "seed_current_week_templates":
            title, log_text = self._execute_action("seed_current_week_templates", "", receive_id)
            return {"summary": title, "detail": log_text or "本周周报模板已开始生成"}
        if tool_name == "run_review":
            title, log_text = self._execute_action("run_review", "", receive_id)
            return {"summary": title, "detail": log_text or "周评分流程已开始执行"}
        if tool_name == "run_followup":
            title, log_text = self._execute_action("run_followup", "", receive_id)
            return {"summary": title, "detail": log_text or "周提醒流程已开始执行"}
        if tool_name == "run_summary":
            title, log_text = self._execute_action("run_summary", "", receive_id)
            return {"summary": title, "detail": log_text or "周总结流程已开始执行"}
        if tool_name == "run_all":
            title, log_text = self._execute_action("run_all", "", receive_id)
            return {"summary": title, "detail": log_text or "全流程已开始执行"}
        if tool_name == "analyze":
            title, log_text = self._execute_action("analyze", "", receive_id)
            return {"summary": title, "detail": log_text or "管理分析已开始执行"}
        if tool_name == "query_scores":
            week_label = normalize_week_label(str(tool_args.get("week_label") or ""))
            rows = get_scores_for_week(week_label)
            summary = f"{week_label} 共 {len(rows)} 人"
            detail = self._format_score_details(rows)
            return {"summary": summary, "detail": detail}
        if tool_name == "query_scores_detail":
            week_label = normalize_week_label(str(tool_args.get("week_label") or ""))
            rows = get_scores_for_week(week_label)
            summary = f"{week_label} 共 {len(rows)} 人"
            detail = self._format_score_details(rows)
            return {"summary": summary, "detail": detail}
        if tool_name == "query_reports":
            week_label = normalize_week_label(str(tool_args.get("week_label") or ""))
            rows = get_reports_for_week(week_label)
            total = len(rows)
            submitted = len([item for item in rows if item.get("record_count", 0) > 0])
            missing = total - submitted
            summary = f"{week_label} 共 {total} 人，已提交 {submitted}，未提交 {missing}"
            detail = self._format_report_details(rows)
            return {"summary": summary, "detail": detail}
        if tool_name == "query_reports_detail":
            week_label = normalize_week_label(str(tool_args.get("week_label") or ""))
            rows = get_reports_for_week(week_label)
            total = len(rows)
            submitted = len([item for item in rows if item.get("record_count", 0) > 0])
            missing = total - submitted
            summary = f"{week_label} 共 {total} 人，已提交 {submitted}，未提交 {missing}"
            detail = self._format_report_details(rows)
            return {"summary": summary, "detail": detail}
        if tool_name == "query_scores_range":
            start_week = week_label_from_text(str(tool_args.get("start_week") or ""))
            end_week = week_label_from_text(str(tool_args.get("end_week") or ""))
            results = get_scores_for_week_range(start_week, end_week)
            summary = f"{start_week} - {end_week} 共 {len(results)} 周"
            detail = "已返回区间评分结果"
            return {"summary": summary, "detail": detail}
        if tool_name == "query_people_status":
            available_only = bool(tool_args.get("available_only", False))
            skills = self._parse_tool_skill_args(tool_args.get("skills"))
            name_keyword = str(tool_args.get("name_keyword") or "").strip()
            limit_raw = tool_args.get("limit")
            try:
                limit = int(limit_raw) if limit_raw is not None else 20
            except (TypeError, ValueError):
                limit = 20
            result = query_people_status(
                available_only=available_only,
                skills=skills,
                name_keyword=name_keyword,
                limit=limit,
            )
            rows = result.get("rows") or []
            summary_data = result.get("summary") or {}
            summary = (
                f"人员状态匹配 {summary_data.get('matched_records', len(rows))} 人"
                f"（可安排 {summary_data.get('available_records', 0)} 人）"
            )
            detail = self._format_people_status_details(rows, str(result.get("table_url") or ""))
            return {"summary": summary, "detail": detail}
        if tool_name == "list_permissions":
            send_interactive_card(receive_id, self._permissions_card())
            snapshot = self.state.snapshot()
            names = "、".join(snapshot.allowed_user_names) if snapshot.allowed_user_names else "无"
            return {"summary": f"权限人 {len(snapshot.allowed_user_names)} 人", "detail": f"名单: {names}"}
        if tool_name == "add_permission":
            name = str(tool_args.get("name") or "").strip()
            if name:
                self._execute_add_permission(name, receive_id)
                return {"summary": f"已添加权限人 {name}", "detail": "权限名单已更新"}
            return {"summary": "未提供权限人姓名", "detail": "缺少 name 参数"}
        if tool_name == "remove_permission":
            name = str(tool_args.get("name") or "").strip()
            if name:
                self._execute_remove_permission(name, receive_id)
                return {"summary": f"已移除权限人 {name}", "detail": "权限名单已更新"}
            return {"summary": "未提供权限人姓名", "detail": "缺少 name 参数"}
        if tool_name == "list_summary_receivers":
            send_interactive_card(receive_id, self._summary_receivers_card())
            snapshot = self.state.snapshot()
            names = "、".join(snapshot.summary_receiver_names) if snapshot.summary_receiver_names else "无"
            return {"summary": f"周总结接收人 {len(snapshot.summary_receiver_names)} 人", "detail": f"名单: {names}"}
        if tool_name == "add_summary_receiver":
            name = str(tool_args.get("name") or "").strip()
            if name:
                self._execute_add_summary_receiver(name, receive_id)
                return {"summary": f"已添加周总结接收人 {name}", "detail": "接收人名单已更新"}
            return {"summary": "未提供周总结接收人姓名", "detail": "缺少 name 参数"}
        if tool_name == "remove_summary_receiver":
            name = str(tool_args.get("name") or "").strip()
            if name:
                self._execute_remove_summary_receiver(name, receive_id)
                return {"summary": f"已移除周总结接收人 {name}", "detail": "接收人名单已更新"}
            return {"summary": "未提供周总结接收人姓名", "detail": "缺少 name 参数"}
        return {"summary": "未知工具"}

    def _format_score_details(self, rows: list[dict[str, Any]]) -> str:
        if not rows:
            return "暂无评分明细"
        parts: list[str] = []
        for item in rows:
            name = item.get("name") or "未知"
            score = item.get("score") or "未评分"
            grade = item.get("grade") or "-"
            advice = item.get("advice") or "-"
            parts.append(f"{name}: {score} 分 | 等级: {grade} | 建议: {advice}")
        return "; ".join(parts)

    def _format_report_details(self, rows: list[dict[str, Any]]) -> str:
        if not rows:
            return "暂无周报记录"
        parts: list[str] = []
        for item in rows:
            name = item.get("name") or "未知"
            count = int(item.get("record_count") or 0)
            summaries = item.get("summaries") or []
            if not summaries:
                parts.append(f"{name}: 未提交")
                continue
            limited = summaries[:6]
            summary_text = "；".join(limited)
            if len(summaries) > 6:
                summary_text += "……"
            parts.append(f"{name}: {count} 条 | {summary_text}")
        return " | ".join(parts)

    def _format_people_status_details(self, rows: list[dict[str, Any]], table_url: str) -> str:
        if not rows:
            return f"暂无匹配人员。状态表: {table_url}" if table_url else "暂无匹配人员"
        parts: list[str] = []
        for item in rows:
            name = str(item.get("name") or "未知")
            availability = str(item.get("availability") or "未知")
            skills = ", ".join(item.get("skills") or []) or "-"
            proactivity = str(item.get("proactivity") or "-")
            capability = str(item.get("capability") or "-")
            note = str(item.get("note") or "-")
            parts.append(
                f"{name}: 可用状态={availability} | 技术栈={skills} | 积极性={proactivity} | 技能能力={capability} | 备注={note}"
            )
        detail = " ; ".join(parts)
        if table_url:
            detail = f"{detail} ; 状态表: {table_url}"
        return detail

    def _parse_tool_skill_args(self, raw_value: Any) -> list[str]:
        if raw_value is None:
            return []
        if isinstance(raw_value, list):
            return [str(item).strip() for item in raw_value if str(item).strip()]
        text = str(raw_value).replace("，", ",").replace("、", ",")
        return [item.strip() for item in text.split(",") if item.strip()]
    def _append_history(self, open_id: str, text: str) -> None:
        if not open_id:
            return
        with self._chat_lock:
            current = self._chat_history.get(open_id, "")
            combined = (current + "\n" + text).strip() if current else text
            if len(combined) > self._history_limit:
                combined = combined[-self._history_limit :]
            self._chat_history[open_id] = combined
            self._chat_updated[open_id] = datetime.now(self._timezone)
            self._persist_history(open_id, combined)

    def _get_history(self, open_id: str) -> str:
        if not open_id:
            return ""
        with self._chat_lock:
            if open_id not in self._chat_history:
                self._chat_history[open_id] = self._load_history(open_id)
            last_time = self._chat_updated.get(open_id)
            if last_time and datetime.now(self._timezone) - last_time > timedelta(days=1):
                self._chat_history.pop(open_id, None)
                self._chat_updated.pop(open_id, None)
                self._clear_history_file(open_id)
                return ""
            return self._chat_history.get(open_id, "")

    def _history_path(self, open_id: str) -> Path:
        safe_id = "".join(ch for ch in open_id if ch.isalnum() or ch in {"_", "-"})
        return self._history_dir / f"{safe_id}.txt"

    def _load_history(self, open_id: str) -> str:
        path = self._history_path(open_id)
        if not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def _persist_history(self, open_id: str, content: str) -> None:
        path = self._history_path(open_id)
        try:
            path.write_text(content, encoding="utf-8")
        except OSError:
            return

    def _clear_history_file(self, open_id: str) -> None:
        path = self._history_path(open_id)
        try:
            if path.exists():
                path.unlink()
        except OSError:
            return

    def _run_async_loop(self) -> None:
        asyncio.set_event_loop(self._async_loop)
        self._async_loop.run_forever()

    def _submit_async(self, coro: asyncio.Future) -> None:
        asyncio.run_coroutine_threadsafe(coro, self._async_loop)

    async def _async_reply(self, message_id: str, text: str) -> None:
        await asyncio.to_thread(reply_text_message, message_id=message_id, text=text, reply_in_thread=False)

    async def _async_process(
        self,
        text: str,
        receive_id: str,
        message_id: str,
        dedupe_key: str,
        received_at: datetime,
    ) -> None:
        await asyncio.to_thread(self._process_message, text, receive_id, message_id, dedupe_key, received_at)

    def _is_explicit_help(self, text: str) -> bool:
        clean = str(text or "").strip()
        return any(keyword in clean for keyword in ["帮助", "菜单", "指令", "怎么用", "有哪些功能"])

    def _mark_busy(self, open_id: str) -> bool:
        if not open_id:
            return False
        with self._busy_lock:
            if open_id in self._busy_users:
                return False
            self._busy_users.add(open_id)
            return True

    def _mark_idle(self, open_id: str) -> None:
        if not open_id:
            return
        with self._busy_lock:
            self._busy_users.discard(open_id)

    def _is_duplicate_message(self, message_id: str) -> bool:
        if not message_id:
            return False
        now = datetime.now(self._timezone)
        with self._seen_lock:
            expired = [mid for mid, ts in self._seen_messages.items() if now - ts > self._seen_ttl]
            for mid in expired:
                self._seen_messages.pop(mid, None)
            if message_id in self._seen_messages:
                return True
            self._seen_messages[message_id] = now
        return False

    def _acquire_task_slot(self, action: str, receive_id: str) -> bool:
        heavy_actions = {"seed_current_week_templates", "run_review", "run_followup", "run_summary", "run_all", "analyze"}
        if action in heavy_actions:
            if not self._run_lock.acquire(blocking=False):
                send_interactive_card(
                    receive_id,
                    self._result_card("正在执行中", [f"当前已有任务在执行，请稍后再试。动作：{self._action_label(action, '')}"]),
                )
                return False
        with self._task_lock:
            if action in self._task_running:
                send_interactive_card(
                    receive_id,
                    self._result_card("任务重复", [f"{self._action_label(action, '')} 正在执行中，请稍后。"]),
                )
                if action in heavy_actions and self._run_lock.locked():
                    self._run_lock.release()
                return False
            self._task_running.add(action)
        return True

    def _release_task_slot(self, action: str) -> None:
        with self._task_lock:
            self._task_running.discard(action)
        if self._run_lock.locked():
            self._run_lock.release()

    def _current_week_key(self) -> str:
        return get_week_context().current_week_label

    def _mark_task_done(self, action: str) -> None:
        self._task_last_week[action] = self._current_week_key()
        self._task_last_time[action] = datetime.now(self._timezone)

    def _has_task_done(self, action: str) -> bool:
        return self._task_last_week.get(action) == self._current_week_key()

    def _review_cooldown_ready(self, minutes: int = 10) -> bool:
        last_time = self._task_last_time.get("run_review")
        if not last_time:
            return False
        return datetime.now(self._timezone) >= last_time + timedelta(minutes=minutes)

    def _schedule_loop(self) -> None:
        while True:
            try:
                self._run_schedules()
            except Exception as exc:
                if ADMIN_RECEIVE_ID:
                    send_interactive_card(
                        ADMIN_RECEIVE_ID,
                        self._error_card("schedule_loop", exc),
                    )
            time.sleep(30)

    def _run_schedules(self) -> None:
        now = datetime.now(self._timezone)
        today = now.strftime("%Y-%m-%d")
        weekday = now.weekday()

        if weekday == 2:
            self._run_followup_if_time("followup_wed", today, now, clock_time(20, 0))
        if weekday == 6:
            self._run_followup_if_time("followup_sun", today, now, clock_time(21, 0))
            self._run_review_and_summary_if_time("review_sun", today, now, clock_time(22, 0))

    def _run_followup_if_time(self, marker: str, today: str, now: datetime, target_time: clock_time) -> None:
        if now.time() < target_time:
            return
        if self.state.get_schedule_marker(marker) == today:
            return
        if not self._run_lock.acquire(blocking=False):
            return
        try:
            output = run_weekly_followup()
            self.state.set_schedule_marker(marker, today)
            self._mark_task_done("run_followup")
            if ADMIN_RECEIVE_ID:
                send_interactive_card(
                    ADMIN_RECEIVE_ID,
                    self._result_card(
                        "周提醒自动执行完成",
                        [f"输出文件：{output}", f"触发时间：{target_time.strftime('%H:%M')}"]
                    ),
                )
        finally:
            self._run_lock.release()

    def _run_review_and_summary_if_time(self, marker: str, today: str, now: datetime, target_time: clock_time) -> None:
        if now.time() < target_time:
            return
        if self.state.get_schedule_marker(marker) == today:
            return
        if not self._run_lock.acquire(blocking=False):
            return
        try:
            if not self._has_task_done("run_followup"):
                run_weekly_followup()
                self._mark_task_done("run_followup")
            review_output = run_weekly_review()
            receivers = self.state.snapshot().summary_receiver_names
            self._mark_task_done("run_review")
            if not self._review_cooldown_ready(minutes=10):
                time.sleep(600)
            summary_output = run_manager_weekly_summary(
                admin_receive_id=ADMIN_RECEIVE_ID,
                receiver_names=receivers,
            )
            self.state.set_schedule_marker(marker, today)
            self._mark_task_done("run_summary")
            if ADMIN_RECEIVE_ID:
                send_interactive_card(
                    ADMIN_RECEIVE_ID,
                    self._result_card(
                        "周评分+周总结自动执行完成",
                        [
                            f"周评分输出：{review_output}",
                            f"周总结输出：{summary_output}",
                            f"触发时间：{target_time.strftime('%H:%M')}",
                        ],
                    ),
                )
        finally:
            self._run_lock.release()

    def _schedule_status_text(self) -> str:
        wed = self.state.get_schedule_marker("followup_wed") or "未执行"
        sun_follow = self.state.get_schedule_marker("followup_sun") or "未执行"
        sun_review = self.state.get_schedule_marker("review_sun") or "未执行"
        return f"周三提醒:{wed} | 周日提醒:{sun_follow} | 周日评分+总结:{sun_review}"


def parse_super_admin_bot_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动飞书超级管理机器人")
    parser.add_argument(
        "--mode",
        choices=["longconn", "webhook"],
        default="",
        help="事件订阅方式：longconn=长连接，webhook=开发者服务器",
    )
    return parser.parse_args()


def choose_event_subscription_mode(cli_mode: str = "") -> str:
    normalized_cli_mode = (cli_mode or "").strip().lower()
    if normalized_cli_mode in {"longconn", "webhook"}:
        return normalized_cli_mode

    normalized_env_mode = FEISHU_EVENT_SUBSCRIPTION_MODE.strip().lower()
    if normalized_env_mode in {"longconn", "webhook"}:
        print(f"已使用 .env 中的 FEISHU_EVENT_SUBSCRIPTION_MODE={normalized_env_mode}", flush=True)
        return normalized_env_mode

    print("请选择飞书事件订阅方式：", flush=True)
    print("1. 长连接接收事件（推荐已有 lark SDK 时使用）", flush=True)
    print("2. 开发者服务器接收事件（适合配合内网穿透）", flush=True)
    while True:
        selected = input("请输入 1 或 2: ").strip()
        if selected == "1":
            return "longconn"
        if selected == "2":
            return "webhook"
        print("输入无效，请重新输入 1 或 2。", flush=True)


def run_super_admin_bot(subscription_mode: str = "") -> None:
    bot = SuperAdminBot()
    bot.start(choose_event_subscription_mode(subscription_mode))
