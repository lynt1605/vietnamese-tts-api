"""Tạo audio MP3 từ văn bản bằng edge-tts, có chia nhỏ văn bản dài."""
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import edge_tts

# Giọng bản địa tiếng Việt và các giọng "Multilingual" có thể đọc tiếng Việt (giọng hơi lơ lớ).
VOICES: dict[str, dict] = {
    "vi-VN-HoaiMyNeural": {"gender": "Nữ", "type": "vietnamese", "description": "Nữ, tiếng Việt chuẩn (miền Bắc)"},
    "vi-VN-NamMinhNeural": {"gender": "Nam", "type": "vietnamese", "description": "Nam, tiếng Việt chuẩn (miền Bắc)"},
    "en-US-AvaMultilingualNeural": {"gender": "Nữ", "type": "multilingual", "description": "Nữ, đa ngôn ngữ, giọng trẻ"},
    "en-US-EmmaMultilingualNeural": {"gender": "Nữ", "type": "multilingual", "description": "Nữ, đa ngôn ngữ, giọng vui tươi"},
    "fr-FR-VivienneMultilingualNeural": {"gender": "Nữ", "type": "multilingual", "description": "Nữ, đa ngôn ngữ, giọng nhẹ nhàng"},
    "de-DE-SeraphinaMultilingualNeural": {"gender": "Nữ", "type": "multilingual", "description": "Nữ, đa ngôn ngữ, giọng trầm ấm"},
    "pt-BR-ThalitaMultilingualNeural": {"gender": "Nữ", "type": "multilingual", "description": "Nữ, đa ngôn ngữ"},
    "en-US-AndrewMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ, giọng ấm"},
    "en-US-BrianMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ, giọng tự nhiên"},
    "en-AU-WilliamMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ"},
    "fr-FR-RemyMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ"},
    "de-DE-FlorianMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ"},
    "it-IT-GiuseppeMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ"},
    "ko-KR-HyunsuMultilingualNeural": {"gender": "Nam", "type": "multilingual", "description": "Nam, đa ngôn ngữ"},
}


@dataclass(frozen=True)
class VoiceOptions:
    voice: str = "vi-VN-HoaiMyNeural"
    speed: float = 1.0  # 0.5 đến 2.0
    pitch: int = 0  # Hz, -50 đến +50 (âm là trầm hơn)
    volume: int = 0  # %, -50 đến +50

    @property
    def rate_str(self) -> str:
        return f"{round((self.speed - 1.0) * 100):+d}%"

    @property
    def pitch_str(self) -> str:
        return f"{self.pitch:+d}Hz"

    @property
    def volume_str(self) -> str:
        return f"{self.volume:+d}%"


_SENTENCE_END = re.compile(r"(?<=[.!?…;:])\s+|\n+")


def split_text(text: str, max_chars: int) -> list[str]:
    """Chia văn bản dài thành các đoạn <= max_chars, ưu tiên cắt ở cuối câu."""
    sentences = [s.strip() for s in _SENTENCE_END.split(text) if s and s.strip()]
    pieces: list[str] = []
    for s in sentences:
        while len(s) > max_chars:  # câu quá dài: cắt theo dấu phẩy hoặc khoảng trắng
            cut = max(s.rfind(",", 0, max_chars), s.rfind(" ", 0, max_chars))
            if cut <= 0:
                cut = max_chars
            pieces.append(s[: cut + 1].strip())
            s = s[cut + 1 :].strip()
        if s:
            pieces.append(s)

    chunks: list[str] = []
    current = ""
    for p in pieces:
        if current and len(current) + 1 + len(p) > max_chars:
            chunks.append(current)
            current = p
        else:
            current = f"{current} {p}" if current else p
    if current:
        chunks.append(current)
    return chunks


async def synthesize_chunk(text: str, opts: VoiceOptions) -> bytes:
    communicate = edge_tts.Communicate(
        text, opts.voice, rate=opts.rate_str, pitch=opts.pitch_str, volume=opts.volume_str
    )
    audio = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError("TTS engine không trả về dữ liệu âm thanh")
    return bytes(audio)


ProgressCallback = Callable[[int, int], Awaitable[None]]


async def synthesize(
    text: str, opts: VoiceOptions, chunk_max_chars: int, on_progress: ProgressCallback | None = None
) -> bytes:
    """Đọc toàn bộ văn bản, ghép các đoạn MP3 lại thành một file."""
    chunks = split_text(text, chunk_max_chars)
    audio = bytearray()
    for i, chunk in enumerate(chunks, start=1):
        audio.extend(await synthesize_chunk(chunk, opts))
        if on_progress:
            await on_progress(i, len(chunks))
    return bytes(audio)
