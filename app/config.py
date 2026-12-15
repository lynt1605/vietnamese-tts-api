from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    redis_url: str = "redis://localhost:6379/0"
    audio_dir: str = "./data/audio"  # nơi lưu file MP3 (dùng chung giữa API và worker)

    default_voice: str = "vi-VN-HoaiMyNeural"
    sync_max_chars: int = 3000  # POST /tts trả audio ngay, chỉ cho văn bản ngắn
    job_max_chars: int = 500_000  # POST /jobs cho văn bản dài, xử lý nền
    chunk_max_chars: int = 2000  # độ dài mỗi đoạn khi chia văn bản dài

    cache_ttl_seconds: int = 7 * 24 * 3600  # audio được giữ 7 ngày
    job_ttl_seconds: int = 24 * 3600  # thông tin job được giữ 1 ngày

    rate_limit_requests: int = 30
    rate_limit_window_seconds: int = 60

    worker_concurrency: int = 2  # số job worker xử lý song song
    run_worker_in_api: bool = False  # true: chạy worker ngay trong tiến trình API


settings = Settings()
