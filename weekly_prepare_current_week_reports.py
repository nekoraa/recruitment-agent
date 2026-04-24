from weekly_bot.report_template_pipeline import create_current_week_report_templates
from weekly_bot.settings import require_weekly_env


def main() -> None:
    require_weekly_env()
    output_path = create_current_week_report_templates()
    print(f"执行完成，汇总已写入: {output_path}")


if __name__ == "__main__":
    main()
