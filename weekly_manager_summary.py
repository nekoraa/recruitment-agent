from weekly_bot.manager_summary_pipeline import run_manager_weekly_summary
from weekly_bot.settings import require_weekly_env


def main() -> None:
    require_weekly_env()
    output_path = run_manager_weekly_summary()
    print(f"执行完成，周总结已写入: {output_path}")


if __name__ == "__main__":
    main()
