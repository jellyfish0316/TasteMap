"""Application settings, loaded from environment / .env.

Import the singleton `settings` everywhere; do not read os.environ directly.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    app_env: str = "development"
    app_debug: bool = True
    api_v1_prefix: str = "/api/v1"

    # Auth
    jwt_secret: str = "change-me-in-prod"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7

    # Datastores
    database_url: str = "postgresql+psycopg://tastemap:tastemap@localhost:5432/tastemap"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    #: Run import tasks inline (no broker/worker needed). Handy for local dev/tests.
    celery_task_always_eager: bool = False
    #: DEV/TEST ONLY. Route every import to a built-in fake parser with canned data
    #: and synthesize place matches — no scraping, no API keys. Never enable in prod.
    fake_imports: bool = False
    #: Profile/channel fan-out cap: max posts a single profile import will fetch +
    #: extract. Each post is one LLM call, so this bounds cost/latency — especially
    #: under CELERY_TASK_ALWAYS_EAGER (the whole loop runs inside the request).
    profile_max_posts: int = 25
    #: Comment fan-out cap for "求推薦" (asking-for-recs) posts: when a single post
    #: is a request rather than a recommendation, we crawl its replies for the
    #: recommended places. This bounds how many replies we harvest + feed the LLM.
    reply_max_comments: int = 30

    # Shared external services
    #: Which LLM backend the shared extractor uses: "anthropic" or "openai".
    llm_provider: str = "anthropic"
    anthropic_api_key: str | None = None
    llm_model: str = "claude-sonnet-4-6"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    google_places_api_key: str | None = None

    # Per-platform credentials (optional; each owner fills their own)
    google_maps_api_key: str | None = None
    youtube_api_key: str | None = None
    youtube_frame_ocr_enabled: bool = False
    youtube_frame_ocr_interval_seconds: int = 8
    youtube_frame_ocr_max_minutes: int = 20
    youtube_frame_ocr_max_frames: int = 180
    youtube_frame_ocr_languages: str = "chi_tra+eng"
    youtube_asr_enabled: bool = False
    #: ASR backend: "local" (faster-whisper, CPU/GPU on this box) or "openai"
    #: (OpenAI Whisper API — reuses OPENAI_API_KEY, no local model/GPU needed).
    youtube_asr_backend: str = "local"
    #: OpenAI Whisper model + per-file upload ceiling (the API rejects files > 25 MB).
    youtube_asr_openai_model: str = "whisper-1"
    youtube_asr_openai_max_mb: int = 25
    youtube_asr_model_size: str = "small"
    youtube_asr_device: str = "cpu"
    youtube_asr_compute_type: str = "int8"
    youtube_asr_language: str | None = "zh"
    youtube_asr_max_minutes: int = 20
    youtube_asr_beam_size: int = 1
    youtube_asr_vad_min_silence_ms: int = 500
    youtube_asr_initial_prompt: str = (
        "這是台灣中文美食旅遊影片，內容可能包含餐廳、店名、地名、地址、菜名、"
        "價格、夜市、小吃、咖啡廳、甜點、牛肉湯、米糕、鍋燒意麵、滷肉飯。"
    )
    youtube_asr_cache_enabled: bool = True
    youtube_asr_cache_dir: str = ".cache/youtube_asr"
    youtube_asr_default_clip_minutes: int = 0
    youtube_asr_channel_enabled: bool = False
    x_bearer_token: str | None = None
    instagram_token: str | None = None
    threads_token: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
