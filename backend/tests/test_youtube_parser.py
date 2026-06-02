import pytest

from app.core.errors import ParseError
from app.integrations.base import SourceContent
from app.integrations.youtube_parser import VideoMetadata, VideoRef, YouTubeParser


def test_youtube_detects_video_and_channel_urls() -> None:
    parser = YouTubeParser()

    assert parser.detect_source_type("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "video"
    assert parser.detect_source_type("https://youtu.be/dQw4w9WgXcQ") == "video"
    assert parser.detect_source_type("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "video"
    assert parser.detect_source_type("https://www.youtube.com/@foodvlogger") == "channel"
    assert (
        parser.detect_source_type("https://www.youtube.com/channel/UC12345678901234567890")
        == "channel"
    )


@pytest.mark.parametrize(
    ("url", "video_id"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?si=abc&v=dQw4w9WgXcQ&t=10s", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_youtube_video_id_from_common_url_shapes(url: str, video_id: str) -> None:
    assert YouTubeParser()._video_id_from_url(url) == video_id


@pytest.mark.parametrize(
    ("url", "seconds"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=477s", 477),
        ("https://youtu.be/dQw4w9WgXcQ?t=13m11s", 791),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ?start=90", 90),
    ],
)
def test_youtube_start_seconds_from_url(url: str, seconds: int) -> None:
    assert YouTubeParser()._start_seconds_from_url(url) == seconds


def test_youtube_chapters_from_description() -> None:
    parser = YouTubeParser()

    chapters = parser._chapters_from_description(
        """
        00:00 intro
        02:13 文章牛肉湯
        1:05:40 阿堂鹹粥
        """
    )

    assert chapters == [
        {"seconds": 0, "title": "intro"},
        {"seconds": 133, "title": "文章牛肉湯"},
        {"seconds": 3940, "title": "阿堂鹹粥"},
    ]


def test_youtube_segments_from_transcript_include_deep_links() -> None:
    parser = YouTubeParser()

    segments = parser._segments_from_transcript(
        "dQw4w9WgXcQ",
        [
            {"start": 0, "text": "今天介紹台南美食"},
            {"start": 40, "text": "第一家是文章牛肉湯"},
            {"start": 95, "text": "第二家是阿堂鹹粥"},
        ],
        window_seconds=90,
    )

    assert len(segments) == 2
    assert segments[0].timestamp_seconds == 0
    assert segments[0].source_url == "https://youtu.be/dQw4w9WgXcQ?t=0"
    assert "文章牛肉湯" in segments[0].text
    assert segments[1].timestamp_seconds == 95
    assert segments[1].source_url == "https://youtu.be/dQw4w9WgXcQ?t=95"


def test_youtube_fetch_video_builds_source_content(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(
            video_id=video_id,
            title="台南必吃 10 家美食",
            description="02:13 文章牛肉湯",
            author="Food Channel",
            channel_id="UC123",
            thumbnail_url="https://img.youtube.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        ),
    )
    monkeypatch.setattr(
        parser,
        "_fetch_transcript",
        lambda video_id: [
            {"start": 133, "text": "文章牛肉湯的湯頭很清甜"},
            {"start": 180, "text": "牛肉很新鮮"},
        ],
    )
    monkeypatch.setattr(parser, "_fetch_frame_ocr", lambda video_id: [])
    monkeypatch.setattr(parser, "_fetch_audio_asr", lambda video_id, **kwargs: [])
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.platform == "youtube"
    assert content.source_type == "video"
    assert content.source_url == "https://youtu.be/dQw4w9WgXcQ"
    assert content.author == "Food Channel"
    assert content.title == "台南必吃 10 家美食"
    assert content.suggested_collection_name == "台南必吃 10 家美食"
    assert content.image_urls == ["https://img.youtube.com/vi/dQw4w9WgXcQ/hqdefault.jpg"]
    assert content.raw["video_id"] == "dQw4w9WgXcQ"
    assert content.segments[0].timestamp_seconds == 133
    assert content.segments[0].source_url == "https://youtu.be/dQw4w9WgXcQ?t=133"
    assert "文章牛肉湯" in content.text


def test_youtube_fetch_video_uses_frame_ocr_when_transcript_is_missing(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(
            video_id=video_id,
            title="台南國華街美食",
            description="",
            author="Food Channel",
        ),
    )
    monkeypatch.setattr(parser, "_fetch_transcript", lambda video_id: [])
    monkeypatch.setattr(parser, "_fetch_audio_asr", lambda video_id, **kwargs: [])
    monkeypatch.setattr(
        parser,
        "_fetch_frame_ocr",
        lambda video_id: [
            {"start": 16, "text": "阿堂鹹粥\n虱目魚粥 $120"},
            {"start": 40, "text": "文章牛肉湯\n台南市中西區"},
        ],
    )
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.raw["transcript_segments"] == 0
    assert content.raw["asr_segments"] == 0
    assert content.raw["frame_ocr_segments"] == 2
    assert content.segments[0].timestamp_seconds == 16
    assert content.segments[0].source_url == "https://youtu.be/dQw4w9WgXcQ?t=16"
    assert "Local food clues:" in content.text
    assert "Frame OCR:" in content.text
    assert "阿堂鹹粥" in content.text
    assert "文章牛肉湯" in content.text


def test_youtube_fetch_video_uses_asr_before_frame_ocr_when_transcript_is_missing(
    monkeypatch,
) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(video_id=video_id, title="Food video"),
    )
    monkeypatch.setattr(parser, "_fetch_transcript", lambda video_id: [])
    monkeypatch.setattr(
        parser,
        "_fetch_audio_asr",
        lambda video_id, **kwargs: [{"start": 12, "duration": 4.0, "text": "今天吃牛肉湯"}],
    )

    def fail_ocr(video_id: str):
        raise AssertionError("Frame OCR should not run when ASR produces a transcript")

    monkeypatch.setattr(parser, "_fetch_frame_ocr", fail_ocr)
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.raw["transcript_segments"] == 0
    assert content.raw["asr_segments"] == 1
    assert content.raw["frame_ocr_segments"] == 0
    assert content.segments[0].timestamp_seconds == 12
    assert "今天吃牛肉湯" in content.text


def test_youtube_channel_video_skips_asr_by_default(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        "app.integrations.youtube_parser.settings.youtube_asr_channel_enabled", False
    )
    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(video_id=video_id, title="Food video"),
    )
    monkeypatch.setattr(parser, "_fetch_transcript", lambda video_id: [])

    def fail_asr(video_id: str, **kwargs):
        raise AssertionError("Channel fan-out should not ASR every video by default")

    monkeypatch.setattr(parser, "_fetch_audio_asr", fail_asr)
    monkeypatch.setattr(
        parser,
        "_fetch_frame_ocr",
        lambda video_id: [{"start": 20, "duration": 8.0, "text": "豆花 70 元"}],
    )
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser._fetch_video_content(
        VideoRef(video_id="dQw4w9WgXcQ", url="https://youtu.be/dQw4w9WgXcQ"),
        original_channel_url="https://www.youtube.com/@foodvlogger",
    )

    assert content.raw["asr_segments"] == 0
    assert content.raw["frame_ocr_segments"] == 1


def test_youtube_fetch_video_falls_back_to_frame_ocr_when_asr_fails(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(video_id=video_id, title="Food video"),
    )
    monkeypatch.setattr(parser, "_fetch_transcript", lambda video_id: [])
    monkeypatch.setattr(parser, "_fetch_audio_asr", lambda video_id, **kwargs: [])
    monkeypatch.setattr(
        parser,
        "_fetch_frame_ocr",
        lambda video_id: [{"start": 20, "duration": 8.0, "text": "豆花 70 元"}],
    )
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.raw["asr_segments"] == 0
    assert content.raw["frame_ocr_segments"] == 1
    assert "豆花 70 元" in content.text


def test_youtube_fetch_video_skips_frame_ocr_when_transcript_exists(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(video_id=video_id, title="Food video"),
    )
    monkeypatch.setattr(
        parser,
        "_fetch_transcript",
        lambda video_id: [{"start": 0, "text": "公開字幕"}],
    )

    def fail_ocr(video_id: str):
        raise AssertionError("Frame OCR should not run when transcript exists")

    monkeypatch.setattr(parser, "_fetch_frame_ocr", fail_ocr)
    monkeypatch.setattr(parser, "_fetch_audio_asr", lambda video_id, **kwargs: [])
    monkeypatch.setattr(parser, "_fetch_top_comments", lambda video_id: [])

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.raw["frame_ocr_segments"] == 0
    assert "公開字幕" in content.text


def test_youtube_fetch_video_includes_top_comments(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(
        parser,
        "_fetch_video_metadata",
        lambda video_id: VideoMetadata(
            video_id=video_id,
            title="台南必比登",
            description="00:30 第一站",
            author="Food Channel",
        ),
    )
    monkeypatch.setattr(parser, "_fetch_transcript", lambda video_id: [])
    monkeypatch.setattr(parser, "_fetch_audio_asr", lambda video_id, **kwargs: [])
    monkeypatch.setattr(parser, "_fetch_frame_ocr", lambda video_id: [])
    monkeypatch.setattr(
        parser,
        "_fetch_top_comments",
        lambda video_id: [
            "店家清單：阿堂鹹粥、文章牛肉湯",
            "Google Maps 連結在留言置頂",
        ],
    )

    content = parser.fetch("https://youtu.be/dQw4w9WgXcQ")[0]

    assert content.raw["top_comments_count"] == 2
    assert "Top comments:" in content.text
    assert "阿堂鹹粥" in content.text
    assert "Google Maps" in content.text


def test_youtube_top_comments_from_api(monkeypatch) -> None:
    parser = YouTubeParser()
    monkeypatch.setattr("app.integrations.youtube_parser.settings.youtube_api_key", "fake-key")
    monkeypatch.setattr(
        parser,
        "_get_json",
        lambda url, *, params, failure_message: {
            "items": [
                {
                    "snippet": {
                        "topLevelComment": {"snippet": {"textOriginal": "置頂：店家是文章牛肉湯"}}
                    }
                },
                {"snippet": {"topLevelComment": {"snippet": {"textOriginal": "推薦牛肉湯和鹹粥"}}}},
            ]
        },
    )

    comments = parser._fetch_top_comments("dQw4w9WgXcQ")

    assert comments == ["置頂：店家是文章牛肉湯", "推薦牛肉湯和鹹粥"]


def test_youtube_metadata_prefers_player_response_author(monkeypatch) -> None:
    parser = YouTubeParser()
    html = """
    <html>
      <head><meta name="author" content="@wrong-handle"></head>
      <script>
        var ytInitialPlayerResponse = {
          "videoDetails": {
            "title": "台南美食",
            "author": "吃貨豪豪HowHowEat",
            "channelId": "UCa2YiSXNTkmOA-QTKdzzbSQ",
            "shortDescription": "台南國華街美食"
          }
        };
      </script>
    </html>
    """
    monkeypatch.setattr(parser, "_fetch_text", lambda url: (html, url))

    metadata = parser._fetch_video_metadata_from_page("64yERMEmE_A")

    assert metadata.title == "台南美食"
    assert metadata.author == "吃貨豪豪HowHowEat"
    assert metadata.channel_id == "UCa2YiSXNTkmOA-QTKdzzbSQ"
    assert metadata.description == "台南國華街美食"


def test_youtube_channel_import_fans_out_food_videos(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(parser, "_resolve_channel_id", lambda url: "UC12345678901234567890")
    monkeypatch.setattr(
        parser,
        "_list_channel_videos",
        lambda channel_id: [
            VideoRef(video_id="aaaaaaaaaaa", url="https://www.youtube.com/watch?v=aaaaaaaaaaa"),
            VideoRef(video_id="bbbbbbbbbbb", url="https://www.youtube.com/watch?v=bbbbbbbbbbb"),
        ],
    )

    def fake_fetch(
        ref: VideoRef, *, source_type: str = "video", original_channel_url: str | None = None
    ):
        if ref.video_id == "aaaaaaaaaaa":
            return _content_for_test(ref, "台南必吃美食", "文章牛肉湯")
        return _content_for_test(ref, "我的相機開箱", "camera review")

    monkeypatch.setattr(parser, "_fetch_video_content", fake_fetch)

    units = parser.fetch("https://www.youtube.com/@foodvlogger")

    assert len(units) == 1
    assert units[0].title == "台南必吃美食"
    assert units[0].source_url == "https://www.youtube.com/watch?v=aaaaaaaaaaa"


def test_youtube_channel_import_skips_failed_videos(monkeypatch) -> None:
    parser = YouTubeParser()

    monkeypatch.setattr(parser, "_resolve_channel_id", lambda url: "UC12345678901234567890")
    monkeypatch.setattr(
        parser,
        "_list_channel_videos",
        lambda channel_id: [
            VideoRef(video_id="aaaaaaaaaaa", url="https://www.youtube.com/watch?v=aaaaaaaaaaa"),
            VideoRef(video_id="bbbbbbbbbbb", url="https://www.youtube.com/watch?v=bbbbbbbbbbb"),
        ],
    )

    def fake_fetch(
        ref: VideoRef, *, source_type: str = "video", original_channel_url: str | None = None
    ):
        if ref.video_id == "aaaaaaaaaaa":
            raise ParseError("captions disabled")
        return _content_for_test(ref, "東京咖啡廳 Vlog", "咖啡和甜點")

    monkeypatch.setattr(parser, "_fetch_video_content", fake_fetch)

    units = parser.fetch("https://www.youtube.com/@foodvlogger")

    assert len(units) == 1
    assert units[0].title == "東京咖啡廳 Vlog"


def test_youtube_rss_video_listing(monkeypatch) -> None:
    parser = YouTubeParser()
    rss = """
    <feed xmlns="http://www.w3.org/2005/Atom"
          xmlns:yt="http://www.youtube.com/xml/schemas/2015">
      <entry>
        <yt:videoId>dQw4w9WgXcQ</yt:videoId>
        <link rel="alternate" href="https://www.youtube.com/watch?v=dQw4w9WgXcQ" />
      </entry>
    </feed>
    """
    monkeypatch.setattr(parser, "_fetch_text", lambda url: (rss, url))

    refs = parser._list_channel_videos_from_rss("UC12345678901234567890")

    assert refs == [
        VideoRef(video_id="dQw4w9WgXcQ", url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    ]


def _content_for_test(ref: VideoRef, title: str, text: str) -> SourceContent:
    return SourceContent(
        platform="youtube",
        source_url=ref.url,
        source_type="video",
        author="Food Channel",
        title=title,
        text=text,
        suggested_collection_name=title,
        raw={"video_id": ref.video_id},
    )
