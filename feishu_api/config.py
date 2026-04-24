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

APP_ID = ENV.get("FEISHU_APP_ID", "cli_xxxxxxxxxxxxxxxx")
APP_SECRET = ENV.get("FEISHU_APP_SECRET", "xxxxxxxxxxxxxxxx")
APP_TOKEN = ENV.get("FEISHU_APP_TOKEN", "bascnxxxxxxxxxxxxxx")
TABLE_ID = ENV.get("FEISHU_TABLE_ID", "tblxxxxxxxxxxxxxx")
USER_ACCESS_TOKEN = ENV.get("FEISHU_USER_ACCESS_TOKEN", "")


def require_base_env() -> None:
    missing = []

    if APP_ID.startswith("cli_xxx"):
        missing.append("FEISHU_APP_ID")
    if APP_SECRET == "xxxxxxxxxxxxxxxx":
        missing.append("FEISHU_APP_SECRET")
    if APP_TOKEN.startswith("bascnxxx"):
        missing.append("FEISHU_APP_TOKEN")

    if missing:
        raise RuntimeError(f"请先在 {ENV_FILE} 中设置 {', '.join(missing)}")


def has_table_id() -> bool:
    return not TABLE_ID.startswith("tblxxx")
