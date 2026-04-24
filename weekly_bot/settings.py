from feishu_api.config import BASE_DIR, ENV_FILE, load_dotenv


ENV = load_dotenv(ENV_FILE)


def _parse_name_list(raw: str) -> list[str]:
    normalized = raw.replace("，", ",").replace("、", ",").replace("\n", ",").replace(";", ",")
    items = [item.strip() for item in normalized.split(",")]
    return [item for item in items if item]


def _parse_bool(raw: str, default: bool = False) -> bool:
    if raw is None:
        return default
    value = str(raw).strip().lower()
    if value in {"1", "true", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "no", "n", "off"}:
        return False
    return default


DASHSCOPE_API_KEY = ENV.get("DASHSCOPE_API_KEY", "")
DASHSCOPE_BASE_URL = ENV.get("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
DASHSCOPE_MODEL = ENV.get("DASHSCOPE_MODEL", "qwen3.5-flash")
DASHSCOPE_MODEL_REVIEW = ENV.get("DASHSCOPE_MODEL_REVIEW", DASHSCOPE_MODEL)
DASHSCOPE_MODEL_FOLLOWUP = ENV.get("DASHSCOPE_MODEL_FOLLOWUP", DASHSCOPE_MODEL)
DASHSCOPE_MODEL_SUMMARY = ENV.get("DASHSCOPE_MODEL_SUMMARY", DASHSCOPE_MODEL)
DASHSCOPE_MODEL_ADMIN = ENV.get("DASHSCOPE_MODEL_ADMIN", DASHSCOPE_MODEL)

REPORT_APP_TOKEN = ENV.get("REPORT_APP_TOKEN", "FefAb3YMJaq7cisTXEZcBy8qnwe")
SCORE_APP_TOKEN = ENV.get("SCORE_APP_TOKEN", "EKdobDI19aYZZesYUlRcHmSlnQc")
SCORE_TEMPLATE_TABLE_ID = ENV.get("SCORE_TEMPLATE_TABLE_ID", "tblZbfGmyJzuZwD6")
FEISHU_BITABLE_WEB_BASE_URL = ENV.get("FEISHU_BITABLE_WEB_BASE_URL", "https://fw-robot.feishu.cn").rstrip("/")
PEOPLE_STATUS_APP_TOKEN = ENV.get("PEOPLE_STATUS_APP_TOKEN", "DDXcbsJH7aociPsMx8wcUF1knm2")
PEOPLE_STATUS_TABLE_ID = ENV.get("PEOPLE_STATUS_TABLE_ID", "tblDG5w6dQuqPEwF")
PEOPLE_STATUS_VIEW_ID = ENV.get("PEOPLE_STATUS_VIEW_ID", "vewiIiFups")

ADMIN_RECEIVE_ID = ENV.get("FEISHU_TEST_RECEIVE_ID", "")
WEEKLY_SUMMARY_RECEIVER_NAMES = _parse_name_list(ENV.get("WEEKLY_SUMMARY_RECEIVER_NAMES", ""))
DEFAULT_ALLOWED_USER_NAMES = _parse_name_list(ENV.get("FEISHU_BOT_ALLOWED_USER_NAMES", ""))
FEISHU_EVENT_SUBSCRIPTION_MODE = ENV.get("FEISHU_EVENT_SUBSCRIPTION_MODE", "").strip().lower()
FEISHU_BOT_SERVER_HOST = ENV.get("FEISHU_BOT_SERVER_HOST", "0.0.0.0").strip() or "0.0.0.0"
FEISHU_BOT_SERVER_PORT = int(ENV.get("FEISHU_BOT_SERVER_PORT", "8080").strip() or "8080")
FEISHU_BOT_CALLBACK_PATH = ENV.get("FEISHU_BOT_CALLBACK_PATH", "/feishu/events").strip() or "/feishu/events"
FEISHU_BOT_VERIFICATION_TOKEN = (
    ENV.get("FEISHU_BOT_VERIFICATION_TOKEN", "").strip() or ENV.get("FEISHU_VERIFICATION_TOKEN", "").strip()
)
FEISHU_BOT_ENCRYPT_KEY = ENV.get("FEISHU_BOT_ENCRYPT_KEY", "").strip() or ENV.get("FEISHU_ENCRYPT_KEY", "").strip()
PERMISSION_DENIED_TEXT = (
    ENV.get("FEISHU_BOT_PERMISSION_DENIED_TEXT", "权限不足，暂不支持该操作。").strip()
    or "权限不足，暂不支持该操作。"
)
SUPER_BOT_TRIGGER_PREFIX = ENV.get("SUPER_ADMIN_BOT_TRIGGER_PREFIX", "/管理").strip() or "/管理"
SUPER_ADMIN_LOG_VERBOSE = _parse_bool(ENV.get("SUPER_ADMIN_LOG_VERBOSE", "1"), default=True)

WEEKLY_OUTPUT_DIR = BASE_DIR / "weekly_outputs"
WEEKLY_DATA_DIR = BASE_DIR / "weekly_data"
SUPER_ADMIN_STATE_PATH = WEEKLY_DATA_DIR / "super_admin_state.json"

SKIP_REPORT_TABLES = {"示例"}
SKIP_SCORE_TABLES = {"评分表模板"}


def require_weekly_env() -> None:
    if not DASHSCOPE_API_KEY:
        raise RuntimeError(f"请先在 {ENV_FILE} 中设置 DASHSCOPE_API_KEY")
