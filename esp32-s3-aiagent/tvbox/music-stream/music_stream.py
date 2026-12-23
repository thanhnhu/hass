"""YouTube search and MP3 stream for the TV box; runs on a residential IP that YouTube does not block."""
import glob
import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8788
STALE_EXTRACT_AGE = 1800
CANDIDATES = 3
FIRST_AUDIO_TIMEOUT = 20
ID_RE = re.compile(r"[A-Za-z0-9_-]{6,20}")
# The Bluetooth speaker is whatever MPD plays to, so there is only one place to change it.
MPD_CONF = os.environ.get("MPD_CONF", "/DATA/AppData/tvbox-speaker/mpd.conf")
SINK_RE = re.compile(r'sink\s+"bluez_output\.((?:[0-9A-Fa-f]{2}_){5}[0-9A-Fa-f]{2})')
STREAMS_REMEMBERED = 20
# First id of a /stream request -> {"state": "starting", "playing" (audio is being delivered), "ended" or "failed"}.
_streams = {}


def speaker_connected():
    """Is the Bluetooth speaker connected? None when that cannot be told."""
    try:
        with open(MPD_CONF, encoding="utf-8") as conf:
            address = SINK_RE.search(conf.read()).group(1).upper()
        output = subprocess.run(
            ["busctl", "get-property", "org.bluez", f"/org/bluez/hci0/dev_{address}", "org.bluez.Device1", "Connected"],
            capture_output=True, text=True, timeout=4,
        )
    except (OSError, AttributeError, subprocess.SubprocessError) as error:
        print(f"speaker check failed: {type(error).__name__}", flush=True)
        return None
    connected = {"b true": True, "b false": False}.get(output.stdout.strip())
    if connected is None:
        print(f"speaker check failed: {output.stderr.strip()[:200]}", flush=True)
    return connected


def remember_stream(video_id):
    """State of a new stream, for the caller to keep up to date. An older stream of the same song keeps its own,
    so its end does not hide the new one."""
    _streams.pop(video_id, None)
    stream = _streams[video_id] = {"state": "starting"}
    while len(_streams) > STREAMS_REMEMBERED:
        _streams.pop(next(iter(_streams)))
    return stream


def clean_stale_extracts():
    """yt-dlp is a PyInstaller binary that unpacks ~40 MB into $TMPDIR/_MEIxxxx on every run and only
    removes it on a clean exit. Leftovers from killed runs once filled the service's private /tmp
    (370 MB), after which every search failed instantly with 404."""
    for path in glob.glob(os.path.join(tempfile.gettempdir(), "_MEI*")):
        try:
            if time.time() - os.path.getmtime(path) > STALE_EXTRACT_AGE:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def results(source, count):
    lines = subprocess.run(
        ["yt-dlp", "--no-warnings", "--no-cache-dir", "--flat-playlist", "--playlist-items", f"1-{count}",
         "--print", "%(id)s|%(title)s", source],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip().splitlines()
    found = []
    for line in lines:
        video_id, _, title = line.partition("|")
        if ID_RE.fullmatch(video_id):
            found.append({"id": video_id, "title": title})
    return found


def search(query):
    """Up to CANDIDATES results, best first. No audio probe: /stream falls back to the next one instead."""
    clean_stale_extracts()
    # YouTube Music's "songs" tab returns the song itself; plain YouTube search often returns TV shows
    # or vlogs with the same words in the title (e.g. "hẹn hò" -> a dating show).
    songs = f"https://music.youtube.com/search?q={urllib.parse.quote_plus(query)}#songs"
    found = results(songs, CANDIDATES)
    if len(found) < CANDIDATES:
        seen = {item["id"] for item in found}
        found += [item for item in results(f"ytsearch{CANDIDATES}:{query} bài hát", CANDIDATES) if item["id"] not in seen]
    return found[:CANDIDATES]


def start_pipeline(video_id):
    downloader = subprocess.Popen(
        ["yt-dlp", "--no-warnings", "--no-cache-dir", "-q", "-f", "bestaudio[ext=m4a]/bestaudio", "-o", "-",
         f"https://www.youtube.com/watch?v={video_id}"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    encoder = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vn", "-f", "mp3", "-b:a", "128k", "pipe:1"],
        stdin=downloader.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    downloader.stdout.close()
    return downloader, encoder


def stop_pipeline(processes):
    # SIGTERM first: a SIGKILLed yt-dlp leaves its 40 MB unpack directory behind in /tmp.
    for process in processes:
        process.terminate()
    for process in processes:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def first_audio(encoder):
    """First chunk of encoded audio, or b"" if the source produced nothing within FIRST_AUDIO_TIMEOUT."""
    ready, _, _ = select.select([encoder.stdout], [], [], FIRST_AUDIO_TIMEOUT)
    return os.read(encoder.stdout.fileno(), 16384) if ready else b""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/health":
            return self.send_json(200, {"ok": True})
        if url.path == "/speaker":
            return self.send_json(200, {"connected": speaker_connected()})
        if url.path.startswith("/stream-state/"):
            return self.send_json(200, {"state": _streams.get(url.path.split("/")[2], {}).get("state", "unknown")})
        if url.path == "/search":
            query = urllib.parse.parse_qs(url.query).get("q", [""])[0].strip()
            if not query:
                return self.send_json(400, {"error": "missing q"})
            found = search(query)
            if not found:
                return self.send_json(404, {"error": "not found"})
            return self.send_json(200, {**found[0], "candidates": [item["id"] for item in found]})
        if url.path.startswith("/stream/"):
            alternates = urllib.parse.parse_qs(url.query).get("alt", [""])[0].split(",")
            return self.stream([url.path.split("/")[2], *alternates])
        self.send_json(404, {"error": "not found"})

    def stream(self, video_ids):
        """Stream the first candidate that actually produces audio; skip blocked/removed videos."""
        video_ids = [item for item in video_ids if ID_RE.fullmatch(item)][:CANDIDATES]
        if not video_ids:
            return self.send_json(400, {"error": "bad id"})
        state = remember_stream(video_ids[0])
        for attempt, video_id in enumerate(video_ids, start=1):
            processes = start_pipeline(video_id)
            chunk = first_audio(processes[1])
            if not chunk:
                stop_pipeline(processes)
                print(f"stream {video_id} produced no audio (attempt {attempt}/{len(video_ids)})", flush=True)
                continue
            print(f"stream {video_id} playing (attempt {attempt}/{len(video_ids)})", flush=True)
            state["state"] = "playing"
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            try:
                while chunk:
                    self.wfile.write(chunk)
                    chunk = processes[1].stdout.read(16384)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                stop_pipeline(processes)
                # Otherwise the next request for this song looks answered before anybody has fetched it.
                state["state"] = "ended"
            return
        state["state"] = "failed"
        self.send_json(404, {"error": "no playable source"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
