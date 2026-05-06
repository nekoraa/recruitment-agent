from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"
BASE_URL = "https://open.feishu.cn/open-apis"


def load_dotenv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'").strip('"')

    return values


ENV = load_dotenv(ENV_FILE)

APP_ID = ENV.get("FEISHU_APP_ID", "").strip()
APP_SECRET = ENV.get("FEISHU_APP_SECRET", "").strip()
BOT_SERVER_HOST = ENV.get("FEISHU_BOT_SERVER_HOST", "0.0.0.0").strip() or "0.0.0.0"
BOT_SERVER_PORT = int(ENV.get("FEISHU_BOT_SERVER_PORT", "5000").strip() or "5000")
BOT_CALLBACK_PATH = ENV.get("FEISHU_BOT_CALLBACK_PATH", "/feishu/events").strip() or "/feishu/events"
BOT_VERIFICATION_TOKEN = ENV.get("FEISHU_BOT_VERIFICATION_TOKEN", "").strip()
BOT_ENCRYPT_KEY = ENV.get("FEISHU_BOT_ENCRYPT_KEY", "").strip()
DOWNLOAD_DIR = (BASE_DIR / (ENV.get("FEISHU_BOT_DOWNLOAD_DIR", "downloads").strip() or "downloads")).resolve()
TALENT_API_BASE_URL = ENV.get("TALENT_API_BASE_URL", "http://121.196.245.154").strip().rstrip("/")
TALENT_API_KEY = ENV.get("TALENT_API_KEY", "").strip()
TALENT_CALLBACK_IP = ENV.get("TALENT_CALLBACK_IP", "202.182.125.24:24343").strip()
TALENT_CALLBACK_SERVER_HOST = ENV.get("TALENT_CALLBACK_SERVER_HOST", BOT_SERVER_HOST).strip() or BOT_SERVER_HOST
TALENT_CALLBACK_SERVER_PORT = int(ENV.get("TALENT_CALLBACK_SERVER_PORT", "7788").strip() or "7788")
TALENT_CALLBACK_PATH = ENV.get("TALENT_CALLBACK_PATH", "/").strip() or "/"
TALENT_UPLOAD_PATH = ENV.get("TALENT_UPLOAD_PATH", "/api/upload/callback/").strip() or "/api/upload/callback/"


def require_base_env() -> None:
    missing: list[str] = []
    if not APP_ID:
        missing.append("FEISHU_APP_ID")
    if not APP_SECRET:
        missing.append("FEISHU_APP_SECRET")
    if not TALENT_API_KEY:
        missing.append("TALENT_API_KEY")
    if missing:
        raise RuntimeError(f"Please configure {', '.join(missing)} in {ENV_FILE}")
