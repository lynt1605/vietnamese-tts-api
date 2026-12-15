# API chuyển văn bản tiếng Việt thành giọng nói

API nhận văn bản tiếng Việt (ngắn hoặc rất dài) và trả về file MP3. Dùng **FastAPI**, engine **edge-tts** (giọng Microsoft, miễn phí, không cần API key) và **Redis**.

Redis được dùng cho 3 việc:

- **Hàng đợi job:** văn bản dài được đưa vào hàng đợi (`tts:queue`), worker chạy nền xử lý và cập nhật tiến độ vào Redis.
- **Cache audio:** cùng văn bản và cùng tuỳ chọn giọng thì lần sau trả ngay (header `X-Cache: HIT`), không tạo lại. File MP3 lưu trên đĩa, Redis giữ chỉ mục có thời hạn 7 ngày.
- **Giới hạn request:** mặc định 30 request / 60 giây cho mỗi IP, vượt quá trả về `429`.

> edge-tts cần máy có Internet tới `speech.platform.bing.com`.

## Chạy bằng Docker

```bash
docker compose up --build
```

Lệnh này chạy 3 dịch vụ: `api` (cổng 8000), `worker` (xử lý văn bản dài) và `redis`. Mở tài liệu API tại http://localhost:8000/docs

## Trang web để thử

Mở http://localhost:8000/ (hoặc địa chỉ trên Render): dán văn bản, chọn giọng, tốc độ, cao độ, âm lượng rồi bấm **Đọc**. Văn bản trên 3000 ký tự sẽ tự chuyển sang chế độ xử lý nền và hiện thanh tiến độ.

## Deploy miễn phí lên Render

Repo có sẵn file `render.yaml` tạo 2 dịch vụ miễn phí: web `tts-api` và Redis `tts-redis` (Render Key Value).

1. Đăng nhập https://dashboard.render.com bằng GitHub.
2. Chọn **New** > **Blueprint**, cấp quyền cho repo này rồi chọn nó.
3. Bấm **Apply**. Sau khoảng 3 đến 5 phút, mở địa chỉ `https://tts-api-xxxx.onrender.com`.

Lưu ý gói miễn phí: dịch vụ ngủ sau 15 phút không dùng (lần gọi đầu tiên chờ khoảng 1 phút), worker chạy chung trong tiến trình API (`RUN_WORKER_IN_API=true`), file MP3 lưu tạm và mất khi dịch vụ khởi động lại.

## Tuỳ chọn giọng đọc

Áp dụng cho cả `POST /tts` và `POST /jobs`:

| Trường | Giá trị | Mặc định |
|---|---|---|
| `voice` | Xem `GET /voices` | `vi-VN-HoaiMyNeural` |
| `speed` | 0.5 (chậm) đến 2.0 (nhanh) | 1.0 |
| `pitch` | -50 đến +50 (Hz). Âm là giọng trầm hơn, dương là cao hơn | 0 |
| `volume` | -50 đến +50 (%) | 0 |

Giọng có sẵn (`GET /voices`):

- **Tiếng Việt chuẩn:** `vi-VN-HoaiMyNeural` (nữ), `vi-VN-NamMinhNeural` (nam). Đây là 2 giọng tiếng Việt duy nhất mà Microsoft cung cấp.
- **Đa ngôn ngữ (multilingual):** 12 giọng nam và nữ như `en-US-AvaMultilingualNeural`, `en-US-AndrewMultilingualNeural`... Các giọng này đọc được tiếng Việt nhưng có thể hơi lơ lớ. Kết hợp với `speed`, `pitch`, `volume` để tạo thêm nhiều kiểu giọng.

## Văn bản ngắn: `POST /tts` (trả MP3 ngay)

Tối đa 3000 ký tự.

```bash
curl -X POST http://localhost:8000/tts \
  -H "Content-Type: application/json" \
  -d '{"text": "Xin chào các bạn.", "voice": "vi-VN-NamMinhNeural", "speed": 1.2, "pitch": -5}' \
  --output speech.mp3
```

## Văn bản dài: `POST /jobs` (xử lý nền)

Tối đa 500.000 ký tự (cấu hình được). Văn bản được chia thành các đoạn khoảng 2000 ký tự theo ranh giới câu, đọc từng đoạn rồi ghép thành một file MP3.

**1. Tạo job**

```bash
curl -X POST http://localhost:8000/jobs \
  -H "Content-Type: application/json" \
  -d '{"text": "... văn bản rất dài ...", "voice": "vi-VN-HoaiMyNeural", "speed": 1.0}'
```

```json
{"job_id": "3f2a...", "status": "queued", "progress": 0, "chunks_done": 0, "chunks_total": 42, "queue_position": 1, "audio_url": null}
```

Gửi file văn bản thay vì gõ tay:

```bash
jq -Rs '{text: ., voice: "vi-VN-HoaiMyNeural"}' truyen.txt | \
  curl -X POST http://localhost:8000/jobs -H "Content-Type: application/json" -d @-
```

**2. Theo dõi tiến độ:** `GET /jobs/{job_id}`. Trạng thái: `queued`, `processing`, `done`, `failed`. Trường `progress` là phần trăm.

**3. Tải file:** khi `status` là `done`, tải tại `GET /jobs/{job_id}/audio`:

```bash
curl http://localhost:8000/jobs/3f2a.../audio --output sach-noi.mp3
```

## Tất cả endpoint

| Endpoint | Mô tả |
|---|---|
| `POST /tts` | Văn bản ngắn, trả về `audio/mpeg` |
| `POST /jobs` | Văn bản dài, trả về `202` và `job_id` |
| `GET /jobs/{id}` | Trạng thái và tiến độ job |
| `GET /jobs/{id}/audio` | Tải MP3 khi job xong (`409` nếu chưa xong) |
| `GET /voices` | Danh sách giọng |
| `GET /health` | Kiểm tra Redis và số job đang chờ |

Mã lỗi: `422` dữ liệu không hợp lệ, `429` quá nhiều request, `502` engine TTS lỗi (ví dụ mất mạng), `404` không có job.

## Chạy không dùng Docker

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# cần Redis đang chạy, ví dụ: docker run -d -p 6379:6379 redis:7-alpine
uvicorn app.main:app --reload    # terminal 1
python -m app.worker             # terminal 2
```

## Chạy test

Test dùng `fakeredis` và giả lập engine TTS nên không cần Redis hay Internet:

```bash
pip install -r requirements-dev.txt
pytest
```

## Cấu trúc

```
app/
  main.py     # FastAPI: endpoint, kiểm tra đầu vào
  tts.py      # danh sách giọng, chia văn bản, gọi edge-tts
  jobs.py     # hàng đợi job bằng Redis
  worker.py   # worker chạy nền: python -m app.worker
  storage.py  # lưu file MP3, cache và rate limit bằng Redis
  config.py   # cấu hình từ biến môi trường
  static/     # trang web thử nghiệm
render.yaml   # cấu hình deploy lên Render
tests/
```
