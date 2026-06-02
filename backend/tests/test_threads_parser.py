import pytest

from app.core.errors import ParseError
from app.integrations.threads_parser import ThreadsParser


def test_threads_post_from_meta_tags() -> None:
    parser = ThreadsParser()
    html = """
    <html>
      <head>
        <meta property="og:title" content="Tester on Threads">
        <meta property="og:description" content="Loved this ramen shop for dinner.">
        <meta property="og:image" content="https://example.com/ramen.jpg">
        <link rel="canonical" href="https://www.threads.net/@tester/post/ABC123">
      </head>
    </html>
    """

    content = parser._parse_post(
        url="https://www.threads.net/@tester/post/ABC123",
        final_url="https://www.threads.net/@tester/post/ABC123",
        html=html,
    )

    assert content.platform == "threads"
    assert content.source_type == "post"
    assert content.source_url == "https://www.threads.net/@tester/post/ABC123"
    assert content.author == "tester"
    assert content.title == "Tester on Threads"
    assert content.text == "Loved this ramen shop for dinner."
    assert content.image_urls == ["https://example.com/ramen.jpg"]
    assert content.suggested_collection_name == "@tester Threads food finds"
    assert content.raw["post_id"] == "ABC123"


def test_threads_post_prefers_food_text_from_json() -> None:
    parser = ThreadsParser()
    html = """
    <html>
      <head>
        <meta property="og:description" content="A normal day out.">
        <link rel="canonical" href="https://www.threads.net/@foodie/post/XYZ789">
        <script type="application/json">
          {
            "post": {
              "text": "Dinner at Little Bowl was great. Order the beef noodles."
            }
          }
        </script>
      </head>
    </html>
    """

    content = parser._parse_post(
        url="https://www.threads.net/@foodie/post/XYZ789",
        final_url="https://www.threads.net/@foodie/post/XYZ789",
        html=html,
    )

    assert content.text == "Dinner at Little Bowl was great. Order the beef noodles."


def test_threads_post_anchors_on_matching_node_not_longer_decoy() -> None:
    # The page embeds OTHER posts too (author's other posts, recommendations).
    # The parser must pick the node whose `code` matches the URL — even when a
    # different embedded post has much longer text.
    parser = ThreadsParser()
    html = """
    <html>
      <head>
        <meta property="og:description" content="short fallback caption">
        <link rel="canonical" href="https://www.threads.com/@chef/post/TARGET1">
      </head>
      <body>
        <script type="application/json">
          {"data": {"media": {"code": "OTHER99", "caption":
            {"text": "DECOY a totally different and much much much longer post about ramen and sushi dinner"}}}}
        </script>
        <script type="application/json">
          {"data": {"media": {"code": "TARGET1",
            "user": {"username": "chef"},
            "caption": {"text": "Beef noodles at Little Bowl."},
            "image_versions2": {"candidates": [{"url": "https://img/real.jpg"}]}}}}
        </script>
      </body>
    </html>
    """

    content = parser._parse_post(
        url="https://www.threads.com/@chef/post/TARGET1",
        final_url="https://www.threads.com/@chef/post/TARGET1",
        html=html,
    )

    assert content.text == "Beef noodles at Little Bowl."
    assert content.author == "chef"
    assert content.image_urls == ["https://img/real.jpg"]


_PROFILE_HTML = """
<html>
  <head><link rel="canonical" href="https://www.threads.com/@chef"></head>
  <body>
    <script type="application/json">
      {"data": {"posts": [
        {"code": "AAA", "user": {"username": "chef"},
         "caption": {"text": "Ramen at Ichiran was great."},
         "image_versions2": {"candidates": [{"url": "https://img/a.jpg"}]}},
        {"code": "BBB", "user": {"username": "chef"},
         "caption": {"text": "Coffee at Fika, lovely."}},
        {"code": "REF1"}
      ]}}
    </script>
  </body>
</html>
"""


def test_threads_profile_fans_out_one_unit_per_post() -> None:
    parser = ThreadsParser()

    units = parser._parse_profile(
        url="https://www.threads.com/@chef",
        final_url="https://www.threads.com/@chef",
        html=_PROFILE_HTML,
    )

    # Two real posts; the bare {"code": "REF1"} reference (no caption) is ignored.
    assert len(units) == 2
    assert all(u.source_type == "post" for u in units)
    assert units[0].source_url == "https://www.threads.com/@chef/post/AAA"
    assert units[0].text == "Ramen at Ichiran was great."
    assert units[0].image_urls == ["https://img/a.jpg"]
    assert units[1].source_url == "https://www.threads.com/@chef/post/BBB"
    assert all(u.suggested_collection_name == "@chef Threads food finds" for u in units)


