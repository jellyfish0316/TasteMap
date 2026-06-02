from __future__ import annotations
from dotenv import load_dotenv
from pathlib import Path
import os
import re
import time
from typing import Optional

import requests


ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env.example")
from app.core.errors import ParseError
from app.integrations.base import (
    ContentSegment,
    SourceContent,
    SourceParser,
)


class XParser(SourceParser):
    platform = "x"

    url_patterns = [
        r"(twitter\.com|x\.com)/"
    ]

    FOOD_KEYWORDS = {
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

    def __init__(self):
        self.bearer_token = os.environ.get("X_BEARER_TOKEN")

        if not self.bearer_token:
            raise ParseError("Missing X_BEARER_TOKEN")

        # user_id -> latest tweet id
        self._since_map: dict[str, str] = {}

    @property
    def _api_headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.bearer_token}",
            "User-Agent": "TasteMapBackendParser",
        }

    # ==================================================
    # Common Request Helper
    # ==================================================
    
    
    def _safe_get(self, url: str, params: dict | None = None, retry: int = 3):

        if retry <= 0:
            raise ParseError("Max retry reached")

        response = requests.get(
            url,
            headers=self._api_headers,
            params=params,
            timeout=15,
        )

        if response.status_code == 429:
            print("Rate limit reached. Sleep 15s...")
            time.sleep(15)
            return self._safe_get(url, params, retry - 1)

        if response.status_code != 200:
            raise ParseError(
                f"X API Error {response.status_code}: {response.text}"
            )

        return response


    # ==================================================
    # Detect Source Type
    # ==================================================

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        if re.search(r"/status/\d+", url):
            return "post"

        return "profile"

    def fetch(self, url: str) -> list[SourceContent]:
        source_type = self.detect_source_type(url)

        if source_type == "post":
            return self._fetch_post(url)

        return self._fetch_profile(url)

    # ==================================================
    # Tweet
    # ==================================================

    def _fetch_post(self, url: str) -> list[SourceContent]:
        tweet_id = self._extract_tweet_id(url)

        if not tweet_id:
            raise ParseError("Invalid tweet URL")

        api_url = f"https://api.twitter.com/2/tweets/{tweet_id}"

        params = {
            "tweet.fields":
                "text,author_id,conversation_id,created_at,"
                "attachments",

            "expansions":
                "author_id,attachments.media_keys",

            "user.fields":
                "username",

            "media.fields":
                "url,preview_image_url",
        }

        res = self._safe_get(api_url, params)
        payload = res.json()

        tweet = payload.get("data")

        if not tweet:
            raise ParseError("Tweet not found")

        users = payload.get("includes", {}).get("users", [])
        media = payload.get("includes", {}).get("media", [])

        username = "Unknown"

        if users:
            username = users[0].get("username", "Unknown")

        image_urls = []

        for m in media:
            if "url" in m:
                image_urls.append(m["url"])
            elif "preview_image_url" in m:
                image_urls.append(m["preview_image_url"])

        segments = [
            ContentSegment(
                text=tweet["text"],
                source_url=url,
            )
        ]

        conversation_id = tweet.get("conversation_id")

        if conversation_id:
            thread = self._fetch_thread(
                conversation_id,
                username,
            )

            for item in thread:
                segments.append(
                    ContentSegment(
                        text=item["text"],
                        source_url=item["url"],
                    )
                )

        full_text = "\n".join(
            segment.text
            for segment in segments
        )

        return [
            SourceContent(
                platform="x",
                source_url=url,
                source_type="post",
                author=username,
                text=full_text,
                segments=segments,
                image_urls=image_urls,
                suggested_collection_name=f"@{username}",
            )
        ]

    # ==================================================
    # Thread
    # ==================================================

    def _fetch_thread(
        self,
        conversation_id: str,
        username: str,
    ):
        api_url = (
            "https://api.twitter.com/2/tweets/search/recent"
        )

        params = {
            "query":
                f"conversation_id:{conversation_id} "
                f"from:{username}",

            "tweet.fields":
                "text,created_at,author_id",

            "max_results": 100,
        }

        res = self._safe_get(api_url, params)

        tweets = res.json().get("data", [])

        tweets = sorted(
            tweets,
            key=lambda x: x.get("created_at", "")
        )

        results = []

        for tweet in tweets:
            if tweet["id"] == conversation_id:
                continue

            results.append(
                {
                    "text": tweet["text"],
                    "url":
                        f"https://x.com/"
                        f"{username}/status/{tweet['id']}",
                }
            )

        return results

    # ==================================================
    # Profile
    # ==================================================

    def _fetch_profile(
        self,
        url: str,
    ) -> list[SourceContent]:

        username = self._extract_username(url)

        if not username:
            raise ParseError("Invalid profile URL")

        user_url = (
            f"https://api.twitter.com/2/users/"
            f"by/username/{username}"
        )

        user_res = self._safe_get(user_url)

        user_data = user_res.json().get("data")

        if not user_data:
            raise ParseError("User not found")

        user_id = user_data["id"]

        timeline_url = (
            f"https://api.twitter.com/2/users/"
            f"{user_id}/tweets"
        )

        params = {
            "max_results": 20,
            "tweet.fields":
                "text,created_at",
            "exclude":
                "retweets,replies",
        }

        latest_id = self._since_map.get(user_id)

        if latest_id:
            params["since_id"] = latest_id

        timeline_res = self._safe_get(
            timeline_url,
            params,
        )

        tweets = (
            timeline_res
            .json()
            .get("data", [])
        )

        if not tweets:
            return []

        self._since_map[user_id] = tweets[0]["id"]

        results = []

        for tweet in tweets:
            text = tweet["text"]

            if not self._is_food_related(text):
                continue

            results.append(
                SourceContent(
                    platform="x",
                    source_url=(
                        f"https://x.com/"
                        f"{username}/status/{tweet['id']}"
                    ),
                    source_type="post",
                    author=username,
                    text=text,
                    segments=[
                        ContentSegment(
                            text=text,
                            source_url=(
                                f"https://x.com/"
                                f"{username}/status/{tweet['id']}"
                            ),
                        )
                    ],
                    image_urls=[],
                    suggested_collection_name=f"@{username}",
                )
            )

        return results

    # ==================================================
    # Helpers
    # ==================================================

    def _extract_tweet_id(
        self,
        url: str,
    ) -> Optional[str]:

        match = re.search(
            r"/status/(\d+)",
            url,
        )

        return (
            match.group(1)
            if match
            else None
        )

    def _extract_username(
        self,
        url: str,
    ) -> Optional[str]:

        match = re.search(
            r"(?:twitter\.com|x\.com)/@?([A-Za-z0-9_]+)",
            url,
        )

        return (
            match.group(1)
            if match
            else None
        )

    def _is_food_related(
        self,
        text: str,
    ) -> bool:

        text_lower = text.lower()

        for keyword in self.FOOD_KEYWORDS:
            if keyword.lower() in text_lower:
                return True

        return False