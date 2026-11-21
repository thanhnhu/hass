import json
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("RUNNER_TOKEN", "t")
import runner  # noqa: E402


class RunnerTests(unittest.TestCase):
    def setUp(self):
        runner._state.update(running=None, process=None, session_id=None, finished_at=0, last=None, logged_in=True)

    def test_summary_line_is_used_for_speech(self):
        result = "Đã cài **htop** bằng apt.\n\nTÓM TẮT: Đã cài htop, gõ htop để dùng."
        self.assertEqual(runner.spoken_summary(result), "Đã cài htop, gõ htop để dùng.")
        self.assertEqual(runner.spoken_summary("## Xong\n`ok`"), "Xong ok")

    def test_busy_while_running_and_resume_only_when_recent(self):
        with patch.object(runner.threading, "Thread") as thread:
            self.assertEqual(runner.start("a", False)["status"], "started")
            self.assertEqual(runner.start("b", False)["status"], "busy")
            runner._state.update(running=None, session_id="s1", finished_at=runner.time.time())
            self.assertTrue(runner.start("c", False)["resumed"])
            runner._state.update(running=None)
            self.assertFalse(runner.start("d", True)["resumed"])
            runner._state.update(running=None, finished_at=runner.time.time() - runner.RESUME_WINDOW - 1)
            self.assertFalse(runner.start("e", False)["resumed"])
            self.assertEqual(thread.call_args.kwargs["args"], ("e", None, None))

    def test_command_resumes_session_and_blocks_secrets(self):
        command = runner.build_command("cài htop", "s1")
        self.assertEqual(command[1:3], ["-p", "cài htop"])
        self.assertIn("--resume", command)
        self.assertIn("Read(/etc/claude-runner.env)", command)
        self.assertNotIn("--resume", runner.build_command("x", None))

    def test_child_does_not_receive_ha_token_and_result_is_reported(self):
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({"result": "TÓM TẮT: Xong.", "is_error": False, "session_id": "s2"}), "")
        with patch.dict(os.environ, {"HA_TOKEN": "secret"}), \
                patch.object(runner.subprocess, "Popen", return_value=process) as popen, \
                patch.object(runner, "ha_call") as ha_call:
            runner.run_task("kiểm tra", None)
        self.assertNotIn("HA_TOKEN", popen.call_args.kwargs["env"])
        self.assertEqual(runner._state["session_id"], "s2")
        self.assertEqual(runner._state["last"]["summary"], "Xong.")
        announce = ha_call.call_args_list[0].args
        self.assertEqual(announce[:2], ("tts", "speak"))
        self.assertEqual(announce[2]["message"], "Claude báo: Xong.")

    def test_telegram_task_replies_in_chat_not_on_speaker(self):
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({"result": "RAM trống 19 GiB.\nTÓM TẮT: Còn 19 GiB.", "is_error": False}), "")
        with patch.object(runner.subprocess, "Popen", return_value=process), \
                patch.object(runner, "ha_call") as ha_call, patch.object(runner, "telegram_send") as send:
            runner.run_task("kiểm tra RAM", None, 42)
        ha_call.assert_not_called()
        chat_id, text = send.call_args.args
        self.assertEqual(chat_id, 42)
        self.assertIn("RAM trống 19 GiB.", text)

    def test_voice_task_is_read_aloud_and_telegram_only_as_fallback(self):
        with patch.object(runner, "TELEGRAM_NOTIFY_CHAT", 7), patch.object(runner, "ha_call", return_value=True) as ha_call,                 patch.object(runner, "telegram_send", return_value=True) as send:
            runner.report("kiểm tra RAM", True, "Chi tiết..." + chr(10) + "TÓM TẮT: Còn 19 GiB.")
        self.assertEqual([call.args[:2] for call in ha_call.call_args_list], [("tts", "speak")])
        self.assertEqual(ha_call.call_args.args[2]["message"], "Claude báo: Còn 19 GiB.")
        send.assert_not_called()
        with patch.object(runner, "TELEGRAM_NOTIFY_CHAT", 7), patch.object(runner, "ha_call", return_value=False),                 patch.object(runner, "telegram_send", return_value=True) as send:
            runner.report("kiểm tra RAM", True, "TÓM TẮT: Còn 19 GiB.")
        self.assertEqual(send.call_args.args[0], 7)

    def test_telegram_task_is_answered_only_in_telegram(self):
        with patch.object(runner, "ha_call") as ha_call, patch.object(runner, "telegram_send", return_value=True) as send:
            runner.report("kiểm tra RAM", True, "TÓM TẮT: Còn 19 GiB.", 42)
        ha_call.assert_not_called()
        self.assertEqual(send.call_args.args[0], 42)

    def test_failure_is_announced_as_error(self):
        process = MagicMock(returncode=0)
        process.communicate.return_value = (json.dumps({"result": "Not logged in · Please run /login", "is_error": True}), "")
        with patch.object(runner.subprocess, "Popen", return_value=process), patch.object(runner, "ha_call") as ha_call:
            runner.run_task("kiểm tra", None)
        self.assertIn("gặp lỗi", ha_call.call_args_list[0].args[2]["message"])
        self.assertIsNone(runner._state["running"])
        self.assertFalse(runner.status()["logged_in"])


if __name__ == "__main__":
    unittest.main()
