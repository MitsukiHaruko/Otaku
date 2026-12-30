import itertools

from resources.lib.ui import client, control, database

api_info = database.get_info('TMDB') or {}
apiKey = api_info.get('api_key', '')
baseUrl = "https://api.themoviedb.org/3/"
thumbPath = "https://image.tmdb.org/t/p/w500"
backgroundPath = "https://image.tmdb.org/t/p/original"
SEASON_PICTURES = 12  # of each kind, before those of the whole show


def _find_id(meta_ids):
    """The number of a title at TMDB. None if neither the mappings nor TMDB itself know it."""
    mid = meta_ids.get('themoviedb_id')
    if mid is None:
        tvdb = meta_ids.get('thetvdb_id')
        if tvdb:
            params = {
                'external_source': 'tvdb_id',
                "api_key": apiKey
            }
            response = client.get(f'{baseUrl}find/{tvdb}', params=params)
            res = control.safe_json(response)
            res = res.get('tv_results')
            if res:
                mid = res[0].get('id')
    return mid


def pictures(meta_ids, mtype, season=None):
    """Every poster and background of a title (see artwork_sources.pictures): those of its season first, then the best rated ones.
    None if TMDB couldn't be asked."""
    mid = _find_id(meta_ids)
    found = {'poster': [], 'fanart': []}
    if not mid:
        return found
    paths = [f'tv/{mid}/season/{season}'] if season and mtype == 'tv' else []
    languages = dict.fromkeys(('en', 'ja', control.xbmc.getLanguage(control.xbmc.ISO_639_1) or 'en', 'null'))
    for path in (*paths, f'{mtype[0:5]}/{mid}'):
        response = client.get(f'{baseUrl}{path}/images', params={'include_image_language': ','.join(languages), 'api_key': apiKey}, timeout=10)
        if not response and response.status_code != 404:
            return None
        known = control.safe_json(response)
        for kind, name, size in (('poster', 'posters', thumbPath), ('fanart', 'backdrops', backgroundPath)):
            found[kind] += [{'url': size + item['file_path'], 'width': item.get('width') or 0, 'height': item.get('height') or 0,
                             'language': item.get('iso_639_1') or 'none'} for item in known.get(name) or []
                            if item.get('file_path')][:SEASON_PICTURES if 'season' in path else None]
    return found


def getArt(meta_ids, mtype, limit=None):
    art = {}
    mid = _find_id(meta_ids)

    if mid:
        params = {
            'include_image_language': 'en,ja,null',
            "api_key": apiKey
        }
        response = client.get(f'{baseUrl}{mtype[0:5]}/{mid}/images', params=params)
        res = control.safe_json(response)

        if res:
            # Backdrops are for fanart (wide 16:9 background images)
            if res.get('backdrops'):
                # Plain artwork before versions with the title written on them
                backdrops = sorted(res['backdrops'], key=lambda item: bool(item.get('iso_639_1')))
                backdrops = backdrops[:limit] if limit else backdrops
                items = [backgroundPath + item['file_path'] for item in backdrops if item.get('file_path')]
                art['fanart'] = items

            # Posters are for thumbnails (portrait images)
            if res.get('posters'):
                posters = res['posters'][:limit] if limit else res['posters']
                items = [thumbPath + item['file_path'] for item in posters if item.get('file_path')]
                art['thumb'] = items

            # Logos are clearlogos (transparent PNG title/logo images)
            if res.get('logos'):
                logos = res['logos'][:limit] if limit else res['logos']
                items = [backgroundPath + item["file_path"] for item in logos if item.get('file_path')]
                art['clearlogo'] = items
    return art


def searchByTitle(title, mtype):
    """Search TMDB by title and return the discovered TMDB ID, or None."""
    if not title:
        return None
    search_type = 'movie' if mtype == 'movies' else 'tv'
    params = {
        'query': title,
        'api_key': apiKey
    }
    response = client.get(f'{baseUrl}search/{search_type}', params=params)
    res = control.safe_json(response)
    results = res.get('results', [])
    if results:
        return results[0].get('id')
    return None


def _find_adult(titles, year, animation_only=True):
    """Search results for an adult anime as (type, result), best first. TMDB hides adult titles from normal searches.

    Adult titles are often short or generic, so a result only counts when TMDB marks it as
    adult animation released within a year of the anime. Some entries lack the animation genre.
    """
    if not year:
        return
    seen = set()
    for title in titles:
        for search_type in ('tv', 'movie'):
            params = {'query': title, 'include_adult': 'true', 'api_key': apiKey}
            res = control.safe_json(client.get(f'{baseUrl}search/{search_type}', params=params)) or {}
            for item in (res.get('results') or [])[:5]:
                released = (item.get('first_air_date') or item.get('release_date') or '')[:4]
                if (item.get('adult') and (16 in (item.get('genre_ids') or []) or not animation_only)
                        and (search_type, item['id']) not in seen and released.isdigit() and abs(int(released) - int(year)) <= 1):
                    seen.add((search_type, item['id']))
                    yield search_type, item


def search_adult_backdrops(titles, year):
    """Backdrops of an adult anime found by title."""
    for search_type, item in _find_adult(titles, year):
        if item.get('backdrop_path'):
            art = getArt({'themoviedb_id': item['id']}, 'movies' if search_type == 'movie' else 'tv')
            return art.get('fanart') or [backgroundPath + item['backdrop_path']]
    return []


def search_adult_episodes(titles, year):
    """{episode: (title, plot, image, air date)} of an adult anime found by title.

    Takes the first match with descriptions. The caller must compare the air dates.
    """
    found = {}
    for search_type, item in itertools.islice(_find_adult(titles, year, animation_only=False), 5):
        if search_type == 'movie':
            image = thumbPath + item['backdrop_path'] if item.get('backdrop_path') else None
            episodes = {1: (None, item.get('overview'), image, item.get('release_date'))}
            if item.get('overview'):
                return episodes
            found = found or episodes
            continue
        season = control.safe_json(client.get(f'{baseUrl}tv/{item["id"]}/season/1', params={'api_key': apiKey})) or {}
        episodes = {}
        for ep in season.get('episodes') or []:
            number, name = ep.get('episode_number'), ep.get('name')
            image = thumbPath + ep['still_path'] if ep.get('still_path') else None
            episodes[number] = (None if name == f'Episode {number}' else name, ep.get('overview'), image, ep.get('air_date'))
        if any(plot for _, plot, _, _ in episodes.values()):
            return episodes
        found = found or episodes
    return found


def get_episode_titles(tmdb_id, season_number, episode_number):
    params = {
        'include_image_language': 'en,ja,null',
        "api_key": apiKey
    }
    response = client.get(f'{baseUrl}tv/{tmdb_id}/season/{season_number}/episode/{episode_number}/translations', params=params)
    res = control.safe_json(response)

    # Extract English name, fallback to Japanese if not found
    translations = res.get('translations', [])
    for t in translations:
        if t.get('iso_639_1') == 'en':
            data = t.get('data', {})
            name = data.get('name')
            if name:
                return [name]
    for t in translations:
        if t.get('iso_639_1') == 'ja':
            data = t.get('data', {})
            name = data.get('name')
            if name:
                return [name]
    return []
