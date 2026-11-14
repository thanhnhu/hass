"""Telegram front-end for the voice router: chat with the home assistant and Claude Code by text.

Long-polls the Bot API, forwards messages from allowed chats to the router (same brain as the voice
pipeline, with source=telegram) and replies with the answer. Unknown chats only get their chat ID back,
so the owner can add it to TELEGRAM_ALLOWED_CHATS.
"""
import base64
import json
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ALLOWED = {int(item) for item in os.environ.get("TELEGRAM_ALLOWED_CHATS", "").replace(" ", "").split(",") if item.lstrip("-").isdigit()}
ROUTER_URL = os.environ.get("ROUTER_URL", "http://100.92.183.123:8787").rstrip("/")
ROUTER_TOKEN = os.environ.get("ROUTER_TOKEN", "")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_STT_MODEL = os.environ.get("GEMINI_STT_MODEL", "gemini-3.5-flash-lite")
WHISPER_HOST = os.environ.get("WHISPER_HOST", "127.0.0.1")
WHISPER_PORT = int(os.environ.get("WHISPER_PORT", "10300"))
HISTORY_MESSAGES = 8
HISTORY_TTL = 1800

HELP = (
    "Nhắn chữ hoặc gửi tin nhắn thoại, như nói với loa: \"bật máy lọc\", \"trong phòng bao nhiêu độ\", \"giá vàng\", "
    "\"xổ số miền Bắc hôm qua\", \"phát nhạc Sơn Tùng\"...\n\n"
    "Claude Code trên VPS:\n"
    "/claude <việc cần làm> (hoặc \"Claude ơi, ...\") - kết quả sẽ nhắn lại ở đây\n"
    "/status - Claude đang làm gì / kết quả gần nhất\n"
    "/cancel - huỷ việc Claude đang làm\n"
    "/new - quên ngữ cảnh hội thoại"
)
COMMAND_TEXT = {"/status": "Claude ơi, xong chưa", "/cancel": "Claude ơi, dừng lại"}

_history = {}
_history_lock = threading.Lock()
_warned = {}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def api(method, payload, timeout=20):
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{TOKEN}/{method}", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())["result"]


def send(chat_id, text):
    text = text or "(không có câu trả lời)"
    for start in range(0, len(text), 4000):
        try:
            api("sendMessage", {"chat_id": chat_id, "text": text[start:start + 4000]})
        except Exception as error:
            log(f"send failed to {chat_id}: {type(error).__name__}")


def wyoming_transcribe(pcm, rate=16000):
    """Speech to text with the same Whisper server the voice pipeline uses (Wyoming protocol)."""
    def event(sock, kind, data=None, payload=b""):
        body = json.dumps(data or {}).encode()
        header = {"type": kind, "data_length": len(body)}
        if payload:
            header["payload_length"] = len(payload)
        sock.sendall(json.dumps(header).encode() + b"\n" + body + payload)

    with socket.create_connection((WHISPER_HOST, WHISPER_PORT), timeout=60) as sock:
        audio = {"rate": rate, "width": 2, "channels": 1}
        event(sock, "transcribe", {"language": "vi"})
        event(sock, "audio-start", audio)
        for start in range(0, len(pcm), 32000):
            event(sock, "audio-chunk", audio, pcm[start:start + 32000])
        event(sock, "audio-stop")
        reader = sock.makefile("rb")
        while True:
            line = reader.readline()
            if not line:
                raise RuntimeError("whisper closed the connection")
            header = json.loads(line)
            data = json.loads(reader.read(header["data_length"])) if header.get("data_length") else header.get("data", {})
            if header.get("payload_length"):
                reader.read(header["payload_length"])
            if header["type"] == "transcript":
                return (data.get("text") or "").strip()


def gemini_transcribe(audio, mime_type):
    payload = {"contents": [{"parts": [
        {"text": "Chép lại chính xác lời nói tiếng Việt trong đoạn ghi âm. Chỉ trả về đúng câu đã nói, không thêm gì khác."},
        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio).decode()}},
    ]}], "generationConfig": {"temperature": 0}}
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_STT_MODEL}:generateContent",
        data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
    with urllib.request.urlopen(request, timeout=30) as response:
        parts = json.loads(response.read())["candidates"][0]["content"]["parts"]
    return " ".join(part.get("text", "") for part in parts).strip()


