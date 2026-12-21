"""ready_link.py - The next episode's stream link, fetched while the current one plays
=====================================================================================
While an episode plays, the next one is searched ahead (player.py, smartplay.prefetch). The release it
would play with is then known: the SeaDex release auto select would pick, or the release the show was
last watched with (SmartPlay). Its stream link is fetched from the debrid service right away and kept,
so the next episode starts at once: no source search and no resolving when it is played.

The link is used once, only for that episode, only while the same settings still pick that release, and
only if it still answers. Otherwise playback goes the normal way.
"""

import json
import os
import time

from resources.lib.ui import control, release_memory

_FILE = 'ready_link.json'
_MAX_AGE = 6 * 3600  # debrid links last longer; the link is checked before it is used anyway
_KINDS = ('torrent', 'hoster')  # cached debrid sources; others need a dialog or expire within minutes


def _path():
    return os.path.join(control.dataPath, _FILE)


def _save(data):
    try:
        with open(_path(), 'w', encoding='utf-8') as f:
            json.dump(data, f, default=str)
    except OSError as e:
        control.log(f'Ready link: not saved: {e}', 'warning')


def forget():
    try:
        os.remove(_path())
    except OSError:
        pass


def _take(mal_id, episode):
    """The ready link of this episode, removed from storage. None if there is none or it is too old."""
    try:
        with open(_path(), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if data.get('mal_id') != str(mal_id) or data.get('episode') != int(episode):
        return None  # kept for the episode it is for
    forget()
    if time.time() - data.get('time', 0) > _MAX_AGE:
        return None
    return data


def _still_picked(data):
    """Whether the settings would still play this release without asking."""
    from resources.lib.windows import seadex_select
    source = data['source']
    if data['how'] == 'seadex':
        return seadex_select.enabled() and seadex_select.automatic(data['mal_id'], [source]) is source
    return control.getBool('general.smartplay') and release_memory.find(data['mal_id'], data['episode'], [source]) is source


def _pick(mal_id, episode, args):
    """Search ahead like a normal search would, and return (providers with new results, release, how)."""
    from resources.lib import pages
    from resources.lib.windows import seadex_select
    found = []
    if seadex_select.enabled():
        # SeaDex first, as when playing: the other providers only matter when it has nothing
        count = pages.prefetch(args, only=('seadex',), found=found)
        if releases := seadex_select.releases(found):
            return count, seadex_select.automatic(mal_id, releases), 'seadex'
        found = []
        count += pages.prefetch(args, found=found)
    else:
        count = pages.prefetch(args, found=found)
    if control.getBool('general.smartplay') and release_memory.recall(mal_id):
        return count, release_memory.find(mal_id, episode, found), 'release'
    return count, None, None


def prepare(mal_id, episode, args):
    """Search the episode ahead and fetch the stream link of the release it will play with.

    Returns the number of providers with new results."""
    forget()  # a link for another episode is of no use any more
    count, source, how = _pick(mal_id, episode, args)
    if not source or source.get('type') not in _KINDS:
        return count
    from resources.lib.ui import ffprobe_chapters
    from resources.lib.windows import resolver
    link = resolver.resolve_source(resolver.RESOLVERS[source['debrid_provider']], source)
    if not link:
        control.log(f"Ready link: no link for {source['release_title']}", 'warning')
        return count
    try:
        linkinfo = resolver.Resolver.prefetch_play_link(link)
    except Exception as e:
        control.log(f'Ready link: link does not answer: {e}', 'warning')
        return count
    ffprobe_chapters.attach_to_linkinfo(linkinfo)
    _save({'mal_id': str(mal_id), 'episode': int(episode), 'how': how, 'source': source,
           'link': link, 'chapters': linkinfo.get('chapters') or [], 'time': time.time()})
    control.log(f"Ready link: episode {episode} of {mal_id} is ready ({source['release_title']})")
    return count


def play(mal_id, episode, action_args):
    """Play the episode with its ready link. Returns False when the normal way has to be taken."""
    data = _take(mal_id, episode)
    if not data or not _still_picked(data):
        return False
    from resources.lib.windows import resolver
    try:
        linkinfo = resolver.Resolver.prefetch_play_link(data['link'])  # the link may have expired
    except Exception as e:
        control.log(f'Ready link: expired, searching normally: {e}', 'warning')
        return False
    linkinfo['chapters'] = data.get('chapters') or []
    control.log(f"Ready link: playing episode {episode} of {mal_id} at once")
    xml_file = 'resolver_alt.xml' if control.getInt('general.dialog') in (5, 6) else 'resolver.xml'
    resolver.Resolver(xml_file, control.ADDON_PATH, actionArgs=action_args).play_ready(data['source'], data['link'], linkinfo)
    return True
