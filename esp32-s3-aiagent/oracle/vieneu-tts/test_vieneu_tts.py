import asyncio
import json
import unittest

import numpy as np

import vieneu_tts as tts


class FakeEngine:
    sample_rate = 24000
    _preset_voices = {"Mỹ Duyên": {}, "Đức Trí": {}}

    def __init__(self):
        self.calls = []

    def infer(self, text, voice):
        self.calls.append((text, voice))
        return np.zeros(2400, np.float32)


class Tests(unittest.TestCase):
    def test_sentences_are_split_but_short_ones_are_joined(self):
        self.assertEqual(tts.sentences("Dạ. Em bật đèn phòng khách rồi ạ. Bạn cần gì nữa không ạ? Vâng."),
                         ["Dạ. Em bật đèn phòng khách rồi ạ.", "Bạn cần gì nữa không ạ? Vâng."])
        self.assertEqual(tts.sentences("Giá 1.290.000 đồng"), ["Giá 1.290.000 đồng"])
        self.assertEqual(tts.sentences("  "), [])

    def talk(self, *events):
        async def run():
            engine = FakeEngine()
            server = await asyncio.start_server(tts.Server(engine).handle, "127.0.0.1", 0)
            reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
            for event in events:
                writer.write(tts.encode_event(*event))
            writer.write_eof()
            answers = []
            while (event := await tts.read_event(reader)) is not None:
                answers.append(event)
            writer.close()
            server.close()
            return engine, answers
        return asyncio.run(run())

    def test_info_lists_ascii_voice_ids(self):
        _, answers = self.talk(("describe",))
        program = answers[0][1]["tts"][0]
        self.assertTrue(program["supports_synthesize_streaming"])
        self.assertEqual([v["name"] for v in program["voices"]], ["my-duyen", "duc-tri"])

    def test_streaming_request_is_spoken_once(self):
        voice = {"voice": {"name": "duc-tri"}}
        engine, answers = self.talk(("synthesize-start", voice), ("synthesize-chunk", {"text": "Xin "}),
                                    ("synthesize-chunk", {"text": "chào."}), ("synthesize", {"text": "Xin chào.", **voice}),
                                    ("synthesize-stop",))
        self.assertEqual(engine.calls, [("Xin chào.", "Đức Trí")])
        kinds = [kind for kind, _, _ in answers]
        self.assertEqual((kinds[0], kinds[-2:]), ("audio-start", ["audio-stop", "synthesize-stopped"]))
        self.assertEqual(sum(len(payload) for _, _, payload in answers), 4800)

    def test_plain_request_and_unknown_voice(self):
        engine, _ = self.talk(("synthesize", {"text": "Xin chào.", "voice": {"name": "?"}}))
        self.assertEqual(engine.calls, [("Xin chào.", "Mỹ Duyên")])


if __name__ == "__main__":
    unittest.main()
