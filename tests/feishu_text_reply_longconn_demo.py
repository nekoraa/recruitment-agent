import argparse
import json
import sys
from pathlib import Path
from typing import Any
from datetime import datetime
import threading


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from feishu_api.config import APP_ID, APP_SECRET, ENV, require_base_env
from weekly_bot.feishu_contacts import find_unique_open_id_by_name
from weekly_bot.feishu_messenger import reply_text_message

try:
    import lark_oapi as lark
    from lark_oapi.api.im.v1.model.p2_im_message_receive_v1 import P2ImMessageReceiveV1
except ImportError as exc:
    raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc


DEFAULT_TRIGGER_COMMAND = ENV.get("FEISHU_BOT_TRIGGER_COMMAND", "").strip()
DEFAULT_REPLY_TEXT = ENV.get("FEISHU_BOT_REPLY_TEXT", "收到，我来回复你了。")
DEFAULT_REPLY_IN_THREAD = ENV.get("FEISHU_BOT_REPLY_IN_THREAD", "false").strip().lower() in {"1", "true", "yes", "on"}
DEFAULT_ALLOWED_USER_NAMES = ENV.get("FEISHU_BOT_ALLOWED_USER_NAMES", "").strip()
DEFAULT_PERMISSION_DENIED_TEXT = ENV.get("FEISHU_BOT_PERMISSION_DENIED_TEXT", "权限不足，暂不支持该操作。").strip() or "权限不足，暂不支持该操作。"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="飞书长连接模式自动回复测试 demo")
    parser.add_argument("--trigger", default=DEFAULT_TRIGGER_COMMAND, help="触发指令；留空表示收到任意文本就回复")
    parser.add_argument("--reply-text", default=DEFAULT_REPLY_TEXT, help="回复内容，支持 {text} 占位")
    parser.add_argument("--reply-in-thread", action="store_true", default=DEFAULT_REPLY_IN_THREAD, help="是否在线程内回复")
    return parser.parse_args()


def _parse_name_list(raw: str) -> list[str]:
    normalized = raw.replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",").replace("\n", ",")
    names = [item.strip() for item in normalized.split(",")]
    return [item for item in names if item]


def _extract_text_content(data: P2ImMessageReceiveV1) -> str:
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


