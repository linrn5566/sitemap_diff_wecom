import logging
import asyncio
import gzip
import shutil
import time
from pathlib import Path
from threading import Lock
from urllib.parse import urlparse

import requests

from core.config import wecom_config

logger = logging.getLogger(__name__)

WECOM_MIN_FILE_SIZE = 5
WECOM_MAX_FILE_SIZE = 20 * 1024 * 1024
WECOM_REQUEST_INTERVAL_SECONDS = 3.2
WECOM_RATE_LIMIT_RETRY_SECONDS = 65
WECOM_MAX_RETRIES = 3


class WeComBot:
    """企业微信群机器人 Webhook 客户端"""

    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url
        self._request_lock = Lock()
        self._last_request_at = 0.0

    # ------------------------------------------------------------------
    #  底层发送
    # ------------------------------------------------------------------

    def _wait_for_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        sleep_seconds = WECOM_REQUEST_INTERVAL_SECONDS - elapsed
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    def _request_json(self, request_factory, action: str) -> dict | None:
        """按企业微信机器人频率限制串行请求，并在限频时等待重试。"""
        with self._request_lock:
            for attempt in range(1, WECOM_MAX_RETRIES + 1):
                self._wait_for_rate_limit()
                try:
                    resp = request_factory()
                    self._last_request_at = time.monotonic()
                    data = resp.json()
                except Exception as e:
                    self._last_request_at = time.monotonic()
                    if attempt < WECOM_MAX_RETRIES:
                        retry_seconds = min(5 * attempt, 15)
                        logger.warning(
                            f"企业微信{action}请求失败，{retry_seconds} 秒后重试 "
                            f"({attempt}/{WECOM_MAX_RETRIES}): {e}"
                        )
                        time.sleep(retry_seconds)
                        continue
                    logger.error(f"企业微信{action}请求失败: {e}")
                    return None

                if data.get("errcode") == 45009 and attempt < WECOM_MAX_RETRIES:
                    logger.warning(
                        f"企业微信接口触发频率限制，{WECOM_RATE_LIMIT_RETRY_SECONDS} 秒后重试 "
                        f"({attempt}/{WECOM_MAX_RETRIES}): {data}"
                    )
                    time.sleep(WECOM_RATE_LIMIT_RETRY_SECONDS)
                    continue

                return data

        return None

    def _post(self, payload: dict) -> bool:
        """发送 webhook 请求"""
        data = self._request_json(
            lambda: requests.post(self.webhook_url, json=payload, timeout=10),
            "webhook",
        )
        if not data:
            return False
        if data.get("errcode") == 0:
            return True
        logger.error(f"企业微信返回错误: {data}")
        return False

    def send_text(self, content: str) -> bool:
        """发送文本消息（单条上限 2048 字节）"""
        return self._post({"msgtype": "text", "text": {"content": content}})

    def send_markdown(self, content: str) -> bool:
        """发送 Markdown 消息（单条上限 4096 字节）"""
        return self._post({"msgtype": "markdown", "markdown": {"content": content}})

    def send_file(self, file_path: Path) -> bool:
        """发送文件（先上传素材再发送文件消息）"""
        upload_path = None
        remove_upload_file = False
        try:
            upload_path, remove_upload_file = self._prepare_upload_file(file_path)
            if not upload_path:
                return False

            # 1. 上传文件获取 media_id
            key = self._extract_key()
            if not key:
                logger.error("无法从 webhook URL 提取 key")
                return False

            upload_url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/upload_media?key={key}&type=file"
            def upload_request():
                with open(upload_path, "rb") as f:
                    return requests.post(
                        upload_url,
                        files={"file": (upload_path.name, f)},
                        timeout=30,
                    )

            data = self._request_json(upload_request, "上传文件")
            if not data:
                return False
            if data.get("errcode") != 0:
                logger.error(f"上传文件失败: {data}")
                return False

            media_id = data["media_id"]

            # 2. 发送文件消息
            return self._post({"msgtype": "file", "file": {"media_id": media_id}})
        except Exception as e:
            logger.error(f"发送文件失败: {file_path}, {e}")
            return False
        finally:
            if remove_upload_file and upload_path and upload_path.exists():
                try:
                    upload_path.unlink()
                except OSError as e:
                    logger.warning(f"删除临时压缩文件失败: {upload_path}, {e}")

    def _prepare_upload_file(self, file_path: Path) -> tuple[Path | None, bool]:
        """准备企业微信可上传的文件，过大的 XML 会先压缩成 .gz。"""
        size = file_path.stat().st_size
        if size < WECOM_MIN_FILE_SIZE:
            logger.warning(f"文件过小，跳过上传: {file_path}, size={size}")
            return None, False

        if size <= WECOM_MAX_FILE_SIZE:
            return file_path, False

        compressed_path = file_path.with_name(f"{file_path.name}.gz")
        logger.warning(
            f"文件超过企业微信 20MB 上传限制，尝试 gzip 压缩: {file_path}, size={size}"
        )

        with open(file_path, "rb") as src, gzip.open(compressed_path, "wb") as dst:
            shutil.copyfileobj(src, dst)

        compressed_size = compressed_path.stat().st_size
        if WECOM_MIN_FILE_SIZE <= compressed_size <= WECOM_MAX_FILE_SIZE:
            logger.info(
                f"已压缩 sitemap 文件用于上传: {compressed_path}, size={compressed_size}"
            )
            return compressed_path, True

        logger.error(
            f"压缩后文件仍不满足企业微信上传限制，跳过上传: {compressed_path}, size={compressed_size}"
        )
        try:
            compressed_path.unlink()
        except OSError:
            pass
        return None, False

    def _extract_key(self) -> str:
        """从 webhook URL 中提取 key 参数"""
        from urllib.parse import urlparse, parse_qs

        parsed = urlparse(self.webhook_url)
        params = parse_qs(parsed.query)
        return params.get("key", [""])[0]

    # ------------------------------------------------------------------
    #  便捷方法
    # ------------------------------------------------------------------

    def send_text_long(self, content: str, chunk_size: int = 2000) -> bool:
        """发送长文本，自动分段"""
        success = True
        for i in range(0, len(content), chunk_size):
            chunk = content[i : i + chunk_size]
            if not self.send_text(chunk):
                success = False
            asyncio.sleep(0.5) if False else None  # 同步调用，不 sleep
        return success

    def send_markdown_long(self, content: str, chunk_size: int = 4000) -> bool:
        """发送长 Markdown，自动分段"""
        success = True
        for i in range(0, len(content), chunk_size):
            chunk = content[i : i + chunk_size]
            if not self.send_markdown(chunk):
                success = False
        return success


