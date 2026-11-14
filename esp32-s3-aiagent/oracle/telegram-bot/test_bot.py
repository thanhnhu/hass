import os
import unittest
from unittest.mock import patch

os.environ["TELEGRAM_ALLOWED_CHATS"] = "42"
import bot  # noqa: E402


def message(chat_id, text):
    return {"chat": {"id": chat_id}, "from": {"username": "u"}, "text": text}


class BotTests(unittest.TestCase):
    def setUp(self):
        bot._history.clear()
        bot._warned.clear()
        patcher = patch.object(bot, "api")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_unknown_chat_only_gets_its_id_once(self):
        with patch.object(bot, "send") as send, patch.object(bot, "ask_router") as router:
            bot.handle(message(7, "tắt điều hoà"))
            bot.handle(message(7, "tắt điều hoà"))
        router.assert_not_called()
        send.assert_called_once()
        self.assertIn("7", send.call_args.args[1])

    def test_allowed_chat_keeps_history_and_maps_commands(self):
        with patch.object(bot, "send") as send, patch.object(bot, "ask_router", return_value="Đã bật.") as router:
            bot.handle(message(42, "bật máy lọc"))
            bot.handle(message(42, "/status"))
        first, second = router.call_args_list
        self.assertEqual(first.args, (42, [{"role": "user", "content": "bật máy lọc"}]))
        self.assertEqual(second.args[1][-1], {"role": "user", "content": "Claude ơi, xong chưa"})
        self.assertEqual(len(second.args[1]), 3)
        self.assertEqual(send.call_args.args, (42, "Đã bật."))

    def test_voice_note_is_transcribed_echoed_and_answered(self):
        voice = {"chat": {"id": 42}, "from": {}, "voice": {"file_id": "f1"}}
        with patch.object(bot, "send") as send, patch.object(bot, "voice_to_text", return_value="bật máy lọc") as stt, \
                patch.object(bot, "ask_router", return_value="Dạ, đã bật.") as router:
            bot.handle(voice)
        stt.assert_called_once_with("f1")
        self.assertEqual(router.call_args.args[1][-1]["content"], "bật máy lọc")
        self.assertEqual([call.args[1] for call in send.call_args_list], ["🎙️ bật máy lọc", "Dạ, đã bật."])

    def test_non_text_messages_get_a_reply_instead_of_silence(self):
        with patch.object(bot, "send") as send, patch.object(bot, "ask_router") as router:
            bot.handle({"chat": {"id": 42}, "from": {}, "sticker": {}})
        router.assert_not_called()
        self.assertIn("tin nhắn chữ", send.call_args.args[1])

    def test_new_clears_history_and_router_errors_are_reported(self):
        with patch.object(bot, "send") as send, patch.object(bot, "ask_router", side_effect=TimeoutError):
            bot.handle(message(42, "/new"))
            bot.handle(message(42, "xin chào"))
        self.assertIn("Router đang lỗi", send.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
