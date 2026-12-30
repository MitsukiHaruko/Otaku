"""artwork_sources.py - Artwork candidates from every source
============================================================
Newer seasons often have no TVDB/TMDb mapping, so Fanart.tv, TMDb and TVDB return
nothing and the list falls back to the (low resolution) cover. This module:

- finds the series IDs of an earlier season by following MAL's prequel chain,
  so backgrounds come from the whole series (the way TMDb-based add-ons show them);
- lists every background and poster available for a show, with its source and
  size, for skins (artwork) and the Select Fanart / Select Poster pickers;
- stores and reads which of them were chosen for a show.
"""

import pickle
import random
import re
import time

from resources.lib.endpoints import fanart, tmdb, tvdb
from resources.lib.ui import client, control, database, extras, utils

ANILIST_URL = 'https://graphql.anilist.co'
KITSU_URL = 'https://kitsu.io/api/edge/anime/'
SIMKL_URL = 'https://api.simkl.com/'
MAX_PREQUEL_HOPS = 8
# Keeps the lists short enough to scroll with a remote.
MAX_PER_SOURCE = 30
KINDS = ('poster', 'fanart')
PICTURES_HOURS = 24
PICTURES_WAIT = 8  # seconds for all sources together: what comes later is there the next time
_IMAGES_QUERY = '''
query ($id: Int) {
  Media(idMal: $id, type: ANIME) { bannerImage coverImage { extraLarge } }
}'''


# ═══════════════════════════════════════════════════════════════════════════
#  Series IDs from the prequel chain
# ═══════════════════════════════════════════════════════════════════════════

def _usable_ids(meta_ids):
    """TVDB/TMDb IDs from a mapping row, ignoring placeholders such as 'movie'."""
    ids = {}
    for key in ('thetvdb_id', 'themoviedb_id'):
        value = (meta_ids or {}).get(key)
        if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
            ids[key] = int(value)
    return ids


def find_series_ids(mal_id):
    """Return TVDB/TMDb IDs of the nearest earlier season that has them, or {}."""
    return _usable_ids(_find_earlier(mal_id))


def _find_earlier(mal_id):
    """The mapping row of the nearest earlier season that has TVDB/TMDb IDs, or {}."""
    seen = {mal_id}
    current = mal_id
    for _ in range(MAX_PREQUEL_HOPS):
        prequels = [p for p in control.safe_call(utils.get_prequels, current, default=[], log_msg='MAL prequel lookup failed') or []
                    if p not in seen]
        if not prequels:
            break
        for prequel_id in prequels:
            seen.add(prequel_id)
            row = database.get_mappings(prequel_id, 'mal_id')
            if ids := _usable_ids(row):
                control.log(f'Artwork: using series IDs {ids} from prequel mal_id={prequel_id} for mal_id={mal_id}')
                return row
        current = prequels[0]
    return {}


# ═══════════════════════════════════════════════════════════════════════════
#  Kitsu, MyAnimeList, AniList and Simkl images
# ═══════════════════════════════════════════════════════════════════════════

def kitsu_images(mal_id):
    """Kitsu's wide cover (3360x800 when available) and poster for a show. None if Kitsu couldn't be asked."""
    kitsu_id = (database.get_mappings(mal_id, 'mal_id') or {}).get('kitsu_id')
    if not kitsu_id:
        return {}
    response = client.get(f'{KITSU_URL}{kitsu_id}', headers={'Accept': 'application/vnd.api+json'}, timeout=10)
    if _failed(response):
        return None
    attributes = ((control.safe_json(response) or {}).get('data') or {}).get('attributes') or {}
    images = {}
    cover = attributes.get('coverImage') or {}
    if cover.get('original'):
        size = ((cover.get('meta') or {}).get('dimensions') or {}).get('large') or {}
        images['cover'] = (cover['original'], size.get('width'), size.get('height'))
        images['small cover'] = cover.get('small')
    poster = attributes.get('posterImage') or {}
    if poster.get('original'):
        images['poster'] = poster['original']
        images['small poster'] = poster.get('medium')
    return images


def anilist_images(mal_id):
    """AniList's banner and poster for a show. None if AniList couldn't be asked."""
    response = client.post(ANILIST_URL, json_data={'query': _IMAGES_QUERY, 'variables': {'id': int(mal_id)}}, timeout=10)
    if _failed(response):
        return None
    media = ((control.safe_json(response) or {}).get('data') or {}).get('Media') or {}
    return {'banner': media.get('bannerImage'), 'poster': (media.get('coverImage') or {}).get('extraLarge')}


