"""Lưu audio: file MP3 trên đĩa, Redis giữ chỉ mục cache có thời hạn (TTL)."""
import hashlib
import json
import os
import time
from pathlib import Path

from redis.asyncio import Redis

from app.config import settings
from app.tts import VoiceOptions


def audio_id(text: str, opts: VoiceOptions) -> str:
    payload = json.dumps(
        {"t": text, "v": opts.voice, "s": opts.speed, "p": opts.pitch, "vol": opts.volume},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audio_path(aid: str) -> Path:
    return Path(settings.audio_dir) / f"{aid}.mp3"


async def get_cached(redis: Redis, aid: str) -> Path | None:
    path = audio_path(aid)
    if await redis.exists(f"tts:cache:{aid}") and path.exists():
        return path
    return None


async def save(redis: Redis, aid: str, audio: bytes) -> Path:
    path = audio_path(aid)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(audio)
    os.replace(tmp, path)
    await redis.set(f"tts:cache:{aid}", 1, ex=settings.cache_ttl_seconds)
    return path


def cleanup_expired_files() -> int:
    """Xoá file MP3 cũ hơn thời hạn cache. Worker gọi định kỳ."""
    folder = Path(settings.audio_dir)
    if not folder.exists():
        return 0
    cutoff = time.time() - settings.cache_ttl_seconds
    removed = 0
    for f in folder.glob("*.mp3"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)
            removed += 1
    return removed


async def hit_rate_limit(redis: Redis, client_id: str) -> tuple[bool, int]:
    """Giới hạn request theo cửa sổ thời gian cố định. Trả về (bị_chặn, còn_lại)."""
    limit, window = settings.rate_limit_requests, settings.rate_limit_window_seconds
    key = f"tts:ratelimit:{client_id}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, window, nx=True)
        count, _ = await pipe.execute()
    return count > limit, max(0, limit - count)
