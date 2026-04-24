from weekly_bot.super_admin_bot import parse_super_admin_bot_args, run_super_admin_bot


def main() -> None:
    args = parse_super_admin_bot_args()
    run_super_admin_bot(args.mode)


if __name__ == "__main__":
    main()
