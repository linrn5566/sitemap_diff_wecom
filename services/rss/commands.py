import logging
import asyncio
import time
from pathlib import Path
from urllib.parse import urlparse

from .manager import RSSManager

logger = logging.getLogger(__name__)

rss_manager = RSSManager()


# ------------------------------------------------------------------
#  通知函数（通过企业微信 Webhook 推送）
# ------------------------------------------------------------------


def send_update_notification(
    bot,
    url: str,
    new_urls: list[str],
    dated_file: Path | None,
) -> None:
    """发送 Sitemap 更新通知，包括文件和新增 URL 列表。"""
    domain = urlparse(url).netloc

    try:
        # 1. 发送标题消息
        if new_urls:
            header = (
                f"**✨ {domain} ✨**\n"
                f"------------------------------------\n"
                f"发现新增内容！ (共 {len(new_urls)} 条)\n"
                f"> 来源: {url}"
            )
        else:
            header = (
                f"**✅ {domain}**\n"
                f"------------------------------------\n"
                f"{domain} 今日 sitemap 无更新\n"
                f"> 来源: {url}"
            )
        bot.send_markdown(header)

        # 2. 发送 sitemap 文件
        if dated_file and dated_file.exists():
            try:
                if bot.send_file(dated_file):
                    logger.info(f"已发送 sitemap 文件: {dated_file} for {url}")
                else:
                    logger.warning(f"sitemap 文件未发送，可能超过企业微信上传限制: {dated_file}")
                    bot.send_markdown(
                        f"⚠️ `{domain}` 的 sitemap 文件过大，已跳过文件上传；更新摘要和新增 URL 正常推送。"
                    )
            finally:
                try:
                    dated_file.unlink()
                    logger.info(f"已删除临时 sitemap 文件: {dated_file}")
                except OSError as e:
                    logger.error(f"删除文件失败: {dated_file}, {e}")

        # 3. 批量发送新增 URL（每 20 条一组，避免触发频率限制）
        if new_urls:
            logger.info(f"开始发送 {len(new_urls)} 个新 URL for {domain}")
            url_batches = _chunk_list(new_urls, 20)
            for batch_idx, batch in enumerate(url_batches):
                url_text = "\n".join(batch)
                batch_header = f"**📋 {domain} 新增 URL ({batch_idx + 1}/{len(url_batches)})**\n\n"
                bot.send_markdown_long(batch_header + url_text)
                time.sleep(1)  # 企业微信限制每分钟 20 条，适当延迟

            # 发送更新结束消息
            end_msg = f"**✨ {domain} 更新推送完成 ✨**\n------------------------------------"
            bot.send_markdown(end_msg)
            logger.info(f"已发送 {len(new_urls)} 个新 URL for {domain}")

    except Exception as e:
        logger.error(f"发送 URL 更新消息失败 for {url}: {e}", exc_info=True)


def send_keywords_summary(
    bot,
    all_new_urls: list[str],
) -> None:
    """从 URL 列表中提取关键词并按域名分组发送汇总消息。"""
    if not all_new_urls:
        return

    domain_keywords = _extract_keywords_from_urls(all_new_urls)

    if not domain_keywords:
        return

    # 构建汇总消息
    summary = (
        "━━━━━━━━━━━━━━━━━━\n"
        "**🎯 #今日新增 #关键词 #速览 🎯**\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
    )

    for domain, keywords in domain_keywords.items():
        if not keywords:
            continue
        section = f"**📌 {domain}:**\n"
        for i, keyword in enumerate(keywords, 1):
            section += f"  {i}. {keyword}\n"
        section += "\n"
        summary += section

    bot.send_markdown_long(summary)


