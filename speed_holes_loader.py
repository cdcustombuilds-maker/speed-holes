"""Locate the newest complete Speed Holes runtime when Fusion starts."""

import json
from pathlib import Path
import re


MANIFEST = 'Speed Holes.manifest'
UPDATE_FOLDER = '.speed-holes-updates'
VERSION_PART = r'(?:0|[1-9][0-9]{0,5})'


def version_number(value):
    if not isinstance(value, str) or not re.fullmatch(rf'{VERSION_PART}\.{VERSION_PART}\.{VERSION_PART}', value):
        raise ValueError('Expected a three-part version number.')
    return tuple(int(part) for part in value.split('.'))


def manifest_version(folder):
    value = json.loads((Path(folder) / MANIFEST).read_text(encoding='utf-8'))['version']
    version_number(value)
    return value


def runtime_directory(installation):
    installation = Path(installation)
    updates = installation / UPDATE_FOLDER
    if (installation / '.git').exists() or updates.is_symlink() or not updates.is_dir():
        return installation
    newest = version_number(manifest_version(installation))
    selected = installation
    for folder in updates.iterdir():
        try:
            number = version_number(folder.name)
            if (number > newest and folder.is_dir() and not folder.is_symlink()
                    and manifest_version(folder) == folder.name
                    and (folder / 'commands' / 'speed_holes_command.py').is_file()):
                newest, selected = number, folder
        except (OSError, KeyError, ValueError):
            continue
    return selected
