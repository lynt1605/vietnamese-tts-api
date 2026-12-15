"""Worker lấy job từ hàng đợi Redis và tạo audio. Chạy: python -m app.worker"""
import asyncio
import logging

from redis.asyncio import Redis

from app import jobs, storage
from app.config import settings

log = logging.getLogger("tts.worker")


async def worker_loop(redis: Redis, name: str) -> None:
    while True:
        try:
            # timeout của BLPOP phải nhỏ hơn socket_timeout của client
            item = await redis.blpop([jobs.QUEUE_KEY], timeout=2)
            if item is None:
                continue
            job_id = item[1].decode()
            log.info("[%s] xử lý job %s", name, job_id)
            await jobs.process_job(redis, job_id)
            job = await jobs.get_job(redis, job_id)
            log.info("[%s] job %s: %s", name, job_id, job["status"] if job else "hết hạn")
        except Exception:
            log.exception("[%s] lỗi, thử lại sau 3 giây", name)
            await asyncio.sleep(3)


async def cleanup_loop() -> None:
    while True:
        removed = await asyncio.to_thread(storage.cleanup_expired_files)
        if removed:
            log.info("đã xoá %d file audio hết hạn", removed)
        await asyncio.sleep(3600)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    redis = Redis.from_url(settings.redis_url, socket_timeout=30)
    log.info("worker khởi động với %d luồng", settings.worker_concurrency)
    tasks = [worker_loop(redis, f"w{i}") for i in range(settings.worker_concurrency)]
    await asyncio.gather(cleanup_loop(), *tasks)


if __name__ == "__main__":
    asyncio.run(main())
