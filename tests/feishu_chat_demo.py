import argparse
import json
import sys
import uuid
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from feishu_api.auth import get_tenant_access_token
from feishu_api.config import ENV, require_base_env

try:
    import lark_oapi as lark
    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody, CreateMessageResponse
except ImportError as exc:
    raise RuntimeError("当前环境未安装 lark_oapi，请先执行: pip install lark-oapi") from exc


DEFAULT_MESSAGE = "测试消息：飞书聊天接口已打通。"


def create_client() -> lark.Client:
    return (
        lark.Client.builder()
        .enable_set_token(True)
        .log_level(lark.LogLevel.INFO)
        .build()
    )


def create_request_option(tenant_access_token: str) -> lark.RequestOption:
    return (
        lark.RequestOption.builder()
        .tenant_access_token(tenant_access_token)
        .build()
    )


def resolve_receive_id(cli_value: str | None) -> str:
    receive_id = cli_value or ENV.get("FEISHU_TEST_RECEIVE_ID", "")
    if not receive_id:
        raise RuntimeError("请提供接收人 ID，可通过 --receive-id 传入，或在 .env 中配置 FEISHU_TEST_RECEIVE_ID")
    return receive_id


def build_request(receive_id: str, text: str) -> CreateMessageRequest:
    content = json.dumps({"text": text}, ensure_ascii=False)
    return (
        CreateMessageRequest.builder()
        .receive_id_type("open_id")
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(receive_id)
            .msg_type("text")
            .content(content)
            .uuid(str(uuid.uuid4()))
            .build()
        )
        .build()
    )


def send_text_message(receive_id: str, text: str) -> dict:
    tenant_access_token = get_tenant_access_token()
    client = create_client()
    option = create_request_option(tenant_access_token)
    request = build_request(receive_id, text)

    response: CreateMessageResponse = client.im.v1.message.create(request, option)
    if not response.success():
        raise RuntimeError(
            "发送飞书消息失败: "
            f"code={response.code}, msg={response.msg}, log_id={response.get_log_id()}, "
            f"resp={response.raw.content}"
        )

    return json.loads(response.raw.content)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="飞书聊天消息发送测试 demo")
    parser.add_argument("--receive-id", help="消息接收人的 open_id；不传则读取 .env 中的 FEISHU_TEST_RECEIVE_ID")
    parser.add_argument("--text", default=DEFAULT_MESSAGE, help="要发送的文本内容")
    return parser.parse_args()


def main() -> None:
    require_base_env()
    args = parse_args()
    receive_id = resolve_receive_id(args.receive_id)
    payload = send_text_message(receive_id, args.text)
    print("消息发送成功：")
    print(json.dumps(payload, indent=4, ensure_ascii=False))


if __name__ == "__main__":
    main()
