import logging
import asyncio
import argparse
import sys

from core.config import wecom_config, telegram_config, discord_config


def run_cli(args):
    """CLI 模式：交互式管理 sitemap 订阅"""
    from services.rss.commands import cli_rss_list, cli_rss_add, cli_rss_del, cli_news

    if args.command == "list":
        cli_rss_list()
    elif args.command == "add":
        if not args.url:
            print("请提供 sitemap URL，例如: python site-bot.py add https://example.com/sitemap.xml")
            sys.exit(1)
        cli_rss_add(args.url)
    elif args.command == "del":
        if not args.url:
            print("请提供要删除的 sitemap URL，例如: python site-bot.py del https://example.com/sitemap.xml")
            sys.exit(1)
        cli_rss_del(args.url)
    elif args.command == "news":
        cli_news()


def main():
    parser = argparse.ArgumentParser(
        description="Sitemap 监控机器人（企业微信 Webhook 推送）"
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["list", "add", "del", "news"],
        help="CLI 命令: list=查看订阅, add=添加订阅, del=删除订阅, news=强制推送汇总",
    )
    parser.add_argument("url", nargs="?", help="sitemap URL（add/del 命令需要）")
    args = parser.parse_args()

    # Setup logging
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(funcName)s:%(lineno)d] - %(message)s",
        level=logging.INFO,
    )

    # CLI 模式
    if args.command:
        run_cli(args)
        return

    # 守护模式：运行定时监控任务
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    tasks = []
    wecom_webhook = wecom_config["webhook_url"]
    telegram_token = str(telegram_config["token"])
    discord_token = str(discord_config["token"])

    logging.info(f"wecom webhook: {'已配置' if wecom_webhook else '未配置'}")
    logging.info(f"telegram token: {'已配置' if telegram_token else '未配置'}")
    logging.info(f"discord token: {'已配置' if discord_token else '未配置'}")

    # 企业微信（主要）
    if wecom_webhook:
        from apps import wecom_bot

        tasks.append(wecom_bot.init_task())
        tasks.append(wecom_bot.start_task())
        tasks.append(wecom_bot.scheduled_task())

    # Telegram（可选，向后兼容）
    if telegram_token:
        from apps import telegram_bot

        tasks.append(telegram_bot.init_task())
        for tel_token in telegram_token.split(","):
            tasks.append(telegram_bot.start_task(tel_token))
            tasks.append(telegram_bot.scheduled_task(tel_token))

    # Discord（可选，向后兼容）
    if discord_token:
        from apps import discord_bot

        tasks.append(discord_bot.start_task())

    if not tasks:
        logging.error("未配置任何通知方式，请至少配置 WECOM_WEBHOOK_URL")
        sys.exit(1)

    try:
        loop.run_until_complete(asyncio.gather(*tasks))
        loop.run_forever()
    except KeyboardInterrupt:
        logging.info("Ctrl-C close!!")
    finally:
        loop.close()


if __name__ == "__main__":
    main()
