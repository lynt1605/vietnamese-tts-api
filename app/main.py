import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field, field_validator
from redis.asyncio import Redis

from app import jobs, storage, tts
from app.config import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.redis = Redis.from_url(settings.redis_url)
    worker_task = None
    if settings.run_worker_in_api:
        # Dùng khi host miễn phí không cho chạy worker riêng (ví dụ Render free)
        from app.worker import main as worker_main

        worker_task = asyncio.create_task(worker_main())
    yield
    if worker_task:
        worker_task.cancel()
    await app.state.redis.aclose()


app = FastAPI(title="Vietnamese Text-to-Speech API", version="2.0.0", lifespan=lifespan)


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


class VoiceFields(BaseModel):
    voice: str = Field(settings.default_voice, description="Giọng đọc, xem GET /voices")
    speed: float = Field(1.0, ge=0.5, le=2.0, description="Tốc độ: 0.5 (chậm) đến 2.0 (nhanh), 1.0 là bình thường")
    pitch: int = Field(0, ge=-50, le=50, description="Cao độ (Hz): âm là trầm hơn, dương là cao hơn")
    volume: int = Field(0, ge=-50, le=50, description="Âm lượng (%) so với mặc định")

    @field_validator("voice")
    @classmethod
    def check_voice(cls, v: str) -> str:
        if v not in tts.VOICES:
            raise ValueError("Giọng không hợp lệ, xem danh sách tại GET /voices")
        return v

    def options(self) -> tts.VoiceOptions:
        return tts.VoiceOptions(voice=self.voice, speed=self.speed, pitch=self.pitch, volume=self.volume)


def _clean_text(v: str, limit: int) -> str:
    v = v.strip()
    if not v:
        raise ValueError("Văn bản không được để trống")
    if len(v) > limit:
        raise ValueError(f"Văn bản dài tối đa {limit} ký tự")
    return v


class TTSRequest(VoiceFields):
    text: str = Field(..., description=f"Văn bản ngắn (tối đa {settings.sync_max_chars} ký tự)")

    @field_validator("text")
    @classmethod
    def check_text(cls, v: str) -> str:
        try:
            return _clean_text(v, settings.sync_max_chars)
        except ValueError as e:
            raise ValueError(f"{e}. Văn bản dài hãy dùng POST /jobs") from None


class JobRequest(VoiceFields):
    text: str = Field(..., description=f"Văn bản dài (tối đa {settings.job_max_chars} ký tự)")

    @field_validator("text")
    @classmethod
    def check_text(cls, v: str) -> str:
        return _clean_text(v, settings.job_max_chars)


async def rate_limit(request: Request, redis: Redis = Depends(get_redis)) -> int:
    client_id = request.client.host if request.client else "unknown"
    blocked, remaining = await storage.hit_rate_limit(redis, client_id)
    if blocked:
        raise HTTPException(status_code=429, detail="Quá nhiều request, vui lòng thử lại sau")
    return remaining


def _mp3_response(path, cache_status: str) -> FileResponse:
    return FileResponse(
        path, media_type="audio/mpeg", filename="speech.mp3", headers={"X-Cache": cache_status}
    )


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index():
    """Trang web đơn giản để thử API."""
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/health")
async def health(redis: Redis = Depends(get_redis)):
    try:
        await redis.ping()
        redis_ok = True
        queued = await redis.llen(jobs.QUEUE_KEY)
    except Exception:
        redis_ok, queued = False, None
    return {"status": "ok" if redis_ok else "degraded", "redis": redis_ok, "jobs_in_queue": queued}


@app.get("/voices")
async def voices():
    """Danh sách giọng. type=vietnamese là giọng Việt chuẩn; multilingual đọc được tiếng Việt nhưng hơi lơ lớ."""
    return [{"id": k, **v} for k, v in tts.VOICES.items()]


@app.post("/tts", response_class=FileResponse, responses={200: {"content": {"audio/mpeg": {}}}})
async def text_to_speech(
    body: TTSRequest, redis: Redis = Depends(get_redis), _: int = Depends(rate_limit)
):
    """Văn bản ngắn: trả về file MP3 ngay."""
    opts = body.options()
    aid = storage.audio_id(body.text, opts)
    path = await storage.get_cached(redis, aid)
    if path:
        return _mp3_response(path, "HIT")
    try:
        audio = await tts.synthesize(body.text, opts, settings.chunk_max_chars)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lỗi khi tạo âm thanh: {exc}") from exc
    path = await storage.save(redis, aid, audio)
    return _mp3_response(path, "MISS")


@app.post("/jobs", status_code=202)
async def create_job(body: JobRequest, redis: Redis = Depends(get_redis), _: int = Depends(rate_limit)):
    """Văn bản dài: tạo job chạy nền, trả về job_id để theo dõi tiến độ."""
    return await jobs.create_job(redis, body.text, body.options())


@app.get("/jobs/{job_id}")
async def get_job(job_id: str, redis: Redis = Depends(get_redis)):
    job = await jobs.get_job(redis, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy job (có thể đã hết hạn)")
    return job


@app.get("/jobs/{job_id}/audio", response_class=FileResponse, responses={200: {"content": {"audio/mpeg": {}}}})
async def get_job_audio(job_id: str, redis: Redis = Depends(get_redis)):
    job = await jobs.get_job(redis, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Không tìm thấy job (có thể đã hết hạn)")
    if job["status"] != "done":
        raise HTTPException(status_code=409, detail=f"Job chưa xong, trạng thái: {job['status']}")
    raw = await redis.hget(jobs.job_key(job_id), "audio_id")
    path = await storage.get_cached(redis, raw.decode())
    if not path:
        raise HTTPException(status_code=410, detail="File audio đã hết hạn, hãy tạo job mới")
    return _mp3_response(path, "HIT")
