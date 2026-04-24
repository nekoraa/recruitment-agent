from weekly_bot.feishu_messenger import send_text_message
from weekly_bot.pipeline import run_weekly_review
from weekly_bot.settings import ADMIN_RECEIVE_ID, require_weekly_env


def main() -> None:
    require_weekly_env()
    try:
        output_path = run_weekly_review()
        print(f"执行完成，汇总已写入: {output_path}")
    except Exception as exc:
        if ADMIN_RECEIVE_ID:
            try:
                send_text_message(ADMIN_RECEIVE_ID, f"周报评分入口脚本异常\n错误: {exc}")
            except Exception:
                pass
        print(f"执行失败: {exc}")


if __name__ == "__main__":
    main()
