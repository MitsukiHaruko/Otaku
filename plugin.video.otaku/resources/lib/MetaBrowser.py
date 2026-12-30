import datetime
import pickle
import statistics
import time

from resources.lib.ui import control, database, extras, utils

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

    lengths = extras.ask(f'episode_lengths_{int(mal_id)}', _anizip_lengths, mal_id, LENGTHS_HOURS)
    disc = extras.ask(f'disc_{int(mal_id)}', _film_disc, mal_id, DISC_HOURS)
    data = _find_episodes(mal_id, show, show_meta)
    from resources.lib.ui import artwork_sources
    kodi_meta = control.safe_call(pickle.loads, show['kodi_meta'], default={}) or {}
    for episode in filter(None, data or []):
        if episode['info'].get('tvshowtitle'):  # stored with the name the show had then, maybe in another language
            episode['info']['tvshowtitle'] = kodi_meta.get('title_userPreferred') or episode['info']['tvshowtitle']
    adult = artwork_sources.is_adult(kodi_meta)
    control.safe_call(_fill_episode_gaps, mal_id, data, _anizip_details, wait=DETAILS_WAIT, log_msg=f'Filling episode gaps failed for MAL {mal_id}')
    if adult:
        from resources.lib.ui import get_meta
        if not any(row['anidb_ep_id'] for row in database.get_episode_list(mal_id)):  # else AniDB's details are there already
            control.safe_call(_fill_episode_gaps, mal_id, data, _anidb_details, log_msg=f'Filling episode gaps failed for MAL {mal_id}')
        control.safe_call(_fill_episode_gaps, mal_id, data, get_meta.adult_episode_details, dates_required=True,
                          log_msg=f'Filling adult episode gaps failed for MAL {mal_id}')
        _describe_by_show(data, kodi_meta.get('plot'))
    _fill_backgrounds(data, show_meta)
    until = time.monotonic() + EXTRAS_WAIT
    control.safe_call(_add_lengths, data, kodi_meta, lengths(until), log_msg=f'Lengths of the episodes failed for MAL {mal_id}')
    if picture := disc(until).get('url'):
        for episode in filter(None, data or []):
            episode['image']['discart'] = picture
    if kodi_meta.get('episodes') == 1 and len(data or []) == 1 and data[0] and data[0]['url'].startswith('play/'):
        # The address it has in every other list: it plays as the film it is, and shows how far that has been watched
        data[0]['url'] = f'play_movie/{mal_id}/'
        # The entry is the film itself: its rating is the film's, which no source has as that of an episode
        data[0]['info'].update(rating=kodi_meta.get('rating'), is_show=True)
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


def _find_episodes(mal_id, show, show_meta):
    """Episodes from the first source that has any, else the stored or plainly numbered ones."""
    from resources.lib.ui import artwork_sources
    kodi_meta = control.safe_call(pickle.loads, show['kodi_meta'], default={}) or {}
    if control.getBool('override.meta.api'):
        sources = [control.getSetting('meta.api')]
    elif artwork_sources.is_adult(kodi_meta):
        # AniDB knows nearly every adult title; the other lists are often incomplete or of another show
        sources = ['anidb', 'simkl', 'anizip', 'jikanmoe', 'kitsu']
    else:
        sources = ['simkl', 'anizip', 'jikanmoe', 'anidb', 'kitsu']

    stored = database.get_episode_list(mal_id)
    cache_key = f'no_episodes_{mal_id}_{"_".join(sources)}'
    if not stored:
        checked = database.cache_get(cache_key)
        if checked and database.is_cache_valid(checked['date'], NO_EPISODES_HOURS):
            return _numbered_episodes(mal_id, kodi_meta, show_meta)
    for source in sources:
        # A source that is down or sends something unexpected must not keep the others from being asked
        data = control.safe_call(_episodes_from, source, mal_id, show_meta, default=[], log_msg=f'{source} episodes failed for MAL {mal_id}')
        if data:
            return data
    if stored:
        from resources.lib import indexers
        return indexers.process_episodes(stored, kodi_meta.get('eps_watched'))
    database.cache_insert(cache_key, '1')
    return _numbered_episodes(mal_id, kodi_meta, show_meta)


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


def _fill_episode_gaps(mal_id, episodes, source, dates_required=False, wait=None):
    """Add titles, descriptions and images the episode source lacked to the stored and the listed episodes.

    source(mal_id) returns {episode: (title, plot, image, air date)}. With dates_required only episodes
    with the same air date count, for a source whose show was found by its title.
    """
    rows = {}
    for row in database.get_episode_list(mal_id) if episodes else []:
        stored = pickle.loads(row['kodi_meta'])
        if gaps := _episode_gaps(row['number'], stored['info'], stored['image']):
            rows[row['number']] = (row, stored, gaps)
    if not rows:
        return
    details = extras.within(wait, database.get, source, EPISODE_DETAILS_HOURS, int(mal_id)) or {}
    listed = {ep['info']['episode']: ep for ep in episodes if ep}
    for number, (row, stored, gaps) in rows.items():
        title, plot, image, aired = details.get(number) or (None,) * 4
        dates = _date_part(stored['info'].get('aired')), _date_part(aired)
        if not all(dates):
            if dates_required:
                continue
        elif abs((dates[0] - dates[1]).days) > 3:
            continue  # numbered differently there: these are the details of another episode
        found = {key: value for key, value in (('title', title), ('plot', plot), ('image', image)) if value and key in gaps}
        if aired and not dates[0]:
            found['aired'] = aired[:10]
        if not found:
            continue
        _apply_details(stored, found)
        database.update_episode(mal_id, row['season'], number, row['last_updated'], pickle.dumps(stored), row['filler'], row['anidb_ep_id'])
        if number in listed:
            if control.getBool('interface.cleantitles') and listed[number]['info'].get('playcount') != 1:
                found = {key: value for key, value in found.items() if key in ('image', 'aired')}  # titles and plots are hidden
            _apply_details(listed[number], found)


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


