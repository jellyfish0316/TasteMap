"""Local ASR fallback for YouTube videos without public captions."""

from __future__ import annotations

import shutil
import tempfile
import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import ParseError

YOUTUBE_WATCH_URL = "https://www.youtube.com/watch?v={video_id}"


def transcribe_youtube_audio(
    video_id: str,
    *,
    start_seconds: int | None = None,
    clip_seconds: int | None = None,
) -> list[dict[str, Any]]:
    """Download audio and transcribe it locally with faster-whisper.

    This is intentionally opt-in. It does not use paid APIs, but it downloads a
    model on first use and can be CPU-intensive for long videos.
    """
    if not settings.youtube_asr_enabled:
        return []

    _ensure_ffmpeg()
    start_seconds = max(0, int(start_seconds or 0))
    clip_seconds = _effective_clip_seconds(clip_seconds)
    cache_path = _cache_path(video_id, start_seconds=start_seconds, clip_seconds=clip_seconds)
    cached = _read_cache(cache_path)
    if cached is not None:
        return cached

    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise ParseError("yt-dlp is required for YouTube ASR") from exc

    with tempfile.TemporaryDirectory(prefix="tastemap-youtube-asr-") as tmp:
        tmp_path = Path(tmp)
        info = _fetch_video_info(YoutubeDL, video_id)
        _check_duration(info, clip_seconds=clip_seconds)
        audio_path = _download_audio(
            YoutubeDL,
            video_id,
            tmp_path,
            start_seconds=start_seconds,
            clip_seconds=clip_seconds,
        )
        result = _transcribe(audio_path, start_seconds=start_seconds)
        _write_cache(cache_path, result)
        return result


def _transcribe(audio_path: Path, *, start_seconds: int) -> list[dict[str, Any]]:
    """Transcribe a downloaded audio file with the configured backend.

    Both backends return the SAME shape — list of {text, start, duration} — so
    nothing downstream (segmenting, prompt building, extraction) cares which ran.
    """
    backend = (settings.youtube_asr_backend or "local").lower()
    if backend == "openai":
        return _transcribe_openai(audio_path, start_seconds=start_seconds)
    if backend == "local":
        return _transcribe_local(audio_path, start_seconds=start_seconds)
    raise ParseError(
        f"Unknown YOUTUBE_ASR_BACKEND {backend!r} (expected 'local' or 'openai')"
    )


