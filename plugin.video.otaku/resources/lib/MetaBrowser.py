import datetime
import pickle
import statistics
import time

from resources.lib.ui import control, database, utils

FINISHED = ('FINISHED', 'Finished Airing')
AIRING = ('RELEASING', 'Currently Airing')
UPCOMING = ('NOT_YET_RELEASED', 'Not yet aired')
NO_EPISODES_HOURS = 6  # how long to remember that no source had episodes for a show

EPISODE_DETAILS_HOURS = 24  # how long episode details from other sources are kept, so gaps of new episodes get filled
LENGTHS_HOURS = 7 * 24  # how long the lengths of a show's episodes are kept before they are asked for again
DISC_HOURS = 30 * 24  # the same for the picture of a film's disc
EXTRAS_WAIT = 0.7  # seconds an episode list waits for either the first time, counted from when it is ready itself
DETAILS_WAIT = 3  # seconds it waits for what fills the gaps of its episodes: a site that doesn't answer would hold it up for long
ODD_LENGTH = 5 * 60  # seconds an episode has to be longer or shorter than the show's others for skins to point it out

# Lazy browser initialization for improved startup performance
_BROWSER_INSTANCE = None


def _get_browser():
    """Lazy-load browser instance on first access"""
    global _BROWSER_INSTANCE
    if _BROWSER_INSTANCE is None:
        if control.getStr('browser.api') == 'otaku':
            from resources.lib.OtakuBrowser import OtakuBrowser
            _BROWSER_INSTANCE = OtakuBrowser()
        elif control.getStr('browser.api') == 'mal':
            from resources.lib.MalBrowser import MalBrowser
            _BROWSER_INSTANCE = MalBrowser()
        else:
            from resources.lib.AniListBrowser import AniListBrowser
            _BROWSER_INSTANCE = AniListBrowser()
    return _BROWSER_INSTANCE


# Backwards compatibility: BROWSER property that lazily initializes
class _BrowserProxy:
    """Proxy that provides attribute access to the lazily-loaded browser"""
    def __getattribute__(self, name):
        return getattr(_get_browser(), name)


BROWSER = _BrowserProxy()


def get_anime_init(mal_id):
    # Lazy import indexers - only import what's actually needed
    show_meta = database.get_show_meta(mal_id)
    show = database.get_show(mal_id)

    # Ensure both shows and shows_meta tables are populated
    # shows_meta can exist from collect_meta batch runs without the shows entry
    if not show_meta or not show:
        BROWSER.get_anime(mal_id)
        show_meta = database.get_show_meta(mal_id)
        show = database.get_show(mal_id)
        if not show_meta or not show:
            return [], 'episodes'

    if control.getBool('override.meta.api'):
        # Import only the specified indexer when override is enabled
        meta_api = control.getSetting('meta.api')
        if meta_api == 'simkl':
            from resources.lib.indexers import simkl
            data = simkl.SIMKLAPI().get_episodes(mal_id, show_meta)
        elif meta_api == 'anizip':
            from resources.lib.indexers import anizip
            data = anizip.ANIZIPAPI().get_episodes(mal_id, show_meta)
        elif meta_api == 'jikanmoe':
            from resources.lib.indexers import jikanmoe
            data = jikanmoe.JikanAPI().get_episodes(mal_id, show_meta)
        elif meta_api == 'anidb':
            from resources.lib.indexers import anidb
            data = anidb.ANIDBAPI().get_episodes(mal_id, show_meta)
        elif meta_api == 'kitsu':
            from resources.lib.indexers import kitsu
            data = kitsu.KitsuAPI().get_episodes(mal_id, show_meta)
        elif meta_api == 'otaku':
            from resources.lib.indexers import otaku
            data = otaku.OtakuAPI().get_episodes(mal_id, show_meta)
        else:
            data = None
    else:
        # Fallback chain - import indexers one by one as needed
        from resources.lib.indexers import simkl
        data = simkl.SIMKLAPI().get_episodes(mal_id, show_meta)
        if not data:
            from resources.lib.indexers import anizip
            data = anizip.ANIZIPAPI().get_episodes(mal_id, show_meta)
        if not data:
            from resources.lib.indexers import jikanmoe
            data = jikanmoe.JikanAPI().get_episodes(mal_id, show_meta)
        if not data:
            from resources.lib.indexers import anidb
            data = anidb.ANIDBAPI().get_episodes(mal_id, show_meta)
        if not data:
            from resources.lib.indexers import kitsu
            data = kitsu.KitsuAPI().get_episodes(mal_id, show_meta)
        if not data:
            data = []
    _fill_backgrounds(data, show_meta)
    return data, 'episodes'


