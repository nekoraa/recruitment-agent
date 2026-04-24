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
BOT_SERVER_PORT = int(ENV.get("FEISHU_BOT_SERVER_PORT", "8080").strip() or "8080")
BOT_CALLBACK_PATH = ENV.get("FEISHU_BOT_CALLBACK_PATH", "/feishu/events").strip() or "/feishu/events"
BOT_VERIFICATION_TOKEN = ENV.get("FEISHU_BOT_VERIFICATION_TOKEN", "").strip()
BOT_ENCRYPT_KEY = ENV.get("FEISHU_BOT_ENCRYPT_KEY", "").strip()
DOWNLOAD_DIR = (BASE_DIR / (ENV.get("FEISHU_BOT_DOWNLOAD_DIR", "downloads").strip() or "downloads")).resolve()


def require_base_env() -> None:
    missing: list[str] = []
    if not APP_ID:
        missing.append("FEISHU_APP_ID")
    if not APP_SECRET:
        missing.append("FEISHU_APP_SECRET")
    if missing:
        raise RuntimeError(f"Please configure {', '.join(missing)} in {ENV_FILE}")
