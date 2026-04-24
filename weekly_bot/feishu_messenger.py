import json
import uuid

from feishu_api.auth import get_tenant_access_token

try:
    import lark_oapi as lark
    from lark_oapi.api.im.v1 import (
        CreateMessageRequest,
        CreateMessageRequestBody,
        CreateMessageResponse,
        ReplyMessageRequest,
        ReplyMessageRequestBody,
        ReplyMessageResponse,
    )
except ImportError as exc:
    raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc


def _create_client() -> lark.Client:
    return (
        lark.Client.builder()
        .enable_set_token(True)
        .log_level(lark.LogLevel.INFO)
        .build()
    )


def _create_request_option(tenant_access_token: str) -> lark.RequestOption:
    return (
        lark.RequestOption.builder()
        .tenant_access_token(tenant_access_token)
        .build()
    )


def _send_message(receive_id: str, msg_type: str, content: dict) -> dict:
    tenant_access_token = get_tenant_access_token()
    client = _create_client()
    option = _create_request_option(tenant_access_token)

    request = (
        CreateMessageRequest.builder()
        .receive_id_type("open_id")
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(receive_id)
            .msg_type(msg_type)
            .content(json.dumps(content, ensure_ascii=False))
            .uuid(str(uuid.uuid4()))
            .build()
        )
        .build()
    )

    response: CreateMessageResponse = client.im.v1.message.create(request, option)
    if not response.success():
        raise RuntimeError(
            "发送飞书消息失败: "
            f"code={response.code}, msg={response.msg}, log_id={response.get_log_id()}, "
            f"resp={response.raw.content}"
        )
    return json.loads(response.raw.content)


def send_text_message(receive_id: str, text: str) -> dict:
    return _send_message(receive_id, "text", {"text": text})


def send_interactive_card(receive_id: str, card: dict) -> dict:
    return _send_message(receive_id, "interactive", card)


def reply_text_message(message_id: str, text: str, *, reply_in_thread: bool = False) -> dict:
    tenant_access_token = get_tenant_access_token()
    client = _create_client()
    option = _create_request_option(tenant_access_token)

    request = (
        ReplyMessageRequest.builder()
        .message_id(message_id)
        .request_body(
            ReplyMessageRequestBody.builder()
            .content(json.dumps({"text": text}, ensure_ascii=False))
            .msg_type("text")
            .reply_in_thread(reply_in_thread)
            .uuid(str(uuid.uuid4()))
            .build()
        )
        .build()
    )

    response: ReplyMessageResponse = client.im.v1.message.reply(request, option)
    if not response.success():
        raise RuntimeError(
            "回复飞书消息失败: "
            f"code={response.code}, msg={response.msg}, log_id={response.get_log_id()}, "
            f"resp={response.raw.content}"
        )
    return json.loads(response.raw.content)
