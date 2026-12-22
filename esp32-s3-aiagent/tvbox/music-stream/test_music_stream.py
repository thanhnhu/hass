import os
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import music_stream


class SpeakerTests(unittest.TestCase):
    def check(self, conf, stdout="", stderr="", error=None):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "mpd.conf")
            with open(path, "w", encoding="utf-8") as file:
                file.write(conf)
            run = MagicMock(return_value=MagicMock(stdout=stdout, stderr=stderr), side_effect=error)
            with patch.object(music_stream, "MPD_CONF", path), patch.object(music_stream.subprocess, "run", run):
                return music_stream.speaker_connected(), run

    CONF = 'audio_output {\n    type "pulse"\n    sink "bluez_output.AA_BB_CC_DD_EE_FF.1"\n}'

    def test_reads_the_speaker_mpd_uses(self):
        connected, run = self.check(self.CONF, "b true\n")
        self.assertIs(connected, True)
        self.assertIn("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF", run.call_args.args[0])
        self.assertIs(self.check(self.CONF, "b false\n")[0], False)

    def test_unknown_is_not_reported_as_disconnected(self):
        self.assertIsNone(self.check(self.CONF, "", "Transport endpoint is not connected")[0])
        self.assertIsNone(self.check('sink "alsa_output.hdmi"')[0])
        self.assertIsNone(self.check(self.CONF, error=subprocess.TimeoutExpired("busctl", 4))[0])
        with patch.object(music_stream, "MPD_CONF", "/does/not/exist"):
            self.assertIsNone(music_stream.speaker_connected())


class StreamStateTests(unittest.TestCase):
    def play(self, chunks):
        """Run Handler.stream with one fake pipeline per candidate; each delivers the given first chunk."""
        handler = MagicMock()
        encoders = [MagicMock(stdout=MagicMock(read=MagicMock(return_value=b""))) for _ in chunks]
        with patch.object(music_stream, "start_pipeline", side_effect=[(MagicMock(), item) for item in encoders]), \
                patch.object(music_stream, "first_audio", side_effect=chunks), patch.object(music_stream, "stop_pipeline"):
            music_stream.Handler.stream(handler, ["aaaaaa1", "bbbbbb2"][:len(chunks)])
        return music_stream._streams["aaaaaa1"]

    def test_state_follows_the_audio(self):
        self.assertEqual(self.play([b"mp3"]), "playing")
        self.assertEqual(self.play([b"", b"mp3"]), "playing")
        self.assertEqual(self.play([b"", b""]), "failed")

    def test_only_recent_streams_are_remembered(self):
        for number in range(music_stream.STREAMS_REMEMBERED + 5):
            music_stream.remember_stream(f"video{number:03d}", "playing")
        self.assertEqual(len(music_stream._streams), music_stream.STREAMS_REMEMBERED)


if __name__ == "__main__":
    unittest.main()