def _episodes_from(source, mal_id, show_meta):
    # Imported one by one as needed
    if source == 'simkl':
        from resources.lib.indexers.simkl import SIMKLAPI as api
    elif source == 'anizip':
        from resources.lib.indexers.anizip import ANIZIPAPI as api
    elif source == 'jikanmoe':
        from resources.lib.indexers.jikanmoe import JikanAPI as api
    elif source == 'anidb':
        from resources.lib.indexers.anidb import ANIDBAPI as api
    elif source == 'kitsu':
        from resources.lib.indexers.kitsu import KitsuAPI as api
    elif source == 'otaku':
        from resources.lib.indexers.otaku import OtakuAPI as api
    else:
        return []
    return api().get_episodes(mal_id, show_meta)


def _numbered_episodes(mal_id, kodi_meta, show_meta):
    """Plain 'Episode N' entries from the show's episode count, so a show no source knows can still be played.

    They are not stored: stored episodes of a finished show are never fetched again.
    """
    status = kodi_meta.get('status')
    if status not in FINISHED and (status not in AIRING or control.getBool('interface.aired_episodes')):
        return []  # can't tell which episodes are out
    from resources.lib import indexers
    count = control.safe_call(int, kodi_meta.get('episodes'), default=0)
    watched = control.safe_call(int, indexers.get_eps_watched(mal_id, kodi_meta), default=0)
    art = control.safe_call(pickle.loads, show_meta['art'], default={}) or {}
    poster = kodi_meta.get('poster')
    unique_ids = {'mal_id': str(mal_id), **database.get_unique_ids(mal_id, 'mal_id')}
    items = []
    for number in range(1, count + 1):
        info = {
            'UniqueIDs': unique_ids,
            'title': f'Episode {number}',
            'plot': '',
            'season': 1,
            'episode': number,
            'tvshowtitle': kodi_meta.get('title_userPreferred'),
            'mediatype': 'episode',
            **{key: kodi_meta.get(key) for key in ('status', 'genre', 'country', 'cast', 'studio', 'mpaa', 'year')},
        }
        if watched >= number:
            info['playcount'] = 1
        items.append(utils.allocate_item(f'Episode {number}', f'play/{mal_id}/{number}', False, True, [], poster, info, art.get('fanart'), poster))
    return items


def get_episode_page(mal_id):
    """(items, content type, whether no episode information was found) for a show's episode list.

    Without episode information a 'Search by title' entry follows the numbered episodes.
    """
    data, content = get_anime_init(mal_id)
    if database.get_episode_list(mal_id):
        return data, content, False
    show = database.get_show(mal_id)
    kodi_meta = pickle.loads(show['kodi_meta']) if show else {}
    if kodi_meta.get('status') not in FINISHED + AIRING:
        return data, content, False  # not released yet, or the show couldn't be loaded
    show_meta = database.get_show_meta(mal_id)
    art = (pickle.loads(show_meta['art']) or {}) if show_meta else {}
    poster = kodi_meta.get('poster')
    info = {'UniqueIDs': {'mal_id': str(mal_id)}, 'title': control.lang(30549), 'plot': control.lang(30550), 'mediatype': 'video'}
    search = utils.allocate_item(control.lang(30549), title_search_url(mal_id), False, False, [], poster, info, art.get('fanart'), poster)
    return list(data or []) + [search], content, True


def title_search_url(mal_id):
    return f'play_movie/{mal_id}/?title_search=1'


def _anizip_details(mal_id):
    """{episode: (title, plot, image, air date)} from AniZip, or None when the request failed (so it isn't cached)."""
    from resources.lib.indexers.anizip import ANIZIPAPI
    result = control.safe_call(ANIZIPAPI().get_anime_info, mal_id, log_msg='AniZip details failed')
    if not result:
        return None
    details = {}
    for number, ep in (result.get('episodes') or {}).items():
        if number.isdigit():
            details[int(number)] = ((ep.get('title') or {}).get('en'), ep.get('overview') or ep.get('summary'), ep.get('image'), ep.get('airDate') or ep.get('airdate'))
    return details


def _anidb_details(mal_id):
    """{episode: (title, plot, image, air date)} from AniDB, or None when it has no episodes."""
    from resources.lib.indexers.anidb import ANIDBAPI
    api = ANIDBAPI()
    episodes = api.get_episode_meta(mal_id)['episodes'] if api.get_anidb_id(mal_id) else []
    return {ep['episode']: (None if ep['title'] == f'Episode {ep["episode"]}' else ep['title'], ep['summary'], None, ep['airdate'])
            for ep in episodes} or None


