from weekly_bot.weekly_tools import get_scores_for_week, normalize_week_label
from weekly_bot.settings import require_weekly_env


def main() -> None:
    require_weekly_env()
    week_label = normalize_week_label(input("请输入周次（例如 2026年第15周）：").strip())
    rows = get_scores_for_week(week_label)
    print(f"周次: {week_label}")
    for item in rows:
        print(f"- {item['name']} | 总分: {item['score'] or '未评分'} | 等级: {item['grade'] or '-'} | 建议: {item['advice'] or '-'}")


if __name__ == "__main__":
    main()
