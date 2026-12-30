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
from resources.lib.ui import client, control, database, utils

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

def _provider_art(meta_ids, mtype):
    """Unlimited artwork from Fanart.tv, TMDb and TVDB for a set of IDs."""
    if not meta_ids:
        return []
    results = []
    for name, getter in (('Fanart.tv', fanart.getArt), ('TMDb', tmdb.getArt), ('TVDB', tvdb.getArt)):
        art = control.safe_call(getter, meta_ids, mtype, limit=None, default={}, log_msg=f'{name} fetch failed') or {}
        results.append((name, art))
    return results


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
                ('anilist.co', 'AniList'), ('myanimelist.net', 'MyAnimeList'))


def _source_label(url):
    return next((label for host, label in _HOST_LABELS if host in url), '')


def _add(choices, url, label):
    if url and url not in {c['url'] for c in choices}:
        choices.append({'url': url, 'label': label})


def _add_many(choices, urls, label):
    for url in (urls or [])[:MAX_PER_SOURCE]:
        _add(choices, url, label)


def _show_ids(mal_id):
    own = _usable_ids(database.get_mappings(mal_id, 'mal_id'))
    return own, ({} if own else find_series_ids(mal_id))


def background_choices(mal_id, mtype='tv', stored=None):
    """Every background for a show: full-size art first, the cover last."""
    choices = []
    for url in stored or []:
        _add(choices, url, f'{_source_label(url)} (in use)')
    own, series = _show_ids(mal_id)
    for ids, scope in ((own, ''), (series, ' (series)')):
        for name, art in _provider_art(ids, mtype):
            _add_many(choices, art.get('fanart'), f'{name}{scope}')
    kitsu = control.safe_call(kitsu_images, mal_id, default={}, log_msg='Kitsu image fetch failed') or {}
    if kitsu.get('cover'):
        url, width, height = kitsu['cover']
        _add(choices, url, f'Kitsu banner {width}x{height}' if width else 'Kitsu banner')
    anilist = control.safe_call(anilist_images, mal_id, default={}, log_msg='AniList image fetch failed') or {}
    _add(choices, anilist.get('banner'), 'AniList banner (low resolution)')
    return choices


def poster_choices(mal_id, mtype='tv', current=None):
    """Every poster for a show, the current one first."""
    choices = []
    if current:
        _add(choices, current, f'{_source_label(current)} (in use)')
    anilist = control.safe_call(anilist_images, mal_id, default={}, log_msg='AniList image fetch failed') or {}
    _add(choices, anilist.get('poster'), 'AniList')
    kitsu = control.safe_call(kitsu_images, mal_id, default={}, log_msg='Kitsu image fetch failed') or {}
    _add(choices, kitsu.get('poster'), 'Kitsu')
    own, series = _show_ids(mal_id)
    for ids, scope in ((own, ''), (series, ' (series)')):
        for name, art in _provider_art(ids, mtype):
            # Fanart.tv "thumb" images are landscape; only TMDb and TVDB thumbs are posters.
            if name != 'Fanart.tv':
                _add_many(choices, art.get('thumb'), f'{name}{scope}')
    return choices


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
