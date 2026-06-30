import json
import logging
import gzip
import time
import hashlib
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse
import requests


class RSSManager:
    def __init__(self):
        self.config_dir = Path("storage/rss/config")
        self.sitemap_dir = Path("storage/rss/sitemaps")  # 存储sitemap的基础目录
        self.feeds_file = self.config_dir / "feeds.json"
        self._init_directories()

    def _init_directories(self):
        """初始化必要的目录"""
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.sitemap_dir.mkdir(parents=True, exist_ok=True)

        if not self.feeds_file.exists():
            self.feeds_file.write_text("[]")

    def _sitemap_storage_dir(self, url: str) -> Path:
        """获取单个 sitemap URL 的独立存储目录（按完整 URL 区分，避免同域名互相覆盖）"""
        parsed = urlparse(url)
        domain = parsed.netloc
        url_hash = hashlib.md5(url.encode()).hexdigest()[:8]
        path_slug = parsed.path.replace("/", "_").replace(".", "-").strip("-")[:50]
        dir_path = self.sitemap_dir / domain / f"{path_slug}_{url_hash}"
        dir_path.mkdir(parents=True, exist_ok=True)
        return dir_path

    def download_sitemap(self, url: str) -> tuple[bool, str, Path | None, list[str]]:
        """下载并保存sitemap文件

        Args:
            url: sitemap的URL

        Returns:
            tuple[bool, str, Path | None, list[str]]: (是否成功, 错误信息, 带日期的文件路径, 新增的URL列表)
        """
        try:
            # 获取域名作为目录名
            logging.info(f"尝试下载sitemap: {url}")
            domain = urlparse(url).netloc
            sitemap_dir = self._sitemap_storage_dir(url)

            # 检查今天是否已经更新过
            last_update_file = sitemap_dir / "last_update.txt"
            today = datetime.now().strftime("%Y%m%d")
            logging.info(f"今天的日期: {today}")

            # 保存文件
            current_file = sitemap_dir / "sitemap-current.xml"
            latest_file = sitemap_dir / "sitemap-latest.xml"
            dated_file = sitemap_dir / f"{domain}_sitemap_{today}.xml"

            if last_update_file.exists():
                last_date = last_update_file.read_text().strip()
                logging.info(f"上次更新日期: {last_date}")
                if last_date == today:
                    if (
                        dated_file.exists()
                        and current_file.exists()
                        and latest_file.exists()
                    ):
                        current_content = current_file.read_text()
                        latest_content = latest_file.read_text()
                        new_urls = self.compare_sitemaps(
                            current_content, latest_content
                        )
                        return True, "今天已经更新过此sitemap, 但没发送", dated_file, new_urls
                    return (
                        dated_file.exists(),
                        "今天已经更新过此sitemap",
                        dated_file,
                        [],
                    )

            # 下载新文件
            response = self._request_sitemap(url)
            sitemap_content = self._decode_sitemap_content(url, response)

            new_urls = []
            # 如果存在current文件，比较差异
            if current_file.exists():
                old_content = current_file.read_text()
                new_urls = self.compare_sitemaps(sitemap_content, old_content)
                current_file.replace(latest_file)

            # 保存新文件
            current_file.write_text(sitemap_content)
            dated_file.write_text(sitemap_content)  # 临时文件，用于发送到频道后删除

            # 更新最后更新日期
            last_update_file.write_text(today)

            logging.info(f"sitemap已保存到: {current_file}")
            return True, "", dated_file, new_urls  # 只添加新URLs返回

        except requests.exceptions.RequestException as e:
            return False, f"下载失败: {str(e)}", None, []  # 只添加空列表返回
        except Exception as e:
            return False, f"保存失败: {str(e)}", None, []  # 只添加空列表返回

    def _request_sitemap(self, url: str) -> requests.Response:
        """使用更接近浏览器的请求方式下载 sitemap，降低部分站点 403 的概率。"""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}/"
        session = requests.Session()

        browser_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "application/xml,text/xml,application/xhtml+xml,text/html,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,zh;q=0.7",
            "Accept-Encoding": "gzip, deflate",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Referer": origin,
        }
        googlebot_headers = {
            "User-Agent": "Googlebot/2.1 (+http://www.google.com/bot.html)",
            "Accept": "*/*",
        }

        attempts = [
            ("browser headers", browser_headers, False),
            ("browser headers after homepage warmup", browser_headers, True),
            ("googlebot headers", googlebot_headers, False),
        ]

        last_response = None
        for index, (name, headers, warmup) in enumerate(attempts, 1):
            if warmup:
                try:
                    session.get(origin, headers=headers, timeout=10)
                except requests.exceptions.RequestException as e:
                    logging.warning(f"sitemap 预热首页失败 ({origin}): {e}")

            logging.info(f"下载 sitemap 尝试 {index}/{len(attempts)}: {name}")
            response = session.get(url, timeout=20, headers=headers)
            last_response = response
            if response.status_code != 403:
                response.raise_for_status()
                return response

            logging.warning(f"sitemap 下载被拒绝 403，准备重试: {url}")
            time.sleep(1)

        if last_response is not None:
            last_response.raise_for_status()
        raise requests.exceptions.RequestException(f"下载失败: {url}")

    def _decode_sitemap_content(self, url: str, response: requests.Response) -> str:
        """解码普通 XML 或 .gz sitemap 内容。"""
        content = response.content
        if url.lower().endswith(".gz") or content.startswith(b"\x1f\x8b"):
            if content.startswith(b"\x1f\x8b"):
                sitemap_content = gzip.decompress(content).decode("utf-8")
                logging.info(
                    f"检测到 gzip 压缩 sitemap，已解压，解压后大小: {len(sitemap_content)} 字符"
                )
                return sitemap_content

            logging.info("URL 以 .gz 结尾，但响应内容已被服务器或 requests 解压，按文本处理")

        response.encoding = response.encoding or "utf-8"
        return response.text

    def add_feed(self, url: str) -> tuple[bool, str, Path | None, list[str]]:
        """添加sitemap监控

        Args:
            url: sitemap的URL

        Returns:
            tuple[bool, str, Path | None, list[str]]: (是否成功, 错误信息, 带日期的文件路径, 新增的URL列表)
        """
        try:
            logging.info(f"尝试添加sitemap监控: {url}")

            # 验证是否已存在
            feeds = self.get_feeds()
            if url not in feeds:
                # 如果是新的feed，先尝试下载
                success, error_msg, dated_file, new_urls = self.download_sitemap(url)
                if not success:
                    return False, error_msg, None, []

                # 添加到监控列表
                feeds.append(url)
                self.feeds_file.write_text(json.dumps(feeds, indent=2))
                logging.info(f"成功添加sitemap监控: {url}")
                return True, "", dated_file, new_urls
            else:
                # 如果feed已存在，仍然尝试下载（可能是新的一天）
                success, error_msg, dated_file, new_urls = self.download_sitemap(url)
                if not success:
                    return False, error_msg, None, []
                return True, "已存在的feed更新成功", dated_file, new_urls

        except Exception as e:
            logging.error(f"添加sitemap监控失败: {url}", exc_info=True)
            return False, f"添加失败: {str(e)}", None, []

    def remove_feed(self, url: str) -> tuple[bool, str]:
        """删除RSS订阅

        Args:
            url: RSS订阅链接

        Returns:
            tuple[bool, str]: (是否删除成功, 错误信息)
        """
        try:
            logging.info(f"尝试删除RSS订阅: {url}")
            feeds = self.get_feeds()

            if url not in feeds:
                logging.warning(f"RSS订阅不存在: {url}")
                return False, "该RSS订阅不存在"

            feeds.remove(url)
            logging.info(f"正在写入RSS订阅到文件: {self.feeds_file}")
            self.feeds_file.write_text(json.dumps(feeds, indent=2))
            logging.info(f"成功删除RSS订阅: {url}")

            # 清理该 sitemap 的存储目录
            try:
                sitemap_dir = self._sitemap_storage_dir(url)
                if sitemap_dir.exists():
                    import shutil
                    shutil.rmtree(sitemap_dir)
                    logging.info(f"已清理 sitemap 存储目录: {sitemap_dir}")
            except Exception as cleanup_err:
                logging.warning(f"清理 sitemap 存储目录失败: {cleanup_err}")

            return True, ""
        except Exception as e:
            logging.error(f"删除RSS订阅失败: {url}", exc_info=True)
            return False, f"删除失败: {str(e)}"

    def get_feeds(self) -> list:
        """获取所有监控的feeds"""
        try:
            content = self.feeds_file.read_text(encoding="utf-8-sig")
            return json.loads(content)
        except Exception as e:
            logging.error("读取feeds文件失败", exc_info=True)
            return []

    def compare_sitemaps(self, current_content: str, old_content: str) -> list[str]:
        """比较新旧sitemap，返回新增的URL列表"""
        try:
            from xml.etree import ElementTree as ET

            current_root = ET.fromstring(current_content)
            old_root = ET.fromstring(old_content)

            current_urls = set()
            old_urls = set()

            ns = {"ns": "http://www.sitemaps.org/schemas/sitemap/0.9"}

            for url in current_root.findall(".//ns:url/ns:loc", ns):
                current_urls.add(url.text)

            for url in old_root.findall(".//ns:url/ns:loc", ns):
                old_urls.add(url.text)

            return list(current_urls - old_urls)
        except Exception as e:
            logging.error(f"比较sitemap失败: {str(e)}")
            return []
