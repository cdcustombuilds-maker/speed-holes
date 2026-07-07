"""Round-trip tests for cross-session last-used settings."""

import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib import user_settings  # noqa: E402
from modifiers import presets  # noqa: E402


class UserSettingsTests(unittest.TestCase):
    def test_round_trip_preserves_registry_defaults(self):
        settings = presets.default_settings()
        settings['cell_size'] = '25 mm'
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / 'nested' / 'last_settings.json'
            with mock.patch.object(user_settings, '_settings_path', return_value=path):
                self.assertTrue(user_settings.save_last_settings(settings))
                self.assertEqual(user_settings.load_last_settings(), settings)

    def test_missing_file_returns_none(self):
        path = pathlib.Path(tempfile.gettempdir()) / 'speed_holes_does_not_exist.json'
        with mock.patch.object(user_settings, '_settings_path', return_value=path):
            self.assertIsNone(user_settings.load_last_settings())

    def test_corrupt_file_returns_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / 'last_settings.json'
            path.write_text('{not json', encoding='utf-8')
            with mock.patch.object(user_settings, '_settings_path', return_value=path):
                self.assertIsNone(user_settings.load_last_settings())


if __name__ == '__main__':
    unittest.main()