def force_send_keywords_summary(bot) -> None:
    """强制从存储的 current/latest sitemap 文件比对生成并发送关键词汇总。"""
    feeds = rss_manager.get_feeds()

    if not feeds:
        logger.info("没有配置任何 sitemap feeds，无法生成汇总。")
        bot.send_text("⚠️ 没有配置任何 sitemap feeds，无法生成关键词汇总。")
        return

    logger.info(f"开始为 {len(feeds)} 个 feeds 强制生成关键词汇总。")
    all_new_urls = []

    for feed_url in feeds:
        try:
            sitemap_dir = rss_manager._sitemap_storage_dir(feed_url)
            current_file = sitemap_dir / "sitemap-current.xml"
            latest_file = sitemap_dir / "sitemap-latest.xml"

            if current_file.exists() and latest_file.exists():
                current_content = current_file.read_text()
                latest_content = latest_file.read_text()
                new_urls = rss_manager.compare_sitemaps(current_content, latest_content)
                if new_urls:
                    logger.info(
                        f"强制汇总 - {domain} 发现 {len(new_urls)} 个新 URL"
                    )
                    all_new_urls.extend(new_urls)
                else:
                    logger.info(f"强制汇总 - {domain} 无新 URL")
            else:
                logger.warning(
                    f"强制汇总 - {feed_url} current/latest 文件不存在，跳过"
                )
        except Exception as e:
            logger.error(f"强制汇总 - 处理 feed {feed_url} 时出错: {e}")
            continue

    if all_new_urls:
        logger.info(
            f"强制汇总 - 共收集到 {len(all_new_urls)} 个新 URL 用于生成汇总。"
        )
        send_keywords_summary(bot, all_new_urls)
    else:
        logger.info("强制汇总 - 所有 feeds 均无新增内容，不发送汇总。")
        bot.send_text("ℹ️ 所有监控源的 current/latest sitemap 对比均无新增内容，无需发送关键词汇总。")


# ------------------------------------------------------------------
#  CLI 命令函数
# ------------------------------------------------------------------


def cli_rss_list() -> None:
    """列出所有监控的 sitemap"""
    feeds = rss_manager.get_feeds()
    if not feeds:
        print("当前没有 RSS 订阅")
        return
    print(f"当前 RSS 订阅列表（共 {len(feeds)} 个）：")
    for i, feed in enumerate(feeds, 1):
        print(f"  {i}. {feed}")


def cli_rss_add(url: str) -> None:
    """添加 sitemap 监控"""
    if "sitemap" not in url.lower():
        print("URL 必须包含 sitemap 关键词")
        return

    print(f"正在添加 sitemap 监控: {url}")
    success, error_msg, dated_file, new_urls = rss_manager.add_feed(url)

    if success:
        if "已存在的feed更新成功" in error_msg:
            print(f"该 sitemap 已在监控列表中")
        else:
            print(f"✅ 成功添加 sitemap 监控: {url}")

        if new_urls:
            print(f"发现 {len(new_urls)} 个新 URL:")
            for u in new_urls:
                print(f"  - {u}")

        # 推送通知到企业微信
        from apps.wecom_bot import get_bot

        try:
            bot = get_bot()
            send_update_notification(bot, url, new_urls, dated_file)
            print("✅ 已推送通知到企业微信")
        except ValueError as e:
            print(f"⚠️ 未推送通知（{e}）")
        except Exception as e:
            print(f"⚠️ 推送通知失败: {e}")
    else:
        if "今天已经更新过此sitemap" in error_msg:
            print(f"该 sitemap 今天已经更新过")
        else:
            print(f"❌ 添加 sitemap 监控失败: {url}\n原因: {error_msg}")


def cli_rss_del(url: str) -> None:
    """删除 sitemap 监控"""
    success, error_msg = rss_manager.remove_feed(url)
    if success:
        print(f"✅ 成功删除 RSS 订阅: {url}")
    else:
        print(f"❌ 删除 RSS 订阅失败: {url}\n原因: {error_msg}")


def cli_news() -> None:
    """强制发送关键词汇总到企业微信"""
    from apps.wecom_bot import get_bot

    try:
        bot = get_bot()
    except ValueError as e:
        print(f"❌ {e}")
        return

    print("⏳ 正在从已存储的 sitemap 数据生成关键词汇总...")
    force_send_keywords_summary(bot)
    print("✅ 关键词汇总已尝试发送至企业微信群。如果没有任何新增内容，则不会发送。")


# ------------------------------------------------------------------
#  辅助函数
# ------------------------------------------------------------------


def _extract_keywords_from_urls(urls: list[str]) -> dict[str, list[str]]:
    """从 URL 列表中提取域名和关键词"""
    domain_keywords: dict[str, list[str]] = {}

    for url in urls:
        try:
            parsed = urlparse(url)
            domain = parsed.netloc
            path_parts = parsed.path.rstrip("/").split("/")
            if path_parts and path_parts[-1]:
                keyword = path_parts[-1]
                if keyword.strip():
                    domain_keywords.setdefault(domain, [])
                    if keyword not in domain_keywords[domain]:
                        domain_keywords[domain].append(keyword)
        except Exception as e:
            logger.debug(f"从 URL 提取关键词失败: {url}, {e}")

    return domain_keywords


def _chunk_list(lst: list, size: int) -> list[list]:
    """将列表分成固定大小的块"""
    return [lst[i : i + size] for i in range(0, len(lst), size)]