def test_threads_fetch_profile_uses_profile_crawler(monkeypatch) -> None:
    parser = ThreadsParser()

    def fake_fetch_profile_html(url: str) -> tuple[str, str, list[dict]]:
        assert url == "https://www.threads.com/@chef"
        return _PROFILE_HTML, "https://www.threads.com/@chef", []

    monkeypatch.setattr(parser, "_fetch_profile_html", fake_fetch_profile_html)

    units = parser.fetch("https://www.threads.com/@chef")

    assert len(units) == 2
    assert units[0].source_url == "https://www.threads.com/@chef/post/AAA"
    assert units[1].source_url == "https://www.threads.com/@chef/post/BBB"


def test_threads_profile_skips_reposts_from_other_users() -> None:
    parser = ThreadsParser()
    html = """
    <html>
      <head><link rel="canonical" href="https://www.threads.com/@chef"></head>
      <body>
        <script type="application/json">
          {"data": {"posts": [
            {"code": "AAA", "user": {"username": "chef"},
             "caption": {"text": "My own post about dinner."}},
            {"code": "ZZZ", "user": {"username": "someone_else"},
             "caption": {"text": "A recommended post from another account."}}
          ]}}
        </script>
      </body>
    </html>
    """

    units = parser._parse_profile(
        url="https://www.threads.com/@chef",
        final_url="https://www.threads.com/@chef",
        html=html,
    )

    assert len(units) == 1
    assert units[0].author == "chef"
    assert units[0].source_url == "https://www.threads.com/@chef/post/AAA"


def test_threads_profile_respects_max_posts_cap(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "profile_max_posts", 1)
    parser = ThreadsParser()

    units = parser._parse_profile(
        url="https://www.threads.com/@chef",
        final_url="https://www.threads.com/@chef",
        html=_PROFILE_HTML,
    )

    assert len(units) == 1
    assert units[0].source_url == "https://www.threads.com/@chef/post/AAA"


class _FakeMouse:
    def __init__(self) -> None:
        self.wheel_calls = 0

    def wheel(self, x: int, y: int) -> None:
        self.wheel_calls += 1


class _FakePage:
    """Minimal page double: each scroll-wait makes one more post 'arrive' over the wire."""

    def __init__(self, collected: dict, codes_per_wait: list[str]) -> None:
        self.collected = collected
        self.codes_per_wait = list(codes_per_wait)
        self.mouse = _FakeMouse()
        self.wait_calls = 0

    def wait_for_timeout(self, milliseconds: int) -> None:
        assert milliseconds == 1_000
        if self.wait_calls < len(self.codes_per_wait):
            code = self.codes_per_wait[self.wait_calls]
            self.collected[code] = {"code": code}
        self.wait_calls += 1


def test_threads_profile_scrolls_until_max_posts() -> None:
    parser = ThreadsParser()
    collected = {"AAA": {"code": "AAA"}}  # first batch already captured before scrolling
    page = _FakePage(collected, codes_per_wait=["BBB", "CCC"])

    parser._scroll_profile_page(page, collected, max_posts=3)

    # Stops the moment the 3rd post is captured: two scrolls, no wasted rounds.
    assert page.mouse.wheel_calls == 2
    assert set(collected) == {"AAA", "BBB", "CCC"}


def test_threads_profile_merges_scrolled_posts() -> None:
    # The HTML only carries the first posts; the rest were harvested from GraphQL
    # responses while scrolling and arrive as `extra_nodes`. They must be merged
    # in (deduped by `code`) so the profile isn't capped at the first screen.
    parser = ThreadsParser()
    extra = [
        {"code": "BBB", "user": {"username": "chef"}, "caption": {"text": "Coffee at Fika."}},
        {"code": "CCC", "user": {"username": "chef"}, "caption": {"text": "Tacos al pastor."}},
    ]

    units = parser._parse_profile(
        url="https://www.threads.com/@chef",
        final_url="https://www.threads.com/@chef",
        html=_PROFILE_HTML,  # embeds AAA + BBB (+ a bare REF1 reference)
        extra_nodes=extra,
    )

    codes = [u.source_url.rsplit("/", 1)[-1] for u in units]
    # AAA & BBB from HTML, CCC added from the scroll capture, BBB not duplicated.
    assert codes == ["AAA", "BBB", "CCC"]


def test_threads_profile_with_no_posts_is_clear_error() -> None:
    parser = ThreadsParser()

    with pytest.raises(ParseError, match="No public posts found"):
        parser._parse_profile(
            url="https://www.threads.com/@empty",
            final_url="https://www.threads.com/@empty",
            html="<html><body>nothing here</body></html>",
        )


