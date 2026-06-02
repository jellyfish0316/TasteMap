"""Threads parser — OWNER: <threads engineer>.

Supports: Single Post URL, Profile URL (profile scan can be a later/advanced phase).
Your job: turn the URL into a SourceContent. The shared LLM step does extraction.

What to fill in `fetch()`:
  - post:    visible post text. Threads posts are short, situational write-ups —
             great for context_tags (適合讀書, 約會, 排隊久). Just give the LLM the
             text; it fills those tags.
             Two flavours of post:
               * recommendation (推薦文) — "這家牛肉湯真的超強，湯頭很甜" — the place
                 is in the post; extract it straight from the text.
               * request for recs (求推薦文) — "台南有推薦的咖啡廳嗎？" / "成大附近宵夜
                 求推薦" — the post asks a question; the actual places live in the
                 REPLIES. We crawl the comments and feed them to the LLM, with the
                 question as shared context (region/intent).
  - profile: scan public posts, filter to food, merge. Profile import only ever
             parses the posts themselves — it never crawls comments.

Reference: like Instagram, public post import first; profile scan as advanced.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable

import httpx
from bs4 import BeautifulSoup

from app.core.config import settings
from app.core.errors import ParseError
from app.integrations.base import ContentSegment, SourceContent, SourceParser

POST_RE = re.compile(r"threads\.(?:net|com)/@(?P<author>[^/?#]+)/post/(?P<post_id>[^/?#]+)")
PROFILE_RE = re.compile(r"threads\.(?:net|com)/@(?P<author>[^/?#]+)(?:[/#?].*)?$")
FOOD_HINT_RE = re.compile(
    r"(restaurant|cafe|coffee|brunch|lunch|dinner|breakfast|bar|bakery|ramen|"
    r"sushi|noodle|burger|pizza|dessert|food|eat|drink)",
    re.IGNORECASE,
)

# A post is a *request* for recommendations (求推薦文) rather than a recommendation
# itself when it solicits suggestions. We detect the explicit soliciting cues — the
# place names then live in the replies, not the post. Kept deliberately conservative
# so a normal rave ("這家牛肉湯真的超強") is never mistaken for a question.
REQUEST_RE = re.compile(
    r"""
      求 \s* (?:推薦|推|介紹|名單|清單|分享|店|口袋)         # 求推薦 / 求介紹 / 求名單 …
    | 求 .{0,20}? (?:推薦|介紹|名單|清單|懶人包)             # 求台大/公館附近美食推薦
    | 跪求 | 拜託 .{0,6} 推
    | 推薦 \s* [嗎?？]                                       # …推薦嗎？
    | 有 (?:沒有|無) .{0,12} (?:推薦|好吃|好喝|名單)          # 有沒有…推薦
    | 有 .{0,8} 推薦 .{0,6} [嗎?？]                           # 有推薦的咖啡廳嗎？
    | 哪 (?:家|間|裡|邊) .{0,10} (?:推薦|好吃|好喝|值得)      # 哪家比較推薦
    | 推不推薦
    | 口袋名單
    # English
    | \b any \s+ (?:rec|recs|recommendation|recommendations) \b
    | \b looking \s+ for \b
    | \b (?:can|could) \s+ (?:you|anyone|someone) \s+ recommend \b
    | \b where \s+ (?:to|should|can) \b .* \?
    | \b recommend (?:ation)?s? \b [^?\n]* \?
    """,
    re.IGNORECASE | re.VERBOSE,
)


class ThreadsParser(SourceParser):
    platform = "threads"
    url_patterns = [r"threads\.(net|com)/"]
    # TODO(threads owner): tune this. You own extraction quality; not the format.
    extraction_guidance = (
        "Input is short situational write-ups. Be aggressive about context_tags "
        "(適合讀書, 約會, 排隊久, 安靜, CP值高) — that's Threads' strength. Keep "
        "summary to the one-line vibe; don't invent dishes that aren't mentioned.\n"
        "When source_type is 'thread', the main text is a user ASKING for "
        "recommendations (求推薦, e.g. '台南有推薦的咖啡廳嗎？') and each segment is a "
        "reply. The question itself is NOT a place — do not emit it. Extract the "
        "places that repliers recommend, and use the question for region_hint and "
        "context_tags (e.g. '生日餐廳' → 慶生/約會; '宵夜' → late-night). A reply that "
        "is just chatter ('推爆', '+1') with no place name is not a recommendation."
    )

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        # Post URLs look like threads.net/@user/post/<id>; bare @user is a profile.
        if re.search(r"/post/", url):
            return "post"
        return "profile"

    def fetch(self, url: str) -> list[SourceContent]:
        # post    -> [one SourceContent]  (recommendation: the post itself;
        #            request-for-recs: one 'thread' SourceContent built from replies)
        # profile -> one SourceContent PER post (capped at settings.profile_max_posts);
        #            profiles never crawl comments.
        source_type = self.detect_source_type(url)

        if source_type == "profile":
            html, final_url, nodes = self._fetch_profile_html(url)
            return self._parse_profile(url=url, final_url=final_url, html=html, extra_nodes=nodes)

        html, final_url = self._fetch_html(url)
        content = self._parse_post(url=url, final_url=final_url, html=html)

        # A 求推薦文 has no place in the post — the recommendations are in the replies.
        # Crawl them and hand the LLM the question (context) + each reply (segment).
        if self._looks_like_request(content.text):
            thread = self._fetch_request_thread(
                url=url, final_url=final_url, request_text=content.text, author=content.author
            )
            if thread is not None:
                return [thread]
            # No readable replies (yet) — fall back to the post as-is.

        if not content.text.strip() and not content.image_urls:
            raise ParseError("Could not find visible text or images on this Threads post")
        return [content]

    def _looks_like_request(self, text: str) -> bool:
        """True if the post is asking for recommendations (求推薦文) rather than giving one.

        Conservative on purpose: it keys on explicit soliciting cues (求推薦, 推薦嗎,
        有沒有…推薦, "any recs", "looking for"…), so a normal rave that merely contains
        the word 推薦 isn't misread as a question.
        """
        return bool(text) and REQUEST_RE.search(text) is not None

    def _fetch_profile_html(self, url: str) -> tuple[str, str, list[dict]]:
        """Load a profile in a real browser and scroll, harvesting posts as they stream.

        Threads server-renders only the first batch of posts into the page; the
        rest stream in over GraphQL/XHR while you scroll and get injected into the
        DOM, never re-emitted as ``<script type="application/json">`` blobs. So we
        listen to every network response and pull post nodes straight from the
        GraphQL JSON (the same shape ``_find_post_nodes`` keys on), scrolling until
        we have ``profile_max_posts``. Returns the final HTML (for the handle /
        canonical link) plus every captured post node.
        """
        return self._harvest_via_playwright(url, settings.profile_max_posts)

    def _fetch_request_thread(
        self, url: str, final_url: str, request_text: str, author: str | None
    ) -> SourceContent | None:
        """Build a single 'thread' unit for a 求推薦文: the question + its reply places.

        Replies are client-rendered on Threads (same as profile posts), so we reuse
        the Playwright harvester to capture every reply node. The author's own
        question is one of those nodes (its ``code`` matches the URL); we drop it and
        turn each remaining reply into a ``ContentSegment``. The question stays as the
        unit's ``text`` so the LLM gets the region/intent as shared context. Returns
        ``None`` when no readable replies were found (caller falls back to the post).
        """
        post_id = self._post_id_from_url(url)
        # +1 budget so the question node itself doesn't eat into the reply cap.
        _html, _page_url, nodes = self._harvest_via_playwright(url, settings.reply_max_comments + 1)

        segments: list[ContentSegment] = []
        for node in nodes:
            code = node.get("code")
            if post_id and code == post_id:
                continue  # the question itself, not a reply
            text = self._text_from_node(node)
            if not text:
                continue
            reply_author = self._username_from_node(node)
            reply_url = (
                f"https://www.threads.com/@{reply_author}/post/{code}"
                if reply_author and isinstance(code, str) and code
                else None
            )
            segments.append(ContentSegment(text=text, source_url=reply_url))
            if len(segments) >= settings.reply_max_comments:
                break

        if not segments:
            return None

        handle = author or self._author_from_url(url)
        return SourceContent(
            platform=self.platform,
            source_url=final_url or url,
            source_type="thread",
            author=handle,
            title=None,
            text=request_text,
            segments=segments,
            suggested_collection_name=self._request_collection_name(request_text, handle),
            raw={
                "original_url": url,
                "final_url": final_url,
                "post_id": post_id,
                "kind": "recommendation_request",
                "reply_count": len(segments),
            },
        )

    def _request_collection_name(self, request_text: str, handle: str | None) -> str:
        """A list name for a crawled request thread, derived from the question asked."""
        topic = re.sub(r"\s+", " ", request_text).strip().rstrip("?？ ")
        if topic:
            return topic[:40]
        return f"@{handle} Threads 求推薦" if handle else "Threads 求推薦"

    def _harvest_via_playwright(self, url: str, max_nodes: int) -> tuple[str, str, list[dict]]:
        """Load ``url`` in a headless browser, scroll, and harvest streamed post nodes.

        Shared by the profile fan-out and the 求推薦 reply crawl: both need the same
        trick of listening to GraphQL/XHR responses and pulling post nodes (``code`` +
        ``caption``) straight out of the JSON, since scrolled-in content is injected
        into the DOM and never re-emitted as ``<script type="application/json">``.
        Scrolls until ``max_nodes`` nodes are captured (or the stream dries up) and
        returns the final HTML, final URL, and every captured node deduped by code.
        """
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise ParseError(
                "Threads profile import requires Playwright. Install project dependencies "
                "and run `playwright install chromium`."
            ) from exc

        collected: dict[str, dict] = {}

        def harvest_response(response: object) -> None:
            # Pull post nodes out of GraphQL/XHR JSON as it arrives. A single
            # unreadable response (binary, redirect, already-discarded body) must
            # never bubble up and abort the scroll.
            try:
                content_type = response.headers.get("content-type", "")
                if not any(token in content_type for token in ("json", "javascript")):
                    return
                body = response.text()
                if not body or '"code"' not in body:
                    return
                self._collect_post_nodes(json.loads(body.removeprefix("for (;;);")), collected)
            except Exception:
                return

        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page(
                        viewport={"width": 1280, "height": 1800},
                        user_agent=(
                            "Mozilla/5.0 (compatible; TasteMapBot/0.1; "
                            "+https://github.com/jellyfish0316/TasteMap)"
                        ),
                    )
                    page.on("response", harvest_response)
                    response = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                    if response is not None and response.status >= 400:
                        raise ParseError(f"Threads returned HTTP {response.status}")
                    page.wait_for_timeout(1_500)
                    # Seed from the server-rendered HTML too — the first batch can
                    # live only in embedded JSON, never in a captured response.
                    self._collect_post_nodes_from_html(page.content(), collected)
                    self._scroll_profile_page(page, collected, max_nodes)
                    return page.content(), page.url, list(collected.values())
                finally:
                    browser.close()
        except PlaywrightTimeoutError as exc:
            raise ParseError("Timed out while loading Threads page") from exc
        except PlaywrightError as exc:
            raise ParseError(f"Could not load Threads page in Playwright: {exc}") from exc

    def _scroll_profile_page(self, page: object, collected: dict, max_posts: int) -> None:
        """Scroll until we've captured ``max_posts`` posts or the stream dries up.

        Counts the posts harvested from network responses (see ``_fetch_profile_html``),
        not the page HTML: scrolled-in posts never re-appear as embedded JSON, so an
        HTML-based count would stay frozen at the first screen and we'd bail early.
        """
        previous_count = 0
        stable_rounds = 0

        for _ in range(20):
            post_count = len(collected)
            if post_count >= max_posts:
                break
            if post_count <= previous_count:
                stable_rounds += 1
            else:
                stable_rounds = 0
                previous_count = post_count
            if stable_rounds >= 3:
                break

            page.mouse.wheel(0, 2500)
            page.wait_for_timeout(1_000)

    def _parse_profile(
        self, url: str, final_url: str, html: str, extra_nodes: list[dict] | None = None
    ) -> list[SourceContent]:
        """Fan a profile out into one SourceContent per post.

        Posts come from two places, deduped by `code`: the ones embedded in the
        final page HTML, plus `extra_nodes` harvested from GraphQL responses while
        scrolling (the bulk of a long profile — see `_fetch_profile_html`). We cap
        at `profile_max_posts` so a big profile can't blow up cost/latency, and a
        post with no readable text or image is skipped rather than failing the
        whole import.
        """
        soup = BeautifulSoup(html, "html.parser")
        handle = self._author_from_url(
            self._canonical_url(soup) or final_url or url
        ) or self._author_from_url(url)
        suggested = f"@{handle} Threads food finds" if handle else "Threads food finds"

        nodes = self._merge_nodes(self._find_post_nodes(soup), extra_nodes or [])
        if not nodes:
            raise ParseError(
                "No public posts found on this Threads profile (it may be private "
                "or rendered client-side); paste a single post URL instead."
            )

        contents: list[SourceContent] = []
        for node in nodes[: settings.profile_max_posts]:
            text = self._text_from_node(node)
            image_urls = self._images_from_node(node)
            if not text and not image_urls:
                continue  # skip a post we can't read; don't sink the rest
            author = self._username_from_node(node) or handle
            # Profile pages embed reposts / recommended posts from OTHER users too —
            # only import the profile owner's own posts.
            if handle and author and author != handle:
                continue
            code = node.get("code")
            post_url = (
                f"https://www.threads.com/@{author}/post/{code}"
                if author and isinstance(code, str) and code
                else url
            )
            contents.append(
                SourceContent(
                    platform=self.platform,
                    source_url=post_url,
                    source_type="post",
                    author=author,
                    title=None,
                    text=text,
                    image_urls=image_urls,
                    suggested_collection_name=suggested,
                    raw={"original_url": url, "final_url": final_url, "post_id": code},
                )
            )

        if not contents:
            raise ParseError("Found posts on this profile but none had readable text or images.")
        return contents

    def _find_post_nodes(self, soup: BeautifulSoup) -> list[dict]:
        """Every embedded post node on the page, in first-seen order, deduped by `code`.

        Same shape `_find_post_node` keys on (a real media node carries `code` +
        `caption`), but collects ALL of them for a profile fan-out instead of one.
        """
        found: dict[str, dict] = {}
        self._collect_nodes_from_soup(soup, found)
        return list(found.values())

    def _collect_post_nodes_from_html(self, html: str, found: dict[str, dict]) -> None:
        """Harvest post nodes from a raw HTML string into the shared `found` dict."""
        self._collect_nodes_from_soup(BeautifulSoup(html, "html.parser"), found)

    def _collect_nodes_from_soup(self, soup: BeautifulSoup, found: dict[str, dict]) -> None:
        for script in soup.find_all("script", type="application/json"):
            raw = script.string
            if not raw or '"code"' not in raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            self._collect_post_nodes(data, found)

    def _collect_post_nodes(self, value: object, found: dict[str, dict]) -> None:
        """Recursively collect real post nodes (`code` + `caption`) into `found`, keyed by code.

        Shared by the HTML scan and the live GraphQL-response capture, so both
        feed the same deduped set.
        """
        if isinstance(value, dict):
            code = value.get("code")
            if isinstance(code, str) and code and "caption" in value and code not in found:
                found[code] = value
            for nested in value.values():
                self._collect_post_nodes(nested, found)
        elif isinstance(value, list):
            for item in value:
                self._collect_post_nodes(item, found)

    def _merge_nodes(self, *node_lists: list[dict]) -> list[dict]:
        """Combine post-node lists, deduped by `code`, preserving first-seen order."""
        merged: dict[str, dict] = {}
        for nodes in node_lists:
            for node in nodes:
                code = node.get("code")
                if isinstance(code, str) and code and code not in merged:
                    merged[code] = node
        return list(merged.values())

    def _fetch_html(self, url: str) -> tuple[str, str]:
        try:
            with httpx.Client(
                follow_redirects=True,
                timeout=10,
                headers={
                    "accept": "text/html,application/xhtml+xml",
                    "user-agent": (
                        "Mozilla/5.0 (compatible; TasteMapBot/0.1; "
                        "+https://github.com/jellyfish0316/TasteMap)"
                    ),
                },
            ) as client:
                response = client.get(url)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ParseError(f"Threads returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ParseError(f"Could not fetch Threads URL: {exc}") from exc
        return response.text, str(response.url)

    def _parse_post(self, url: str, final_url: str, html: str) -> SourceContent:
        soup = BeautifulSoup(html, "html.parser")
        canonical_url = self._canonical_url(soup) or final_url or url
        author = self._author_from_url(canonical_url) or self._author_from_url(url)
        title = self._meta_content(soup, "og:title") or self._meta_content(soup, "twitter:title")
        description = self._meta_content(soup, "og:description") or self._meta_content(
            soup, "twitter:description"
        )

        # Anchor on THIS post's embedded JSON node (code == the URL's post id). The
        # page also embeds other posts (the author's, recommended, replies), so a
        # whole-page text scan can pick the wrong post — only fall back to that
        # heuristic when we can't find the exact node.
        post_id = self._post_id_from_url(canonical_url) or self._post_id_from_url(url)
        node = self._find_post_node(soup, post_id) if post_id else None
        if node is not None:
            text = self._text_from_node(node) or self._best_text(soup, description)
            image_urls = self._images_from_node(node)
            author = self._username_from_node(node) or author
        else:
            text = self._best_text(soup, description)
            image_urls = self._image_urls(soup)

        return SourceContent(
            platform=self.platform,
            source_url=canonical_url,
            source_type="post",
            author=author,
            title=title,
            text=text,
            image_urls=image_urls,
            suggested_collection_name=(
                f"@{author} Threads food finds" if author else "Threads food finds"
            ),
            raw={
                "original_url": url,
                "final_url": final_url,
                "post_id": post_id,
            },
        )

    def _find_post_node(self, soup: BeautifulSoup, post_id: str) -> dict | None:
        """Return the embedded media object whose `code` matches this post's id.

        Threads server-renders many posts into `application/json` scripts; we want
        the one node that actually IS this post. A real media node carries a
        `caption` key (unlike lightweight references that only echo the code).
        """
        found: dict | None = None

        def walk(value: object) -> None:
            nonlocal found
            if found is not None:
                return
            if isinstance(value, dict):
                if value.get("code") == post_id and "caption" in value:
                    found = value
                    return
                for nested in value.values():
                    walk(nested)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        for script in soup.find_all("script", type="application/json"):
            raw = script.string
            if not raw or post_id not in raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            walk(data)
            if found is not None:
                break
        return found

    def _text_from_node(self, node: dict) -> str:
        caption = node.get("caption")
        if isinstance(caption, dict):
            text = caption.get("text")
        elif isinstance(caption, str):
            text = caption
        else:
            text = None
        return text.strip() if isinstance(text, str) else ""

    def _username_from_node(self, node: dict) -> str | None:
        user = node.get("user")
        username = user.get("username") if isinstance(user, dict) else None
        return username if isinstance(username, str) and username else None

    def _images_from_node(self, node: dict) -> list[str]:
        """Real post photos from the matched node (carousel-aware), not the avatar."""

        def best_url(image_versions2: object) -> str | None:
            candidates = (
                image_versions2.get("candidates") if isinstance(image_versions2, dict) else None
            )
            if isinstance(candidates, list) and candidates:
                url = candidates[0].get("url") if isinstance(candidates[0], dict) else None
                return url if isinstance(url, str) else None
            return None

        urls: list[str] = []
        carousel = node.get("carousel_media")
        media_items = carousel if isinstance(carousel, list) and carousel else [node]
        for media in media_items:
            if not isinstance(media, dict):
                continue
            url = best_url(media.get("image_versions2"))
            if url and url not in urls:
                urls.append(url)
        return urls

    def _best_text(self, soup: BeautifulSoup, description: str | None) -> str:
        candidates = [description or ""]
        candidates.extend(self._texts_from_json_scripts(soup))
        candidates.extend(self._article_texts(soup))

        cleaned: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            text = self._clean_text(candidate)
            if not text or text in seen:
                continue
            seen.add(text)
            cleaned.append(text)

        foodish = [text for text in cleaned if FOOD_HINT_RE.search(text)]
        if foodish:
            return max(foodish, key=len)
        return max(cleaned, key=len, default="")

    def _texts_from_json_scripts(self, soup: BeautifulSoup) -> list[str]:
        texts: list[str] = []
        for script in soup.find_all("script", type="application/json"):
            raw = script.string
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            texts.extend(self._walk_text_values(data))
        return texts

    def _walk_text_values(self, value: object) -> Iterable[str]:
        if isinstance(value, dict):
            for key, nested in value.items():
                if key in {
                    "text",
                    "caption",
                    "description",
                    "accessibility_caption",
                } and isinstance(nested, str):
                    yield nested
                else:
                    yield from self._walk_text_values(nested)
        elif isinstance(value, list):
            for item in value:
                yield from self._walk_text_values(item)

    def _article_texts(self, soup: BeautifulSoup) -> list[str]:
        selectors = ["article", "[role='article']", "main"]
        texts: list[str] = []
        for selector in selectors:
            for element in soup.select(selector):
                texts.append(element.get_text(" ", strip=True))
        return texts

    def _image_urls(self, soup: BeautifulSoup) -> list[str]:
        urls: list[str] = []
        for prop in ("og:image", "twitter:image"):
            image = self._meta_content(soup, prop)
            if image and image not in urls:
                urls.append(image)
        return urls

    def _meta_content(self, soup: BeautifulSoup, name: str) -> str | None:
        tag = soup.find("meta", property=name) or soup.find("meta", attrs={"name": name})
        content = tag.get("content") if tag else None
        return self._clean_text(content) if isinstance(content, str) else None

    def _canonical_url(self, soup: BeautifulSoup) -> str | None:
        tag = soup.find("link", rel="canonical")
        href = tag.get("href") if tag else None
        return href if isinstance(href, str) and href else None

    def _author_from_url(self, url: str) -> str | None:
        match = POST_RE.search(url) or PROFILE_RE.search(url)
        if not match:
            return None
        return match.group("author")

    def _post_id_from_url(self, url: str) -> str | None:
        match = POST_RE.search(url)
        return match.group("post_id") if match else None

    def _clean_text(self, text: str | None) -> str:
        if not text:
            return ""
        text = re.sub(r"\s+", " ", text).strip()
        return text.removeprefix("Threads").strip()
