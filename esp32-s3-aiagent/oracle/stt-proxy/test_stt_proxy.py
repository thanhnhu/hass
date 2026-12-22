import array
import asyncio
import io
import json
import unittest
import urllib.error
from unittest import mock
from unittest.mock import patch

import stt_proxy


FORMAT = {"rate": 16000, "width": 2, "channels": 1}


def tone(level, seconds):
    return array.array("h", [level, -level] * int(8000 * seconds)).tobytes()


class FakeReader:
    def __init__(self, data):
        self.stream = asyncio.StreamReader()
        self.stream.feed_data(data)
        self.stream.feed_eof()


class FakeWriter:
    def __init__(self):
        self.data = b""

    def write(self, chunk):
        self.data += chunk

    async def drain(self):
        pass

    def close(self):
        pass


def session(*events):
    return b"".join(stt_proxy.encode_event(*event) for event in events)


def replies(raw):
    out, rest = [], raw
    while rest:
        line, rest = rest.split(b"\n", 1)
        header = json.loads(line)
        data, rest = json.loads(rest[:header["data_length"]]), rest[header["data_length"]:]
        out.append((header["type"], data))
    return out


class ProxyTests(unittest.TestCase):
    def run_session(self, raw):
        async def go():
            writer = FakeWriter()
            await stt_proxy.handle(FakeReader(raw).stream, writer)
            return replies(writer.data)
        return asyncio.run(go())

    def setUp(self):
        stt_proxy._gemini_paused_until = 0
        stt_proxy.GEMINI_KEY = "k"

    def test_describe_advertises_vietnamese_asr(self):
        (kind, data), = self.run_session(session(("describe",)))
        self.assertEqual(kind, "info")
        self.assertIn("vi", data["asr"][0]["models"][0]["languages"])

    def transcribe_session(self):
        fmt = {"rate": 16000, "width": 2, "channels": 1}
        return session(("transcribe", {"language": "vi"}), ("audio-start", fmt),
                       ("audio-chunk", fmt, tone(1000, 1)), ("audio-stop",))

    def test_gemini_answer_wins_over_parallel_whisper(self):
        async def whisper(pcm, fmt, language):
            await asyncio.sleep(0.05)
            return "whisper text"
        with patch.object(stt_proxy, "gemini_transcribe", return_value="bật máy lọc") as gemini, \
                patch.object(stt_proxy, "whisper_transcribe", side_effect=whisper):
            result = self.run_session(self.transcribe_session())
        self.assertEqual(result, [("transcript", {"text": "bật máy lọc", "language": "vi"})])
        self.assertTrue(gemini.call_args.args[0].startswith(b"RIFF"))

    def test_quota_error_falls_back_to_whisper_and_pauses_gemini(self):
        async def whisper(pcm, fmt, language):
            return "bật quạt"
        error = urllib.error.HTTPError("u", 429, "quota", {}, None)
        with patch.object(stt_proxy, "gemini_transcribe", side_effect=error) as gemini, \
                patch.object(stt_proxy, "whisper_transcribe", side_effect=whisper):
            first = self.run_session(self.transcribe_session())
            second = self.run_session(self.transcribe_session())
        self.assertEqual(first[0][1]["text"], "bật quạt")
        self.assertEqual(second[0][1]["text"], "bật quạt")
        self.assertEqual(gemini.call_count, 1)

    def test_slow_primary_gemini_is_hedged_with_backup_model(self):
        import time as real_time

        def gemini(wav, model):
            if model == stt_proxy.GEMINI_MODEL:
                real_time.sleep(0.5)
                return "chậm"
            return "bật quạt xoay"

        async def whisper(pcm, fmt, language):
            await asyncio.sleep(2)
            return "whisper"
        with patch.object(stt_proxy, "HEDGE_AFTER", 0.05), patch.object(stt_proxy, "gemini_transcribe", side_effect=gemini), \
                patch.object(stt_proxy, "whisper_transcribe", side_effect=whisper):
            result = self.run_session(self.transcribe_session())
        self.assertEqual(result[0][1]["text"], "bật quạt xoay")

    def test_total_failure_returns_empty_transcript(self):
        async def whisper(pcm, fmt, language):
            raise ConnectionRefusedError
        with patch.object(stt_proxy, "gemini_transcribe", side_effect=TimeoutError) as gemini, \
                patch.object(stt_proxy, "whisper_transcribe", side_effect=whisper):
            result = self.run_session(self.transcribe_session())
        self.assertEqual(result[0][1]["text"], stt_proxy.STT_ERROR_TEXT)
        gemini.assert_called_once()


class SilenceTest(unittest.TestCase):
    def run_with(self, pcm):
        async def gemini(_):
            return "bật tivi", "model"

        async def whisper(*_):
            await asyncio.sleep(5)

        with mock.patch.object(stt_proxy, "gemini_hedged", gemini), mock.patch.object(stt_proxy, "GEMINI_KEY", "x"), \
                mock.patch.object(stt_proxy, "whisper_transcribe", whisper), mock.patch.object(stt_proxy, "log"):
            return asyncio.run(stt_proxy.transcribe(pcm, FORMAT, "vi"))

    def test_beep_then_silence_is_no_command(self):
        self.assertEqual(self.run_with(tone(10000, 0.4) + tone(20, 2)), "")

    def test_cut_off_recording_is_no_command(self):
        self.assertEqual(self.run_with(tone(10000, 0.3)), "")

    def test_quiet_speech_still_counts(self):
        self.assertEqual(self.run_with(tone(10000, 0.4) + tone(620, 1)), "bật tivi")


class GeminiAnswerTest(unittest.TestCase):
    def answer(self, text):
        body = json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode()
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(body)):
            return stt_proxy.gemini_transcribe(b"")

    def test_no_speech_marker_becomes_empty(self):
        self.assertEqual(self.answer("[không có lời nói]\n"), "")

    def test_text_is_kept(self):
        self.assertEqual(self.answer('"Tắt nhạc đi."\n'), "Tắt nhạc đi.")


if __name__ == "__main__":
    unittest.main()
