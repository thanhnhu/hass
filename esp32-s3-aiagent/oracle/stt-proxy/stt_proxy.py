"""Wyoming speech-to-text proxy: Gemini first, local Whisper as fallback.

Home Assistant's Assist pipeline has a single STT engine and no fallback. This server speaks the same
Wyoming protocol as wyoming-faster-whisper, so HA can use it as its STT engine. Audio is sent to Gemini,
which hears Vietnamese far better than Whisper `small` and rarely invents "subscribe"-style sentences from
noise. If Gemini fails, is slow, or is out of quota, the same audio goes to the local Whisper server.
"""
import array
import asyncio
import base64
import io
import json
import math
import os
import time
import urllib.error
import urllib.request
import wave

BIND = os.environ.get("STT_PROXY_BIND", "100.92.183.123")
PORT = int(os.environ.get("STT_PROXY_PORT", "10301"))
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_STT_MODEL", "gemini-3.5-flash-lite")
GEMINI_TIMEOUT = float(os.environ.get("GEMINI_STT_TIMEOUT", "8"))
# Gemini answers in ~1-2 s but sometimes stalls for 8 s+; after this long a second model is asked too.
GEMINI_BACKUP_MODEL = os.environ.get("GEMINI_STT_BACKUP_MODEL", "gemini-3.1-flash-lite")
HEDGE_AFTER = float(os.environ.get("STT_HEDGE_AFTER", "2.5"))
QUOTA_COOLDOWN = float(os.environ.get("STT_QUOTA_COOLDOWN", "900"))
WHISPER_HOST = os.environ.get("WHISPER_HOST", "127.0.0.1")
WHISPER_PORT = int(os.environ.get("WHISPER_PORT", "10300"))
WHISPER_TIMEOUT = float(os.environ.get("WHISPER_TIMEOUT", "15"))
# Sent instead of an empty transcript when every engine failed, so the router can say "nói lại giúp em"
# instead of the assistant going silent (an empty transcript means "nobody spoke").
STT_ERROR_TEXT = "[stt-error]"
# Naming the smart speaker and asking for an empty answer made Gemini turn noise into commands ("Bật tivi", "Tắt điều hòa").
NO_SPEECH = "[không có lời nói]"
PROMPT = (
    "Chép lại nguyên văn lời nói tiếng Việt trong đoạn âm thanh. Chỉ trả về đúng những từ nghe được, không đoán thêm, "
    "không giải thích. Nếu không có giọng người nói (chỉ có tiếng ồn, tiếng bíp, nhạc hoặc im lặng) thì trả về đúng: "
    + NO_SPEECH
)
# The first half second holds the board's own beep. The quietest real command so far peaked at 620.
SKIP_START = 0.5
MIN_LEVEL = float(os.environ.get("STT_MIN_LEVEL", "250"))
INFO = {
    "asr": [{
        "name": "gemini-stt-proxy", "description": "Gemini speech-to-text with Whisper fallback",
        "attribution": {"name": "Google Gemini / faster-whisper", "url": "https://ai.google.dev"},
        "installed": True, "version": "1.0",
        "models": [{
            "name": GEMINI_MODEL, "description": "Gemini, fallback Whisper",
            "attribution": {"name": "Google Gemini", "url": "https://ai.google.dev"},
            "installed": True, "languages": ["vi"], "version": "1.0",
        }],
    }],
    "tts": [], "handle": [], "intent": [], "wake": [], "mic": [], "snd": [],
}

_gemini_paused_until = 0.0


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


async def read_event(reader):
    line = await reader.readline()
    if not line:
        return None
    header = json.loads(line)
    data = header.get("data") or {}
    if header.get("data_length"):
        data = json.loads(await reader.readexactly(header["data_length"]))
    payload = await reader.readexactly(header["payload_length"]) if header.get("payload_length") else b""
    return header["type"], data, payload


def encode_event(kind, data=None, payload=b""):
    body = json.dumps(data or {}, ensure_ascii=False).encode()
    header = {"type": kind, "version": "1.5.0", "data_length": len(body)}
    if payload:
        header["payload_length"] = len(payload)
    return json.dumps(header).encode() + b"\n" + body + payload


def to_wav(pcm, rate, width, channels):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


