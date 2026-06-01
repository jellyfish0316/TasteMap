"""Instagram parser — OWNER: <instagram engineer>.

Supports: Profile URL, Post URL, Reel URL. (MVP: public content only — no stories,
no private accounts, no comments.)
Your job: turn the URL into a SourceContent. The shared LLM step does extraction.

What to fill in `fetch()`:
  - post:    caption + creator handle (oEmbed gives embed HTML + basic metadata);
             add image_urls so the LLM step can OCR text baked into images.
  - reel:    caption + hashtags + on-screen text (OCR of frames) into `text`/
             `image_urls`; audio transcript optional.
  - profile: scrape the public post list, fetch each post/reel, merge results.
             Set suggested_collection_name to e.g. "@<handle> 推薦地圖".

Reference: Instagram oEmbed for single-post preview/metadata; a scraper for the
public profile feed. Caption text is often the richest signal.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from playwright.sync_api import Page, sync_playwright

from app.core.errors import ParseError
from app.integrations.base import SourceContent, SourceParser


class InstagramParser(SourceParser):
    platform = "instagram"
    url_patterns = [r"instagram\.com/"]
    max_profile_posts = 12

    extraction_guidance = (
        "Input is a caption (emoji/hashtags) plus any OCR'd on-screen text. Treat "
        "text baked into images as primary signal. Set is_ad=true on sponsored/業配 "
        "posts and is_negative=true on 踩雷. Pull dishes from hashtags when relevant."
    )

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        if re.search(r"instagram\.com/reel/", url):
            return "reel"
        if re.search(r"instagram\.com/p/", url):
            return "post"
        return "profile"

    def fetch(self, url: str) -> list[SourceContent]:
        source_type = self.detect_source_type(url)

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()

                if source_type == "profile":
                    units = self._fetch_profile(page, url)
                else:
                    units = [self._fetch_single(page, url, source_type)]

                browser.close()

        except Exception as exc:
            raise ParseError(f"Failed to fetch Instagram content: {exc}") from exc

        if not units:
            raise ParseError("Instagram page loaded but no posts/reels were found.")

        return units

    def _fetch_profile(self, page: Page, url: str) -> list[SourceContent]:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(8000)

        handle = self._extract_handle_from_url(url)

        # 滾一下，讓更多貼文連結載入
        page.mouse.wheel(0, 2000)
        page.wait_for_timeout(3000)

        links = page.locator('a[href*="/p/"], a[href*="/reel/"]').evaluate_all(
            "(els) => els.map(e => e.href)"
        )

        unique_links: list[str] = []
        seen = set()
        for link in links:
            full_url = urljoin(url, link)
            if full_url not in seen:
                seen.add(full_url)
                unique_links.append(full_url)

        units: list[SourceContent] = []

        for post_url in unique_links[: self.max_profile_posts]:
            try:
                post_type = self.detect_source_type(post_url)
                unit = self._fetch_single(page, post_url, post_type)
                if handle and not unit.suggested_collection_name:
                    unit.suggested_collection_name = f"@{handle} 推薦地圖"
                units.append(unit)
            except Exception as exc:
                
                print(f"Failed to fetch {post_url}: {exc}")
                continue

        return units

    def _fetch_single(self, page: Page, url: str, source_type: str) -> SourceContent:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(8000)

        text = page.locator("body").inner_text()
        title = page.title()

        if not text.strip():
            raise ParseError("Instagram page loaded but no text was found.")

        author = self._extract_handle_from_url(url) or self._extract_author(text)
        clean_text = self._clean_body_text(text)
        

        return SourceContent(
            platform=self.platform,
            source_url=url,
            source_type=source_type,
            author=author,
            title=title,
            text=clean_text,
            image_urls=[],
            suggested_collection_name=f"@{author} 推薦地圖" if author else None,
            raw={
                "raw_text": text,
            },
        )

    def _extract_author(self, text: str) -> str | None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]

        for line in lines:
            if re.fullmatch(r"[A-Za-z0-9._]{3,30}", line):
                if line.lower() not in {"login", "signup", "instagram"}:
                    return line

        return None

    def _extract_handle_from_url(self, url: str) -> str | None:
        match = re.search(r"instagram\.com/([^/?#]+)/?", url)
        if not match:
            return None

        handle = match.group(1)
        if handle in {"p", "reel", "explore", "accounts"}:
            return None

        return handle

    def _clean_body_text(self, text: str) -> str:
        stop_markers = [
            "登入以按讚或回應。",
            "更多「",
            "查看更多貼文",
            "Meta",
            "關於",
            "部落格",
            "工作機會",
            "使用說明",
            "API",
            "隱私",
            "使用條款",
        ]

        cleaned = text
        for marker in stop_markers:
            if marker in cleaned:
                cleaned = cleaned.split(marker)[0]

        return cleaned.strip()