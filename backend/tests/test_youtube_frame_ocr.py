from pathlib import Path

import pytest

from app.core.errors import ParseError
from app.integrations.youtube_frame_ocr import (
    _check_duration,
    _clean_ocr_text,
    _dedupe_lines,
    _is_near_duplicate,
    _line_score_value,
    _select_useful_lines,
    _timestamp_from_frame_name,
)


def test_timestamp_from_frame_name_uses_sampling_interval(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_frame_ocr_interval_seconds", 8)

    assert _timestamp_from_frame_name(Path("frame_00001.jpg")) == 0
    assert _timestamp_from_frame_name(Path("frame_00004.jpg")) == 24


def test_clean_ocr_text_removes_blank_and_tiny_lines() -> None:
    text = """
    阿堂鹹粥

    x
    虱目魚粥   $120
    """

    assert _clean_ocr_text(text) == "阿堂鹹粥\n虱目魚粥 $120"


def test_near_duplicate_detects_repeated_caption_windows() -> None:
    assert _is_near_duplicate("阿堂鹹粥 虱目魚粥 台南", "阿堂鹹粥 虱目魚粥 台南") is True
    assert _is_near_duplicate("阿堂鹹粥 虱目魚粥 台南", "文章牛肉湯 溫體牛肉") is False


def test_frame_ocr_duration_limit(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_frame_ocr_max_minutes", 1)

    with pytest.raises(ParseError, match="YOUTUBE_FRAME_OCR_MAX_MINUTES"):
        _check_duration({"duration": 61})


def test_dedupe_lines_normalizes_repeated_ocr_noise() -> None:
    assert _dedupe_lines(["subtitle: 豆花 70元", "subtitle: 豆花 70元", "x"]) == [
        "subtitle: 豆花 70元"
    ]


def test_select_useful_lines_prefers_food_and_address_text() -> None:
    lines = [
        "full: Aww we Mi Pos",
        "subtitle: 豆花 加 三 種 料 /70 元",
        "center_title: 台南市中西區國華街",
    ]

    selected = _select_useful_lines(lines, max_lines=2)

    assert set(selected) == {
        "center_title: 台南市中西區國華街",
        "subtitle: 豆花 加 三 種 料 /70 元",
    }
    assert _line_score_value(selected[0]) > _line_score_value(lines[0])