def _episode_gaps(number, info, image):
    """Which of title, plot and image a stored episode lacks."""
    gaps = []
    if info.get('title') in (None, '', f'Episode {number}'):
        gaps.append('title')
    if info.get('plot') in (None, '', 'No plot available'):
        gaps.append('plot')
    if not image.get('thumb') or image.get('thumb') == image.get('poster'):
        gaps.append('image')
    return gaps


def _describe_by_show(episodes, plot):
    """Show the show's description, marked as such, for episodes without their own. Not stored, so a real one can follow."""
    if not plot or control.getBool('interface.cleantitles'):
        return
    for episode in episodes or []:
        if episode and episode['info'].get('plot') in (None, '', 'No plot available'):
            episode['info']['plot'] = f'[I]{control.lang(30553)}[/I][CR]{plot}'


def _apply_details(episode, found):
    if 'title' in found:
        episode['name'] = episode['info']['title'] = found['title']
    if 'plot' in found:
        episode['info']['plot'] = found['plot']
    if 'aired' in found:
        episode['info']['aired'] = found['aired']
    if 'image' in found:
        episode['image']['icon'] = episode['image']['thumb'] = found['image']


def _fill_backgrounds(episodes, show_meta):
    """Give episodes the show's backgrounds when those are more than they have. Stored episodes keep the
    artwork from when they were first fetched, which can be before all backgrounds were found."""
    def count(fanart):
        return len(fanart) if isinstance(fanart, list) else int(bool(fanart))

    if not episodes:
        return
    art = control.safe_call(pickle.loads, show_meta['art'], default={}) or {}
    for episode in episodes:
        if episode and count(art.get('fanart')) > count(episode['image'].get('fanart')):
            episode['image']['fanart'] = art['fanart']


def get_sources(mal_id, episode, media_type, rescrape=False, source_select=False, silent=False):
    from resources.lib import pages
    if not (show := database.get_show(mal_id)):
        show = BROWSER.get_anime(mal_id)
    kodi_meta = pickle.loads(show['kodi_meta'])

    # Pre-fetch season and part once so scrapers don't each do redundant DB lookups
    episode_data = database.get_episode(mal_id)
    season = episode_data.get('season') if episode_data else None

    hints = {}
    if media_type != 'movie':
        season, hints = utils.get_source_context(mal_id, kodi_meta, season, episode)

    part = None
    mal_mapping = database.get_mappings(mal_id, 'mal_id')
    if mal_mapping and 'thetvdb_part' in mal_mapping:
        part = mal_mapping['thetvdb_part']

    actionArgs = {
        'query': kodi_meta['query'],
        'mal_id': mal_id,
        'episode': episode,
        'episodes': kodi_meta['episodes'],
        'status': kodi_meta['status'],
        'duration': kodi_meta['duration'],
        'media_type': media_type,
        'season': season,
        'part': part,
        'hints': hints,
    }

    sources = pages.getSourcesHelper(actionArgs)
    return sources


# Lazy-loaded Next Up API instance
_NEXT_UP_API = None


def _get_next_up_api():
    """Lazy-load Next Up API instance"""
    global _NEXT_UP_API
    if _NEXT_UP_API is None:
        from resources.lib.indexers import otaku_next_up
        _NEXT_UP_API = otaku_next_up.Otaku_Next_Up_API()
    return _NEXT_UP_API


def _apply_airing_at(episode_meta, airing_at):
    if isinstance(airing_at, (int, float)) and not isinstance(airing_at, bool) and airing_at > 0:
        try:
            airing_date = datetime.datetime.fromtimestamp(airing_at).date()
        except (OverflowError, OSError, ValueError):
            return episode_meta
        known = _date_part(episode_meta.get('aired'))
        # AniList can number episodes differently from MAL (e.g. counting a pre-release
        # special). When its broadcast date disagrees with the known date by more than a
        # day, it refers to another episode: keep the known date and flag the conflict.
        if known and abs((airing_date - known).days) > 1:
            episode_meta['airing_at_conflict'] = True
        else:
            episode_meta['aired'] = airing_date.strftime('%Y-%m-%d')
    return episode_meta


def _date_part(aired):
    # Parsed by hand: datetime.strptime fails intermittently in Kodi's embedded Python.
    try:
        year, month, day = (int(part) for part in str(aired)[:10].split('-'))
        return datetime.date(year, month, day)
    except (ValueError, TypeError):
        return None


