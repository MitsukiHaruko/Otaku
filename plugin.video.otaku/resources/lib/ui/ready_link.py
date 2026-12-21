"""ready_link.py - The next episode's stream link, fetched while the current one plays
=====================================================================================
While an episode plays, the next one is searched ahead (player.py, smartplay.prefetch). The release it
would play with is then known: the SeaDex release auto select would pick, or the release the show was
last watched with (SmartPlay). Its stream link is fetched from the debrid service right away and kept,
so the next episode starts at once: no source search and no resolving when it is played.

One link is kept per show, for the next episode, with no time limit:
- it is used once, only for that episode, only while the same settings still pick that release;
- playing that episode replaces it with the link of the episode after (fetched during playback);
- debrid links expire (TorBox: after 3 hours). An expired link is fetched again when played, for the
  same release and without a search. With TorBox auto delete off the torrent is still in the account,
  so that is one quick request (debrid/torbox.py keeps its id and files);
- it is removed with the show: deleted from a watchlist, set to completed, dropped or planned, removed
  from Otaku's database, or the watch history cleared (all in Kodi);
- once a week the service also looks every kept show up on the watchlists (weekly_cleanup), for changes
  made on a watchlist's website or another app: a show no list has as watching, rewatching or on hold
  loses its link once a second look an hour later says the same (a failed request looks like a missing
  entry on some services). Without a watchlist to ask, links unused for 30 days are removed instead.
All links are in one small file (ready_links.json).
"""

import json
import os
import time

from resources.lib.ui import control, release_memory

_FILE = 'ready_links.json'
_STATE = 'ready_links_cleanup.json'  # time of the last weekly look, shows that looked removed once
_WEEK = 7 * 86400
_UNUSED = 30 * 86400  # without a watchlist to ask: links older than this are removed
_OLD_FILE = 'ready_link.json'  # one link only, before links were kept per show
_KINDS = ('torrent', 'hoster')  # cached debrid sources; others need a dialog or expire within minutes
_LINK_LIFE = {'TorBox': 3 * 3600}  # links known to be dead after this: fetched again without checking first
_KEEP_STATUSES = {'watching', 'current', 'repeating', 'rewatching', 'on_hold', 'paused', 'hold'}


def _path(name=_FILE):
    return os.path.join(control.dataPath, name)


def _load():
    try:
        os.remove(_path(_OLD_FILE))
    except OSError:
        pass
    try:
        with open(_path(), encoding='utf-8') as f:
            links = json.load(f)
    except (OSError, ValueError):
        return {}
    return links if isinstance(links, dict) else {}


def _save(links):
    try:
        with open(_path(), 'w', encoding='utf-8') as f:
            json.dump(links, f, default=str)
    except OSError as e:
        control.log(f'Ready link: not saved: {e}', 'warning')


def forget(mal_id):
    links = _load()
    if links.pop(str(mal_id), None):
        _save(links)


def clear():
    _save({})
    try:
        os.remove(_path(_STATE))
    except OSError:
        pass


def status_changed(mal_id, status):
    """A watchlist status was set: keep the link while the show is still being watched (or on hold)."""
    if str(status or '').lower() not in _KEEP_STATUSES:
        forget(mal_id)


def _take(mal_id, episode):
    """The ready link of this episode, removed from storage. None if there is none."""
    links = _load()
    data = links.get(str(mal_id))
    if not data or data.get('episode') != int(episode):
        return None  # kept for the episode it is for
    del links[str(mal_id)]
    _save(links)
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


def _fetch(source):
    """(link, linkinfo) of a release from its debrid service, (None, None) when it has none or it does not answer."""
    from resources.lib.windows import resolver
    link = resolver.resolve_source(resolver.RESOLVERS[source['debrid_provider']], source)
    if not link:
        control.log(f"Ready link: no link for {source['release_title']}", 'warning')
        return None, None
    try:
        return link, resolver.Resolver.prefetch_play_link(link)
    except Exception as e:
        control.log(f'Ready link: link does not answer: {e}', 'warning')
        return None, None


def _answers(link):
    from resources.lib.windows import resolver
    try:
        return resolver.Resolver.prefetch_play_link(link)
    except Exception:
        return None