def _transcribe_local(audio_path: Path, *, start_seconds: int) -> list[dict[str, Any]]:
    """faster-whisper, running on this machine's CPU/GPU."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ParseError("faster-whisper is required for the local YouTube ASR backend") from exc

    model = WhisperModel(
        settings.youtube_asr_model_size,
        device=settings.youtube_asr_device,
        compute_type=settings.youtube_asr_compute_type,
    )
    segments, _ = model.transcribe(
        str(audio_path),
        language=settings.youtube_asr_language or None,
        initial_prompt=settings.youtube_asr_initial_prompt or None,
        beam_size=settings.youtube_asr_beam_size,
        condition_on_previous_text=False,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": settings.youtube_asr_vad_min_silence_ms},
    )
    return [
        {
            "text": _clean_asr_text(getattr(segment, "text", "")),
            "start": start_seconds + int(float(getattr(segment, "start", 0))),
            "duration": max(
                0.0,
                float(getattr(segment, "end", 0)) - float(getattr(segment, "start", 0)),
            ),
        }
        for segment in segments
        if _clean_asr_text(getattr(segment, "text", ""))
    ]


def _transcribe_openai(audio_path: Path, *, start_seconds: int) -> list[dict[str, Any]]:
    """OpenAI Whisper API. No local model/GPU; reuses OPENAI_API_KEY.

    Uses verbose_json + segment granularity so we keep per-segment timestamps
    (needed for the deep links back into the video).
    """
    try:
        from openai import OpenAI
    except ImportError as exc:
        raise ParseError("openai is required for the OpenAI Whisper ASR backend") from exc
    if not settings.openai_api_key:
        raise ParseError("OPENAI_API_KEY is required for the OpenAI Whisper ASR backend")

    size_mb = audio_path.stat().st_size / (1024 * 1024)
    if size_mb > settings.youtube_asr_openai_max_mb:
        raise ParseError(
            f"Audio is {size_mb:.1f}MB, over the OpenAI Whisper "
            f"{settings.youtube_asr_openai_max_mb}MB limit. Set YOUTUBE_ASR_DEFAULT_CLIP_MINUTES "
            f"to transcribe a shorter window, or use the local backend."
        )

    client = OpenAI(api_key=settings.openai_api_key)
    try:
        with audio_path.open("rb") as fh:
            resp = client.audio.transcriptions.create(
                model=settings.youtube_asr_openai_model,
                file=fh,
                language=settings.youtube_asr_language or None,
                prompt=settings.youtube_asr_initial_prompt or None,
                response_format="verbose_json",
                timestamp_granularities=["segment"],
            )
    except Exception as exc:  # network / API errors
        raise ParseError(f"OpenAI Whisper transcription failed: {exc}") from exc

    result: list[dict[str, Any]] = []
    for segment in getattr(resp, "segments", None) or []:
        text = _clean_asr_text(_segment_field(segment, "text"))
        if not text:
            continue
        start = float(_segment_field(segment, "start") or 0)
        end = float(_segment_field(segment, "end") or 0)
        result.append(
            {
                "text": text,
                "start": start_seconds + int(start),
                "duration": max(0.0, end - start),
            }
        )
    return result


def _segment_field(segment: Any, name: str) -> Any:
    """Read a field off an OpenAI segment (object in newer SDKs, dict in older)."""
    if isinstance(segment, dict):
        return segment.get(name)
    return getattr(segment, name, None)


def _fetch_video_info(youtube_dl_cls: Any, video_id: str) -> dict[str, Any]:
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    try:
        with youtube_dl_cls(options) as ydl:
            info = ydl.extract_info(YOUTUBE_WATCH_URL.format(video_id=video_id), download=False)
    except Exception as exc:
        raise ParseError(f"Could not inspect YouTube video for ASR: {exc}") from exc
    return info if isinstance(info, dict) else {}


def _download_audio(
    youtube_dl_cls: Any,
    video_id: str,
    directory: Path,
    *,
    start_seconds: int = 0,
    clip_seconds: int | None = None,
) -> Path:
    outtmpl = str(directory / f"{video_id}.%(ext)s")
    options = _download_options(
        outtmpl,
        start_seconds=start_seconds,
        clip_seconds=clip_seconds,
    )
    try:
        with youtube_dl_cls(options) as ydl:
            ydl.extract_info(YOUTUBE_WATCH_URL.format(video_id=video_id), download=True)
    except Exception as exc:
        raise ParseError(f"Could not download YouTube audio for ASR: {exc}") from exc

    candidates = [path for path in directory.iterdir() if path.is_file() and path.stem == video_id]
    if not candidates:
        raise ParseError("yt-dlp finished but no audio file was created for ASR")
    return candidates[0]


def _download_options(
    outtmpl: str,
    *,
    start_seconds: int = 0,
    clip_seconds: int | None = None,
) -> dict[str, Any]:
    options: dict[str, Any] = {
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "64",
            }
        ],
    }

    end_seconds = start_seconds + clip_seconds if clip_seconds else None
    if start_seconds > 0 or end_seconds:
        try:
            from yt_dlp.utils import download_range_func
        except ImportError:
            return options

        options["download_ranges"] = download_range_func(
            None,
            [(start_seconds, end_seconds)],
        )
        options["force_keyframes_at_cuts"] = True
    return options


def _check_duration(info: dict[str, Any], *, clip_seconds: int | None = None) -> None:
    duration = info.get("duration")
    max_seconds = settings.youtube_asr_max_minutes * 60
    if clip_seconds and clip_seconds <= max_seconds:
        return
    if isinstance(duration, (int, float)) and duration > max_seconds:
        raise ParseError(
            f"YouTube video is longer than YOUTUBE_ASR_MAX_MINUTES "
            f"({settings.youtube_asr_max_minutes} minutes)"
        )


def _effective_clip_seconds(clip_seconds: int | None) -> int | None:
    if clip_seconds is not None:
        return max(0, int(clip_seconds)) or None
    minutes = settings.youtube_asr_default_clip_minutes
    return max(0, minutes) * 60 or None


def _cache_path(video_id: str, *, start_seconds: int, clip_seconds: int | None) -> Path | None:
    if not settings.youtube_asr_cache_enabled:
        return None
    backend = (settings.youtube_asr_backend or "local").lower()
    if backend == "openai":
        parts = [
            video_id,
            "openai",
            settings.youtube_asr_openai_model,
            settings.youtube_asr_language or "auto",
            _prompt_hash(settings.youtube_asr_initial_prompt),
            str(start_seconds),
            str(clip_seconds or 0),
        ]
    else:
        # Local key format kept verbatim so previously-warmed caches still hit.
        parts = [
            video_id,
            settings.youtube_asr_model_size,
            settings.youtube_asr_device,
            settings.youtube_asr_compute_type,
            settings.youtube_asr_language or "auto",
            str(settings.youtube_asr_beam_size),
            _prompt_hash(settings.youtube_asr_initial_prompt),
            str(start_seconds),
            str(clip_seconds or 0),
        ]
    cache_key = "_".join(parts)
    safe_key = "".join(char if char.isalnum() or char in "._-" else "_" for char in cache_key)
    return Path(settings.youtube_asr_cache_dir) / f"{safe_key}.json"


def _prompt_hash(prompt: str | None) -> str:
    return hashlib.sha1((prompt or "").encode("utf-8")).hexdigest()[:10]


def _read_cache(cache_path: Path | None) -> list[dict[str, Any]] | None:
    if cache_path is None or not cache_path.exists():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, list):
        return None
    return [item for item in data if isinstance(item, dict)]


def _write_cache(cache_path: Path | None, segments: list[dict[str, Any]]) -> None:
    if cache_path is None:
        return
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
    except OSError:
        return


def _ensure_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        raise ParseError("ffmpeg is required for YouTube ASR but was not found in PATH")


def _clean_asr_text(text: str) -> str:
    return " ".join(text.split()).strip()
