"""store.py - Small JSON files in the addon profile
==================================================
What Otaku remembers per show (the picked release, the SeaDex choice, the next episode's link, kept
TorBox torrents) lives in its own file here, not in Kodi's settings. A setting write rewrites the
whole settings file and makes the service reload every setting, and reads go through the service's
window property cache, which is out of date until that reload has run.

Files are replaced in one step (written to a temporary file first), so a power cut while saving
cannot leave half a file behind.
"""

import json
import os

from resources.lib.ui import control


def _path(name):
    return os.path.join(control.dataPath, name)


def exists(name):
    return os.path.exists(_path(name))


def load(name, default):
    """The stored data, or *default* when there is none or the file is damaged (then of the same type)."""
    try:
        with open(_path(name), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def save(name, data):
    path = _path(name)
    temp = f'{path}.tmp'
    try:
        os.makedirs(control.dataPath, exist_ok=True)
        with open(temp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'), default=str)
        os.replace(temp, path)
    except OSError as e:
        control.log(f'Not saved: {name}: {e}', 'warning')


def remove(name):
    try:
        os.remove(_path(name))
    except OSError:
        pass


def old_setting(setting_id):
    """A value Otaku used to keep in its settings, read from the settings file itself (the setting is gone)."""
    from xml.etree import ElementTree
    try:
        root = ElementTree.parse(_path('settings.xml')).getroot()
    except (OSError, ElementTree.ParseError):
        return ''
    found = root.find(f"setting[@id='{setting_id}']")
    return (found.text or '') if found is not None else ''


def migrated(name, default, setting_id, convert):
    """Like load, but on first use the data is taken over from the old setting (converted by *convert*)."""
    if exists(name):
        return load(name, default)
    try:
        data = convert(old_setting(setting_id))
    except (ValueError, TypeError, AttributeError):
        data = default
    if not isinstance(data, type(default)):
        data = default
    save(name, data)
    return data
