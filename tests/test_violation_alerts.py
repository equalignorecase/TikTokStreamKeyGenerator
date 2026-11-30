"""TikTok warnings must pop up with a close button, reach the log and the chat log."""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from tests import test_client_modes as base

gui = base.gui


def safety_payload():
    return {
        'active_violation_records': [{
            'violation_id': '9001',
            'punish_info': {
                'punish_title': 'Community Guidelines warning',
                'punish_reason': 'Unsafe content',
            },
            'live_info': {'title': 'Test live'},
        }],
        'active_violation_ids': ['9001'],
        'active_violation_count': 1,
        'active_violation_summaries': [
            'Community Guidelines warning | Unsafe content | Room: Test live',
        ],
    }


class ViolationAlertTests(unittest.TestCase):
    setUpClass = classmethod(base.ModeTests.setUpClass.__func__)
    setUp = base.ModeTests.setUp

    def test_new_warning_shows_popup_logs_it_and_reaches_chat_log(self):
        window = base.ModeTests.window(self)
        with tempfile.TemporaryDirectory() as log_dir, \
                patch.object(gui, '_runtime_logs_dir', return_value=log_dir):
            window.apply_audience_safety({'audience': {}, 'safety': safety_payload()})

            self.assertIn('Community Guidelines warning', window.chat_output.toPlainText())

            dialog = getattr(window, '_violation_warning_dialog', None)
            self.assertIsNotNone(dialog)
            self.assertEqual(dialog.windowTitle(), 'TikTok warning')
            self.assertIn('Unsafe content', dialog.informativeText())
            self.assertIn('Close', [button.text() for button in dialog.buttons()])

            log_path = os.path.join(log_dir, 'tiktok_warnings.log')
            with open(log_path, 'r', encoding='utf-8') as file:
                self.assertIn('Unsafe content', file.read())

            # The same active violation must not alert twice.
            window.apply_audience_safety({'audience': {}, 'safety': safety_payload()})
            # Ending/resetting the stream view must not re-alert an old warning.
            window.clear_output_fields()
            window.apply_audience_safety({'audience': {}, 'safety': safety_payload()})
            with open(log_path, 'r', encoding='utf-8') as file:
                self.assertEqual(len(file.readlines()), 1)

    def test_warning_text_is_localized_in_thai(self):
        window = base.ModeTests.window(self)
        window.apply_ui_language('th')
        with tempfile.TemporaryDirectory() as log_dir, \
                patch.object(gui, '_runtime_logs_dir', return_value=log_dir):
            window.handle_new_violation_detected(['คำเตือนทดสอบ'])

            self.assertIn('คำเตือนจาก TikTok', window.chat_output.toPlainText())
            dialog = getattr(window, '_violation_warning_dialog', None)
            self.assertIsNotNone(dialog)
            self.assertEqual(dialog.windowTitle(), 'คำเตือนจาก TikTok')
            self.assertIn('ปิด', [button.text() for button in dialog.buttons()])


if __name__ == '__main__':
    unittest.main()
