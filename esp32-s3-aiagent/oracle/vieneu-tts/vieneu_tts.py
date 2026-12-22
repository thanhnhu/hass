"""Wyoming text-to-speech server for VieNeu-TTS v3 Nano (https://github.com/pnnbao97/VieNeu-TTS).

Home Assistant adds it as a Wyoming integration next to Piper; the Assist pipeline picks the engine and voice.
Sentences are sent as soon as each one is ready, so long answers start about as fast as short ones.
"""
import asyncio
import json
import os
import re
import time
import unicodedata

import numpy as np

BIND = os.environ.get("VIENEU_BIND", "100.92.183.123")
PORT = int(os.environ.get("VIENEU_PORT", "10210"))
THREADS = int(os.environ.get("VIENEU_THREADS", "2"))  # with other programs busy on the 4 cores, 2 beat 3 and 4
STEPS = int(os.environ.get("VIENEU_STEPS", "8"))
DEFAULT_VOICE = os.environ.get("VIENEU_VOICE", "my-duyen")
CHUNK_BYTES = 4096
MIN_SENTENCE = 25  # shorter pieces are joined with the next one: a lone "Dạ." sounds cut off


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def slug(name):
    text = unicodedata.normalize("NFD", name.replace("Đ", "D").replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c)).lower().replace(" ", "-")


def sentences(text):
    pieces, current = [], ""
    for part in re.split(r"(?<=[.!?;:…])\s+", re.sub(r"\s+", " ", text).strip()):
        current = f"{current} {part}".strip()
        if len(current) >= MIN_SENTENCE:
            pieces.append(current)
            current = ""
    if current:
        if pieces and len(current) < MIN_SENTENCE:
            pieces[-1] += " " + current
        else:
            pieces.append(current)
    return pieces


async def read_event(reader):
    line = await reader.readline()
    if not line:
        return None
    header = json.loads(line)
    data = header.get("data") or {}
    if header.get("data_length"):
        data = {**data, **json.loads(await reader.readexactly(header["data_length"]))}
    payload = await reader.readexactly(header["payload_length"]) if header.get("payload_length") else b""
    return header["type"], data, payload


def encode_event(kind, data=None, payload=b""):
    body = json.dumps(data or {}, ensure_ascii=False).encode()
    header = {"type": kind, "version": "1.5.2", "data_length": len(body)}
    if payload:
        header["payload_length"] = len(payload)
    return json.dumps(header).encode() + b"\n" + body + payload


class Server:
    def __init__(self, engine):
        self.engine = engine
        self.rate = engine.sample_rate
        self.voices = {slug(name): name for name in engine._preset_voices}
        self.lock = asyncio.Lock()  # one sentence at a time

    def info(self):
        credit = {"name": "VieNeu-TTS", "url": "https://github.com/pnnbao97/VieNeu-TTS"}
        return {"asr": [], "handle": [], "intent": [], "wake": [], "mic": [], "snd": [], "tts": [{
            "name": "vieneu", "description": "VieNeu-TTS v3 Nano", "attribution": credit, "installed": True,
            "version": "3.9.0", "supports_synthesize_streaming": True,
            "voices": [{"name": key, "description": name, "attribution": credit, "installed": True,
                        "version": "3", "languages": ["vi"]} for key, name in self.voices.items()],
        }]}

    def speak(self, text, voice):
        audio = np.asarray(self.engine.infer(text, voice=self.voices[voice]), dtype=np.float32).reshape(-1)
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    async def synthesize(self, writer, text, voice):
        voice = voice if voice in self.voices else DEFAULT_VOICE
        audio_format = {"rate": self.rate, "width": 2, "channels": 1}
        started, first, size = time.time(), None, 0
        writer.write(encode_event("audio-start", audio_format))
        async with self.lock:
            for sentence in sentences(text):
                pcm = await asyncio.get_running_loop().run_in_executor(None, self.speak, sentence, voice)
                first = first or time.time() - started
                size += len(pcm)
                for start in range(0, len(pcm), CHUNK_BYTES):
                    writer.write(encode_event("audio-chunk", audio_format, pcm[start:start + CHUNK_BYTES]))
                await writer.drain()
        writer.write(encode_event("audio-stop"))
        log(f"{voice} {len(text)} chars, {size / 2 / self.rate:.1f}s speech, first {first or 0:.2f}s, all {time.time() - started:.2f}s")

    async def handle(self, reader, writer):
        streaming, text, voice = False, "", None
        try:
            while (event := await read_event(reader)) is not None:
                kind, data, _ = event
                if kind == "describe":
                    writer.write(encode_event("info", self.info()))
                elif kind == "ping":
                    writer.write(encode_event("pong", data))
                elif kind == "synthesize-start":
                    streaming, text, voice = True, "", (data.get("voice") or {}).get("name")
                elif kind == "synthesize-chunk":
                    text += data.get("text", "")
                elif kind == "synthesize-stop":
                    await self.synthesize(writer, text, voice)
                    writer.write(encode_event("synthesize-stopped"))
                    streaming = False
                elif kind == "synthesize" and not streaming:  # inside a stream it only repeats the chunks
                    await self.synthesize(writer, data.get("text", ""), (data.get("voice") or {}).get("name"))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, json.JSONDecodeError):
            pass
        except Exception as error:
            log(f"synthesis failed: {type(error).__name__}: {error}")
            writer.write(encode_event("error", {"text": str(error)[:200], "code": type(error).__name__}))
        finally:
            writer.close()


async def main():
    from vieneu import Vieneu
    engine = Vieneu(mode="v3nano", threads=THREADS, steps=STEPS)
    service = Server(engine)
    service.speak("Dạ, em nghe.", DEFAULT_VOICE)  # warm up
    server = await asyncio.start_server(service.handle, BIND, PORT)
    log(f"vieneu tts on {BIND}:{PORT}, voices {', '.join(service.voices)}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