def voice_to_text(file_id):
    """Telegram voice note -> text. Gemini hears Vietnamese far better than the local Whisper `small`
    model (which turned "bật máy lọc không khí" into "bựng mấy do không thể"); Whisper is the fallback."""
    path = api("getFile", {"file_id": file_id})["file_path"]
    with urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/{path}", timeout=30) as response:
        audio = response.read()
    if GEMINI_KEY:
        try:
            return gemini_transcribe(audio, "audio/ogg")
        except Exception as error:
            log(f"gemini transcription failed, using whisper: {type(error).__name__}")
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                         input=audio, capture_output=True, timeout=60, check=True).stdout
    return wyoming_transcribe(pcm)


def ask_router(chat_id, messages):
    headers = {"Content-Type": "application/json"}
    if ROUTER_TOKEN:
        headers["Authorization"] = f"Bearer {ROUTER_TOKEN}"
    request = urllib.request.Request(
        f"{ROUTER_URL}/v1/chat/completions", method="POST", headers=headers,
        data=json.dumps({"model": "voice-router", "messages": messages, "source": "telegram",
                         "telegram_chat_id": chat_id}).encode())
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())["choices"][0]["message"]["content"]


def history_for(chat_id):
    with _history_lock:
        stamp, messages = _history.get(chat_id, (0, []))
        return list(messages) if time.time() - stamp < HISTORY_TTL else []


def remember(chat_id, messages):
    with _history_lock:
        _history[chat_id] = (time.time(), messages[-HISTORY_MESSAGES:])


def handle(message):
    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()
    sender = message.get("from") or {}
    if chat_id not in ALLOWED:
        log(f"unauthorized chat {chat_id} (@{sender.get('username', '?')}, {sender.get('first_name', '')}): {text[:40]!r}")
        if time.time() - _warned.get(chat_id, 0) > 3600:
            _warned[chat_id] = time.time()
            send(chat_id, f"Chat ID của bạn là {chat_id}. Chat này chưa được cấp quyền điều khiển.")
        return
    voice = message.get("voice") or message.get("audio")
    if not text and voice:
        try:
            api("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=5)
            text = voice_to_text(voice["file_id"])
        except Exception as error:
            log(f"voice transcription failed: {type(error).__name__}: {error}")
            return send(chat_id, "Dạ, em chưa nghe được tin nhắn thoại này, bạn thử lại hoặc nhắn chữ nhé.")
        if not text:
            return send(chat_id, "Dạ, em không nghe rõ, bạn nói lại giúp em nhé.")
        send(chat_id, f"🎙️ {text}")
    if not text:
        # Stickers, photos... used to be dropped silently, which looked like the bot was down.
        return send(chat_id, "Dạ, em chỉ đọc được tin nhắn chữ và tin nhắn thoại thôi ạ.")
    command = text.split()[0].split("@")[0].lower()
    if command in ("/start", "/help"):
        return send(chat_id, HELP)
    if command == "/new":
        remember(chat_id, [])
        return send(chat_id, "Đã quên ngữ cảnh, bắt đầu hội thoại mới.")
    text = COMMAND_TEXT.get(command, text)
    try:
        api("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=5)
    except Exception:
        pass
    messages = history_for(chat_id) + [{"role": "user", "content": text}]
    try:
        reply = ask_router(chat_id, messages)
    except Exception as error:
        log(f"router failed: {type(error).__name__}: {error}")
        return send(chat_id, "Router đang lỗi, bạn thử lại sau nhé.")
    remember(chat_id, messages + [{"role": "assistant", "content": reply}])
    log(f"{chat_id} | {text[:60]!r} -> {reply[:80]!r}")
    send(chat_id, reply)


def main():
    if not TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN is required")
    # Messages queued while OpenClaw/this bot was offline are dropped instead of being executed late.
    api("deleteWebhook", {"drop_pending_updates": True})
    me = api("getMe", {})
    log(f"telegram bot @{me.get('username')} polling, allowed chats: {sorted(ALLOWED) or 'none yet'}")
    offset = None
    pool = ThreadPoolExecutor(max_workers=4)
    while True:
        try:
            updates = api("getUpdates", {"timeout": 50, "offset": offset, "allowed_updates": ["message"]}, timeout=60)
        except urllib.error.HTTPError as error:
            log(f"getUpdates HTTP {error.code}")
            time.sleep(10 if error.code == 409 else 5)
            continue
        except Exception as error:
            log(f"getUpdates failed: {type(error).__name__}")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            if "message" in update:
                pool.submit(handle, update["message"])


if __name__ == "__main__":
    main()
