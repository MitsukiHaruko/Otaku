from resources.lib.ui import client, control, database

api_info = database.get_info('Fanart-TV') or {}
api_key = api_info.get('api_key', '')
baseUrl = "https://webservice.fanart.tv/v3"
lang = ['en', 'ja', '']
headers = {'Api-Key': api_key}
language = ["ja", 'en'][control.getInt("titlelanguage")]
# What the posters and backgrounds are called there, and the size it asks for
PICTURES = {
    'movies': {'poster': {'movieposter': (1000, 1426)}, 'fanart': {'movie4kbackground': (3840, 2160), 'moviebackground': (1920, 1080)}},
    'tv': {'poster': {'seasonposter': (1000, 1426), 'tvposter': (1000, 1426)}, 'fanart': {'show4kbackground': (3840, 2160), 'showbackground': (1920, 1080)}},
}


def getArt(meta_ids, mtype, limit=None):
    art = {}
    if mid := meta_ids.get('themoviedb_id') if mtype == 'movies' else meta_ids.get('thetvdb_id'):
        response = client.get(f'{baseUrl}/{mtype}/{mid}', headers=headers)
        res = control.safe_json(response)
        if res:
            if mtype == 'movies':
                if res.get('moviebackground'):
                    items = [item.get('url') for item in res['moviebackground'] if item.get('lang') in lang]
                    art['fanart'] = items[:limit] if limit else items
                if res.get('moviethumb'):
                    items = [item.get('url') for item in res['moviethumb'] if item.get('lang') in lang]
                    art['thumb'] = items[:limit] if limit else items
            else:
                if res.get('showbackground'):
                    items = [item.get('url') for item in res['showbackground'] if item.get('lang') in lang]
                    art['fanart'] = items[:limit] if limit else items
                if res.get('tvthumb'):
                    items = [item.get('url') for item in res['tvthumb'] if item.get('lang') in lang]
                    art['thumb'] = items[:limit] if limit else items

            if res.get('clearart'):
                items = [item.get('url') for item in res['clearart'] if item.get('lang') in lang]
                art['clearart'] = items[:limit] if limit else items
            elif res.get('hdclearart'):
                items = [item.get('url') for item in res['hdclearart'] if item.get('lang') in lang]
                art['clearart'] = items[:limit] if limit else items
            elif res.get('hdmovieclearart'):
                items = [item.get('url') for item in res['hdmovieclearart'] if item.get('lang') in lang]
                art['clearart'] = items[:limit] if limit else items

            if res.get('clearlogo'):
                items = sorted([item for item in res['clearlogo'] if item.get('lang') in lang], key=lambda x: int(x.get('id', 0)))
                logos = []
                logo = control.safe_next(x['url'] for x in items if x['lang'] == language)
                if logo:
                    logos.append(logo)
                if not logos:
                    logo = control.safe_next(x['url'] for x in items)
                    if logo:
                        logos.append(logo)
                art['clearlogo'] = logos
            elif res.get('hdtvlogo'):
                items = sorted([item for item in res['hdtvlogo'] if item.get('lang') in lang], key=lambda x: int(x.get('id', 0)))
                logos = []
                logo = control.safe_next(x['url'] for x in items if x['lang'] == language)
                if logo:
                    logos.append(logo)
                if not logos:
                    logo = control.safe_next(x['url'] for x in items)
                    if logo:
                        logos.append(logo)
                art['clearlogo'] = logos
            elif res.get('hdmovielogo'):
                items = sorted([item for item in res['hdmovielogo'] if item.get('lang') in lang], key=lambda x: int(x.get('id', 0)))
                logos = []
                logo = control.safe_next(x['url'] for x in items if x['lang'] == language)
                if logo:
                    logos.append(logo)
                if not logos:
                    logo = control.safe_next(x['url'] for x in items)
                    if logo:
                        logos.append(logo)
                art['clearlogo'] = logos
    return art


def pictures(meta_ids, mtype, season=None):
    """Every poster and background of a title (see artwork_sources.pictures): those of its season first, then the most liked ones.
    None if Fanart.tv couldn't be asked."""
    number = meta_ids.get('themoviedb_id' if mtype == 'movies' else 'thetvdb_id')
    response = client.get(f'{baseUrl}/{mtype}/{number}', headers=headers, timeout=10)
    if not response and response.status_code != 404:
        return None
    known, found = control.safe_json(response), {}
    for kind, names in PICTURES[mtype].items():
        found[kind] = [{'url': item['url'], 'width': width, 'height': height, 'language': (item.get('lang') or '').replace('00', 'none')}
                       for name, (width, height) in names.items()
                       for item in sorted(known.get(name) or [], key=lambda item: -control.safe_call(int, item.get('likes'), default=0))
                       if item.get('url') and (name != 'seasonposter' or str(item.get('season')) == str(season))]
    return found


def get_disc(tmdb_id):
    """Address of the picture of a film's disc: a Blu-ray rather than a DVD, in the title language rather than another one.

    '' if Fanart.tv has none (it doesn't have any for series), None if it couldn't be asked."""
    response = client.get(f'{baseUrl}/movies/{tmdb_id}', headers=headers)
    if not response and response.status_code != 404:
        return None
    languages = [language, 'en', '00', '']

    def rank(disc):
        lang = disc.get('lang') or ''
        return (0 if 'bluray' in (disc.get('disc_type') or '') else 1, languages.index(lang) if lang in languages else len(languages),
                -control.safe_call(int, disc.get('likes'), default=0))
    discs = sorted((disc for disc in control.safe_json(response).get('moviedisc') or [] if disc.get('url')), key=rank)
    return discs[0]['url'] if discs else ''