def prepare(mal_id, episode, args):
    """Search the episode ahead and fetch the stream link of the release it will play with.

    Returns the number of providers with new results."""
    forget(mal_id)  # the link of an earlier episode is of no use any more
    count, source, how = _pick(mal_id, episode, args)
    if not source or source.get('type') not in _KINDS:
        return count
    link, linkinfo = _fetch(source)
    if not link:
        return count
    from resources.lib.ui import ffprobe_chapters
    ffprobe_chapters.attach_to_linkinfo(linkinfo)
    now = time.time()
    links = _load()
    links[str(mal_id)] = {'mal_id': str(mal_id), 'episode': int(episode), 'how': how, 'source': source, 'link': link,
                          'chapters': linkinfo.get('chapters') or [], 'time': now}
    _save(links)
    control.log(f"Ready link: episode {episode} of {mal_id} is ready ({source['release_title']})")
    return count


def play(mal_id, episode, action_args):
    """Play the episode with its ready link. Returns False when the normal way has to be taken."""
    data = _take(mal_id, episode)
    if not data or not _still_picked(data):
        return False
    life = _LINK_LIFE.get(data['source'].get('debrid_provider'))
    expired = life and time.time() - data.get('time', 0) > life
    link, linkinfo = data['link'], None if expired else _answers(data['link'])
    if not linkinfo:
        # expired: a new link for the same release, still no search
        control.log('Ready link: expired, fetching a new link for the same release')
        link, linkinfo = _fetch(data['source'])
        if not link:
            return False
    linkinfo['chapters'] = data.get('chapters') or []
    control.log(f"Ready link: playing episode {episode} of {mal_id} at once")
    from resources.lib.windows import resolver
    xml_file = 'resolver_alt.xml' if control.getInt('general.dialog') in (5, 6) else 'resolver.xml'
    resolver.Resolver(xml_file, control.ADDON_PATH, actionArgs=action_args).play_ready(data['source'], link, linkinfo)
    return True


def _load_state():
    try:
        with open(_path(_STATE), encoding='utf-8') as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    return {'last': state.get('last') or 0, 'pending': state.get('pending') or []}


def _save_state(state):
    try:
        with open(_path(_STATE), 'w', encoding='utf-8') as f:
            json.dump(state, f)
    except OSError:
        pass


def _list_verdict(flavors, mal_id):
    """'keep' when a list has the show as watching, rewatching or on hold, 'gone' when none does, None on errors."""
    for flavor in flavors:
        try:
            entry = flavor.get_watchlist_anime_entry(mal_id) or {}
        except Exception:
            return None
        if str(entry.get('status') or '').lower() in _KEEP_STATUSES:
            return 'keep'
    return 'gone'


def _watchlists():
    """The enabled watchlists, when they can answer now. [] without any, None when one cannot be reached."""
    if not control.getBool('watchlist.update.enabled'):
        return []
    from resources.lib.WatchlistFlavor import WatchlistFlavor
    flavors = WatchlistFlavor.get_enabled_watchlists()
    for flavor in flavors:
        try:
            reachable = flavor.get_last_activity_timestamp()
        except Exception:
            reachable = None
        if not reachable:
            return None
    return flavors


def weekly_cleanup(now=None):
    """Once a week: remove the links of shows no longer watched. Called hourly; does nothing in between,
    except the second look at shows that looked removed an hour before."""
    now = now or time.time()
    state = _load_state()
    links = _load()
    pending = [m for m in state['pending'] if m in links]
    if not pending and now - state['last'] < _WEEK:
        return
    if not links:
        _save_state({'last': now, 'pending': []})
        return
    flavors = _watchlists()
    if flavors is None:
        return  # a watchlist cannot be reached now: tried again in an hour, nothing removed
    if not flavors:
        for mal_id, data in links.items():
            if now - data.get('time', 0) > _UNUSED:
                forget(mal_id)
        _save_state({'last': now, 'pending': []})
        return
    check = pending if pending else list(links)
    still = []
    for mal_id in check:
        verdict = _list_verdict(flavors, mal_id)
        if verdict == 'gone' and mal_id in pending:
            forget(mal_id)
            control.log(f'Ready link: {mal_id} is no longer being watched, link removed')
        elif verdict == 'gone' or (verdict is None and mal_id in pending):
            still.append(mal_id)
    _save_state({'last': now if not pending else state['last'], 'pending': still})


def cleanup_loop():
    """Service loop: weekly_cleanup once an hour while nothing plays (no network in between), and the
    TorBox list of kept torrents trimmed, until Kodi ends."""
    import xbmc
    monitor = xbmc.Monitor()
    player = xbmc.Player()
    wait = 300  # first look a while after Kodi started
    while not monitor.waitForAbort(wait):
        wait = 3600
        if player.isPlaying():
            continue
        try:
            weekly_cleanup()
            from resources.lib.debrid import torbox
            torbox.trim_kept()
        except Exception as e:
            control.log(f'Ready link: weekly cleanup failed: {e}', 'warning')