def mal_posters(mal_id):
    """All posters MyAnimeList has for a show. None if it couldn't be asked."""
    response = client.get(f'{control.MAL_API_BASE_URL}/anime/{int(mal_id)}/pictures', timeout=10)
    if _failed(response):
        return None
    found = [(item.get('webp') or item.get('jpg') or {}).get('large_image_url') for item in control.safe_json(response).get('data') or []]
    return [url for url in found if url]


def _failed(response):
    """True for no answer, but not for the answer that there is no such title."""
    return not response and response.status_code != 404


def simkl_background(mal_id):
    """Simkl's 1920x1080 background for a show, or None. Covers many adult titles."""
    client_id = (database.get_info('Simkl') or {}).get('client_id')
    if not client_id:
        return None
    found = control.safe_json(client.get(f'{SIMKL_URL}search/id', params={'mal': mal_id, 'client_id': client_id}))
    simkl_id = (found[0].get('ids') or {}).get('simkl') if isinstance(found, list) and found else None
    if not simkl_id:
        return None
    show = control.safe_json(client.get(f'{SIMKL_URL}anime/{simkl_id}', params={'extended': 'full', 'client_id': client_id}))
    image = show.get('fanart') if isinstance(show, dict) else None
    return f'https://wsrv.nl/?url=https://simkl.in/fanart/{image}_medium.webp' if image else None


# ═══════════════════════════════════════════════════════════════════════════
#  Adult titles
# ═══════════════════════════════════════════════════════════════════════════

def is_adult(anime):
    """True for an adult title, from an AniList/MAL entry or a stored show."""
    if anime.get('isAdult'):
        return True
    genres = anime.get('genres') or anime.get('genre') or []
    return any((g.get('name') if isinstance(g, dict) else g) == 'Hentai' for g in genres)


def release_year(anime):
    """Release year from an AniList/MAL entry or a stored show, or None."""
    year = (anime.get('startDate') or {}).get('year') or anime.get('year')
    if not year:
        aired = anime.get('aired')
        year = str((aired.get('from') if isinstance(aired, dict) else None) or anime.get('start_date') or '')[:4]
    return int(year) if str(year).isdigit() else None


# ═══════════════════════════════════════════════════════════════════════════
#  Every picture of a title
# ═══════════════════════════════════════════════════════════════════════════

# Posters from the sites that have them for each season first, backgrounds from those with large ones
_ORDER = {'poster': ('MyAnimeList', 'AniList', 'Kitsu', 'TMDb', 'TVDB', 'Fanart.tv'),
          'fanart': ('TMDb', 'Fanart.tv', 'TVDB', 'Simkl', 'Kitsu', 'AniList')}
_HOST_LABELS = (('fanart.tv', 'Fanart.tv'), ('tmdb.org', 'TMDb'), ('thetvdb.com', 'TVDB'), ('kitsu', 'Kitsu'),
                ('anilist.co', 'AniList'), ('myanimelist.net', 'MyAnimeList'), ('simkl', 'Simkl'))


def pictures(mal_id):
    """What the sources have for a title: {'poster': [...], 'fanart': [...]}, for each picture a dict with source, url, width and
    height (0 if nobody says) and language ('none' if there are no words on it, '' if nobody says). All of them are asked at once;
    the answers are kept."""
    found = extras.ask(f'pictures_{int(mal_id)}', _find_pictures, mal_id, PICTURES_HOURS)(time.monotonic() + PICTURES_WAIT + 8)
    return {kind: found.get(kind) or [] for kind in KINDS}


def _find_pictures(mal_id):
    mtype, ids, season = _known_as(mal_id)
    finders = {
        'MyAnimeList': lambda: _as_pictures(poster=mal_posters(mal_id)),
        'AniList': lambda: _from_images(anilist_images(mal_id)),
        'Kitsu': lambda: _from_images(kitsu_images(mal_id)),
        'Simkl': lambda: _as_pictures(fanart=[simkl_background(mal_id)], size=(1920, 1080)),
        'TMDb': lambda: tmdb.pictures(ids, mtype, season) if ids else _adult_pictures(mal_id),
    }
    if ids.get('thetvdb_id'):
        finders['TVDB'] = lambda: tvdb.pictures(ids, mtype, season)
    if ids.get('themoviedb_id' if mtype == 'movies' else 'thetvdb_id'):
        finders['Fanart.tv'] = lambda: fanart.pictures(ids, mtype, season)

    def ask(name, finder):
        def find(_mal_id):
            return finder()
        find.__name__ = f'{name} pictures'
        return extras.start(find, mal_id)

    asked = {name: ask(name, finder) for name, finder in finders.items()}
    until = time.monotonic() + PICTURES_WAIT
    answers = {name: answer(until) for name, answer in asked.items()}
    languages = ('', 'none', 'en', 'ja', control.xbmc.getLanguage(control.xbmc.ISO_639_1))
    found = {kind: [] for kind in KINDS}
    for kind, names in _ORDER.items():
        seen = set()
        for name in names:
            theirs = []
            for picture in (answers.get(name) or {}).get(kind) or []:
                picture = {'source': name, **picture, 'url': picture['url'].replace(' ', '%20')}
                if picture['language'] in languages and picture['url'] not in seen:
                    seen.add(picture['url'])
                    theirs.append(picture)
            found[kind] += theirs[:MAX_PER_SOURCE]
    if not all(answers.values()):
        control.log(f"Artwork: no answer from {', '.join(name for name, answer in answers.items() if not answer)} for mal_id={mal_id}")
        found[extras.NOT_ALL] = True
    return found


