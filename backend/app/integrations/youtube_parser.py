"""YouTube parser.

Supports video URLs and channel URLs. The parser fetches metadata, transcript
windows, and channel fan-out units; the shared LLM extractor turns that content
into canonical ExtractedPlace objects.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx

from app.core.config import settings
from app.core.errors import ParseError
from app.integrations.base import ContentSegment, SourceContent, SourceParser

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{20,}$")
FOOD_CLUE_RE = re.compile(
    r"[\u4e00-\u9fffA-Za-z0-9$／/().:\-+ ]{2,}"
    r"(?:[\u5143$]|\bNT\b|[\u98ef\u9eb5\u6e6f\u7ca5\u7fb9\u7cd5\u7c89]"
    r"|[\u8336\u51b0\u8089\u9b5a\u8766\u9910\u98df\u5e97\u5e02\u8def\u8857\u5df7\u865f])"
    r"[\u4e00-\u9fffA-Za-z0-9$／/().:\-+ ]{0,80}",
    re.IGNORECASE,
)
CHAPTER_RE = re.compile(r"(?m)^\s*(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})\s+[-–—:]?\s*(?P<title>.+)$")
FOOD_VIDEO_RE = re.compile(
    r"(food|restaurant|cafe|coffee|brunch|lunch|dinner|breakfast|bakery|"
    r"ramen|sushi|noodle|burger|pizza|dessert|eat|vlog|travel|"
    r"美食|餐廳|咖啡|拉麵|壽司|甜點|小吃|早餐|午餐|晚餐|宵夜|必吃|"
    r"吃|探店|食記|旅遊|旅行|牛肉湯|夜市|料理)",
    re.IGNORECASE,
)

YOUTUBE_WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
YOUTUBE_SHORT_URL = "https://youtu.be/{video_id}"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_RSS_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"

# Keep this assignment ASCII-safe; the earlier pattern may contain mojibake on Windows checkouts.
FOOD_VIDEO_RE = re.compile(
    r"(food|restaurant|cafe|coffee|brunch|lunch|dinner|breakfast|bakery|"
    r"ramen|sushi|noodle|burger|pizza|dessert|eat|vlog|travel|"
    r"\u7f8e\u98df|\u9910\u5ef3|\u5496\u5561|\u62c9\u9eb5|\u58fd\u53f8|"
    r"\u751c\u9ede|\u5c0f\u5403|\u65e9\u9910|\u5348\u9910|\u665a\u9910|"
    r"\u5bb5\u591c|\u5fc5\u5403|\u5403|\u63a2\u5e97|\u98df\u8a18|"
    r"\u65c5\u904a|\u65c5\u884c|\u725b\u8089\u6e6f|\u591c\u5e02|\u6599\u7406)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VideoRef:
    video_id: str
    url: str


@dataclass(frozen=True)
class VideoMetadata:
    video_id: str
    title: str | None = None
    description: str = ""
    author: str | None = None
    channel_id: str | None = None
    thumbnail_url: str | None = None
    published_at: str | None = None


class YouTubeParser(SourceParser):
    platform = "youtube"
    url_patterns = [
        r"youtube\.com/watch",
        r"youtu\.be/",
        r"youtube\.com/shorts/",
        r"youtube\.com/embed/",
        r"youtube\.com/live/",
        r"youtube\.com/(@|channel/|c/|user/)",
    ]
    extraction_guidance = (
        "Input is a spoken-video transcript, often with timestamps. For EACH "
        "restaurant, set timestamp_seconds to when it is first discussed and "
        "source_url to the deep link of that segment. Transcripts are messy/ASR - "
        "infer the real restaurant name. Capture the host's verdict in summary. "
        "If there is no transcript, rely on the video description, chapters, and "
        "top/pinned comments for restaurant names, addresses, Google Maps links, "
        "and recommended dishes. "
        "If the source is a channel import, treat each SourceContent as one video "
        "and do not mix restaurants across videos unless the same restaurant is "
        "explicitly mentioned in both."
    )

    @classmethod
    def detect_source_type(cls, url: str) -> str:
        if re.search(r"youtube\.com/(@|channel/|c/|user/)", url, re.IGNORECASE):
            return "channel"
        return "video"

    def fetch(self, url: str) -> list[SourceContent]:
        source_type = self.detect_source_type(url)
        if source_type == "channel":
            return self._fetch_channel(url)

        video_id = self._video_id_from_url(url)
        if not video_id:
            raise ParseError("Could not find a YouTube video id in this URL")
        return [self._fetch_video_content(VideoRef(video_id=video_id, url=url))]

    def _fetch_channel(self, url: str) -> list[SourceContent]:
        channel_id = self._channel_id_from_url(url) or self._resolve_channel_id(url)
        video_refs = self._list_channel_videos(channel_id)
        if not video_refs:
            raise ParseError("No recent public videos found on this YouTube channel")

        contents: list[SourceContent] = []
        for ref in video_refs[: settings.profile_max_posts]:
            try:
                content = self._fetch_video_content(
                    ref, source_type="video", original_channel_url=url
                )
            except ParseError:
                continue
            if self._looks_food_related(content):
                contents.append(content)

        if not contents:
            raise ParseError(
                "Found recent YouTube videos, but none looked food-related or had readable content"
            )
        return contents

    def _fetch_video_content(
        self,
        ref: VideoRef,
        *,
        source_type: str = "video",
        original_channel_url: str | None = None,
    ) -> SourceContent:
        metadata = self._fetch_video_metadata(ref.video_id)
        public_transcript = self._fetch_transcript(ref.video_id)
        should_try_asr = not public_transcript and (
            original_channel_url is None or settings.youtube_asr_channel_enabled
        )
        asr_transcript = (
            self._fetch_audio_asr(ref.video_id, start_seconds=self._start_seconds_from_url(ref.url))
            if should_try_asr
            else []
        )
        transcript = public_transcript or asr_transcript
        frame_ocr = [] if transcript else self._fetch_frame_ocr(ref.video_id)
        top_comments = self._fetch_top_comments(ref.video_id)
        chapters = self._chapters_from_description(metadata.description)
        segments = self._segments_from_transcript(ref.video_id, transcript or frame_ocr)
        if not segments:
            segments = self._segments_from_chapters(ref.video_id, chapters)

        text = self._build_text(metadata, chapters, transcript, top_comments, frame_ocr)
        if not text.strip() and not segments:
            raise ParseError(
                "Could not find YouTube metadata, description, chapters, or transcript"
            )

        image_urls = [metadata.thumbnail_url] if metadata.thumbnail_url else []
        return SourceContent(
            platform=self.platform,
            source_url=ref.url,
            source_type=source_type,
            author=metadata.author,
            title=metadata.title,
            text=text,
            segments=segments,
            image_urls=image_urls,
            suggested_collection_name=metadata.title or "YouTube food map",
            raw={
                "video_id": ref.video_id,
                "channel_id": metadata.channel_id,
                "published_at": metadata.published_at,
                "original_channel_url": original_channel_url,
                "chapters": chapters,
                "transcript_segments": len(public_transcript),
                "asr_segments": len(asr_transcript),
                "frame_ocr_segments": len(frame_ocr),
                "top_comments_count": len(top_comments),
            },
        )

    def _fetch_video_metadata(self, video_id: str) -> VideoMetadata:
        if settings.youtube_api_key:
            return self._fetch_video_metadata_from_api(video_id)
        return self._fetch_video_metadata_from_page(video_id)

    def _fetch_video_metadata_from_api(self, video_id: str) -> VideoMetadata:
        data = self._get_json(
            f"{YOUTUBE_API_BASE}/videos",
            params={
                "part": "snippet",
                "id": video_id,
                "key": settings.youtube_api_key,
                "maxResults": "1",
            },
            failure_message="Could not fetch YouTube video metadata",
        )
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            raise ParseError("YouTube video was not found or is not public")

        snippet = items[0].get("snippet") if isinstance(items[0], dict) else {}
        thumbnails = snippet.get("thumbnails") if isinstance(snippet, dict) else {}
        thumbnail = self._best_thumbnail(thumbnails)
        return VideoMetadata(
            video_id=video_id,
            title=self._clean(snippet.get("title")),
            description=self._clean(snippet.get("description")),
            author=self._clean(snippet.get("channelTitle")),
            channel_id=self._clean(snippet.get("channelId")),
            thumbnail_url=thumbnail,
            published_at=self._clean(snippet.get("publishedAt")),
        )

    def _fetch_video_metadata_from_page(self, video_id: str) -> VideoMetadata:
        url = YOUTUBE_WATCH_URL.format(video_id=quote(video_id))
        try:
            html, _ = self._fetch_text(url)
        except ParseError:
            return self._fetch_video_metadata_from_oembed(video_id)

        player_details = self._player_video_details(html)
        title = (
            self._clean(player_details.get("title"))
            or self._json_ld_value(html, "name")
            or self._meta_content(html, "og:title")
            or self._meta_content(html, "twitter:title")
        )
        description = (
            self._clean(player_details.get("shortDescription"))
            or self._json_ld_value(html, "description")
            or self._meta_content(html, "og:description")
            or self._meta_content(html, "description")
        )
        author = (
            self._clean(player_details.get("author"))
            or self._json_ld_author(html)
            or self._meta_content(html, "author")
        )
        channel_id = (
            self._clean(player_details.get("channelId"))
            or self._search_json_string(html, "channelId")
            or self._search_json_string(html, "externalId")
        )
        thumbnail = self._meta_content(html, "og:image") or self._meta_content(
            html, "twitter:image"
        )
        if (
            not title
            or not author
            or self._looks_like_bad_youtube_title(title)
            or self._looks_like_bad_youtube_author(author)
        ):
            fallback = self._fetch_video_metadata_from_oembed(video_id)
            title = fallback.title or title
            author = fallback.author or author
            thumbnail = thumbnail or fallback.thumbnail_url

        return VideoMetadata(
            video_id=video_id,
            title=self._clean(title),
            description=self._clean(description),
            author=self._clean(author),
            channel_id=self._clean(channel_id),
            thumbnail_url=self._clean(thumbnail),
            published_at=None,
        )

    def _fetch_video_metadata_from_oembed(self, video_id: str) -> VideoMetadata:
        data = self._get_json(
            "https://www.youtube.com/oembed",
            params={
                "url": YOUTUBE_WATCH_URL.format(video_id=video_id),
                "format": "json",
            },
            failure_message="Could not fetch YouTube oEmbed metadata",
        )
        return VideoMetadata(
            video_id=video_id,
            title=self._clean(data.get("title")),
            description="",
            author=self._clean(data.get("author_name")),
            thumbnail_url=self._clean(data.get("thumbnail_url")),
        )

    def _fetch_transcript(self, video_id: str) -> list[dict[str, Any]]:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
        except ImportError as exc:
            raise ParseError("youtube-transcript-api is not installed") from exc

        languages = ["zh-Hant", "zh-Hans", "zh-TW", "zh", "en"]
        try:
            api = YouTubeTranscriptApi()
            if hasattr(api, "fetch"):
                fetched = api.fetch(video_id, languages=languages)
                return [
                    {
                        "text": self._clean(getattr(item, "text", "")),
                        "start": int(float(getattr(item, "start", 0))),
                        "duration": float(getattr(item, "duration", 0) or 0),
                    }
                    for item in fetched
                    if self._clean(getattr(item, "text", ""))
                ]
            raw = YouTubeTranscriptApi.get_transcript(video_id, languages=languages)
            return [
                {
                    "text": self._clean(item.get("text")),
                    "start": int(float(item.get("start", 0))),
                    "duration": float(item.get("duration", 0) or 0),
                }
                for item in raw
                if self._clean(item.get("text"))
            ]
        except Exception:
            # Many videos disable captions. Description/chapters can still be useful.
            return []

    def _fetch_frame_ocr(self, video_id: str) -> list[dict[str, Any]]:
        try:
            from app.integrations.youtube_frame_ocr import extract_frame_ocr

            return extract_frame_ocr(video_id)
        except ParseError:
            raise
        except Exception as exc:
            raise ParseError(f"YouTube frame OCR failed: {exc}") from exc

    def _fetch_audio_asr(
        self,
        video_id: str,
        *,
        start_seconds: int | None = None,
    ) -> list[dict[str, Any]]:
        try:
            from app.integrations.youtube_audio_asr import transcribe_youtube_audio

            return transcribe_youtube_audio(video_id, start_seconds=start_seconds)
        except ParseError:
            return []
        except Exception as exc:
            raise ParseError(f"YouTube audio ASR failed: {exc}") from exc

    def _fetch_top_comments(self, video_id: str) -> list[str]:
        if not settings.youtube_api_key:
            return []
        data = self._get_json(
            f"{YOUTUBE_API_BASE}/commentThreads",
            params={
                "part": "snippet",
                "videoId": video_id,
                "order": "relevance",
                "maxResults": "5",
                "textFormat": "plainText",
                "key": settings.youtube_api_key,
            },
            failure_message="Could not fetch YouTube top comments",
        )
        comments: list[str] = []
        for item in data.get("items", []):
            snippet = item.get("snippet") if isinstance(item, dict) else None
            top_comment = snippet.get("topLevelComment") if isinstance(snippet, dict) else None
            comment_snippet = top_comment.get("snippet") if isinstance(top_comment, dict) else None
            text = (
                comment_snippet.get("textOriginal") if isinstance(comment_snippet, dict) else None
            )
            cleaned = self._clean(text)
            if cleaned:
                comments.append(cleaned)
        return comments

    def _list_channel_videos(self, channel_id: str) -> list[VideoRef]:
        if settings.youtube_api_key:
            return self._list_channel_videos_from_api(channel_id)
        return self._list_channel_videos_from_rss(channel_id)

    def _list_channel_videos_from_api(self, channel_id: str) -> list[VideoRef]:
        data = self._get_json(
            f"{YOUTUBE_API_BASE}/search",
            params={
                "part": "snippet",
                "channelId": channel_id,
                "type": "video",
                "order": "date",
                "maxResults": str(settings.profile_max_posts),
                "key": settings.youtube_api_key,
            },
            failure_message="Could not fetch YouTube channel videos",
        )
        refs: list[VideoRef] = []
        for item in data.get("items", []):
            if not isinstance(item, dict):
                continue
            id_info = item.get("id")
            video_id = id_info.get("videoId") if isinstance(id_info, dict) else None
            if isinstance(video_id, str) and VIDEO_ID_RE.match(video_id):
                refs.append(
                    VideoRef(
                        video_id=video_id,
                        url=YOUTUBE_WATCH_URL.format(video_id=video_id),
                    )
                )
        return refs

    def _list_channel_videos_from_rss(self, channel_id: str) -> list[VideoRef]:
        xml, _ = self._fetch_text(YOUTUBE_RSS_URL.format(channel_id=quote(channel_id)))
        try:
            root = ET.fromstring(xml)
        except ET.ParseError as exc:
            raise ParseError("YouTube channel RSS feed was not valid XML") from exc

        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
        }
        refs: list[VideoRef] = []
        for entry in root.findall("atom:entry", ns):
            video_id = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
            if not VIDEO_ID_RE.match(video_id):
                continue
            link = entry.find("atom:link[@rel='alternate']", ns)
            href = link.get("href") if link is not None else None
            refs.append(
                VideoRef(
                    video_id=video_id,
                    url=href or YOUTUBE_WATCH_URL.format(video_id=video_id),
                )
            )
            if len(refs) >= settings.profile_max_posts:
                break
        return refs

    def _resolve_channel_id(self, url: str) -> str:
        if settings.youtube_api_key:
            identifier = self._channel_identifier_from_url(url)
            if identifier:
                channel_id = self._resolve_channel_id_from_api(identifier)
                if channel_id:
                    return channel_id

        html, final_url = self._fetch_text(url)
        channel_id = (
            self._search_json_string(html, "channelId")
            or self._search_json_string(html, "externalId")
            or self._channel_id_from_url(final_url)
        )
        if not channel_id:
            raise ParseError(
                "Could not resolve this YouTube channel. Try a /channel/UC... URL "
                "or set YOUTUBE_API_KEY for handle/custom channel lookup."
            )
        return channel_id

    def _resolve_channel_id_from_api(self, identifier: str) -> str | None:
        if identifier.startswith("@"):
            data = self._get_json(
                f"{YOUTUBE_API_BASE}/channels",
                params={
                    "part": "id",
                    "forHandle": identifier.removeprefix("@"),
                    "key": settings.youtube_api_key,
                },
                failure_message="Could not resolve YouTube handle",
            )
            items = data.get("items") if isinstance(data, dict) else None
            if isinstance(items, list) and items:
                channel_id = items[0].get("id")
                return channel_id if isinstance(channel_id, str) else None

        data = self._get_json(
            f"{YOUTUBE_API_BASE}/search",
            params={
                "part": "snippet",
                "q": identifier.removeprefix("@"),
                "type": "channel",
                "maxResults": "1",
                "key": settings.youtube_api_key,
            },
            failure_message="Could not search YouTube channel",
        )
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return None
        id_info = items[0].get("id") if isinstance(items[0], dict) else None
        channel_id = id_info.get("channelId") if isinstance(id_info, dict) else None
        return channel_id if isinstance(channel_id, str) else None

    def _segments_from_transcript(
        self,
        video_id: str,
        transcript: list[dict[str, Any]],
        *,
        window_seconds: int = 90,
        max_chars: int = 1200,
    ) -> list[ContentSegment]:
        if not transcript:
            return []

        segments: list[ContentSegment] = []
        current_start: int | None = None
        current_lines: list[str] = []
        for item in transcript:
            start = int(float(item.get("start", 0)))
            text = self._clean(item.get("text"))
            if not text:
                continue
            should_flush = current_start is not None and (
                start - current_start >= window_seconds
                or len("\n".join(current_lines)) >= max_chars
            )
            if should_flush:
                segments.append(self._make_segment(video_id, current_start or 0, current_lines))
                current_start = start
                current_lines = []
            if current_start is None:
                current_start = start
            current_lines.append(f"[{self._format_timestamp(start)}] {text}")

        if current_lines:
            segments.append(self._make_segment(video_id, current_start or 0, current_lines))
        return segments

    def _segments_from_chapters(
        self, video_id: str, chapters: list[dict[str, Any]]
    ) -> list[ContentSegment]:
        return [
            ContentSegment(
                text=f"[{self._format_timestamp(chapter['seconds'])}] {chapter['title']}",
                timestamp_seconds=chapter["seconds"],
                source_url=self._deep_link(video_id, chapter["seconds"]),
            )
            for chapter in chapters
        ]

    def _make_segment(self, video_id: str, start: int, lines: list[str]) -> ContentSegment:
        return ContentSegment(
            text="\n".join(lines),
            timestamp_seconds=start,
            source_url=self._deep_link(video_id, start),
        )

    def _build_text(
        self,
        metadata: VideoMetadata,
        chapters: list[dict[str, Any]],
        transcript: list[dict[str, Any]],
        top_comments: list[str] | None = None,
        frame_ocr: list[dict[str, Any]] | None = None,
    ) -> str:
        parts: list[str] = []
        if metadata.title:
            parts.append(f"Title: {metadata.title}")
        if metadata.author:
            parts.append(f"Channel: {metadata.author}")
        if metadata.description:
            parts.append(f"Description:\n{metadata.description}")
        if chapters:
            chapter_text = "\n".join(
                f"[{self._format_timestamp(chapter['seconds'])}] {chapter['title']}"
                for chapter in chapters
            )
            parts.append(f"Chapters:\n{chapter_text}")
        if transcript:
            transcript_text = "\n".join(
                f"[{self._format_timestamp(int(item['start']))}] {item['text']}"
                for item in transcript
            )
            parts.append(f"Transcript:\n{transcript_text}")
        if frame_ocr:
            ocr_text = "\n".join(
                f"[{self._format_timestamp(int(item['start']))}] {item['text']}"
                for item in frame_ocr
            )
            food_clues = self._food_clues_from_text(ocr_text)
            if food_clues:
                parts.append("Local food clues:\n" + "\n".join(f"- {clue}" for clue in food_clues))
            parts.append(f"Frame OCR:\n{ocr_text}")
        if top_comments:
            comments_text = "\n\n".join(f"- {comment}" for comment in top_comments)
            parts.append(f"Top comments:\n{comments_text}")
        return "\n\n".join(parts)

    def _chapters_from_description(self, description: str) -> list[dict[str, Any]]:
        chapters: list[dict[str, Any]] = []
        for match in CHAPTER_RE.finditer(description or ""):
            seconds = self._timestamp_to_seconds(match.group("ts"))
            title = self._clean(match.group("title"))
            if title:
                chapters.append({"seconds": seconds, "title": title})
        return chapters

    def _looks_like_bad_youtube_title(self, title: str | None) -> bool:
        cleaned = self._clean(title)
        return bool(cleaned and cleaned.startswith("@") and " " not in cleaned)

    def _looks_like_bad_youtube_author(self, author: str | None) -> bool:
        cleaned = self._clean(author)
        return bool(cleaned and cleaned.startswith("@"))

    def _food_clues_from_text(self, text: str, limit: int = 24) -> list[str]:
        clues: list[str] = []
        seen: set[str] = set()
        for line in text.splitlines():
            cleaned = self._clean(line)
            if not cleaned:
                continue
            matches = FOOD_CLUE_RE.findall(cleaned)
            candidates = matches if matches else [cleaned]
            for candidate in candidates:
                clue = self._clean(candidate).strip(" -:|")
                if len(clue) < 3 or self._food_clue_score(clue) < 4:
                    continue
                normalized = re.sub(r"\W+", "", clue.lower())
                if normalized in seen:
                    continue
                seen.add(normalized)
                clues.append(clue)
                if len(clues) >= limit:
                    return clues
        return clues

    def _food_clue_score(self, text: str) -> int:
        score = 0
        cjk_count = len(re.findall(r"[\u4e00-\u9fff]", text))
        if cjk_count >= 2:
            score += 2
        if re.search(r"(?:\d+\s*[\u5143$]|\bNT\s*\d+)", text, re.IGNORECASE):
            score += 3
        if re.search(r"[\u5e02\u7e23].*[\u8def\u8857\u5df7\u865f]", text):
            score += 4
        if re.search(
            r"[\u98ef\u9eb5\u6e6f\u7ca5\u7fb9\u7cd5\u7c89\u8336\u51b0\u8089\u9b5a\u8766]", text
        ):
            score += 3
        if re.search(r"[\u5e97\u9910\u98df\u9928\u5e02\u5834]", text):
            score += 2
        if cjk_count < 2 and not re.search(r"(?:\d+\s*[\u5143$]|\bNT\s*\d+)", text):
            score -= 4
        if sum(char.isascii() and char.isalpha() for char in text) > len(text) * 0.75:
            score -= 3
        return score

    def _looks_food_related(self, content: SourceContent) -> bool:
        haystack = " ".join(
            [
                content.title or "",
                content.text[:2000],
                " ".join(segment.text for segment in content.segments[:3]),
            ]
        )
        return bool(FOOD_VIDEO_RE.search(haystack))

    def _video_id_from_url(self, url: str) -> str | None:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path_parts = [part for part in parsed.path.split("/") if part]

        if host.endswith("youtu.be") and path_parts:
            candidate = path_parts[0]
            return candidate if VIDEO_ID_RE.match(candidate) else None

        query_video = parse_qs(parsed.query).get("v", [None])[0]
        if query_video and VIDEO_ID_RE.match(query_video):
            return query_video

        if path_parts and path_parts[0] in {"shorts", "embed", "live"} and len(path_parts) >= 2:
            candidate = path_parts[1]
            return candidate if VIDEO_ID_RE.match(candidate) else None

        return None

    def _start_seconds_from_url(self, url: str) -> int:
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        value = query.get("t", [None])[0] or query.get("start", [None])[0]
        if not value:
            return 0
        return self._duration_to_seconds(value)

    def _channel_id_from_url(self, url: str) -> str | None:
        parsed = urlparse(url)
        path_parts = [part for part in parsed.path.split("/") if part]
        if (
            len(path_parts) >= 2
            and path_parts[0] == "channel"
            and CHANNEL_ID_RE.match(path_parts[1])
        ):
            return path_parts[1]
        return None

    def _channel_identifier_from_url(self, url: str) -> str | None:
        parsed = urlparse(url)
        path_parts = [part for part in parsed.path.split("/") if part]
        if not path_parts:
            return None
        first = path_parts[0]
        if first.startswith("@"):
            return first
        if first in {"c", "user"} and len(path_parts) >= 2:
            return path_parts[1]
        if first == "channel" and len(path_parts) >= 2:
            return path_parts[1]
        return None

    def _get_json(
        self, url: str, *, params: dict[str, Any], failure_message: str
    ) -> dict[str, Any]:
        try:
            with httpx.Client(follow_redirects=True, timeout=12) as client:
                response = client.get(url, params=params, headers=self._headers())
                response.raise_for_status()
                data = response.json()
        except httpx.HTTPStatusError as exc:
            raise ParseError(f"{failure_message}: HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ParseError(f"{failure_message}: {exc}") from exc
        return data if isinstance(data, dict) else {}

    def _fetch_text(self, url: str) -> tuple[str, str]:
        try:
            with httpx.Client(follow_redirects=True, timeout=12, headers=self._headers()) as client:
                response = client.get(url)
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ParseError(f"YouTube returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise ParseError(f"Could not fetch YouTube URL: {exc}") from exc
        return response.text, str(response.url)

    def _headers(self) -> dict[str, str]:
        return {
            "accept": "text/html,application/xhtml+xml,application/xml,application/json",
            "user-agent": (
                "Mozilla/5.0 (compatible; TasteMapBot/0.1; "
                "+https://github.com/jellyfish0316/TasteMap)"
            ),
        }

    def _best_thumbnail(self, thumbnails: Any) -> str | None:
        if not isinstance(thumbnails, dict):
            return None
        for key in ("maxres", "standard", "high", "medium", "default"):
            item = thumbnails.get(key)
            url = item.get("url") if isinstance(item, dict) else None
            if isinstance(url, str) and url:
                return url
        return None

    def _player_video_details(self, html: str) -> dict[str, Any]:
        marker = "ytInitialPlayerResponse"
        start = html.find(marker)
        if start == -1:
            return {}
        brace = html.find("{", start)
        if brace == -1:
            return {}
        try:
            data, _ = json.JSONDecoder().raw_decode(html[brace:])
        except json.JSONDecodeError:
            return {}
        details = data.get("videoDetails") if isinstance(data, dict) else None
        return details if isinstance(details, dict) else {}

    def _meta_content(self, html: str, name: str) -> str | None:
        patterns = [
            rf'<meta\s+[^>]*(?:property|name)=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']+)["\']',
            rf'<meta\s+[^>]*content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{re.escape(name)}["\']',
        ]
        for pattern in patterns:
            match = re.search(pattern, html, re.IGNORECASE)
            if match:
                return self._clean(match.group(1))
        return None

    def _json_ld_value(self, html: str, key: str) -> str | None:
        match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]+)"', html)
        return self._clean(match.group(1)) if match else None

    def _json_ld_author(self, html: str) -> str | None:
        match = re.search(r'"author"\s*:\s*\{[^}]*"name"\s*:\s*"([^"]+)"', html)
        return self._clean(match.group(1)) if match else None

    def _search_json_string(self, html: str, key: str) -> str | None:
        match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]+)"', html)
        return self._clean(match.group(1)) if match else None

    def _timestamp_to_seconds(self, timestamp: str) -> int:
        parts = [int(part) for part in timestamp.split(":")]
        if len(parts) == 2:
            minutes, seconds = parts
            return minutes * 60 + seconds
        hours, minutes, seconds = parts
        return hours * 3600 + minutes * 60 + seconds

    def _duration_to_seconds(self, value: str) -> int:
        cleaned = value.strip().lower()
        if cleaned.isdigit():
            return int(cleaned)
        total = 0
        for amount, unit in re.findall(r"(\d+)\s*([hms])", cleaned):
            number = int(amount)
            if unit == "h":
                total += number * 3600
            elif unit == "m":
                total += number * 60
            else:
                total += number
        return total

    def _format_timestamp(self, seconds: int) -> str:
        hours, remainder = divmod(seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{secs:02d}"
        return f"{minutes}:{secs:02d}"

    def _deep_link(self, video_id: str, seconds: int) -> str:
        return f"{YOUTUBE_SHORT_URL.format(video_id=video_id)}?t={seconds}"

    def _clean(self, text: Any) -> str:
        if not isinstance(text, str):
            return ""
        return re.sub(r"\s+", " ", text).strip()
