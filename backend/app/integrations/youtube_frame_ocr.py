"""Frame OCR fallback for YouTube videos with burned-in subtitles."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.errors import ParseError

YOUTUBE_WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
OCR_REGION_SPECS = (
    ("subtitle", (0.0, 0.58, 1.0, 1.0)),
    ("center_title", (0.05, 0.25, 0.95, 0.72)),
    ("top_banner", (0.0, 0.0, 1.0, 0.28)),
)
OCR_CONFIG = "--psm 6"


def extract_frame_ocr(video_id: str) -> list[dict[str, Any]]:
    """Sample video frames and OCR visible text into timestamped segments.

    This is a best-effort fallback for creators who burn captions, shop names,
    prices, and addresses directly into the video. It intentionally runs only
    when enabled because it needs yt-dlp, ffmpeg, and Tesseract installed.
    """
    if not settings.youtube_frame_ocr_enabled:
        return []

    _ensure_ffmpeg()

    try:
        from PIL import Image
        import pytesseract
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise ParseError(
            "yt-dlp, pillow, and pytesseract are required for YouTube frame OCR"
        ) from exc

    with tempfile.TemporaryDirectory(prefix="tastemap-youtube-ocr-") as tmp:
        tmp_path = Path(tmp)
        video_path, info = _download_video(YoutubeDL, video_id, tmp_path)
        _check_duration(info)

        frames_dir = tmp_path / "frames"
        frames_dir.mkdir()
        _extract_frames(video_path, frames_dir)

        segments: list[dict[str, Any]] = []
        previous_text = ""
        for frame_path in sorted(frames_dir.glob("frame_*.jpg")):
            timestamp = _timestamp_from_frame_name(frame_path)
            if timestamp is None:
                continue
            text = _ocr_frame(
                Image.open(frame_path),
                pytesseract,
                settings.youtube_frame_ocr_languages,
            )
            if not text or _is_near_duplicate(previous_text, text):
                continue
            previous_text = text
            segments.append(
                {
                    "text": text,
                    "start": timestamp,
                    "duration": float(settings.youtube_frame_ocr_interval_seconds),
                }
            )
            if len(segments) >= settings.youtube_frame_ocr_max_frames:
                break
        return segments


def _ocr_frame(image: Any, pytesseract: Any, languages: str) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for region_name, box_ratio in OCR_REGION_SPECS:
        crop = _crop_region(image, box_ratio)
        region_lines: list[str] = []
        for variant in _preprocess_image_variants(crop, region_name):
            text = pytesseract.image_to_string(
                variant,
                lang=languages,
                config=OCR_CONFIG,
            )
            region_lines.extend(_clean_ocr_text(text).splitlines())
        for line in _dedupe_lines(region_lines):
            normalized = _normalize_for_dedupe(line)
            if normalized in seen:
                continue
            seen.add(normalized)
            lines.append(f"{region_name}: {line}")
    return "\n".join(_select_useful_lines(lines))


def _crop_region(image: Any, box_ratio: tuple[float, float, float, float]) -> Any:
    width, height = image.size
    left, top, right, bottom = box_ratio
    return image.crop(
        (
            int(width * left),
            int(height * top),
            int(width * right),
            int(height * bottom),
        )
    )


def _preprocess_image_variants(image: Any, region_name: str) -> list[Any]:
    from PIL import ImageEnhance, ImageFilter, ImageOps

    max_width = 1400
    scale = max(2, min(4, max_width // max(1, image.width)))
    resized = image.resize((image.width * scale, image.height * scale))
    grayscale = ImageOps.grayscale(resized)
    contrast = ImageEnhance.Contrast(grayscale).enhance(2.4)
    sharpened = contrast.filter(ImageFilter.SHARPEN)
    threshold = sharpened.point(lambda pixel: 255 if pixel > 150 else 0)
    if region_name == "subtitle":
        return [sharpened, threshold]
    return [threshold]


def _dedupe_lines(lines: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for line in lines:
        normalized = _normalize_for_dedupe(line)
        if len(normalized) < 2 or normalized in seen:
            continue
        seen.add(normalized)
        result.append(line)
    return result


def _select_useful_lines(lines: list[str], max_lines: int = 8) -> list[str]:
    scored = sorted(
        ((_line_score_value(line), index, line) for index, line in enumerate(lines)),
        key=lambda item: (-item[0], item[1]),
    )
    useful = [line for score, _, line in scored if score >= 5]
    return useful[:max_lines]


def _line_score_value(line: str) -> int:
    score = 0
    line = _content_without_region_prefix(line)
    cjk_count = sum("\u4e00" <= char <= "\u9fff" for char in line)
    alpha_count = sum(char.isascii() and char.isalpha() for char in line)
    noisy_count = sum(not (char.isalnum() or "\u4e00" <= char <= "\u9fff") for char in line)
    address_tokens = ("\u53f0", "\u5e02", "\u8def", "\u8857", "\u5df7", "\u865f", "\u5e97")
    food_tokens = (
        "\u5143",
        "$",
        "NT",
        "\u98ef",
        "\u9eb5",
        "\u6e6f",
        "\u8c46\u82b1",
    )
    if cjk_count >= 2:
        score += 3
    if any(token in line for token in address_tokens):
        score += 3
    if any(token in line for token in food_tokens):
        score += 3
    if any(char.isdigit() for char in line):
        score += 1
    if cjk_count < 2 and not any(token in line for token in ("\u5143", "$", "NT")):
        score -= 4
    if alpha_count > len(line) * 0.55:
        score -= 3
    if noisy_count > len(line) * 0.45:
        score -= 2
    if len(line) >= 4:
        score += 1
    return score


def _line_score(line: str) -> int:
    score = 0
    line = _content_without_region_prefix(line)
    cjk_count = sum("\u4e00" <= char <= "\u9fff" for char in line)
    alpha_count = sum(char.isalpha() for char in line)
    noisy_count = sum(not (char.isalnum() or "\u4e00" <= char <= "\u9fff") for char in line)
    if cjk_count >= 2:
        score += 3
    if any(token in line for token in ("台", "市", "路", "街", "巷", "號", "店")):
        score += 3
    if any(token in line for token in ("元", "$", "NT", "飯", "麵", "湯", "豆花")):
        score += 3
    if any(char.isdigit() for char in line):
        score += 1
    if cjk_count < 2 and not any(token in line for token in ("元", "$", "NT")):
        score -= 4
    if alpha_count > len(line) * 0.55:
        score -= 3
    if noisy_count > len(line) * 0.45:
        score -= 2
    if len(line) >= 4:
        score += 1
    return score


def _content_without_region_prefix(line: str) -> str:
    if ": " not in line:
        return line
    prefix, content = line.split(": ", 1)
    return content if prefix in {name for name, _ in OCR_REGION_SPECS} else line


def _download_video(
    youtube_dl_cls: Any, video_id: str, directory: Path
) -> tuple[Path, dict[str, Any]]:
    outtmpl = str(directory / f"{video_id}.%(ext)s")
    options = {
        "format": "bestvideo[height<=480][ext=mp4]/best[height<=480][ext=mp4]/best[height<=480]",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    try:
        with youtube_dl_cls(options) as ydl:
            info = ydl.extract_info(YOUTUBE_WATCH_URL.format(video_id=video_id), download=True)
    except Exception as exc:
        raise ParseError(f"Could not download YouTube video for OCR: {exc}") from exc

    candidates = [path for path in directory.iterdir() if path.is_file() and path.stem == video_id]
    if not candidates:
        raise ParseError("yt-dlp finished but no video file was created for OCR")
    return candidates[0], info if isinstance(info, dict) else {}


def _check_duration(info: dict[str, Any]) -> None:
    duration = info.get("duration")
    max_seconds = settings.youtube_frame_ocr_max_minutes * 60
    if isinstance(duration, (int, float)) and duration > max_seconds:
        raise ParseError(
            f"YouTube video is longer than YOUTUBE_FRAME_OCR_MAX_MINUTES "
            f"({settings.youtube_frame_ocr_max_minutes} minutes)"
        )


def _extract_frames(video_path: Path, frames_dir: Path) -> None:
    interval = max(1, settings.youtube_frame_ocr_interval_seconds)
    max_frames = max(1, settings.youtube_frame_ocr_max_frames)
    output_pattern = frames_dir / "frame_%05d.jpg"
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vf",
        f"fps=1/{interval}",
        "-frames:v",
        str(max_frames),
        str(output_pattern),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        raise ParseError(f"ffmpeg failed while extracting OCR frames: {exc.stderr}") from exc


def _ensure_ffmpeg() -> None:
    if shutil.which("ffmpeg") is None:
        raise ParseError("ffmpeg is required for YouTube frame OCR but was not found in PATH")


def _timestamp_from_frame_name(frame_path: Path) -> int | None:
    try:
        index = int(frame_path.stem.removeprefix("frame_"))
    except ValueError:
        return None
    return max(0, (index - 1) * settings.youtube_frame_ocr_interval_seconds)


def _clean_ocr_text(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if len(line) >= 2]
    return "\n".join(lines).strip()


def _normalize_for_dedupe(text: str) -> str:
    return "".join(char.lower() for char in text if char.isalnum() or "\u4e00" <= char <= "\u9fff")


def _is_near_duplicate(previous: str, current: str) -> bool:
    if not previous or not current:
        return False
    if previous == current:
        return True
    prev_words = set(previous.split())
    curr_words = set(current.split())
    if not prev_words or not curr_words:
        return False
    overlap = len(prev_words & curr_words) / max(len(prev_words), len(curr_words))
    return overlap >= 0.85