def _known_as(mal_id):
    """How TMDb, TVDB and Fanart.tv know a title: 'movies' or 'tv', its numbers there and which of the seasons it is. Those of
    the nearest earlier season if it has none of its own."""
    def is_film(row):
        return (row.get('global_media_type') or row.get('anime_media_type') or '').lower() == 'movie'

    def ids_of(row):
        ids = _usable_ids(row)
        if is_film(row):
            ids.pop('thetvdb_id', None)  # that of the series it belongs to
        return ids

    row = database.get_newest_mappings(mal_id) or {}
    if ids := ids_of(row):
        season = row.get('thetvdb_season')
        return 'movies' if is_film(row) else 'tv', ids, season if isinstance(season, int) else None
    # Those a search by title has found (get_meta.update_meta): as a film if it has a single episode
    if show_meta := database.get_show_meta(mal_id):
        if ids := _usable_ids(control.safe_call(pickle.loads, show_meta['meta_ids'], default={})):
            return 'movies' if is_film(row) or _stored_show(mal_id).get('episodes') == 1 else 'tv', ids, None
    earlier = control.safe_call(_find_earlier, mal_id, default={}, log_msg='Series ID lookup failed') or {}
    return 'movies' if is_film(earlier) else 'tv', ids_of(earlier), None


def _stored_show(mal_id):
    show = database.get_show(mal_id)
    return (control.safe_call(pickle.loads, show['kodi_meta'], default={}) or {}) if show else {}


def _as_pictures(poster=(), fanart=(), size=(0, 0)):
    """Addresses alone as pictures. None stays None: the source gave no answer."""
    if poster is None or fanart is None:
        return None
    return {kind: [{'url': url, 'width': size[0], 'height': size[1], 'language': ''} for url in urls if url]
            for kind, urls in (('poster', poster), ('fanart', fanart))}


def _from_images(images):
    """The pictures of kitsu_images and anilist_images."""
    if images is None:
        return None
    found = _as_pictures([images.get('poster')], [images.get('banner')])
    if images.get('cover'):
        url, width, height = images['cover']
        found['fanart'] = [{'url': url, 'width': width or 0, 'height': height or 0, 'language': ''}]
    for kind, small in (('poster', images.get('small poster')), ('fanart', images.get('small cover'))):
        for picture in found[kind] if small else []:
            picture['small'] = small
    return found


def _adult_pictures(mal_id):
    from resources.lib.ui import get_meta
    return _as_pictures(fanart=[url for url, _ in get_meta.adult_backgrounds(mal_id)])


def _source_label(url):
    return next((label for host, label in _HOST_LABELS if host in url), '')


def _smaller(url):
    """A smaller version of a picture, by the rules its site names them with. The picture itself where there is none."""
    url = re.sub(r'(//image\.tmdb\.org/t/p/)\w+/', r'\1w500/', url)
    url = url.replace('//assets.fanart.tv/fanart/', '//assets.fanart.tv/bigpreview/')
    return re.sub(r'(//artworks\.thetvdb\.com/.+?)(?<!_t)(\.\w+)$', r'\1_t\2', url)


def standard(kind, mal_id):
    """The pictures a title shows while none have been chosen for it: its backgrounds or its poster."""
    if kind == 'poster':
        found = _stored_show(mal_id).get('poster')
    else:
        stored = database.get_show_meta(mal_id)
        found = (control.safe_call(pickle.loads, stored['art'], default={}) or {}).get('fanart') if stored else None
        if not found and (episode := database.get_episode(mal_id)):
            found = ((control.safe_call(pickle.loads, episode['kodi_meta'], default={}) or {}).get('image') or {}).get('fanart')
    found = found if isinstance(found, list) else [found]
    return list(dict.fromkeys(url.replace(' ', '%20') for url in found if url))


