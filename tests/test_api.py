import fakeredis
import pytest
from fastapi.testclient import TestClient

from app import jobs, main, tts
from app.config import settings


@pytest.fixture
def fake_redis():
    return fakeredis.FakeAsyncRedis()


@pytest.fixture
def calls(monkeypatch):
    calls = []

    async def fake_chunk(text, opts):
        calls.append((text, opts))
        return f"<{text}>".encode()

    monkeypatch.setattr(tts, "synthesize_chunk", fake_chunk)
    return calls


@pytest.fixture
def client(fake_redis, calls, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "audio_dir", str(tmp_path))
    main.app.dependency_overrides[main.get_redis] = lambda: fake_redis
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def run_worker_once(client, fake_redis):
    """Chạy worker cho một job trong hàng đợi, dùng event loop của TestClient."""

    async def step():
        item = await fake_redis.lpop(jobs.QUEUE_KEY)
        await jobs.process_job(fake_redis, item.decode())

    client.portal.call(step)


def test_health(client):
    r = client.get("/health").json()
    assert r["redis"] is True and r["jobs_in_queue"] == 0


def test_voices_has_vietnamese_and_multilingual(client):
    voices = client.get("/voices").json()
    types = {v["type"] for v in voices}
    assert {"vietnamese", "multilingual"} <= types
    assert len(voices) >= 10


def test_tts_returns_mp3_and_caches(client, calls):
    body = {"text": "Xin chào Việt Nam"}
    r1 = client.post("/tts", json=body)
    assert r1.status_code == 200
    assert r1.headers["content-type"] == "audio/mpeg"
    assert r1.headers["x-cache"] == "MISS"
    assert r1.content == "<Xin chào Việt Nam>".encode()
    r2 = client.post("/tts", json=body)
    assert r2.headers["x-cache"] == "HIT"
    assert len(calls) == 1


def test_options_are_passed_to_engine(client, calls):
    body = {"text": "Xin chào", "voice": "vi-VN-NamMinhNeural", "speed": 1.5, "pitch": -10, "volume": 20}
    assert client.post("/tts", json=body).status_code == 200
    opts = calls[0][1]
    assert (opts.voice, opts.rate_str, opts.pitch_str, opts.volume_str) == (
        "vi-VN-NamMinhNeural", "+50%", "-10Hz", "+20%",
    )


def test_different_options_are_different_cache_entries(client):
    client.post("/tts", json={"text": "Xin chào", "pitch": 0})
    assert client.post("/tts", json={"text": "Xin chào", "pitch": 10}).headers["x-cache"] == "MISS"


@pytest.mark.parametrize(
    "body",
    [
        {"text": "   "},
        {"text": "a" * (settings.sync_max_chars + 1)},
        {"text": "Xin chào", "voice": "khong-co-giong-nay"},
        {"text": "Xin chào", "speed": 5},
        {"text": "Xin chào", "pitch": 100},
        {"text": "Xin chào", "volume": -90},
    ],
)
def test_invalid_input(client, body):
    assert client.post("/tts", json=body).status_code == 422


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_requests", 2)
    assert client.post("/tts", json={"text": "một"}).status_code == 200
    assert client.post("/jobs", json={"text": "hai"}).status_code == 202
    assert client.post("/tts", json={"text": "ba"}).status_code == 429


def test_engine_error_returns_502(client, monkeypatch):
    async def boom(*a):
        raise RuntimeError("mất mạng")

    monkeypatch.setattr(tts, "synthesize_chunk", boom)
    assert client.post("/tts", json={"text": "lỗi"}).status_code == 502


def test_long_text_job_flow(client, fake_redis, calls, monkeypatch):
    monkeypatch.setattr(settings, "chunk_max_chars", 50)
    text = " ".join(f"Đây là câu số {i}." for i in range(40))  # ~700 ký tự
    r = client.post("/jobs", json={"text": text, "voice": "en-US-AvaMultilingualNeural", "speed": 0.8})
    assert r.status_code == 202
    job = r.json()
    assert job["status"] == "queued" and job["queue_position"] == 1 and job["chunks_total"] > 5

    assert client.get(f"/jobs/{job['job_id']}/audio").status_code == 409
    run_worker_once(client, fake_redis)

    done = client.get(f"/jobs/{job['job_id']}").json()
    assert done["status"] == "done" and done["progress"] == 100
    assert done["chunks_done"] == done["chunks_total"] == len(calls)
    audio = client.get(done["audio_url"])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert audio.content == b"".join(f"<{c}>".encode() for c, _ in calls)

    again = client.post("/jobs", json={"text": text, "voice": "en-US-AvaMultilingualNeural", "speed": 0.8}).json()
    assert again["status"] == "done"  # lấy từ cache, không xếp hàng lại


def test_job_failure_is_reported(client, fake_redis, monkeypatch):
    async def boom(*a):
        raise RuntimeError("mất mạng")

    monkeypatch.setattr(tts, "synthesize_chunk", boom)
    job = client.post("/jobs", json={"text": "Xin chào"}).json()
    run_worker_once(client, fake_redis)
    j = client.get(f"/jobs/{job['job_id']}").json()
    assert j["status"] == "failed" and "mất mạng" in j["error"]


def test_unknown_job_404(client):
    assert client.get("/jobs/khongton tai").status_code == 404


def test_job_text_limit(client):
    assert client.post("/jobs", json={"text": "a" * (settings.job_max_chars + 1)}).status_code == 422


def test_split_text_respects_limit_and_keeps_content():
    text = "Câu một. Câu hai rất dài " + "chữ " * 300 + "kết thúc! Câu ba?\nDòng mới"
    chunks = tts.split_text(text, 100)
    assert all(len(c) <= 100 for c in chunks)
    assert " ".join(chunks).split() == text.split()


def test_speed_strings():
    assert tts.VoiceOptions(speed=1.25).rate_str == "+25%"
    assert tts.VoiceOptions(speed=0.8).rate_str == "-20%"
    assert tts.VoiceOptions(pitch=-5).pitch_str == "-5Hz"


def test_index_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "Chuyển văn bản thành giọng nói" in r.text