def create_event_handler(
    trigger_command: str,
    reply_text: str,
    reply_in_thread: bool,
    allowed_open_ids: set[str],
    permission_denied_text: str,
) -> lark.EventDispatcherHandler:
    def handle_message(data: P2ImMessageReceiveV1) -> None:
        event = getattr(data, "event", None)
        if event is None:
            print("收到事件，但 event 为空", flush=True)
            return

        sender = getattr(event, "sender", None)
        sender_type = str(getattr(sender, "sender_type", "") or "").strip().lower()
        sender_id = ""
        sender_sender_id = getattr(sender, "sender_id", None)
        if sender_sender_id is not None:
            sender_id = str(getattr(sender_sender_id, "open_id", "") or getattr(sender_sender_id, "user_id", "") or "").strip()

        message = getattr(event, "message", None)
        if message is None:
            print("收到事件，但 message 为空", flush=True)
            return

        message_type = str(getattr(message, "message_type", "") or "").strip().lower()
        message_id = str(getattr(message, "message_id", "") or "").strip()
        chat_id = str(getattr(message, "chat_id", "") or "").strip()
        incoming_text = _extract_text_content(data)

        start_ts = datetime.now()
        event_time = getattr(event, "event_time", None)
        event_dt = None
        if isinstance(event_time, (int, float)):
            try:
                event_dt = datetime.fromtimestamp(event_time / 1000)
            except Exception:
                event_dt = None
        delay_ms = None
        if event_dt:
            delay_ms = int((start_ts - event_dt).total_seconds() * 1000)

        print(f"[{start_ts.strftime('%H:%M:%S.%f')[:-3]}] 收到消息事件", flush=True)
        print(f"- thread_id: {threading.get_ident()}", flush=True)
        if event_dt:
            print(f"- event_time: {event_dt.strftime('%H:%M:%S.%f')[:-3]} | 推送延迟: {delay_ms}ms", flush=True)
        print(f"- sender_type: {sender_type or 'unknown'}", flush=True)
        print(f"- sender_id: {sender_id or 'unknown'}", flush=True)
        print(f"- chat_id: {chat_id or 'unknown'}", flush=True)
        print(f"- message_type: {message_type or 'unknown'}", flush=True)
        print(f"- message_id: {message_id or 'missing'}", flush=True)
        print(f"- text: {incoming_text or '<empty>'}", flush=True)

        if sender_type == "app":
            print("跳过原因: 这是机器人自己发出的消息", flush=True)
            return

        if message_type != "text":
            print(f"跳过原因: 当前只处理文本消息，收到的是 {message_type}", flush=True)
            return

        if not message_id:
            print("跳过原因: 缺少 message_id，无法调用回复接口", flush=True)
            return

        if allowed_open_ids and sender_id not in allowed_open_ids:
            print("命中权限控制: 当前发送人不在允许名单内", flush=True)
            try:
                reply_text_message(
                    message_id=message_id,
                    text=permission_denied_text,
                    reply_in_thread=reply_in_thread,
                )
            except Exception as exc:
                print(f"权限不足提示发送失败: {exc}", flush=True)
                return
            print("已回复权限不足", flush=True)
            return

        if trigger_command and trigger_command not in incoming_text:
            print(f"跳过原因: 未命中触发词 {trigger_command}", flush=True)
            return

        resolved_reply_text = incoming_text if incoming_text else reply_text.replace("{text}", incoming_text)
        print(f"准备回复: {resolved_reply_text}", flush=True)

        try:
            send_start = datetime.now()
            reply_text_message(
                message_id=message_id,
                text=resolved_reply_text,
                reply_in_thread=reply_in_thread,
            )
        except Exception as exc:
            print(f"回复失败: {exc}", flush=True)
            return
        send_end = datetime.now()
        cost_ms = int((send_end - send_start).total_seconds() * 1000)
        total_ms = int((send_end - start_ts).total_seconds() * 1000)
        print(f"回复成功 | 发送耗时: {cost_ms}ms | 总耗时: {total_ms}ms", flush=True)

    return (
        lark.EventDispatcherHandler.builder("", "", lark.LogLevel.INFO)
        .register_p2_im_message_receive_v1(handle_message)
        .build()
    )


def main() -> None:
    require_base_env()
    args = parse_args()
    allowed_names = _parse_name_list(DEFAULT_ALLOWED_USER_NAMES)
    allowed_open_ids: set[str] = set()
    unresolved_names: list[str] = []
    for name in allowed_names:
        open_id = find_unique_open_id_by_name(name)
        if not open_id:
            unresolved_names.append(name)
            continue
        allowed_open_ids.add(open_id)

    event_handler = create_event_handler(
        trigger_command=args.trigger.strip(),
        reply_text=args.reply_text,
        reply_in_thread=bool(args.reply_in_thread),
        allowed_open_ids=allowed_open_ids,
        permission_denied_text=DEFAULT_PERMISSION_DENIED_TEXT,
    )

    client = lark.ws.Client(
        APP_ID,
        APP_SECRET,
        log_level=lark.LogLevel.INFO,
        event_handler=event_handler,
    )

    print("飞书长连接机器人已启动", flush=True)
    print(f"APP_ID: {APP_ID}", flush=True)
    print(f"触发指令: {args.trigger or '任意文本'}", flush=True)
    print(f"回复内容: {args.reply_text}", flush=True)
    print(f"线程内回复: {bool(args.reply_in_thread)}", flush=True)
    print(f"允许使用人姓名: {allowed_names or '未配置，默认不做姓名权限校验'}", flush=True)
    print(f"已解析允许 open_id 数量: {len(allowed_open_ids)}", flush=True)
    if unresolved_names:
        print(f"以下姓名未解析到 open_id: {unresolved_names}", flush=True)
    print(f"权限不足回复: {DEFAULT_PERMISSION_DENIED_TEXT}", flush=True)
    print("保持此窗口运行，飞书消息事件会通过长连接推送到本地进程。", flush=True)
    print("如果终端完全没有“收到消息事件”，说明事件没有推到当前进程。", flush=True)
    client.start()


if __name__ == "__main__":
    main()
