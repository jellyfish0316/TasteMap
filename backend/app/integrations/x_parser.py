from __future__ import annotations

import re
import json
import os
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from app.core.errors import ParseError
from app.integrations.base import ContentSegment, SourceContent, SourceParser


class XParser(SourceParser):
    """
    X / Twitter 推文解析器 (輕量無 API Token 穩定版)
    
    支援三種 URL 類型：
    1. 單推文：https://x.com/user/status/123456
    2. 執行緒：同上（自動檢測回覆）
    3. 個人檔案：https://x.com/@user
    
    爬取優先順序：
    1. oEmbed API（X 官方，無需認證，僅限單條主推文）
    2. 指定 Nitter 鏡像輪詢（免費備用，支援推文、執行緒與個人檔案）
    """

    platform = "x"
    url_patterns = [r"(twitter\.com|x\.com)/"]
    extraction_guidance = (
        "推文通常較短，執行緒是排序清單。"
        "每個推文返回一個 ContentSegment，"
        "這樣 LLM 可以將每個餐廳歸因於正確的推文。"
    )

    # 依要求設定指定的活躍 Nitter 鏡像站點列表
    NITTER_INSTANCES = [
        "xcancel.com",
        "nitter.poast.org"
    ]

    # 食物相關關鍵字（完整保留）
    FOOD_KEYWORDS = {
        # 基本食物詞彙
        "餐", "飯", "吃", "食", "美食", "餐廳", "店", "麵", "湯", "飲",
        "咖啡", "甜點", "蛋糕", "披薩", "漢堡", "拉麵", "壽司", "火鍋",
        "烤", "炒", "煮", "烘", "炸", "蒸", "醃", "醬", "辣", "甜",
        
        # 餐廳類型
        "日本料理", "中餐", "西餐", "義大利", "泰式", "韓式", "越南",
        "印度", "墨西哥", "法式", "西班牙", "葡萄牙", "台灣菜", "粵菜",
        "川菜", "湖南", "山東", "福建", "江浙", "上海", "北京",
        
        # 菜色名稱
        "炒飯", "蓋飯", "便當", "丼", "拌飯", "炸醬麵", "擔擔麵",
        "牛肉麵", "陽春麵", "涼麵", "涼皮", "鹵麵", "油麵", "米線",
        "烏龍麵", "蕎麥麵", "素麵", "刀削麵", "褲帶麵", "寬麵",
        "鮮蝦", "蟹", "貝", "海鮮", "魚", "蛤蜊", "扇貝", "牡蠣",
        "干貝", "小卷", "透抽", "章魚", "烏賊", "甲魚", "龜",
        "豬肉", "牛肉", "羊肉", "雞肉", "鴨肉", "鵝肉", "兔肉",
        "肝", "腰", "腸", "下水", "內臟", "骨髓", "肉骨茶",
        "水餃", "小籠包", "湯包", "燒賣", "蒸餃", "春捲", "蛋捲",
        "炸春捲", "月餅", "馬蹄糕", "蘿蔔糕", "年糕", "湯圓",
        "粽子", "粄條", "麻薏", "糍粑", "艾草粿", "紅豆餅",
        
        # 食材
        "番茄", "洋蔥", "馬鈴薯", "南瓜", "冬瓜", "絲瓜", "苦瓜",
        "豆芽", "豆類", "玉米", "青菜", "小白菜", "空心菜", "菠菜",
        "高麗菜", "包心菜", "萵苣", "大白菜", "蘿蔔", "蘿蔔葉",
        "胡蘿蔔", "山藥", "蓮藕", "竹筍", "冬筍", "春筍", "茶樹菇",
        "香菇", "木耳", "銀耳", "洋菇", "素肉", "豆腐", "豆皮",
        "豆干", "腐竹", "油豆腐", "毛豆", "黑豆", "紅豆", "綠豆",
        "黃豆", "花豆", "蒙古豆", "鷹嘴豆",
        
        # 推薦與評價
        "推薦", "必吃", "必點", "必試", "必嚐", "招牌", "特色",
        "限定", "新鮮", "美味", "好吃", "超好吃", "超推", "激推",
        "強推", "私藏", "隱藏版", "秘密", "排隊", "排隊美食",
        "人氣", "熱門", "紅店", "網紅", "打卡", "IG美食",
        
        # Emoji 食物
        "🍔", "🍕", "🍜", "🍱", "🍛", "🥘", "🍲", "🥗",
        "🍰", "☕", "🍵", "🍶", "🍷", "🍸", "🍹",
    }

    # User-Agent（基本的防爬阻擋偽裝）
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

    # ========================================================================
    # 公開方法
    # ========================================================================

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        """判斷 URL 類型"""
        if re.search(r"/status/\d+", url):
            return "post"
        return "profile"

    def fetch(self, url: str) -> list[SourceContent]:
        """根據 URL 類型抓取推文"""
        source_type = self.detect_source_type(url)

        if source_type == "post":
            return self._fetch_post_or_thread(url)
        else:
            return self._fetch_profile(url)

    # ========================================================================
    # 推文/執行緒抓取
    # ========================================================================

    def _fetch_post_or_thread(self, url: str) -> list[SourceContent]:
        """抓取單一推文或執行緒"""
        try:
            normalized_url = url.replace("twitter.com", "x.com")

            tweet_id = self._extract_tweet_id(normalized_url)
            if not tweet_id:
                raise ParseError("無效的推文 URL 格式")

            # 透過精簡後的 Fallback 機制獲取主推文
            main_tweet = self._fetch_tweet_with_fallback(normalized_url, tweet_id)
            if not main_tweet:
                raise ParseError("無法獲取推文內容（oEmbed 與指定的 Nitter 鏡像站均失敗）")

            author = self._extract_username(normalized_url) or main_tweet.get("author_name", "Unknown")
            main_text = main_tweet.get("text", "")

            # 透過指定的 Nitter 列表爬取同作者的回覆串（避免原 X 頁面阻擋）
            reply_tweets = self._fetch_thread_replies(tweet_id, author)

            segments = []
            all_texts = [main_text]

            # 主推文 Segment
            segments.append(
                ContentSegment(
                    text=main_text,
                    source_url=normalized_url
                )
            )

            # 回覆推文 Segments
            for reply in reply_tweets:
                segments.append(
                    ContentSegment(
                        text=reply["text"],
                        source_url=reply["url"]
                    )
                )
                all_texts.append(reply["text"])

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

    # ========================================================================
    # 個人檔案抓取
    # ========================================================================

    def _fetch_profile(self, url: str) -> list[SourceContent]:
        """抓取個人檔案的最近推文"""
        try:
            normalized_url = url.replace("twitter.com", "x.com")

            username = self._extract_username(normalized_url)
            if not username:
                raise ParseError("無效的使用者 URL 格式")

            # 透過指定的 Nitter 鏡像站輪詢抓取最新推文
            tweets = self._fetch_user_tweets(username)

            if not tweets:
                raise ParseError(f"無法獲取 @{username} 的推文（指定鏡像站輪詢均失敗或無公開內容）")

            # 篩選食物相關推文
            food_tweets = [t for t in tweets if self._is_food_related(t["text"])]

            if not food_tweets:
                raise ParseError(f"@{username} 的最新推文中找不到食物相關內容")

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
    # URL 解析
    # ========================================================================

    def _extract_tweet_id(self, url: str) -> Optional[str]:
        """從 URL 提取推文 ID"""
        match = re.search(r"/status/(\d+)", url)
        return match.group(1) if match else None

    def _extract_username(self, url: str) -> Optional[str]:
        """從 URL 提取使用者名稱"""
        url = url.split("?")[0].rstrip("/")
        match = re.search(r"x\.com/@?([a-zA-Z0-9_]+)(?:/|$)", url)
        if match:
            return match.group(1)
        return None

    # ========================================================================
    # 推文核心抓取 (Fallback)
    # ========================================================================

    def _fetch_tweet_with_fallback(self, url: str, tweet_id: str) -> Optional[dict]:
        """優先順序獲取推文（移除了官方 API v2 終端備援）"""
        # 方案 1：oEmbed (官方免認證 API)
        result = self._fetch_tweet_via_oembed(url)
        if result:
            print("✅ 使用 oEmbed 成功")
            return result

        # 方案 2：指定 Nitter 鏡像站列表輪詢
        result = self._fetch_tweet_via_nitter(url)
        if result:
            print("✅ 使用 Nitter 鏡像輪詢成功")
            return result

        print("❌ 所有方案均失敗")
        return None

    def _fetch_tweet_via_oembed(self, url: str) -> Optional[dict]:
        """使用 X oEmbed API 獲取推文"""
        try:
            oembed_url = "https://publish.twitter.com/oembed"
            params = {
                "url": url,
                "omit_script": "true",
                "hide_thread": "false"
            }

            response = requests.get(oembed_url, params=params, headers=self.HEADERS, timeout=10)
            response.raise_for_status()
            data = response.json()

            # X oEmbed has NO "text" field — the tweet body lives inside the
            # "html" blockquote. Extract the <p> text, keeping <br> as newlines.
            text = self._extract_text_from_oembed_html(data.get("html", ""))
            if not text:
                # Empty body -> treat as a miss so the Nitter fallback runs.
                return None

            return {
                "text": text,
                "author_name": data.get("author_name", "Unknown"),
                "author_url": data.get("author_url", ""),
                "url": data.get("url", url),
            }
        except Exception as e:
            print(f"⚠️ oEmbed 失敗: {e}")
            return None

    def _extract_text_from_oembed_html(self, html: str) -> str:
        """Pull the tweet body out of the oEmbed html blockquote.

        The text sits in the first <p>; <br> tags are the original line breaks,
        so convert them to newlines before reading the text.
        """
        if not html:
            return ""
        soup = BeautifulSoup(html, "html.parser")
        p = soup.find("p")
        if not p:
            return ""
        for br in p.find_all("br"):
            br.replace_with("\n")
        return p.get_text().strip()

    def _fetch_tweet_via_nitter(self, url: str) -> Optional[dict]:
        """使用指定的 Nitter 鏡像站輪詢爬取單條推文"""
        username = self._extract_username(url)
        tweet_id = self._extract_tweet_id(url)
        if not username or not tweet_id:
            return None

        for instance in self.NITTER_INSTANCES:
            try:
                nitter_url = f"https://{instance}/{username}/status/{tweet_id}"
                response = requests.get(nitter_url, headers=self.HEADERS, timeout=10)
                if response.status_code != 200:
                    continue

                soup = BeautifulSoup(response.text, "html.parser")
                main_tweet_div = soup.find("div", class_="main-tweet")
                target_soup = main_tweet_div if main_tweet_div else soup

                tweet_elem = target_soup.find("div", class_="tweet-text")
                username_elem = target_soup.find("a", class_="username")

                if tweet_elem:
                    text = tweet_elem.get_text().strip()
                    author = username_elem.get_text().replace("@", "").strip() if username_elem else username
                    return {
                        "text": text,
                        "author_name": author,
                        "author_url": f"https://x.com/{author}",
                        "url": f"https://x.com/{author}/status/{tweet_id}"
                    }
            except Exception as e:
                print(f"⚠️ Nitter 節點 [{instance}] 抓取推文異常: {e}")
                continue
        return None

    # ========================================================================
    # 執行緒與列表爬取（全新升級為鏡像輪詢架構）
    # ========================================================================

    def _fetch_thread_replies(self, tweet_id: str, author: str) -> list[dict]:
        """透過指定鏡像站輪詢解析原作者的執行緒 (Thread) 回覆串"""
        for instance in self.NITTER_INSTANCES:
            try:
                nitter_url = f"https://{instance}/{author}/status/{tweet_id}"
                response = requests.get(nitter_url, headers=self.HEADERS, timeout=10)
                if response.status_code != 200:
                    continue

                soup = BeautifulSoup(response.text, "html.parser")
                replies = []

                # Nitter 結構中，回覆區塊通常帶有 "reply" class
                reply_divs = soup.find_all("div", class_="reply")
                for div in reply_divs:
                    username_elem = div.find("a", class_="username")
                    if not username_elem:
                        continue
                    
                    current_user = username_elem.get_text().replace("@", "").strip()
                    
                    # 精確比對是否為原作者自己的連續推文 (即 Thread 執行緒)
                    if current_user.lower() == author.lower():
                        text_elem = div.find("div", class_="tweet-text")
                        link_elem = div.find("a", class_="tweet-link")
                        
                        if text_elem:
                            reply_path = link_elem["href"] if link_elem else f"/{author}/status/{tweet_id}"
                            replies.append({
                                "text": text_elem.get_text().strip(),
                                "url": urljoin("https://x.com", reply_path)
                            })
                
                if replies:
                    return replies[:10]  # 最多返回前 10 個連貫回覆
            except Exception as e:
                print(f"⚠️ Nitter 節點 [{instance}] 抓取回覆串異常: {e}")
                continue
        return []

    def _fetch_user_tweets(self, username: str, max_tweets: int = 20) -> list[dict]:
        """透過指定鏡像站輪詢爬取使用者最新推文清單"""
        for instance in self.NITTER_INSTANCES:
            try:
                url = f"https://{instance}/{username}"
                response = requests.get(url, headers=self.HEADERS, timeout=10)
                if response.status_code != 200:
                    continue

                soup = BeautifulSoup(response.text, "html.parser")
                tweets = []

                # Nitter 列表中，推文主要容器為 "tweet-body"
                tweet_containers = soup.find_all("div", class_="tweet-body")
                for container in tweet_containers[:max_tweets]:
                    text_elem = container.find("div", class_="tweet-text")
                    link_elem = container.find("a", class_="tweet-link")

                    if text_elem and link_elem:
                        tweets.append({
                            "text": text_elem.get_text().strip(),
                            "url": urljoin("https://x.com", link_elem["href"]),
                            "author": username
                        })
                
                if tweets:
                    return tweets
            except Exception as e:
                print(f"⚠️ Nitter 節點 [{instance}] 抓取用戶清單異常: {e}")
                continue
        return []

    # ========================================================================
    # 內容篩選
    # ========================================================================

    def _is_food_related(self, text: str) -> bool:
        """檢測推文是否與食物相關"""
        text_lower = text.lower()
        for keyword in self.FOOD_KEYWORDS:
            if keyword.lower() in text_lower:
                return True
        return False