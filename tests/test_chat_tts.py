import json
import os
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from Libs.chat_tts import (
    GOOGLE_TTS_URL,
    MAX_TTS_QUEUE,
    GoogleChatTTS,
    build_tts_url,
    format_chat_tts,
    format_gift_tts,
    format_like_tts,
    format_social_tts,
    split_tts_text,
)
from Libs.live_chat import ChatMessage, GiftMessage, LikeMessage, MemberMessage, SocialMessage
import TiktokStreamKeyGenerator as app_module


class ChatTTSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_url_and_formatting(self):
        url = build_tts_url("สวัสดีครับ", lang="th")
        self.assertTrue(url.startswith(GOOGLE_TTS_URL + "?"))
        self.assertIn("ie=UTF-8", url)
        self.assertIn("tl=th", url)
        self.assertIn("client=tw-ob", url)
        self.assertIn("q=", url)

        self.assertEqual(format_chat_tts("สมชาย", "สวัสดี"), "สวัสดี")
        self.assertEqual(format_chat_tts("🔥สมชาย🎮", "สวัสดีครับ😂😂 [smile]"), "สวัสดีครับ")
        self.assertEqual(format_chat_tts("สมชาย", "😂😂🔥 [smile]"), "")
        self.assertEqual(format_chat_tts("🔥💎", "หวัดดี"), "หวัดดี")
        self.assertEqual(format_gift_tts("🔥สมชาย🎮", "Rose🌹", 5), "สมชาย ส่ง Rose 5 ชิ้น")
        self.assertEqual(format_gift_tts("สมชาย", "Rose", 0), "สมชาย ส่ง Rose")
        self.assertEqual(format_social_tts("🔥สมชาย🎮", 1), "สมชาย กดติดตามคุณแล้ว")
        self.assertEqual(format_social_tts("สมชาย", 3), "สมชาย ได้แชร์ LIVE")
        self.assertEqual(format_like_tts("🔥สมชาย🎮"), "สมชาย กดไลก์แล้ว")

    def test_split_tts_text_chunks_long_input(self):
        long_text = " ".join(["สวัสดีครับ"] * 40)
        chunks = split_tts_text(long_text, max_chars=80)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 80)

    def test_google_chat_tts_queue_limit_and_stop(self):
        fetched = []
        tts = GoogleChatTTS(fetcher=lambda text, lang: fetched.append((text, lang)) or "")
        tts._busy = True  # Hold queue without spawning playback threads
        for i in range(MAX_TTS_QUEUE + 5):
            tts.enqueue(f"msg {i}")
        self.assertEqual(len(tts._queue), MAX_TTS_QUEUE)
        self.assertEqual(tts._queue[0][0], "msg 5")

        tts.enqueue("priority test", priority=True)
        self.assertEqual(tts._queue[0][0], "priority test")

        tts.set_volume(65)
        self.assertEqual(tts.volume(), 65)

        tts.stop()
        self.assertEqual(len(tts._queue), 0)
        self.assertFalse(tts._busy)

    def test_window_tts_controls_and_chat_filtering(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "config.json")
            with patch.object(app_module, "CONFIG_PATH", cfg_path), \
                 patch.object(app_module.StreamKeyGeneratorWindow, "ensure_device_identifiers", return_value=True), \
                 patch.object(app_module.StreamKeyGeneratorWindow, "start_device_initialization"), \
                 patch.object(app_module.StreamKeyGeneratorWindow, "refresh_account_info"), \
                 patch.object(app_module.StreamKeyGeneratorWindow, "load_game_tags"), \
                 patch.object(app_module.StreamKeyGeneratorWindow, "check_updates_on_startup"):
                window = app_module.StreamKeyGeneratorWindow()
                try:
                    with patch.object(window.chat_tts, "enqueue") as mock_enqueue:
                        # Test button works even with auto-TTS off
                        window.chat_tts_test_input.setText("ทดสอบเสียง")
                        window.test_chat_tts()
                        mock_enqueue.assert_called_once_with("ทดสอบเสียง", lang="th", priority=True)

                        # Auto-TTS off -> no enqueue on incoming chat
                        mock_enqueue.reset_mock()
                        window.chat_client = object()
                        chat_msg = ChatMessage("m1", "u1", "Alice", "alice", "Hello!", 1700000000, "r1")
                        gift_msg = GiftMessage("m2", "u2", "Bob", "bob", 1700000000, "r1", "g1", "Rose", 1, 3, True, "grp1", 1)
                        join_msg = MemberMessage("m3", "u3", "Carol", "carol", 1700000000, "r1", 1)
                        like_msg = LikeMessage("m4", "u4", "Dave", "dave", 1700000000, "r1", 5, 50)

                        window.on_chat_messages((window._chat_generation, [chat_msg]))
                        mock_enqueue.assert_not_called()

                        # Auto-TTS on -> enqueues chat, completed gift, follow, share, and first like per user; skips join & duplicate like
                        window.chat_tts_checkbox.setChecked(True)
                        window.chat_tts_volume_slider.setValue(75)
                        chat_msg2 = ChatMessage("m5", "u1", "Alice", "alice", "Hi again", 1700000000, "r1")
                        follow_msg = SocialMessage("m6", "u5", "Eve", "eve", 1700000000, "r1", 1)
                        share_msg = SocialMessage("m7", "u6", "Frank", "frank", 1700000000, "r1", 3)
                        like_msg2 = LikeMessage("m7b", "u4", "Dave", "dave", 1700000000, "r1", 10, 60)
                        window.on_chat_messages((window._chat_generation, [chat_msg2, gift_msg, follow_msg, share_msg, join_msg, like_msg, like_msg2]))

                        spoken_calls = [call.args[0] for call in mock_enqueue.call_args_list]
                        self.assertEqual(spoken_calls, [
                            "Hi again",
                            "Bob ส่ง Rose 3 ชิ้น",
                            "Eve กดติดตามคุณแล้ว",
                            "Frank ได้แชร์ LIVE",
                            "Dave กดไลก์แล้ว",
                        ])

                        # Own account events -> still displayed in chat, but skipped by TTS
                        mock_enqueue.reset_mock()
                        window.current_anchor_id = "owner_uid"
                        window.account_username.setText("@owner_handle")
                        self_chat = ChatMessage("m8", "owner_uid", "Owner", "other_name", "Self chat", 1700000000, "r1")
                        self_follow = SocialMessage("m9", "9999", "Owner", "owner_handle", 1700000000, "r1", 1)
                        window.on_chat_messages((window._chat_generation, [self_chat, self_follow]))
                        mock_enqueue.assert_not_called()
                        self.assertIn("Self chat", window.chat_output.toPlainText())

                        # Persistence check
                        window.save_config(show_message=False)
                        with open(cfg_path, "r", encoding="utf-8") as fh:
                            saved = json.load(fh)
                        self.assertTrue(saved.get("chat_tts_enabled"))
                        self.assertEqual(saved.get("chat_tts_volume"), 75)
                finally:
                    window.chat_client = None
                    window.close()


if __name__ == "__main__":
    unittest.main()