def artwork(mal_id, only_known=False):
    """All pictures of a title, the ones it shows first, as dicts like those of pictures() with these besides: kind, small (the
    address of a smaller version), used and standard: its place among the ones it shows, and among the ones it would show if none
    had been chosen; 0 if it isn't among them. only_known: without asking anybody for more than those."""
    found = {} if only_known else pictures(mal_id)
    every = []
    for kind in KINDS:
        usual = standard(kind, mal_id)
        used = chosen(kind, mal_id) or usual
        known = {picture['url']: picture for picture in found.get(kind) or []}
        for url in dict.fromkeys((*used, *usual, *known)):
            picture = known.get(url) or {'url': url, 'source': _source_label(url)}
            every.append({**picture, 'kind': kind, 'small': picture.get('small') or _smaller(url),
                          'used': used.index(url) + 1 if url in used else 0, 'standard': usual.index(url) + 1 if url in usual else 0})
    return every


def _choices(kind, mal_id):
    """The same for the pickers: address and label."""
    found = []
    for picture in artwork(mal_id):
        if picture['kind'] == kind:
            size = f" {picture['width']}x{picture['height']}" if picture.get('width') else ''
            found.append({'url': picture['url'], 'label': f"{picture['source'] or 'Other'}{size}{' (default)' if picture['standard'] else ''}"})
    return found


def background_choices(mal_id):
    """Every background for a show, those it shows first."""
    return _choices('fanart', mal_id)


def poster_choices(mal_id):
    """Every poster for a show, the one it shows first."""
    return _choices('poster', mal_id)


# ═══════════════════════════════════════════════════════════════════════════
#  Per-show selections
# ═══════════════════════════════════════════════════════════════════════════

def chosen(kind, mal_id):
    """The pictures chosen for a title, [] if it shows its standard ones."""
    if kind == 'poster':  # a single one; the picker stores its address as it is
        url = get_selection('poster', mal_id)
        return [url.replace(' ', '%20')] if url else []
    return get_selections(kind, mal_id)


def poster_of(mal_id, usual):
    """The poster chosen for a title, or its usual one."""
    return next(iter(chosen('poster', mal_id)), usual) if mal_id else usual


def choose(kind, mal_id, urls):
    """Have a title show these pictures from now on, in this order; none for the standard ones."""
    urls = decode_selections(encode_selections(urls))
    if kind == 'poster':
        set_selection('poster', mal_id, urls[0] if urls else '')
    else:  # the standard ones aren't written down: so they can still get better
        set_selections('fanart', mal_id, [] if urls == standard('fanart', mal_id) else urls)


def get_selection(kind, mal_id, mal_ids=None, selections=None):
    """The URL chosen for a show (kind is 'fanart' or 'poster'), or ''."""
    if mal_ids is None:
        mal_ids = control.getStringList(f'{kind}.mal_ids')
        selections = control.getStringList(f'{kind}.selections')
    try:
        index = mal_ids.index(str(mal_id))
        return selections[index] if index < len(selections) else ''
    except (ValueError, IndexError, AttributeError):
        return ''


def set_selection(kind, mal_id, url):
    # Shows without a selection aren't kept, and both lists always have the same length
    stored = dict(zip(control.getStringList(f'{kind}.mal_ids'), control.getStringList(f'{kind}.selections')))
    stored[str(mal_id)] = url
    stored = {number: chosen for number, chosen in stored.items() if chosen}
    control.setStringList(f'{kind}.mal_ids', list(stored))
    control.setStringList(f'{kind}.selections', list(stored.values()))


def encode_selections(urls):
    """Join ticked URLs into one stored entry, separated by single spaces.

    Empty URLs and URLs containing '|' (Kodi's list separator) are dropped, literal
    spaces become %20 and duplicates are removed while keeping the order.
    """
    result = []
    for url in urls or []:
        if not url or '|' in url:
            continue
        url = url.replace(' ', '%20')
        if url not in result:
            result.append(url)
    return ' '.join(result)


def decode_selections(value):
    """Split a stored entry into its URLs. '' gives [] and an old single URL gives [url]."""
    return value.split() if value else []


def get_selections(kind, mal_id, mal_ids=None, selections=None):
    """The list of URLs ticked for a show, or [] for the default shuffle."""
    return decode_selections(get_selection(kind, mal_id, mal_ids, selections))


def set_selections(kind, mal_id, urls):
    set_selection(kind, mal_id, encode_selections(urls))


def toggle_selection(kind, mal_id, url):
    """Tick the URL if it is missing, otherwise untick it. Saves and returns the new list."""
    url = url.replace(' ', '%20')
    urls = get_selections(kind, mal_id)
    if url in urls:
        urls.remove(url)
    else:
        urls.append(url)
    set_selections(kind, mal_id, urls)
    return decode_selections(encode_selections(urls))


def pick_selected(value, fallback_list):
    """One random URL from the stored entry, else from the fallback list, else ''."""
    urls = decode_selections(value)
    if urls:
        return random.choice(urls)
    if fallback_list:
        return random.choice(fallback_list)
    return ''
