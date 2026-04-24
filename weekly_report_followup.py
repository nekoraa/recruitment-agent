from weekly_bot.followup_pipeline import run_weekly_followup
from weekly_bot.settings import require_weekly_env


def main() -> None:
    require_weekly_env()
    output_path = run_weekly_followup()
    print(f"执行完成，汇总已写入: {output_path}")


if __name__ == "__main__":
    main()