def get_next_up_meta(mal_id, episode_num, airing_at=None):
    """
    Fetch episode metadata for Next Up feature.
    Used by all watchlist flavors for consistent episode metadata.

    Args:
        mal_id: MyAnimeList ID
        episode_num: Episode number to fetch metadata for
        airing_at: Optional Unix time of the episode's broadcast; overrides the aired date

    Returns:
        dict with: title, image, plot, aired, rating
    """
    next_up_api = _get_next_up_api()

    episode_meta = {
        'title': None,
        'image': None,
        'plot': None,
        'aired': None,
        'rating': None
    }

    # First try database cache
    episodes = database.get_episode_list(mal_id)
    if episodes:
        try:
            # Episodes are 1-indexed, list is 0-indexed
            ep_data = episodes[episode_num - 1] if episode_num <= len(episodes) else None
            if ep_data:
                kodi_meta = pickle.loads(ep_data.get('kodi_meta', b''))
                if kodi_meta:
                    info = kodi_meta.get('info', {})
                    image = kodi_meta.get('image', {})
                    episode_meta['title'] = info.get('title')
                    episode_meta['plot'] = info.get('plot')
                    episode_meta['aired'] = info.get('aired')
                    episode_meta['image'] = image.get('thumb') or image.get('icon')
                    if info.get('rating'):
                        episode_meta['rating'] = info['rating'].get('score')
                        episode_meta['rating_source'] = info['rating'].get('source', '')

                    # If we have a good title and a date, return early
                    if episode_meta['title'] and episode_meta['title'] != f'Episode {episode_num}' and episode_meta['aired']:
                        return _apply_airing_at(episode_meta, airing_at)
        except (IndexError, TypeError, KeyError) as e:
            control.log(f"Episode cache lookup failed for {mal_id} ep {episode_num}: {str(e)}")

    # Fetch from APIs if cache miss or incomplete
    # Track whether any provider had episodes for this show (to detect unaired episodes)
    provider_max_episode = 0
    episode_found = False

    try:
        # Try Simkl first (best quality metadata)
        simkl_eps = next_up_api.get_simkl_episode_meta(mal_id)
        if simkl_eps:
            for ep in simkl_eps:
                if ep.get('type') == 'episode':
                    ep_num = ep.get('episode', 0)
                    if isinstance(ep_num, int) and ep_num > provider_max_episode:
                        provider_max_episode = ep_num
                    if str(ep_num) == str(episode_num):
                        episode_found = True
                        if not episode_meta['title']:
                            episode_meta['title'] = ep.get('title')
                        if not episode_meta['plot']:
                            episode_meta['plot'] = ep.get('description')
                        if not episode_meta['aired']:
                            episode_meta['aired'] = ep.get('date', '')[:10] if ep.get('date') else None
                        if ep.get('img') and not episode_meta['image']:
                            episode_meta['image'] = next_up_api.simklImagePath % ep['img']
                        break
    except Exception as e:
        control.log(f"Simkl episode meta fetch failed: {str(e)}")

    # Try AniZip as fallback
    if not episode_meta['title'] or not episode_meta['aired']:
        try:
            anizip_eps = next_up_api.get_anizip_episode_meta(mal_id)
            if anizip_eps:
                for ep in anizip_eps:
                    ep_num = ep.get('episode', 0)
                    try:
                        ep_num_int = int(ep_num)
                        if ep_num_int > provider_max_episode:
                            provider_max_episode = ep_num_int
                    except (ValueError, TypeError):
                        pass
                    if str(ep_num) == str(episode_num):
                        episode_found = True
                        if not episode_meta['title'] and ep.get('title'):
                            episode_meta['title'] = ep['title'].get('en') or ep['title'].get('x-jat')
                        if not episode_meta['plot']:
                            episode_meta['plot'] = ep.get('overview')
                        if not episode_meta['aired']:
                            episode_meta['aired'] = ep.get('airDate', '')[:10] if ep.get('airDate') else None
                        if not episode_meta['image']:
                            episode_meta['image'] = ep.get('image')
                        break
        except Exception as e:
            control.log(f"AniZip episode meta fetch failed: {str(e)}")

    # If the requested episode wasn't found in any provider but the provider
    # had other episodes for this show, the episode likely hasn't aired yet.
    # Mark it so the caller's unaired check can filter it out.
    if not episode_found and provider_max_episode > 0 and episode_num > provider_max_episode:
        episode_meta['not_yet_aired'] = True

    # Final fallback
    if not episode_meta['title']:
        episode_meta['title'] = f'Episode {episode_num}'

    return _apply_airing_at(episode_meta, airing_at)
