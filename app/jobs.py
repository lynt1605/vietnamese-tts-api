"""Hàng đợi job bằng Redis cho văn bản dài.

- tts:queue           : Redis list chứa job_id chờ xử lý
- tts:job:{job_id}    : Redis hash chứa trạng thái, tiến độ, lỗi, văn bản và tuỳ chọn
"""
import json
import uuid

from redis.asyncio import Redis

from app import storage, tts
from app.config import settings

QUEUE_KEY = "tts:queue"


def job_key(job_id: str) -> str:
    return f"tts:job:{job_id}"


async def create_job(redis: Redis, text: str, opts: tts.VoiceOptions) -> dict:
    job_id = uuid.uuid4().hex
    aid = storage.audio_id(text, opts)
    cached = await storage.get_cached(redis, aid) is not None
    total = len(tts.split_text(text, settings.chunk_max_chars))
    data = {
        "status": "done" if cached else "queued",
        "audio_id": aid,
        "chunks_total": total,
        "chunks_done": total if cached else 0,
        "text_length": len(text),
        "options": json.dumps(opts.__dict__),
        "error": "",
    }
    if not cached:
        data["text"] = text
    async with redis.pipeline(transaction=True) as pipe:
        pipe.hset(job_key(job_id), mapping=data)
        pipe.expire(job_key(job_id), settings.job_ttl_seconds)
        if not cached:
            pipe.rpush(QUEUE_KEY, job_id)
        await pipe.execute()
    return await get_job(redis, job_id)


async def get_job(redis: Redis, job_id: str) -> dict | None:
    raw = await redis.hgetall(job_key(job_id))
    if not raw:
        return None
    d = {k.decode(): v.decode() for k, v in raw.items()}
    total, done = int(d["chunks_total"]), int(d["chunks_done"])
    position = None
    if d["status"] == "queued":
        queue = [x.decode() for x in await redis.lrange(QUEUE_KEY, 0, -1)]
        position = queue.index(job_id) + 1 if job_id in queue else None
    return {
        "job_id": job_id,
        "status": d["status"],
        "progress": round(done * 100 / total) if total else 100,
        "chunks_done": done,
        "chunks_total": total,
        "queue_position": position,
        "text_length": int(d["text_length"]),
        "options": json.loads(d["options"]),
        "error": d["error"] or None,
        "audio_url": f"/jobs/{job_id}/audio" if d["status"] == "done" else None,
    }


async def process_job(redis: Redis, job_id: str) -> None:
    key = job_key(job_id)
    raw = await redis.hgetall(key)
    if not raw:
        return  # job đã hết hạn
    d = {k.decode(): v.decode() for k, v in raw.items()}
    opts = tts.VoiceOptions(**json.loads(d["options"]))
    aid = d["audio_id"]

    if await storage.get_cached(redis, aid):
        await redis.hset(key, mapping={"status": "done", "chunks_done": d["chunks_total"], "text": ""})
        return

    await redis.hset(key, "status", "processing")

    async def on_progress(done: int, total: int) -> None:
        await redis.hset(key, mapping={"chunks_done": done, "chunks_total": total})

    try:
        audio = await tts.synthesize(d["text"], opts, settings.chunk_max_chars, on_progress)
        await storage.save(redis, aid, audio)
        await redis.hset(key, mapping={"status": "done", "text": ""})
    except Exception as exc:
        await redis.hset(key, mapping={"status": "failed", "error": str(exc)})
