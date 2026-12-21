"""seadex_select.py - Auto select a SeaDex release
===================================================
When the setting is on, playback goes straight to the show's SeaDex release. If SeaDex lists
several (or only uncached ones) the user picks one, and the pick is remembered for the show.
SeaDex is searched on its own first; the other providers are only searched when it has nothing.
"""

import re

from resources.lib.ui import control, source_utils, store

_FILE = 'seadex_choices.json'
_OLD_SETTING = 'seadex.choices'
_MAX_CHOICES = 100


def _clean(title):
    # The picks used to be a list setting, which can't hold '|'; titles are compared the same way still
    return str(title).replace('|', ' ')


def _from_setting(old):
    """The picks as the old list setting stored them: 'mal_id:hash:title' joined with ',' (or '|')."""
    entries = re.split(r'[,|](?=\d+:[0-9A-Fa-f]{8,}:)', old) if old else []
    return [entry.split(':', 2) for entry in entries]


def _choices():
    """Remembered picks as [mal_id, hash, title], oldest first."""
    choices = store.migrated(_FILE, [], _OLD_SETTING, _from_setting)
    return [c for c in choices if isinstance(c, list) and len(c) == 3]


def _save(choices):
    store.save(_FILE, choices[-_MAX_CHOICES:])


def forget(mal_id):
    choices = _choices()
    kept = [c for c in choices if c[0] != str(mal_id)]
    if len(kept) != len(choices):
        _save(kept)


def remember(mal_id, source):
    kept = [c for c in _choices() if c[0] != str(mal_id)]
    _save(kept + [[str(mal_id), source['hash'], _clean(source['release_title'])]])


def _releases(sources):
    """One source per SeaDex torrent, cached first, then SeaDex's best releases."""
    unique = {}
    for source in sources:
        if source.get('provider') != 'seadex':
            continue
        current = unique.get(source['hash'])
        if current is None or (source.get('cached') and not current.get('cached')):
            unique[source['hash']] = source
    return sorted(unique.values(), key=lambda s: (not s.get('cached'), 'BEST' not in s['info']))


def _remembered(mal_id, releases):
    for choice_id, info_hash, title in _choices():
        if choice_id == str(mal_id):
            # Shows released one episode per torrent have a new hash every episode, but the same title
            return (next((s for s in releases if s['hash'] == info_hash), None)
                    or next((s for s in releases if _clean(s['release_title']) == title), None))
    return None


def releases(sources):
    """The SeaDex releases among the sources, cached first, then SeaDex's best releases."""
    return _releases(sources)


def automatic(mal_id, found):
    """The release that plays without asking: the only one, or the remembered one, if cached. Else None."""
    source = found[0] if len(found) == 1 else _remembered(mal_id, found)
    return source if source and source.get('cached') else None


def _label(source):
    state = 'Cached' if source.get('cached') else 'Uncached'
    tags = ' '.join(i for i in source['info'] if i != 'SEADEX')
    return ' | '.join(filter(None, (state, source_utils.res[source['quality']], source['size'], tags, source['release_title'])))


def enabled():
    """SeaDex is searched only with a debrid service, like the other torrent providers."""
    return (control.getBool('provider.seadex') and control.getBool('seadex.autoselect')
            and any(control.enabled_debrid().values()))


def play_first(mal_id, episode, media_type, action_args):
    """Search SeaDex alone and play its release, before the other providers are searched.

    Returns True when playback was handled (played, or cancelled by the user), False when the normal
    search of all providers should run: no SeaDex release, the user asked for all releases, or the
    release failed. SeaDex's answer is cached, so the full search doesn't ask it again.
    """
    if not enabled():
        return False
    from resources.lib import MetaBrowser
    # Without the search window (that looked like the normal search): Kodi's busy spinner shows meanwhile
    sources = MetaBrowser.get_sources(mal_id, episode, media_type, silent=True, only=('seadex',))
    if sources is None:
        control.playList.clear()
        return True
    return play(mal_id, sources, action_args)


def play(mal_id, sources, action_args):
    """Play the show's SeaDex release. Returns False when the normal source flow should run instead."""
    if not (control.getBool('provider.seadex') and control.getBool('seadex.autoselect')):
        return False
    releases = _releases(sources)
    if not releases:
        return False
    control.closeBusyDialog()  # left up by the silent SeaDex search

    source = automatic(mal_id, releases)
    if source is None:
        idx = control.select_dialog(control.lang(30544), [_label(s) for s in releases] + [control.lang(30545)])
        if idx == -1:
            control.playList.clear()
            return True
        if idx == len(releases):
            return False
        source = releases[idx]
        remember(mal_id, source)

    control.log(f"SeaDex: selected {source['release_title']}")
    from resources.lib.windows.resolver import Resolver
    xml_file = 'resolver_alt.xml' if control.getInt('general.dialog') in (5, 6) else 'resolver.xml'
    resolver = Resolver(xml_file, control.ADDON_PATH, actionArgs=action_args)
    if resolver.doModal([source], {}, False) or resolver.canceled:
        return True

    forget(mal_id)
    control.notify(control.ADDON_NAME, control.lang(30546))
    return False