# ------------------------------------------------------------------
#  全局实例
# ------------------------------------------------------------------

_bot: WeComBot | None = None


def get_bot() -> WeComBot:
    global _bot
    if _bot is None:
        url = wecom_config["webhook_url"]
        if not url:
            raise ValueError("未配置 WECOM_WEBHOOK_URL，请在 .env 中设置")
        _bot = WeComBot(url)
    return _bot


# ------------------------------------------------------------------
#  任务函数（与 site-bot.py 的调度框架兼容）
# ------------------------------------------------------------------


async def init_task():
    logger.info("Initializing WeCom bot")


async def start_task():
    """启动时验证 webhook 可用性"""
    logger.info("WeCom bot started (webhook mode, no polling)")
    b = get_bot()
    if b.send_text("🤖 Sitemap 监控机器人已启动"):
        logger.info("WeCom webhook 验证成功")
    else:
        logger.error("WeCom webhook 验证失败，请检查 WECOM_WEBHOOK_URL")


def close_all():
    logger.info("Closing WeCom bot")


async def scheduled_task():
    """定时任务 - 每小时检查订阅源更新"""
    await asyncio.sleep(5)

    b = get_bot()

    from services.rss.commands import (
        rss_manager,
        send_update_notification,
        send_keywords_summary,
    )

    while True:
        try:
            feeds = rss_manager.get_feeds()
            logger.info(f"定时任务开始检查订阅源更新，共 {len(feeds)} 个订阅")

            all_new_urls = []
            for url in feeds:
                logger.info(f"正在检查订阅源: {url}")
                success, error_msg, dated_file, new_urls = rss_manager.add_feed(url)

                if success and dated_file and dated_file.exists():
                    send_update_notification(b, url, new_urls, dated_file)
                    if new_urls:
                        logger.info(
                            f"订阅源 {url} 更新成功，发现 {len(new_urls)} 个新URL，已发送通知。"
                        )
                    else:
                        logger.info(f"订阅源 {url} 更新成功，无新增URL，已发送通知。")
                elif "今天已经更新过此sitemap" in error_msg:
                    logger.info(f"订阅源 {url} {error_msg}")
                else:
                    logger.warning(f"订阅源 {url} 更新失败: {error_msg}")
                all_new_urls.extend(new_urls)

            await asyncio.sleep(10)
            send_keywords_summary(b, all_new_urls)

            logger.info("所有订阅源检查完成，等待下一次检查")
            await asyncio.sleep(3600)
        except Exception as e:
            logger.error(f"检查订阅源更新失败: {str(e)}", exc_info=True)
            await asyncio.sleep(60)
