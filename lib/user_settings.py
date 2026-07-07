"""Cross-session persistence of the last-used dialog settings.

Stored per user in ``~/.speed_holes/last_settings.json``. Loading and saving
never raise: a broken or missing file simply falls back to registry defaults.
"""

import json
from pathlib import Path


def _settings_path():
    return Path.home() / '.speed_holes' / 'last_settings.json'


def load_last_settings():
    """Return the saved settings dict, or None when unavailable."""
    try:
        path = _settings_path()
        if not path.is_file():
            return None
        loaded = json.loads(path.read_text(encoding='utf-8'))
        return loaded if isinstance(loaded, dict) else None
    except Exception:
        return None


def save_last_settings(settings):
    """Persist the settings dict; returns True on success."""
    try:
        path = _settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(settings, indent=2, sort_keys=True), encoding='utf-8'
        )
        return True
    except Exception:
        return False
