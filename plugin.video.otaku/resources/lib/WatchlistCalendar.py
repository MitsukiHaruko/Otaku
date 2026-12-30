"""WatchlistCalendar.py - Air times of the shows on the user's watchlists
=======================================================================
AniList publishes the air time of every episode. The schedule of a whole week is fetched
(about three requests, kept for a few hours) and matched with the watchlists by MAL id, so it
works the same for AniList, Kitsu, MyAnimeList and Simkl.
"""

import datetime
import os
import pickle
import random
import re
import time

import xbmc

from resources.lib.ui import airing_info, client, control, database, utils

_ANILIST_URL = 'https://graphql.anilist.co'
_CACHE_HOURS = 3
_MAX_PAGES = 10

_WEEK_QUERY = '''
query ($page: Int, $from: Int, $to: Int) {
    Page(page: $page, perPage: 50) {
        pageInfo { hasNextPage }
        airingSchedules(airingAt_greater: $from, airingAt_lesser: $to, sort: TIME) {
            airingAt
            episode
            media {
                idMal
                episodes
                genres
                title { romaji english }
                coverImage { large }
                bannerImage
                description(asHtml: false)
                studios(isMain: true) { nodes { name } }
            }
        }
    }
}
'''


def week_start(offset=0, today=None):
    """Monday of the week *offset* weeks from now."""
    today = today or datetime.date.today()
    return today + datetime.timedelta(days=7 * offset - today.weekday())


def _timestamp(day):
    # Local midnight. Goes through the date's own time zone offset, so weeks with a clock change are right
    return int(datetime.datetime(day.year, day.month, day.day).timestamp())


def _fetch_week(start, end):
    """Everything that airs between two Unix times, or None if a request failed."""
    result = []
    for page in range(1, _MAX_PAGES + 1):
        variables = {'page': page, 'from': start - 1, 'to': end}
        response = client.post(_ANILIST_URL, json_data={'query': _WEEK_QUERY, 'variables': variables})
        if not response:
            return None
        data = (response.json().get('data') or {}).get('Page')
        if not data:
            return None
        result += [s for s in data['airingSchedules'] if (s.get('media') or {}).get('idMal')]
        if not data['pageInfo']['hasNextPage']:
            break
    return result


def _progress(service, item):
    """Watched episodes of a stored watchlist entry; every service has its own format."""
    if service == 'anilist':
        value = item.get('progress')
    elif service == 'mal':
        value = (item.get('list_status') or {}).get('num_episodes_watched')
    elif service == 'kitsu':
        value = ((item.get('entry') or item).get('attributes') or {}).get('progress')
    else:
        value = item.get('watched_episodes_count')
    return int(value or 0)


def watchlist_shows():
    """{mal_id: {'progress': watched episodes, 'planned': bool}} of all enabled watchlists."""
    from resources.lib.WatchlistFlavor import WatchlistFlavor
    shows = {}
    for service in control.enabled_watchlists():
        # dict.fromkeys: rewatching is the same list as watching on most services
        statuses = dict.fromkeys(WatchlistFlavor._STATUS_MAP[s][service] for s in ('watching', 'rewatching', 'plan_to_watch'))
        planned = WatchlistFlavor._STATUS_MAP['plan_to_watch'][service]
        for status in statuses:
            try:
                WatchlistFlavor.watchlist_status_request(service, status, False, cache_only=True)
            except Exception as e:
                control.log(f'Calendar: could not refresh {service} {status}: {e}', 'warning')
            for row in database.get_watchlist_cache(service, status):
                if not row['mal_id']:
                    continue
                show = shows.setdefault(int(row['mal_id']), {'progress': 0, 'planned': True})
                show['progress'] = max(show['progress'], _progress(service, pickle.loads(row['data'])))
                show['planned'] = show['planned'] and status == planned
    return shows


