"""Runs voice-requested tasks with Claude Code in the background, one at a time.

The voice router posts tasks here ("Claude ơi, ..."). When Claude Code finishes, a short summary is
announced on the ESP32 satellite and the full result is pushed to the phone through Home Assistant.
Listens on localhost only and requires a shared bearer token.
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RUNNER_PORT", "8790"))
BIND = os.environ.get("RUNNER_BIND", "127.0.0.1")
TOKEN = os.environ.get("RUNNER_TOKEN", "")
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", os.path.expanduser("~/.local/bin/claude"))
WORKDIR = os.environ.get("CLAUDE_WORKDIR", os.path.expanduser("~/voice-claude"))
MODEL = os.environ.get("CLAUDE_MODEL", "")
TASK_TIMEOUT = int(os.environ.get("TASK_TIMEOUT", "1200"))
RESUME_WINDOW = int(os.environ.get("RESUME_WINDOW", "1800"))
HA_URL = os.environ.get("HA_URL", "").rstrip("/")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
# voice-router reads results aloud: it knows the current voice, waits until nobody is speaking and opens the mic
# afterwards. Its /announce accepts the same shared token.
ROUTER_URL = os.environ.get("ROUTER_URL", "http://100.92.183.123:8787").rstrip("/")
NOTIFY_SERVICE = os.environ.get("NOTIFY_SERVICE", "mobile_app_sm_a556e")
# Tasks sent from Telegram are answered in that chat instead of on the speaker.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
# Voice tasks ("Jarvis ơi") report to this chat; Home Assistant is the fallback.
TELEGRAM_NOTIFY_CHAT = int(os.environ.get("TELEGRAM_NOTIFY_CHAT", "0") or 0) or None

VOICE_PROMPT = (
    "Yêu cầu này được nói qua loa thông minh và chuyển thành chữ bằng nhận dạng giọng nói, có thể sai chính tả; "
    "hãy đoán ý hợp lý nhất. Không có ai để hỏi lại trong lúc làm, hãy tự quyết định và làm cho xong. "
    "Cuối câu trả lời, viết một dòng bắt đầu bằng 'TÓM TẮT:' gồm tối đa bốn câu ngắn tiếng Việt, đủ ý để nghe là hiểu, không markdown, "
    "để đọc lên loa. Không bao giờ in token, mật khẩu hay nội dung file env ra kết quả."
)
# Speed bumps against catastrophic commands; the real guard rails are in CLAUDE.md.
DISALLOWED_TOOLS = [
    "Bash(rm -rf /:*)", "Bash(sudo rm -rf /:*)", "Bash(mkfs:*)", "Bash(sudo mkfs:*)", "Bash(dd:*)", "Bash(sudo dd:*)",
    "Bash(reboot:*)", "Bash(sudo reboot:*)", "Bash(shutdown:*)", "Bash(sudo shutdown:*)", "Bash(sudo poweroff:*)",
    "Bash(sudo systemctl stop claude-runner:*)", "Bash(sudo systemctl stop voice-router:*)",
    "Bash(sudo iptables -F:*)", "Bash(sudo ufw:*)", "Bash(passwd:*)", "Bash(sudo passwd:*)",
    "Read(/etc/voice-router.env)", "Read(/etc/claude-runner.env)",
]
# Only what Claude Code needs; the runner's own HA token is never passed to it.
CHILD_ENV_KEYS = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "TERM", "CLAUDE_CODE_OAUTH_TOKEN")

_lock = threading.Lock()
_state = {"running": None, "process": None, "session_id": None, "finished_at": 0, "last": None,
          # False after Claude Code answered "Not logged in"; the router then stops delegating to it.
          "logged_in": True}
# The wording changes between Claude Code versions: "Not logged in · Please run /login", later "Failed to
# authenticate: this login reached its time limit ... Run `claude auth login`".
NOT_LOGGED_IN_RE = re.compile(
    r"not logged in|please run /login|failed to authenticate|claude auth login|claude setup-token|invalid api key"
    r"|oauth token has expired", re.IGNORECASE)
LOGGED_OUT_SPEECH = ("Claude trên máy chủ đã hết hạn đăng nhập nên em chưa làm được việc này, "
                     "anh đăng nhập lại Claude giúp em nhé.")
VIETNAMESE_RE = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.IGNORECASE)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def ha_call(domain, service, data):
    if not (HA_URL and HA_TOKEN):
        log("HA_URL/HA_TOKEN missing, cannot report")
        return False
    request = urllib.request.Request(
        f"{HA_URL}/api/services/{domain}/{service}", data=json.dumps(data).encode(), method="POST",
        headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=20).read()
        return True
    except Exception as error:
        log(f"HA {domain}.{service} failed: {type(error).__name__}: {error}")
        return False


def announce(text):
    """True when the board reads it aloud."""
    request = urllib.request.Request(
        f"{ROUTER_URL}/announce", data=json.dumps({"text": text, "listen": True}).encode(), method="POST",
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=120).read()  # may wait for a conversation to finish
        return True
    except Exception as error:
        log(f"announcement failed: {type(error).__name__}: {error}")
        return False


def spoken_summary(result):
    match = re.search(r"TÓM TẮT:\s*(.+)", result or "", flags=re.IGNORECASE | re.DOTALL)
    text = match.group(1) if match else (result or "")
    text = re.sub(r"[*_#`>|]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:600] or "Claude Code đã xong nhưng không có kết quả."


def sounds_foreign(text):
    """True for a sentence that is not Vietnamese. The Vietnamese voice turns it into gibberish: an English
    login error read aloud was taken for Thai."""
    words = text.split()
    return len(words) >= 5 and sum(bool(VIETNAMESE_RE.search(word)) for word in words) < len(words) / 5


def speech_for(ok, result):
    """(sentence to read aloud, True when the full text should go to Telegram because it cannot be read)."""
    if not ok and NOT_LOGGED_IN_RE.search(result or ""):
        return LOGGED_OUT_SPEECH, False
    summary = spoken_summary(result)
    if sounds_foreign(summary):
        return ("Claude đã làm xong, nhưng kết quả không phải tiếng Việt nên em gửi qua Telegram." if ok else
                "Claude gặp lỗi nên chưa làm xong, em gửi chi tiết qua Telegram."), True
    return f"Claude báo: {summary}" if ok else f"Claude báo: Claude Code gặp lỗi: {summary}", False


def telegram_send(chat_id, text):
    """True when Telegram accepted every part of the message."""
    if not (TELEGRAM_BOT_TOKEN and chat_id):
        return False
    for start in range(0, max(len(text), 1), 4000):
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", method="POST",
            data=json.dumps({"chat_id": chat_id, "text": text[start:start + 4000]}).encode(),
            headers={"Content-Type": "application/json"})
        try:
            if not json.loads(urllib.request.urlopen(request, timeout=20).read()).get("ok"):
                return False
        except Exception as error:
            log(f"telegram send failed: {type(error).__name__}")
            return False
    return True


def report(task, ok, result, telegram_chat_id=None):
    """Asked by voice: read the summary aloud on the board speaker (Telegram, then a Home Assistant phone
    notification, only if it cannot be read aloud). Asked in Telegram: answer in that chat."""
    prefix = "✅ Claude Code xong" if ok else "❌ Claude Code gặp lỗi"
    message = prefix + ": " + task[:80] + chr(10) * 2 + (result or spoken_summary(result))
    if telegram_chat_id:
        if not telegram_send(telegram_chat_id, message):
            ha_call("notify", NOTIFY_SERVICE, {"title": f"Claude Code: {task[:60]}", "message": message[:3000]})
        return
    speech, unreadable = speech_for(ok, result)
    spoken = announce(speech)
    if spoken and not unreadable:
        return
    if not spoken:
        log("speaker unavailable, sending the result to Telegram instead")
    if not telegram_send(TELEGRAM_NOTIFY_CHAT, message):
        ha_call("notify", NOTIFY_SERVICE, {"title": f"Claude Code: {task[:60]}", "message": message[:3000]})


def build_command(task, session_id):
    command = [CLAUDE_BIN, "-p", task, "--output-format", "json", "--permission-mode", "bypassPermissions",
               "--append-system-prompt", VOICE_PROMPT, "--disallowedTools", *DISALLOWED_TOOLS]
    if MODEL:
        command += ["--model", MODEL]
    if session_id:
        command += ["--resume", session_id]
    return command


def run_task(task, session_id, telegram_chat_id=None):
    env = {key: os.environ[key] for key in CHILD_ENV_KEYS if key in os.environ}
    started = time.time()
    ok, result, new_session = False, "", session_id
    try:
        process = subprocess.Popen(build_command(task, session_id), cwd=WORKDIR, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        with _lock:
            _state["process"] = process
        try:
            stdout, stderr = process.communicate(timeout=TASK_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            raise RuntimeError(f"quá {TASK_TIMEOUT // 60} phút nên đã dừng")
        if process.returncode < 0:
            raise RuntimeError("đã bị huỷ")
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError:
            raise RuntimeError((stderr or stdout or "không đọc được kết quả").strip()[-300:])
        result = data.get("result") or ""
        ok = not data.get("is_error")
        with _lock:
            _state["logged_in"] = ok or not NOT_LOGGED_IN_RE.search(result)
        if not _state["logged_in"]:
            _state["auth_failed_at"] = time.time()
            log("Claude Code is logged out: run `claude setup-token` (or /login) as ubuntu")
        new_session = data.get("session_id") or session_id
    except Exception as error:
        result = str(error)
    finally:
        with _lock:
            _state.update(running=None, process=None, finished_at=time.time(), session_id=new_session,
                          last={"task": task, "ok": ok, "result": result, "summary": spoken_summary(result),
                                "seconds": round(time.time() - started)})
    log(f"done ok={ok} {time.time() - started:.0f}s | {task[:80]} -> {result[:200]!r}")
    report(task, ok, result, telegram_chat_id)


def start(task, new_session, telegram_chat_id=None):
    with _lock:
        if _state["running"]:
            return {"status": "busy", "task": _state["running"]["task"]}
        recent = time.time() - _state["finished_at"] < RESUME_WINDOW
        session_id = None if new_session or not recent else _state["session_id"]
        _state["running"] = {"task": task, "started": time.time()}
    log(f"start resume={bool(session_id)} | {task[:120]}")
    threading.Thread(target=run_task, args=(task, session_id, telegram_chat_id), daemon=True).start()
    return {"status": "started", "resumed": bool(session_id)}


CREDENTIALS_FILE = os.path.expanduser("~/.claude/.credentials.json")


def has_credentials():
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")) or os.path.exists(CREDENTIALS_FILE)


def credentials_changed_since_failure():
    try:
        return os.path.getmtime(CREDENTIALS_FILE) > _state.get("auth_failed_at", 0)
    except OSError:
        return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))


def status():
    with _lock:
        running = _state["running"]
        if not has_credentials():
            _state["logged_in"] = False
        elif not _state["logged_in"] and credentials_changed_since_failure():
            _state["logged_in"] = True  # someone logged in again; try Claude Code once more
        payload = {"last": _state["last"], "logged_in": _state["logged_in"]}
        if _state["last"]:
            payload["last_age"] = round(time.time() - _state["finished_at"])
        if running:
            payload["running"] = {"task": running["task"], "seconds": round(time.time() - running["started"])}
        return payload


def check_login():
    """Ask Claude Code itself at startup, so that the first voice request after a restart is not promised a
    result it cannot get. A long-lived token in the environment is trusted as it is."""
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return
    try:
        env = {key: os.environ[key] for key in CHILD_ENV_KEYS if key in os.environ}
        output = subprocess.run([CLAUDE_BIN, "auth", "status"], env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30).stdout
        logged_out = json.loads(output).get("loggedIn") is False
    except Exception as error:
        log(f"login check skipped: {type(error).__name__}")
        return
    if logged_out:
        with _lock:
            _state.update(logged_in=False, auth_failed_at=time.time())
        log("Claude Code is logged out: run `claude setup-token` (or /login) as ubuntu")


def cancel():
    with _lock:
        process = _state["process"]
    if process is None:
        return {"status": "idle"}
    process.terminate()
    return {"status": "cancelled"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        return bool(TOKEN) and self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def do_GET(self):
        if self.path == "/health":
            return self.send_json(200, {"ok": True})
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if self.path == "/status":
            return self.send_json(200, status())
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if not self.authorized():
            return self.send_json(401, {"error": "unauthorized"})
        if self.path == "/cancel":
            return self.send_json(200, cancel())
        if self.path != "/task":
            return self.send_json(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length) if 0 < length <= 65536 else b"{}")
        except (ValueError, json.JSONDecodeError):
            return self.send_json(400, {"error": "invalid json"})
        task = str(request.get("text", "")).strip() if isinstance(request, dict) else ""
        if not task:
            return self.send_json(400, {"error": "empty task"})
        chat_id = request.get("telegram_chat_id")
        self.send_json(200, start(task, bool(request.get("new")), chat_id if isinstance(chat_id, int) else None))


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("RUNNER_TOKEN is required")
    os.makedirs(WORKDIR, exist_ok=True)
    log(f"claude runner on {BIND}:{PORT}, workdir {WORKDIR}")
    threading.Thread(target=check_login, daemon=True).start()
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