# --------------------------------------------------------------------------- #
# 推薦文 vs 求推薦文 — classify a post, and crawl replies for the request kind.
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "text",
    [
        "台南有推薦的咖啡廳嗎？",
        "成大附近宵夜求推薦",
        "台北生日餐廳有推薦嗎？",
        "有沒有推薦的拉麵店",
        "求台中約會餐廳口袋名單",
        "求台大/公館附近美食推薦",  # 求…<topic>…推薦 — topic sits between 求 and 推薦
        "哪間火鍋比較推薦",
        "any recommendations for brunch in Taipei?",
        "looking for a good coffee shop near NCKU",
        "can anyone recommend a ramen place?",
    ],
)
def test_request_for_recs_posts_are_detected(text: str) -> None:
    assert ThreadsParser()._looks_like_request(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "這家牛肉湯真的超強，湯頭很甜，肉也很嫩",
        "我超推這家拉麵，湯頭濃郁不能再更愛",
        "Little Bowl 的牛肉麵必點，超好吃",
        "今天去吃了赤崁璽樓，環境很適合約會",
        "",
    ],
)
def test_recommendation_posts_are_not_flagged_as_requests(text: str) -> None:
    assert ThreadsParser()._looks_like_request(text) is False


def _post_html(description: str, canonical: str) -> str:
    return f"""
    <html><head>
      <meta property="og:description" content="{description}">
      <link rel="canonical" href="{canonical}">
    </head></html>
    """


def test_threads_request_post_crawls_replies_into_a_thread_unit(monkeypatch) -> None:
    parser = ThreadsParser()
    canonical = "https://www.threads.com/@asker/post/REQ1"
    html = _post_html("台南有推薦的咖啡廳嗎？", canonical)
    monkeypatch.setattr(parser, "_fetch_html", lambda url: (html, canonical))

    reply_nodes = [
        # The question itself is harvested too — it must be dropped, not treated as a place.
        {
            "code": "REQ1",
            "user": {"username": "asker"},
            "caption": {"text": "台南有推薦的咖啡廳嗎？"},
        },
        {"code": "R1", "user": {"username": "bob"}, "caption": {"text": "推 St.1 Cafe，安靜好坐"}},
        {"code": "R2", "user": {"username": "amy"}, "caption": {"text": "Kokoni 很讚"}},
        {"code": "R3"},  # bare reference, no caption -> skipped
    ]
    captured: dict = {}

    def fake_harvest(url: str, max_nodes: int):
        captured["url"] = url
        captured["max_nodes"] = max_nodes
        return html, url, reply_nodes

    monkeypatch.setattr(parser, "_harvest_via_playwright", fake_harvest)

    units = parser.fetch(canonical)

    assert captured["url"] == canonical
    assert len(units) == 1
    unit = units[0]
    assert unit.source_type == "thread"
    assert unit.text == "台南有推薦的咖啡廳嗎？"  # the question is shared context, not a place
    assert [seg.text for seg in unit.segments] == ["推 St.1 Cafe，安靜好坐", "Kokoni 很讚"]
    assert unit.segments[0].source_url == "https://www.threads.com/@bob/post/R1"
    assert unit.author == "asker"
    assert unit.suggested_collection_name == "台南有推薦的咖啡廳嗎"
    assert unit.raw["kind"] == "recommendation_request"
    assert unit.raw["reply_count"] == 2


def test_threads_recommendation_post_never_crawls_comments(monkeypatch) -> None:
    parser = ThreadsParser()
    canonical = "https://www.threads.com/@foodie/post/REC1"
    html = _post_html("這家牛肉湯真的超強，湯頭很甜，肉也很嫩", canonical)
    monkeypatch.setattr(parser, "_fetch_html", lambda url: (html, canonical))

    def boom(*args, **kwargs):
        raise AssertionError("recommendation posts must not crawl comments")

    monkeypatch.setattr(parser, "_harvest_via_playwright", boom)

    units = parser.fetch(canonical)

    assert len(units) == 1
    assert units[0].source_type == "post"
    assert units[0].text == "這家牛肉湯真的超強，湯頭很甜，肉也很嫩"


def test_threads_request_post_with_no_replies_falls_back_to_post(monkeypatch) -> None:
    parser = ThreadsParser()
    canonical = "https://www.threads.com/@asker/post/REQ2"
    html = _post_html("成大附近宵夜求推薦", canonical)
    monkeypatch.setattr(parser, "_fetch_html", lambda url: (html, canonical))
    # Only the question node comes back — no usable replies yet.
    monkeypatch.setattr(
        parser,
        "_harvest_via_playwright",
        lambda url, max_nodes: (
            html,
            url,
            [{"code": "REQ2", "caption": {"text": "成大附近宵夜求推薦"}}],
        ),
    )

    units = parser.fetch(canonical)

    assert len(units) == 1
    assert units[0].source_type == "post"
    assert units[0].text == "成大附近宵夜求推薦"