def get_week(offset, shows):
    """Seven lists (Monday to Sunday) of the episodes of *shows* airing that week, or None on failure."""
    monday = week_start(offset)
    start, end = _timestamp(monday), _timestamp(monday + datetime.timedelta(days=7))
    schedule = database.get(_fetch_week, _CACHE_HOURS, start, end)
    if schedule is None:
        return None
    title_lang = ['romaji', 'english'][control.getInt('titlelanguage')]
    hide_adult = control.getBool('interface.hide.adult')
    days = [[] for _ in range(7)]
    for airing in schedule:
        media = airing['media']
        show = shows.get(int(media['idMal']))
        if not show or hide_adult and control._is_hidden({'info': {'genre': media.get('genres')}}):
            continue
        days[datetime.datetime.fromtimestamp(airing['airingAt']).weekday()].append({
            'mal_id': int(media['idMal']),
            'title': media['title'].get(title_lang) or media['title'].get('romaji') or '',
            'poster': (media.get('coverImage') or {}).get('large') or '',
            'episode': airing['episode'],
            'episodes': media.get('episodes') or 0,
            'airing_at': airing['airingAt'],
            'planned': show['planned'],
            'progress': show['progress'],
            'banner': media.get('bannerImage') or '',
            'plot': re.sub(r'\s*\(Source:[^)]*\)\s*$', '', re.sub(r'<[^>]+>', '', media.get('description') or '')).strip(),
            'studio': ', '.join(n['name'] for n in (media.get('studios') or {}).get('nodes') or []),
        })
    return days


def show_art(mal_id):
    """Artwork Otaku stored for a show it has opened before, and what was chosen for it (one of each kind), or {}."""
    from resources.lib.ui import artwork_sources
    show_meta = database.get_show_meta(mal_id)
    stored = pickle.loads(show_meta['art']) if show_meta and show_meta.get('art') else {}
    stored.update({kind: urls for kind in artwork_sources.KINDS if (urls := artwork_sources.chosen(kind, mal_id))})
    return {k: random.choice(v) if isinstance(v, list) else v for k, v in stored.items() if v}


def countdown(airing_at, now):
    """(string id, number) describing how far away an air time is."""
    minutes = int(abs(airing_at - now) // 60)
    past = airing_at <= now
    if minutes < 60:
        return (30569 if past else 30566), max(minutes, 1)
    if minutes < 48 * 60:
        return (30570 if past else 30567), minutes // 60
    return (30571 if past else 30568), minutes // (24 * 60)


def _day_label(airing_at, today=None):
    date = datetime.datetime.fromtimestamp(airing_at).date()
    days = (date - (today or datetime.date.today())).days
    if days in (0, 1):
        return xbmc.getLocalizedString(33006 + days)  # Kodi's own 'Today' and 'Tomorrow'
    return xbmc.getLocalizedString(41 + date.weekday())  # Kodi strings 41-47 are Mon..Sun


def upcoming_items():
    """List for a home screen row: the full calendar first, then what airs in the next seven days."""
    picture = os.path.join(control.IMAGES_PATH, 'watchlist-calendar.png')
    items = [utils.allocate_item(control.lang(30558), 'watchlist_calendar', False, False, [], 'airing_anime_calendar.png',
                                 {'title': control.lang(30558), 'plot': control.lang(30575)}, fanart=picture,
                                 poster='airing_anime_calendar.png', landscape=picture)]
    if not control.enabled_watchlists():
        return items
    now = time.time()
    shows = watchlist_shows()
    episodes = [e for offset in (0, 1) for day in get_week(offset, shows) or [] for e in day]
    for episode in episodes:
        if now < episode['airing_at'] < now + 7 * 86400:
            items.append(_upcoming_item(episode))
    return items


def _upcoming_item(episode):
    mal_id = episode['mal_id']
    show_meta = database.get_show_meta(mal_id)
    stored = pickle.loads(show_meta['art']) if show_meta and show_meta.get('art') else {}
    art = {k: random.choice(v) if isinstance(v, list) else v for k, v in stored.items() if v and k != 'fanart'}
    when = f"{_day_label(episode['airing_at'])} {airing_info.format_air_time(episode['airing_at'])}"
    number = control.lang(30564) % episode['episode']
    info = {
        'UniqueIDs': {'mal_id': str(mal_id)},
        'title': f"{when} • {episode['title']}",
        'plot': f"{when} • {number}",
        'mediatype': 'tvshow',
    }
    return utils.allocate_item(
        info['title'], f'animes/{mal_id}/', True, False, [], episode['poster'], info,
        fanart=stored.get('fanart') or episode['poster'], poster=episode['poster'], landscape=art.get('thumb'),
        banner=art.get('banner'), clearart=art.get('clearart'), clearlogo=art.get('clearlogo'))