def gemini_transcribe(wav_bytes, model=None):
    payload = {"contents": [{"parts": [
        {"text": PROMPT},
        {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav_bytes).decode()}},
    ]}], "generationConfig": {"temperature": 0}}
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model or GEMINI_MODEL}:generateContent",
        data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
    with urllib.request.urlopen(request, timeout=GEMINI_TIMEOUT) as response:
        result = json.loads(response.read())
    parts = (result.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    text = " ".join(part.get("text", "") for part in parts).strip().strip('"“”')
    return "" if text.startswith(NO_SPEECH[:10]) else text


def loudest(pcm, audio_format):
    """Loudest 100 ms (RMS) after the beep; 0 for a recording that ends before that."""
    if audio_format["width"] != 2:
        return float("inf")
    samples = array.array("h", pcm[:len(pcm) // 2 * 2])
    rate = audio_format["rate"] * audio_format["channels"]
    step = rate // 10
    return max((math.sqrt(sum(x * x for x in samples[i:i + step]) / step)
                for i in range(int(SKIP_START * rate), len(samples) - step + 1, step)), default=0)


async def whisper_transcribe(pcm, audio_format, language):
    reader, writer = await asyncio.wait_for(asyncio.open_connection(WHISPER_HOST, WHISPER_PORT), 5)
    try:
        writer.write(encode_event("transcribe", {"language": language}))
        writer.write(encode_event("audio-start", audio_format))
        for start in range(0, len(pcm), 32000):
            writer.write(encode_event("audio-chunk", audio_format, pcm[start:start + 32000]))
        writer.write(encode_event("audio-stop"))
        await writer.drain()
        while True:
            event = await asyncio.wait_for(read_event(reader), WHISPER_TIMEOUT)
            if event is None:
                raise RuntimeError("whisper closed the connection")
            if event[0] == "transcript":
                return (event[1].get("text") or "").strip()
    finally:
        writer.close()


async def transcribe(pcm, audio_format, language):
    global _gemini_paused_until
    started = time.time()
    seconds = len(pcm) / max(1, audio_format["rate"] * audio_format["width"] * audio_format["channels"])
    level = loudest(pcm, audio_format)
    if level < MIN_LEVEL:
        log(f"{seconds:.1f}s audio without speech (level {level:.0f})")
        return ""
    # Whisper runs in parallel so a slow or failing Gemini call does not add Whisper's time on top.
    whisper_task = asyncio.create_task(whisper_transcribe(pcm, audio_format, language))
    if GEMINI_KEY and time.time() >= _gemini_paused_until:
        try:
            wav_bytes = to_wav(pcm, audio_format["rate"], audio_format["width"], audio_format["channels"])
            text, model = await gemini_hedged(wav_bytes)
            whisper_task.cancel()
            log(f"{model} {seconds:.1f}s audio in {time.time() - started:.1f}s: {text[:100]!r}")
            return text
        except urllib.error.HTTPError as error:
            if error.code in (429, 403):
                _gemini_paused_until = time.time() + QUOTA_COOLDOWN
            log(f"gemini HTTP {error.code}, using whisper")
        except Exception as error:
            log(f"gemini {type(error).__name__}, using whisper")
    text = await whisper_task
    log(f"whisper {seconds:.1f}s audio in {time.time() - started:.1f}s: {text[:100]!r}")
    return text


async def gemini_hedged(wav_bytes):
    """Primary Gemini model, plus the backup model if the primary is still busy after HEDGE_AFTER s."""
    loop = asyncio.get_running_loop()

    async def run(model):
        return await loop.run_in_executor(None, gemini_transcribe, wav_bytes, model), model

    pending = {asyncio.ensure_future(run(GEMINI_MODEL))}
    deadline = loop.time() + GEMINI_TIMEOUT + 1
    done, pending = await asyncio.wait(pending, timeout=HEDGE_AFTER)
    if not done and GEMINI_BACKUP_MODEL:
        log(f"{GEMINI_MODEL} slow, also asking {GEMINI_BACKUP_MODEL}")
        pending.add(asyncio.ensure_future(run(GEMINI_BACKUP_MODEL)))
    error = None
    while True:
        for task in done:
            try:
                result = task.result()
            except Exception as task_error:
                error = error or task_error
                continue
            for other in pending:
                other.cancel()
            return result
        if not pending:
            raise error or TimeoutError()
        done, pending = await asyncio.wait(pending, timeout=max(0, deadline - loop.time()),
                                           return_when=asyncio.FIRST_COMPLETED)
        if not done:
            raise TimeoutError()


async def handle(reader, writer):
    audio, audio_format, language = bytearray(), {"rate": 16000, "width": 2, "channels": 1}, "vi"
    try:
        while (event := await read_event(reader)) is not None:
            kind, data, payload = event
            if kind == "describe":
                writer.write(encode_event("info", INFO))
            elif kind == "transcribe":
                language = data.get("language") or "vi"
            elif kind == "audio-start":
                audio.clear()
                audio_format = {key: data.get(key, audio_format[key]) for key in ("rate", "width", "channels")}
            elif kind == "audio-chunk":
                audio.extend(payload)
            elif kind == "audio-stop":
                try:
                    text = await transcribe(bytes(audio), audio_format, language)
                except Exception as error:
                    log(f"transcription failed: {type(error).__name__}: {error}")
                    text = STT_ERROR_TEXT
                writer.write(encode_event("transcript", {"text": text, "language": language}))
                audio.clear()
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError, json.JSONDecodeError):
        pass
    finally:
        writer.close()


async def main():
    server = await asyncio.start_server(handle, BIND, PORT)
    log(f"stt proxy on {BIND}:{PORT}, gemini={GEMINI_MODEL if GEMINI_KEY else 'off'}, fallback whisper {WHISPER_HOST}:{WHISPER_PORT}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
