from __future__ import annotations

import re
import time
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from app.core.errors import ParseError
from app.integrations.base import ContentSegment, SourceContent, SourceParser


class XParser(SourceParser):
    """X / Twitter 推文解析器"""

    platform = "x"
    url_patterns = [r"(twitter\.com|x\.com)/"]
    extraction_guidance = (
        
    )

    # 用於檢測食物相關的關鍵字
    FOOD_KEYWORDS = {
        "餐", "飯", "吃", "食", "美食", "餐廳", "店", "麵", "湯", "飲", 
        "咖啡", "甜點", "蛋糕", "披薩", "漢堡", "拉麵", "壽司", "火鍋",
        "烤", "炒", "拉麵", "煮", "烘", "炸", "蒸", "醃", "醬", "辣",
        "新鮮", "美味", "推薦", "必吃", "必點", "招牌", "特色", "限定",
        "🍔", "🍕", "🍜", "🍱", "🍛", "🥘", "🍲", "🥗", "🍰", "☕"
    }

    # User-Agent 用於避免被某些反爬蟲機制封禁
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        """
        判斷 URL 類型
        
        輸入: 
          - https://x.com/user/status/123456 → "post"
          - https://x.com/@user → "profile"
          - https://twitter.com/user → "profile"
        
        輸出: "post" 或 "profile"
        """
        if re.search(r"/status/\d+", url):
            return "post"
        return "profile"

    def fetch(self, url: str) -> list[SourceContent]:
        """
        根據 URL 類型抓取推文
        
        返回: SourceContent 列表
          - 單推文 → [單個 SourceContent]
          - 執行緒 → [一個 SourceContent + 多個 segments]
          - 個人檔案 → [多個 SourceContent，每個推文一個]
        """
        source_type = self.detect_source_type(url)

        if source_type == "post":
            return self._fetch_post_or_thread(url)
        else:
            return self._fetch_profile(url)

    def _fetch_post_or_thread(self, url: str) -> list[SourceContent]:
        """
        抓取單一推文或執行緒
        
        邏輯：
        1. 規範化 URL (twitter.com → x.com)
        2. 使用 oEmbed API 獲取主推文
        3. 嘗試爬取該推文的回覆（檢測執行緒）
        4. 如果有同作者回覆 → 組合成一個 SourceContent + 多個 segments
        5. 如果沒有 → 返回單推文
        """
        try:
            # 規範化 URL
            normalized_url = url.replace("twitter.com", "x.com")

            # 提取推文 ID
            tweet_id = self._extract_tweet_id(normalized_url)
            if not tweet_id:
                raise ParseError("無效的推文 URL 格式")

            # 使用 oEmbed API 獲取主推文
            main_tweet = self._fetch_tweet_via_oembed(normalized_url)
            if not main_tweet:
                raise ParseError("無法獲取推文內容")

            author = main_tweet.get("author_name", "Unknown")
            main_text = main_tweet.get("text", "")

            # 嘗試爬取同作者的回覆（執行緒）
            reply_tweets = self._fetch_thread_replies(tweet_id, author, normalized_url)

            # 構建 segments
            segments = []
            all_texts = [main_text]

            # 主推文
            segments.append(
                ContentSegment(
                    text=main_text,
                    source_url=normalized_url
                )
            )

            # 回覆推文
            for reply in reply_tweets:
                segments.append(
                    ContentSegment(
                        text=reply["text"],
                        source_url=reply["url"]
                    )
                )
                all_texts.append(reply["text"])

            # 合併所有文本
            combined_text = "\n".join(all_texts)

            source_content = SourceContent(
                platform=self.platform,
                source_url=normalized_url,
                source_type="post",
                author=author,
                title=None,
                text=combined_text,
                segments=segments if len(segments) > 1 else [],
                suggested_collection_name=f"@{author} 的餐廳推薦"
            )

            return [source_content]

        except ParseError:
            raise
        except Exception as e:
            raise ParseError(f"抓取推文失敗: {str(e)}")

    def _fetch_profile(self, url: str) -> list[SourceContent]:
        """
        抓取個人檔案的最近推文
        
        邏輯：
        1. 規範化 URL
        2. 爬取使用者的推文清單
        3. 篩選食物相關推文
        4. 為每一條推文建立 SourceContent
        5. 返回列表
        
        注意：每條推文會進行單獨的 LLM 提取，
        所以即使某一條失敗也不會影響其他的
        """
        try:
            # 規範化 URL
            normalized_url = url.replace("twitter.com", "x.com")

            # 提取使用者名稱
            username = self._extract_username(normalized_url)
            if not username:
                raise ParseError("無效的使用者 URL 格式")

            # 爬取使用者的推文列表
            tweets = self._fetch_user_tweets(username)

            if not tweets:
                raise ParseError(f"無法獲取 @{username} 的推文或該使用者無公開推文")

            # 篩選食物相關推文
            food_tweets = [t for t in tweets if self._is_food_related(t["text"])]

            if not food_tweets:
                raise ParseError(f"@{username} 的推文中找不到食物相關內容")

            # 為每一條推文建立 SourceContent
            source_contents = []
            for tweet in food_tweets:
                source_content = SourceContent(
                    platform=self.platform,
                    source_url=tweet["url"],
                    source_type="post",
                    author=username,
                    title=None,
                    text=tweet["text"],
                    segments=[],
                    suggested_collection_name=f"@{username} 的餐廳推薦"
                )
                source_contents.append(source_content)

            return source_contents

        except ParseError:
            raise
        except Exception as e:
            raise ParseError(f"抓取個人檔案失敗: {str(e)}")

    # ========================================================================
    # 輔助方法：URL 解析
    # ========================================================================

    def _extract_tweet_id(self, url: str) -> Optional[str]:
        """
        從 URL 提取推文 ID
        
        範例：
          https://x.com/user/status/1234567890 → "1234567890"
        """
        match = re.search(r"/status/(\d+)", url)
        return match.group(1) if match else None

    def _extract_username(self, url: str) -> Optional[str]:
        """
        從 URL 提取使用者名稱
        
        範例：
          https://x.com/@user → "user"
          https://x.com/user → "user"
          https://x.com/user/status/123 → "user"
        """
        # 移除 URL 參數
        url = url.split("?")[0].rstrip("/")

        # 優先匹配 @username 格式
        match = re.search(r"x\.com/@?([a-zA-Z0-9_]+)(?:/|$)", url)
        if match:
            return match.group(1)

        return None

    # ========================================================================
    # 輔助方法：推文抓取
    # ========================================================================

    def _fetch_tweet_via_oembed(self, url: str) -> Optional[dict]:
        """
        使用 X oEmbed API 獲取推文
        
        優點：
          - 無需認證
          - 完全合法
          - 無請求限制
        
        返回: {"text": "...", "author_name": "...", "url": "..."} 或 None
        """
        try:
            oembed_url = "https://publish.twitter.com/oembed"
            params = {
                "url": url,
                "omit_script": "true",
                "hide_thread": "false"
            }

            response = requests.get(
                oembed_url,
                params=params,
                headers=self.HEADERS,
                timeout=10
            )
            response.raise_for_status()

            data = response.json()

            # 提取關鍵欄位
            return {
                "text": data.get("text", ""),
                "author_name": data.get("author_name", "Unknown"),
                "author_url": data.get("author_url", ""),
                "url": data.get("url", url),
            }

        except Exception as e:
            print(f"⚠️ oEmbed 失敗: {e}")
            return None

    def _fetch_thread_replies(
        self,
        tweet_id: str,
        author: str,
        tweet_url: str
    ) -> list[dict]:
        """
        爬取該推文的同作者回覆（執行緒）
        
        邏輯：
        1. 訪問推文頁面
        2. 解析頁面中的 JSON 資料
        3. 尋找同作者的回覆
        4. 返回回覆推文列表
        
        注意：這是最複雜的部分，因為需要解析動態頁面
        """
        try:
            # 爬取推文頁面
            response = requests.get(
                tweet_url,
                headers=self.HEADERS,
                timeout=10
            )
            response.raise_for_status()

            # 解析 HTML 尋找嵌入的 JSON 資料
            soup = BeautifulSoup(response.text, "html.parser")

            # X 在頁面中嵌入的初始資料通常在 script 標籤中
            # 查找 type="application/json" 的 script
            script_tags = soup.find_all("script", {"type": "application/json"})

            replies = []

            for script in script_tags:
                try:
                    import json
                    data = json.loads(script.string)

                    # 這裡需要遍歷 data 結構尋找回覆
                    # X 的頁面結構很複雜，下面是簡化的邏輯
                    reply_list = self._extract_replies_from_json(
                        data,
                        tweet_id,
                        author
                    )
                    replies.extend(reply_list)

                except json.JSONDecodeError:
                    continue

            return replies[:10]  # 最多返回 10 個回覆

        except Exception as e:
            print(f"⚠️ 爬取回覆失敗: {e}")
            return []

    def _extract_replies_from_json(
        self,
        data: dict,
        tweet_id: str,
        author: str
    ) -> list[dict]:
        """
        從 JSON 資料中提取同作者的回覆
        
        這是一個遞歸函數，用於遍歷嵌套的 JSON 結構
        
        注意：X 的 JSON 結構非常複雜，這裡只是基本的嘗試
        """
        replies = []

        def _recurse(obj, depth=0):
            """遞歸遍歷物件"""
            if depth > 10:  # 防止無限遞歸
                return

            if isinstance(obj, dict):
                # 檢查是否是推文物件
                if "author_id" in obj and "text" in obj:
                    # 檢查是否是同作者的回覆
                    if obj.get("author_id") == author or obj.get("in_reply_to_user_id") == tweet_id:
                        replies.append({
                            "text": obj.get("text", ""),
                            "url": f"https://x.com/{author}/status/{obj.get('id', '')}"
                        })

                # 遞歸遍歷字典值
                for v in obj.values():
                    _recurse(v, depth + 1)

            elif isinstance(obj, list):
                # 遞歸遍歷列表
                for item in obj:
                    _recurse(item, depth + 1)

        _recurse(data)
        return replies

    def _fetch_user_tweets(self, username: str, max_tweets: int = 20) -> list[dict]:
        """
        爬取使用者的推文
        
        邏輯：
        1. 訪問使用者個人頁面
        2. 解析推文列表
        3. 返回推文列表
        
        返回: [{"text": "...", "url": "...", "author": "..."}, ...]
        """
        try:
            url = f"https://x.com/{username}"

            response = requests.get(
                url,
                headers=self.HEADERS,
                timeout=10
            )
            response.raise_for_status()

            soup = BeautifulSoup(response.text, "html.parser")

            tweets = []

            # 查找所有推文容器（X 使用複雜的 class 名稱）
            # 這裡嘗試多種選擇器
            tweet_containers = soup.find_all("article")

            for container in tweet_containers[:max_tweets]:
                try:
                    # 尋找推文文本
                    text_elem = container.find("div", {"lang": True})
                    if not text_elem:
                        text_elem = container.find("div", {"data-testid": "tweet"})

                    text = text_elem.get_text() if text_elem else ""

                    # 尋找推文連結
                    link_elem = container.find("a", href=re.compile(r"/status/"))
                    url_str = link_elem["href"] if link_elem else None

                    if url_str and not url_str.startswith("http"):
                        url_str = urljoin("https://x.com", url_str)

                    if text and url_str:
                        tweets.append({
                            "text": text,
                            "url": url_str,
                            "author": username
                        })

                except Exception as e:
                    print(f"⚠️ 解析推文失敗: {e}")
                    continue

            return tweets

        except Exception as e:
            print(f"⚠️ 爬取使用者推文失敗: {e}")
            return []

    # ========================================================================
    # 輔助方法：內容篩選
    # ========================================================================

    def _is_food_related(self, text: str) -> bool:
        """
        檢測推文是否與食物相關
        
        使用簡單的關鍵字匹配
        """
        text_lower = text.lower()

        # 檢查是否包含食物關鍵字
        for keyword in self.FOOD_KEYWORDS:
            if keyword.lower() in text_lower:
                return True

        return False