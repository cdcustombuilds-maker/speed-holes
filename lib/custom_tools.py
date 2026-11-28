"""Portable custom-tool data and atomic, per-user library storage (no Fusion)."""
import json
import math
import os
import uuid
import re
from pathlib import Path


def validate_geometry(data):
    if not isinstance(data, dict) or data.get('version') not in (1, 2):
        raise ValueError('Unsupported custom tool format. Import the DXF again.')
    loops = data.get('loops')
    if not isinstance(loops, list) or not loops:
        raise ValueError('The tool has no closed contours.')
    for loop in loops:
        if len(loop) < 3 or any(len(p) != 2 or not all(
                isinstance(v, (int, float)) and math.isfinite(v) for v in p) for p in loop):
            raise ValueError('The tool contains invalid contour coordinates.')
    if data['version'] == 2:
        contours = data.get('contours')
        if not isinstance(contours, list) or len(contours) != len(loops):
            raise ValueError('The tool is missing its native curves. Import the DXF again.')
        for contour in contours:
            if not contour:
                raise ValueError('The tool contains an empty curve contour.')
            for curve in contour:
                kind = curve.get('type')
                keys = {'line': ('start', 'end'), 'arc': ('start', 'center'), 'circle': ('center',)}
                if kind not in keys:
                    raise ValueError('The tool contains an unsupported native curve.')
                for key in keys[kind]:
                    p = curve.get(key, [])
                    if len(p) != 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in p):
                        raise ValueError('The tool contains invalid native curve coordinates.')
                if kind != 'line':
                    radius = curve.get('radius', 0)
                    if not isinstance(radius, (int, float)) or not math.isfinite(radius) or radius <= 0:
                        raise ValueError('The tool contains an invalid curve radius.')
                if kind == 'arc':
                    sweep = curve.get('sweep', 0)
                    if not isinstance(sweep, (int, float)) or not math.isfinite(sweep) or not 0 < abs(sweep) < 2*math.pi:
                        raise ValueError('The tool contains an invalid arc sweep.')
    return data


def decode_geometry(value):
    try:
        return validate_geometry(json.loads(value))
    except (TypeError, json.JSONDecodeError) as error:
        raise ValueError('Import a DXF or choose a saved custom tool.') from error


def library_path():
    return Path.home() / '.speed_holes' / 'custom_tools'


def list_tools(directory=None):
    result = []
    directory = Path(directory) if directory is not None else library_path()
    for path in sorted(directory.glob('*.json')):
        try:
            item = json.loads(path.read_text(encoding='utf-8'))
            decode_geometry(item['settings']['custom_geometry'])
            if (item.get('id') != path.stem or not re.fullmatch(r'[0-9a-f]{32}', path.stem)
                    or not isinstance(item.get('name'), str) or not item['name']):
                continue
            result.append(item)
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            continue
    return sorted(result, key=lambda item: item['name'].casefold())


def _tool_path(tool_id, directory=None):
    if not isinstance(tool_id, str) or not re.fullmatch(r'[0-9a-f]{32}', tool_id):
        raise ValueError('Choose a saved custom tool first.')
    directory = Path(directory) if directory is not None else library_path()
    return directory / (tool_id + '.json')


def load_tool(tool_id, directory=None):
    path = _tool_path(tool_id, directory)
    if not path.is_file():
        raise ValueError('This saved tool is no longer available. Reload the library.')
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('id') != tool_id
            or not isinstance(data.get('name'), str) or not data['name']
            or not isinstance(data.get('settings'), dict)):
        raise ValueError('The saved tool file is invalid.')
    decode_geometry(data.get('settings', {}).get('custom_geometry'))
    return data


def _write_tool(tool_id, name, settings, directory=None):
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError('Enter a tool name between 1 and 100 characters.')
    decode_geometry(settings.get('custom_geometry'))
    directory = Path(directory) if directory is not None else library_path()
    directory.mkdir(parents=True, exist_ok=True)
    settings = dict(settings, custom_name=name)
    data = {'version': 1, 'id': tool_id, 'name': name, 'settings': settings}
    temporary = directory / (tool_id + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, directory / (tool_id + '.json'))
    finally:
        if temporary.exists():
            temporary.unlink()
    return data


def save_tool(name, settings, directory=None):
    """Add a new entry without replacing any existing entry."""
    return _write_tool(uuid.uuid4().hex, name, settings, directory)


def update_tool(tool_id, name, settings, directory=None):
    """Replace one existing entry atomically, keeping its stable identity."""
    load_tool(tool_id, directory)  # Validate identity/existence before touching it.
    return _write_tool(tool_id, name, settings, directory)


def remove_tool(tool_id, directory=None):
    """Remove exactly one selected library entry; placed features are independent."""
    load_tool(tool_id, directory)
    _tool_path(tool_id, directory).unlink()
