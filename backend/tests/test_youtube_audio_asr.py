from app.integrations.youtube_audio_asr import (
    _cache_path,
    _check_duration,
    _clean_asr_text,
    _download_options,
    _effective_clip_seconds,
    _read_cache,
    _write_cache,
)

import pytest

from app.core.errors import ParseError


def test_clean_asr_text_collapses_whitespace() -> None:
    assert _clean_asr_text("  今天   來吃\n牛肉湯  ") == "今天 來吃 牛肉湯"


def test_asr_duration_limit(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_asr_max_minutes", 1)

    with pytest.raises(ParseError, match="YOUTUBE_ASR_MAX_MINUTES"):
        _check_duration({"duration": 61}, clip_seconds=None)


def test_asr_duration_limit_allows_short_clip(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_asr_max_minutes", 1)

    _check_duration({"duration": 3600}, clip_seconds=60)


def test_asr_clip_seconds_uses_default_minutes(monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_asr_default_clip_minutes", 8)

    assert _effective_clip_seconds(None) == 480
    assert _effective_clip_seconds(120) == 120
    assert _effective_clip_seconds(0) is None


def test_asr_cache_round_trip(tmp_path, monkeypatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "youtube_asr_cache_enabled", True)
    monkeypatch.setattr(settings, "youtube_asr_cache_dir", str(tmp_path))
    monkeypatch.setattr(settings, "youtube_asr_model_size", "base")
    monkeypatch.setattr(settings, "youtube_asr_beam_size", 1)

    path = _cache_path("dQw4w9WgXcQ", start_seconds=90, clip_seconds=480)
    segments = [{"start": 90, "duration": 3.2, "text": "hello"}]

    _write_cache(path, segments)

    assert _read_cache(path) == segments


def test_asr_download_options_include_range_for_clips() -> None:
    options = _download_options("video.%(ext)s", start_seconds=90, clip_seconds=480)

    assert options["outtmpl"] == "video.%(ext)s"
    assert options["force_keyframes_at_cuts"] is True
    assert "download_ranges" in options