def _anizip_lengths(mal_id):
    """{'usual': minutes most episodes have, 'odd': {episode: minutes} of those much longer or shorter}, or None when the
    request failed.

    AniZip has two sources: TheTVDB (to the minute, but some of its episodes are two in one) and AniDB (in steps of five).
    An episode only counts as different if both say so."""
    from resources.lib.indexers.anizip import ANIZIPAPI
    result = ANIZIPAPI().get_anime_info(mal_id)
    if not result:
        return None
    episodes = {int(number): (ep.get('runtime'), ep.get('length')) for number, ep in (result.get('episodes') or {}).items() if number.isdigit()}
    exact, rounded = (list(filter(None, column)) for column in zip(*episodes.values())) if episodes else ([], [])
    usual, usual_rounded = (statistics.multimode(column)[0] if column else 0 for column in (exact, rounded))
    odd = {}
    for number, (minutes, steps) in episodes.items():
        more, more_rounded = (minutes or usual) - usual, (steps or usual_rounded) - usual_rounded
        if abs(more) >= 3 and (more * more_rounded > 0 or not steps):
            odd[number] = minutes
        elif not minutes and abs(more_rounded) >= 10:
            odd[number] = steps
    return {'usual': usual or usual_rounded, 'odd': odd}


def _film_disc(mal_id):
    """{'url': the picture of the disc a film came on, or ''}, or None when the request failed. Series have none."""
    from resources.lib.endpoints import fanart
    ids = database.get_mappings(mal_id, 'mal_id', fallback=False)
    if not ids or ids['global_media_type'] != 'movie' or not ids['themoviedb_id']:
        return {'url': ''}
    picture = fanart.get_disc(ids['themoviedb_id'])
    return None if picture is None else {'url': picture}


def _add_lengths(episodes, kodi_meta, lengths):
    """Give episodes their length, so skins can say when one would end, and mark those that are not out yet.

    An episode has the show's usual length unless its own is known to differ (property LengthDiffers if it is by much). Not
    stored with the episode: for a new show all of this can still change."""
    usual = kodi_meta.get('duration') or 60 * lengths.get('usual', 0)
    today = datetime.date.today()
    for episode in episodes or []:
        if not episode:
            continue
        if usual:
            episode['info']['duration'] = usual
        minutes = lengths.get('odd', {}).get(episode['info'].get('episode'))
        if minutes and len(episodes) > 1:
            episode['info']['duration'] = 60 * minutes
            if abs(60 * minutes - (usual or 0)) >= ODD_LENGTH:
                episode.setdefault('properties', {})['LengthDiffers'] = 'true'
        aired = _date_part(episode['info'].get('aired'))
        if aired > today if aired else kodi_meta.get('status') in UPCOMING:
            episode.setdefault('properties', {})['AiredUpcoming'] = 'true'  # as in Next Up


def _search_args(mal_id, episode, media_type):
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

    return {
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


def get_sources(mal_id, episode, media_type, rescrape=False, source_select=False, silent=False, only=None, starting=None):
    """Search the enabled providers, or only the ones in `only`. A silent search shows no window; `starting` is the
    busy sign shown instead (ui/starting.py)."""
    from resources.lib import pages
    args = _search_args(mal_id, episode, media_type)
    args.update(rescrape=rescrape, source_select=source_select, silent=silent, only=only, starting=starting)
    return pages.getSourcesHelper(args)


_SETTLED_DAYS = 2  # new releases keep appearing at first, and a search is cached for hours


def _is_settled(episode_data, show):
    """True once an episode is out long enough for its releases to be there."""
    aired = pickle.loads(episode_data['kodi_meta']).get('info', {}).get('aired')
    try:
        return datetime.date.fromisoformat(aired[:10]) <= datetime.date.today() - datetime.timedelta(days=_SETTLED_DAYS)
    except (TypeError, ValueError):
        return pickle.loads(show['kodi_meta']).get('status') in FINISHED


def prefetch_sources(mal_id, episode):
    """Search an episode's sources ahead of time, and fetch the stream link of the release it will play
    with (ready_link). Returns the number of providers with results."""
    episode_data, show = database.get_episode(mal_id, episode), database.get_show(mal_id)
    if not (episode_data and show and _is_settled(episode_data, show)):
        return 0
    from resources.lib.ui import ready_link
    return ready_link.prepare(mal_id, episode, _search_args(mal_id, episode, 'show'))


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
