"""about.py - What a title's page tells beside its story and its episodes
========================================================================
Scores, reviews, the people who made it, the other parts of its story and what is worth knowing. The page of a film has a single
entry, so a skin has room for all of that, and it comes with the list, as properties of the container
(Container.Property(film.…); a skin can have them kept: control.hold_properties): it can be shown together with the page instead
of row after row. A series has the same, called film.… as well. It is kept for some days, but the first time a title is opened it
has to be asked for: the page of a film waits for that a moment (WAIT), the one of a series doesn't. If it is not there by then the
page says film.coming, and a skin that has the properties kept gets the rest once all of it has come.
Numbers start with 1; what nobody knows is empty.

film.score.N.site .value               what it got elsewhere, written the way that site does it (8.3, 83%, 4.0)
film.review.N.name .score .short       the beginning of a review: yours, your friends' (some only gave a score), then the ones AniList's
             .site .date .picture      members found most helpful. friend: 1 for the first two kinds. headline, begins: the same
             .friend .headline .begins for a card with more room (FILM_LINES, CARD_LINES): what its writer put above it, and the text itself
film.reviews                           how many there are
film.read                              the address of all of them as a list, with the whole texts, once the number of the one to
                                       come first (or "about") is put behind it (read)
film.person.N.name .role .picture      director, voices, the others; path: a list of that person's other titles
             .path .first .last        initial (of reviews too): the first letter of the name, in place of a missing picture
film.part.N.name .kind .year .picture  the story in the order to watch it (a series: in which it came out). seen, here: 1
           .path .seen .here
film.tag.R.N                           its genres and what else it is sorted under, as many side by side in row R as fit there
film.fact.N.name .text                 what is worth knowing, a line each
film.about                             the beginning of what else is worth knowing, mostly awards. short: 1 if it is no more than a
          .short .2 .3 .4              few lines. 2, 3, 4: the same for a card with so many lines
film.director .music .based            for a line each. director.long: 1 if it needs two beside a poster
film.badge.picture .colour .sound      of a film: SD, HD, UHD or 8K; Dolby Vision, HDR10plus, HDR or HLG; FLAC 2.0 (what was played last, see
          .age                         media.py), and the age it is rated for
film.episodes                          how many there are, if the list has more entries than that

Friends are the people you follow on AniList. A skin may know of others: the property otaku.friends of Kodi's home window is the
address of a list with what they wrote about a film (%s: its number at TMDB), in the same form as that of film.read. you: 1 for
what is yours there.
"""

import datetime
import html
import pickle
import re
import time

from resources.lib.ui import client, control, database, extras, media, utils

WAIT = 2.5  # seconds after they were asked for: so long the page of a film waits for the answers the first time
LATEST = 15  # the same for what a page tells later. Whoever has not answered by then will not
HOURS, FRIENDS_HOURS = 3 * 24, 6
ANILIST_URL = 'https://graphql.anilist.co'
SCORES, REVIEWS, PEOPLE, PARTS, FACTS = 6, 12, 18, 12, 3  # as many of each at most
FRIENDS = 5  # reviews and scores of yours and your friends that come before the others: there is always room for some of both
WRITERS = 6  # AniList counts asking for the review of one person as one question, and allows 30 of them a minute
SHORT = 190  # letters
TAG_ROWS, ROW_WIDTH, TAG_EDGES, TAG_GAP = 4, 352, 24, 8  # px on a screen that is 1920 wide, for a font of 23 px
NAMES_WIDTH = 262  # the same for the names of the directors, which are written larger, on one line
CARD_WIDTH, FILM_LINES, CARD_LINES, HEADLINES = 414, 5, 6, 2  # for the same font: a review's card, its lines on the page of a film and of a series, and how many at most the headline takes
NOTES_WIDTH = 805  # the same for the card with what is worth knowing, whose letters are larger (26 px on 926)
GIVES_AWAY = re.compile('\ue000(.*?)\ue001', re.S)  # what gives the story away stands between these two in a review

_TITLE = '''
query ($id: Int) {
  Media(idMal: $id, type: ANIME) {
    ...part
    source(version: 3)
    averageScore
    genres
    rankings { rank type allTime year season format }
    characters(sort: [ROLE, RELEVANCE], perPage: 12) { edges { node { name { userPreferred } }
      voiceActors(language: JAPANESE, sort: [RELEVANCE]) { id name { userPreferred } image { large } } } }
    staff(sort: [RELEVANCE], perPage: 25) { edges { role node { id name { userPreferred } image { large } } } }
    reviews(sort: [RATING_DESC], perPage: 8) { nodes { ...whole } }
    relations { edges { relationType(version: 2) node { type ...part } } }
  }
}'''
_WHOLE = '\nfragment whole on Review { summary body(asHtml: true) score createdAt user { id name avatar { large } } }'
_PART = ('\nfragment part on Media { idMal format episodes duration startDate { year month day } title { userPreferred english }'
         ' coverImage { large } }')
_PARTS = '''
query ($ids: [Int]) {
  Page(perPage: 50) { media(idMal_in: $ids, type: ANIME) { ...part } }
}'''
_FRIENDS = '''
query ($id: Int) {
  Media(id: $id) {
    mediaListEntry { ...said }
    reviews(sort: [ID_DESC], perPage: 25) { pageInfo { hasNextPage } nodes { user { id isFollowing } } }
  }
  Page(perPage: 50) { mediaList(mediaId: $id, isFollowing: true, sort: [UPDATED_TIME_DESC]) { ...said } }
}
fragment said on MediaList { score(format: POINT_10_DECIMAL) notes updatedAt user { id name avatar { large } } }'''
DIRECTORS = ('Chief Director', 'General Director', 'Director')
CREW = ('Original Creator', 'Original Story', 'Original Work', 'Script', 'Screenplay', 'Script Composition', 'Series Composition', 'Music',
        'Character Design', 'Original Character Design', 'Art Director', 'Chief Animation Director', 'Theme Song Performance')
AUTHORS = CREW[:3]
SITES = (('myanimelist', 'MyAnimeList', '{:.1f}'), ('anilist', 'AniList', '{:.0f}%'), ('imdb', 'IMDb', '{:.1f}'), ('letterboxd', 'Letterboxd', '{:.1f}'),
         ('tomatoes', 'Tomatoes', '{:.0f}%'), ('metacritic', 'Metacritic', '{:.0f}'), ('tmdb', 'TMDB', '{:.0f}%'), ('trakt', 'Trakt', '{:.0f}%'))
KINDS = {'TV': 'TV', 'TV_SHORT': 'TV', 'MOVIE': 'Movie', 'OVA': 'OVA', 'ONA': 'ONA', 'SPECIAL': 'Special'}
SEASONS = ('TV', 'TV_SHORT', 'ONA')  # of these a story has seasons
BELONGS = ('PREQUEL', 'SEQUEL', 'PARENT', 'SIDE_STORY')  # to the story: no recaps, crossovers and the like
SOURCES = {'MANGA': 30637, 'DOUJINSHI': 30637, 'NOVEL': 30638, 'LIGHT_NOVEL': 30639, 'WEB_NOVEL': 30640, 'VISUAL_NOVEL': 30641, 'VIDEO_GAME': 30642,
           'GAME': 30642, 'COMIC': 30643, 'PICTURE_BOOK': 30644, 'LIVE_ACTION': 30645}


class Page:
    """Asks for all of it at once, while the list of the page is being made."""

    def __init__(self, mal_id):
        self.mal_id = mal_id
        self.film = control.safe_call(media.is_film, mal_id, default=False, log_msg=f'About MAL {mal_id}')
        finders = (_anilist, _mdblist, _myanimelist, _story, _friends) + ((_elsewhere,) if self.film else ())
        # Nobody would see it in the player's menu, nor what comes later than the page of a series if the skin doesn't keep it
        seen = control.for_videos() and (self.film or control.holds_properties())
        self.asked = {find: _ask(find, mal_id) for find in finders} if seen else {}
        self.begun = time.monotonic()
        self.coming = False

    def now(self):
        """What comes with the list."""
        if self.film:
            for answer in self.asked.values():
                answer(self.begun + WAIT)
        if self._there() or not control.holds_properties():
            return self._all() if self.asked else {}
        self.coming = True
        # What stands beside a film's cover should not change any more: that comes now, or not before the rest
        found = self._all() if self.film and self._there(_anilist, _myanimelist) else {}
        return {'film.coming': '1', **_file(self.mal_id, self.film),
                **{key: value for key, value in found.items() if key.startswith(('film.director', 'film.tag.', 'film.badge.'))}}

    def later(self, wait=False):
        """What was missing then, once all of it is there or nothing more is to be expected. Else None."""
        if not self.coming:
            return None
        monitor = control.xbmc.Monitor()
        while not self._there() and time.monotonic() < self.begun + LATEST:
            if not wait or monitor.waitForAbort(.05):
                return None
        self.coming = False
        return {'film.coming': '', **self._all()}

    def _there(self, *finders):
        return all(self.asked[find].there() for find in finders or self.asked)

    def _all(self):
        """What is known by now."""
        return _properties(self.mal_id, self.film, *(answer(0) for answer in self.asked.values()))


def _ask(find, mal_id):
    if find is _elsewhere:
        return extras.start(find, mal_id)
    if find is _friends:
        return extras.ask(_friends_key(mal_id), find, mal_id, FRIENDS_HOURS)
    return extras.ask(f'about{find.__name__}_{int(mal_id)}', find, mal_id, HOURS)


def _friends_key(mal_id):
    return f"about_friends_{int(mal_id)}_{control.getSetting('anilist.userid')}"


def you_changed(mal_id):
    """Your score is another one now: the page of the title asks again."""
    database.cache_remove(_friends_key(mal_id))


def read(mal_id, first):
    """What there is to read about a title, the chosen one first and the others in turn: its reviews, whole, and what else is
    worth knowing. {name, score, site, date, picture, friend, spoiler: 1 if something is left out of text, text, full}"""
    asked = [_ask(find, mal_id) for find in (_anilist, _myanimelist, _friends) + ((_elsewhere,) if media.is_film(mal_id) else ())]
    until = time.monotonic() + 4 * WAIT
    anilist, mal, *friends = (answer(until) for answer in asked)
    found = _reviews(anilist, *friends)
    found.append(_review(control.lang(30646), 'MyAnimeList', mal.get('about') or ''))
    start = len(found) - 1 if first == 'about' else int(first) - 1 if first.isdigit() else 0
    return [review for review in found[start:] + found[:start] if review['full']]


# ═══════════════════════════════════════════════════════════════════════════
#  Questions. Each returns a dict, or None if there was no answer
# ═══════════════════════════════════════════════════════════════════════════

def graphql(query, headers=None, **variables):
    response = client.post(ANILIST_URL, headers=headers, json_data={'query': query, 'variables': variables}, timeout=10)
    return control.safe_json(response).get('data') or ({} if response.status_code == 404 else None)


def _picture(url):
    return '' if not url or re.search(r'/default\.\w+$', url) else url


def name_of(node):
    return ' '.join(((node.get('name') or {}).get('userPreferred') or '').split())


def staff_of(media):
    """[(what somebody did, who)], without the episodes AniList names behind it. Some of it ends with a space there"""
    return [(re.sub(r'\(.*', '', edge.get('role') or '').strip(), edge['node']) for edge in (media.get('staff') or {}).get('edges') or [] if edge.get('node')]


def _person(node, role, voice=False):
    return {'id': node['id'], 'name': name_of(node), 'role': role, 'voice': voice,
            'picture': _picture((node.get('image') or {}).get('large'))}


def _anilist(mal_id):
    data = graphql(_TITLE + _WHOLE + _PART, id=int(mal_id))
    if data is None:
        return None
    media = data.get('Media') or {}
    voices = [_person(edge['voiceActors'][0], name_of(edge.get('node') or {}), True)
              for edge in (media.get('characters') or {}).get('edges') or [] if edge.get('voiceActors')]
    crew = {}  # {person: [what they did]}, in the order of CREW
    edges = staff_of(media)
    for job in DIRECTORS + CREW:
        for role, node in edges:
            if role == job:
                crew.setdefault(node['id'], (node, []))[1].append(role)
    crew = [(roles, _person(node, ', '.join(dict.fromkeys(roles)))) for node, roles in crew.values()]
    reviews = [_whole(review) for review in (media.get('reviews') or {}).get('nodes') or [] if review.get('user')]
    ranks = {'all' if rank.get('allTime') else str(rank.get('year')): rank.get('rank') for rank in media.get('rankings') or []
             if rank.get('type') == 'RATED' and rank.get('format') == media.get('format') and not rank.get('season')}
    related = [edge['node'] for edge in (media.get('relations') or {}).get('edges') or []
               if edge.get('relationType') in BELONGS and (edge.get('node') or {}).get('type') == 'ANIME' and edge['node'].get('idMal')]
    return {'source': media.get('source') or '', 'score': media.get('averageScore') or 0, 'genres': media.get('genres') or [], 'ranks': ranks,
            'reviews': reviews, 'voices': voices, 'directors': [person for roles, person in crew if roles[0] in DIRECTORS],
            'crew': [person for roles, person in crew if roles[0] not in DIRECTORS],
            'parts': [_part(media)] + [_part(node) for node in related if _counts(node)] if media.get('idMal') else []}


def _member(user):
    return {'id': user['id'], 'name': user.get('name') or '', 'picture': _picture((user.get('avatar') or {}).get('large'))}


def _whole(review):
    return {**_member(review['user']), 'score': f"{review['score']}/100" if review.get('score') else '', 'text': _plain(review.get('body') or ''),
            'summary': control.readable(review.get('summary') or '').strip(), 'written': review.get('createdAt') or 0}


def _said(entry):
    """The score and the notes on somebody's list, in the form of a review."""
    return {**_member(entry['user']), 'score': f"{entry['score']:g}/10" if entry.get('score') else '', 'text': control.readable(entry.get('notes') or '').strip(),
            'written': entry.get('updatedAt') or 0}


def _friends(mal_id):
    """What you and the people you follow on AniList think of a title. The ones who only have it on a list are left out."""
    if 'anilist' not in control.enabled_watchlists():
        return _your_score(mal_id)
    anilist_id = database.get_mappings(mal_id, 'mal_id').get('anilist_id')
    if not anilist_id:
        return {}
    login = {'Authorization': f"Bearer {control.getSetting('anilist.token')}"}
    data = graphql(_FRIENDS, login, id=int(anilist_id))
    if data is None:
        return None
    media, you = data.get('Media') or {}, int(control.getSetting('anilist.userid') or 0)
    said = {entry['user']['id']: _said(entry) for entry in [media.get('mediaListEntry')] + ((data.get('Page') or {}).get('mediaList') or [])
            if entry and entry.get('user')}
    reviews = media.get('reviews') or {}
    writers = [user['id'] for user in (review.get('user') for review in reviews.get('nodes') or []) if user and (user.get('isFollowing') or user['id'] == you)]
    if (reviews.get('pageInfo') or {}).get('hasNextPage'):  # the older ones: any of them may have written one
        writers += filter(None, [you, *said])
    wrote = _written_by(list(dict.fromkeys(writers))[:WRITERS], anilist_id, login)
    for review in wrote or []:
        said[review['id']] = {**review, 'score': review['score'] or said.get(review['id'], {}).get('score', '')}
    return {'entries': [{**one, 'you': person == you} for person, one in said.items() if one['score'] or one['text']], extras.NOT_ALL: wrote is None}


def _written_by(people, anilist_id, login):
    if not people:
        return []
    each = ' '.join(f'by{person}: Page(perPage: 1) {{ reviews(mediaId: $id, userId: {person}) {{ ...whole }} }}' for person in people)
    data = graphql(f'query ($id: Int) {{ {each} }}{_WHOLE}', login, id=int(anilist_id))
    return None if data is None else [_whole(review) for page in data.values() for review in (page or {}).get('reviews') or []]


def _your_score(mal_id):
    """The other watchlists only know about you."""
    from resources.lib.WatchlistFlavor import WatchlistFlavor
    flavor = WatchlistFlavor.get_first_enabled_flavor()
    if not flavor:
        return {}
    score = (flavor.get_watchlist_anime_entry(mal_id).get('score') or 0) / (2 if flavor.flavor_name == 'kitsu' else 1)  # Kitsu's best is 20
    return {'entries': [{'id': 0, 'name': '', 'picture': '', 'site': flavor.title, 'score': f'{score:g}/10', 'text': '', 'written': 0, 'you': True}] if score else []}


def _elsewhere(mal_id):
    """What friends the skin knows of wrote."""
    where, tmdb_id = control.getGlobalProp('otaku.friends'), _tmdb_id(mal_id)
    if not where or not tmdb_id:
        return {}
    answer = control.jsonrpc({'jsonrpc': '2.0', 'id': 1, 'method': 'Files.GetDirectory', 'params': {
        'directory': where.replace('%s', str(tmdb_id)), 'media': 'files', 'properties': ['art', 'plot', 'customproperties']}})
    found = []
    for file in (answer.get('result') or {}).get('files') or []:
        says = file.get('customproperties') or {}
        found.append({**{key: says.get(key) or '' for key in ('score', 'site', 'date', 'spoiler', 'full', 'you')}, 'name': file['label'], 'friend': '1',
                      'text': file.get('plot') or '', 'picture': (file.get('art') or {}).get('thumb') or ''})
    return {'entries': found}


def _plain(text):
    """An AniList review (HTML) as text for Kodi: only bold and italic survive. What it marks as a spoiler: GIVES_AWAY."""
    text = re.sub(r"&lt;(/?span(?: class='markdown_spoiler')?)&gt;", r'<\1>', text)  # AniList itself gets that wrong now and then
    text = re.sub(r"<span class='markdown_spoiler'>\s*<span>(.*?)</span>\s*</span>", '\ue000\\1\ue001', text, flags=re.S)
    text = re.sub(r'<(script|style)\b.*?</\1>', '', text, flags=re.S | re.I)
    text = re.sub(r'<br\s*/?>|</li>', '\n', re.sub(r'</p>|</h\d>|</blockquote>|</div>|<hr\s*/?>', '\n\n', text, flags=re.I), flags=re.I)
    text = re.sub(r'<(/?)(?:b|strong)>', r'[\1B]', re.sub(r'<(/?)(?:i|em)>', r'[\1I]', text, flags=re.I), flags=re.I)
    text = control.readable(html.unescape(re.sub(r'<[^>]+>', '', text)))
    # Some of the markup members typed is still there. And of an address, which nobody can follow on a television, only the site
    text = re.sub(r'\[((?:\[/?[BI]\]|[^\]\n])*)\]\((?:https?://[^)\s]*)?\)', r'\1', text)
    text = re.sub(r'^[ \t]*(?:[-_*=~#|—\u2500-\u257f]{3,}[ \t]*$|>+[ \t]*)|~{3}', '', re.sub(r'~!(.*?)!~', '\ue000\\1\ue001', text, flags=re.S), flags=re.M)
    text = re.sub(r'(\*{2,3}|_{2,3})(?=[^\s*_])([^\n]+?)(?<=\S)\1', r'[B]\2[/B]', re.sub(r'^#{1,6}(?:\s+|(?=[^\s#\d]))(.+?)\s*#*$', r'[B]\1[/B]', text, flags=re.M))
    text = re.sub(r'(?<![\w*^<>])([*_])(?=[^\s*_^<>])([^\n]+?)(?<=[^\s*_^<>])\1(?![\w*^<>])', r'[I]\2[/I]', re.sub(r'`([^`\n]+)`', r'\1', text))
    text = re.sub(r'https?://(?:www\.)?([^\s/\[\])>]+)[^\s\[\])>]*', r'\1', text)
    text = re.sub(r'\[B\]\s*\[/B\]|\[I\]\s*\[/I\]', '', text)
    return re.sub(r'\n{3,}', '\n\n', re.sub(r'[ \t]*\n[ \t]*', '\n', text)).strip()


def _mdblist(mal_id):
    from resources.lib.endpoints.mdblist import MDBListAPI
    if media.is_film(mal_id):
        return MDBListAPI().get_scores(mal_id, _tmdb_id(mal_id), 'movie')
    # The other sites have a show as a whole, and MDBList often only knows the MAL id of its first season
    row, show = database.get_newest_mappings(mal_id), ''
    if row.get('anime_media_type') in SEASONS and str(row.get('thetvdb_season')) != '0':
        seasons = [part for part in database.get_parts(row.get('thetvdb_id')) if part['thetvdb_season']]
        show = next(filter(None, (part.get('themoviedb_id') for part in [row] + seasons)), '')
    return MDBListAPI().get_scores(mal_id, show, 'show')


def _tmdb_id(mal_id):
    return database.get_mappings(mal_id, 'mal_id', fallback=False).get('themoviedb_id') or ''


def _myanimelist(mal_id):
    """What MyAnimeList sorts a title under, the age it is rated for there, and the notes about it: mostly awards."""
    response = client.get(f'{control.MAL_API_BASE_URL}/anime/{int(mal_id)}', timeout=10)
    data = control.safe_json(response).get('data')
    if not isinstance(data, dict):
        return {} if response.status_code == 404 else None
    genres, themes = ([one['name'] for kind in kinds for one in data.get(kind) or [] if one.get('name')]
                      for kinds in (('genres', 'explicit_genres'), ('themes', 'demographics')))
    return {'score': data.get('score') or 0, 'genres': genres, 'themes': themes, 'age': control.age_rating(data.get('rating')), 'about': re.sub(r'[ \t]{2,}', ' ', re.sub(r'\s*[\r\n]+\s*', '\n\n', data.get('background') or '')).strip()}


def _story(mal_id):
    """The parts of the story: of a film in the order to watch them (ordered), of a series those that TheTVDB has as one show."""
    film, ids = media.is_film(mal_id), None
    if film:
        from resources.lib.ui.BrowserBase import BrowserBase
        ids = BrowserBase.get_watch_order_ids(mal_id)  # from a site that shuts out who asks often: not for every series
    known = {'ordered': ids is not None, extras.NOT_ALL: film and ids is None}
    seasons = {str(row['mal_id']): (row.get('thetvdb_season'), row.get('thetvdb_part')) for row in database.get_parts(database.get_newest_mappings(mal_id).get('thetvdb_id'))}
    if ids is None:
        ids = sorted(seasons, key=lambda i: abs(int(i) - int(mal_id)))
    if not set(ids) - {str(mal_id)}:
        return {'parts': [], **known}
    data = graphql(_PARTS + _PART, ids=[int(i) for i in ids[:50]])
    if data is None:
        return None
    parts = {str(media['idMal']): _part(media, *seasons.get(str(media['idMal']), ())) for media in (data.get('Page') or {}).get('media') or []
             if _counts(media) or str(media['idMal']) == str(mal_id)}
    return {'parts': [parts[i] for i in ids if i in parts], **known}


def _counts(media):
    """It is a part of a story, no commercial, music video, web short or the like."""
    kind, minutes = media.get('format'), media.get('duration') or 0
    return kind in ('TV', 'MOVIE') or kind in KINDS and minutes >= 15 and minutes * (media.get('episodes') or 1) >= 40


def _part(media, season=0, cour=0):
    """season, cour: as TheTVDB counts them (a: it doesn't). Of a title that is too new for the mappings only its name can tell."""
    title, date, kind = media.get('title') or {}, media.get('startDate') or {}, media.get('format')
    if not season:
        season, cour = utils.named_season(title.values())
    return {'id': media['idMal'], 'name': title.get('english') or title.get('userPreferred') or '', 'kind': KINDS.get(kind, ''),
            'season': season if kind in SEASONS and season != 'a' else 0, 'cour': cour or 0, 'year': date.get('year') or '',
            'date': '-'.join(f'{date.get(part) or 9999:04d}' for part in ('year', 'month', 'day')), 'picture': (media.get('coverImage') or {}).get('large') or ''}


# ═══════════════════════════════════════════════════════════════════════════
#  Answers
# ═══════════════════════════════════════════════════════════════════════════

def _day(seconds):
    return control.safe_call(lambda: control.xbmc.getRegion('dateshort') and datetime.date.fromtimestamp(seconds).strftime(control.xbmc.getRegion('dateshort')), default='')


def _wide(text):
    """About how many px it takes."""
    return sum(23 if letter >= '\u2e80' else 7 if letter in " -'(),.:;!/Ifijlrt" else 19 if letter in 'mwMW' else 16 if letter.isupper() else 13.2 for letter in text)


def on_card(text, most, width=CARD_WIDTH):
    """As much of a text as fits into so many lines of a card, and how many it takes."""
    words, lines, room = _first_lines(text, 500).split(' '), 1, width
    for number, word in enumerate(words):
        if number and _wide(word) > room:
            if lines == most:
                while number > 1 and room < _wide('mm'):  # for the dots
                    number -= 1
                    room += _wide(words[number] + ' ')
                return ' '.join(words[:number]).rstrip(' ,;:.–—-') + ' …', lines
            lines, room = lines + 1, width
        room -= _wide(word + ' ')
    return ' '.join(words), lines


def _card(review, most):
    headline, taken = on_card(review['summary'], HEADLINES) if review.get('summary') and review['text'] else ('', 0)
    return {'headline': headline, 'begins': on_card(review['text'], most - taken)[0]}


def _first_lines(text, most):
    text = re.sub(r'\s+', ' ', re.sub(r'\[/?[BI]\]', '', text)).strip()
    return text if len(text) <= most else text[:most].rsplit(' ', 1)[0].rstrip(' ,;:.–—-') + ' …'


def _review(name, site, text, score='', written=0, picture='', summary='', friend='', you=''):
    """text: without what gives the story away; full: with it, in another colour."""
    return {'name': name, 'site': site, 'score': score, 'date': _day(written) if written else '', 'picture': picture, 'summary': summary,
            'friend': friend, 'you': you, 'spoiler': '1' if GIVES_AWAY.search(text) else '', 'text': GIVES_AWAY.sub('[…]', text),
            'full': GIVES_AWAY.sub(r'[COLOR ffffd34d]\1[/COLOR]', text)}


def _reviews(anilist, friends, elsewhere=None):
    """All there are: yours, your friends' (whoever wrote something first), then AniList's."""
    def shown(one, **more):
        return _review(one['name'], one.get('site', 'AniList'), one['text'], one['score'], one['written'], one['picture'], one.get('summary', ''), **more)

    said = friends.get('entries') or []
    known = ((elsewhere or {}).get('entries') or []) + [shown({**one, 'name': control.lang(30647)}, friend='1', you='1') if one['you'] else shown(one, friend='1') for one in said]
    known.sort(key=lambda review: (not review['you'], not review['text']))
    return known[:FRIENDS] + [shown(review) for review in anilist.get('reviews') or [] if review['id'] not in [one['id'] for one in said]] + known[FRIENDS:]


def _scores(anilist, mdblist, mal):
    numbers = dict(mdblist.get('scores') or {})
    numbers['myanimelist'] = mal.get('score') or numbers.get('myanimelist')
    numbers['anilist'] = anilist.get('score')
    numbers['letterboxd'] = (numbers.get('letterboxd') or 0) / 2  # out of 5 stars there, MDBList doubles it
    return [(name, form.format(numbers[site])) for site, name, form in SITES if numbers.get(site)]


def _facts(anilist, mdblist, mal):
    ranks, lines = anilist.get('ranks') or {}, []
    year = next((year for year in ranks if year != 'all'), None)
    where = [control.lang(30633) % (ranks[year], year)] if year else []
    where += [control.lang(30634) % ranks['all']] if ranks.get('all') else []
    if where:
        lines.append((control.lang(30632), '  ·  '.join(where)))
    if mdblist.get('awards') and not mal.get('about'):
        lines.append((control.lang(30631), mdblist['awards']))
    if (revenue := mdblist.get('revenue') or 0) >= 100000:
        lines.append((control.lang(30635), control.lang(30636) % (f'{revenue / 1e6:.1f}' if revenue < 1e7 else f'{revenue / 1e6:.0f}')))
    return lines


def _in_two(name):
    """A name in two lines."""
    first, _, last = name.partition(' ') if name.count(' ') < 2 else name.rpartition(' ')
    return {'first': first, 'last': last}


def _once_each(people):
    """Someone with two characters, or a director who also lent a voice, is there once, with all of it."""
    found = {}
    for person in people:
        if person['id'] not in found:
            found[person['id']] = dict(person)
        elif person['role'] not in found[person['id']]['role'].split(', '):
            found[person['id']]['role'] += f", {person['role']}"
    return list(found.values())


def _based_on(anilist):
    word = SOURCES.get(anilist.get('source'))
    if not word:
        return ''
    author = next((person['name'] for person in anilist.get('crew') or [] if person['role'].split(', ')[0] in AUTHORS), '')
    return control.lang(word) + (f'  ·  {author}' if author else '')


def _whole_story(anilist, story):
    """All parts, each named by what it is: Season 3, Part 2, Movie. A film's come in the order to watch them, if there is one."""
    parts = story.get('parts') or []
    if not story.get('ordered'):  # a sequel that was only just announced may be news to the mappings
        parts = sorted({part['id']: part for part in (anilist.get('parts') or []) + parts}.values(), key=lambda part: part['date'])
    first = next((part for part in parts if part['kind'] == 'TV'), None)
    if first and not first['season'] and any(part['season'] for part in parts):
        first['season'] = 1
    before = 0
    for part in parts:
        if season := part['season']:
            part['kind'] = control.lang(30652) % part['cour'] if part['cour'] > 1 and season == before else control.xbmc.getLocalizedString(20358).format(season)
            before = season
    return parts


def _tags(mal_id, anilist, mal):
    """Its genres as both sites have them (MyAnimeList often names two where AniList has four), then what else MyAnimeList says
    it is about and for whom."""
    show = database.get_show(mal_id)
    stored = pickle.loads(show['kodi_meta']).get('genre') if show else None
    genres = utils.genres_of([stored] if isinstance(stored, str) else stored, anilist.get('genres'), mal.get('genres'))
    return list(dict.fromkeys(genres + (mal.get('themes') or [])))


def _in_rows(tags):
    """As a skin can show them, none cut off: each goes into the first row that has room for it."""
    rows = []
    for tag in tags:
        width = TAG_EDGES + _wide(tag)
        row = next((row for row in rows if row[0] >= width), None)
        if not row and len(rows) < TAG_ROWS:
            rows.append(row := [ROW_WIDTH])
        if row:
            row[0] -= width + TAG_GAP
            row.append(tag)
    return [row[1:] for row in rows]


def _file(mal_id, film):
    return {f'film.badge.{key}': value for key, value in media.badges(mal_id).items() if value} if film else {}


def _properties(mal_id, film, anilist, mdblist, mal, story, friends, elsewhere=None):
    from resources.lib.ui.BrowserBase import BrowserBase
    found = {}

    def give(kind, rows, most):
        for number, row in enumerate(rows[:most], 1):
            found.update({f'film.{kind}.{number}.{key}': str(value) for key, value in row.items()})

    give('score', [{'site': site, 'value': value} for site, value in _scores(anilist, mdblist, mal)], SCORES)
    everything = _reviews(anilist, friends, elsewhere)
    give('review', [{**{key: review[key] for key in ('name', 'score', 'site', 'date', 'picture', 'friend')}, 'initial': review['name'][:1].upper(),
                     'short': _first_lines(review.get('summary') or review['text'], 105), **_card(review, FILM_LINES if film else CARD_LINES)} for review in everything], REVIEWS)
    found['film.reviews'] = str(len(everything) or '')
    found['film.read'] = control.addon_url(f'title_reviews/{mal_id}/')
    directors, crew = anilist.get('directors') or [], anilist.get('crew') or []
    people = _once_each(directors[:3] + (anilist.get('voices') or [])[:10] + crew[:6])
    give('person', [{'name': person['name'], **_in_two(person['name']), 'role': person['role'], 'picture': person['picture'], 'initial': person['name'][:1],
                     'path': control.addon_url(f"person/{person['id']}/{'voice' if person['voice'] else 'staff'}")} for person in people], PEOPLE)
    completed = BrowserBase.open_completed()
    parts = _whole_story(anilist, story)
    here = next((number for number, part in enumerate(parts) if str(part['id']) == str(mal_id)), 0)
    first = max(0, min(here - 2, len(parts) - PARTS))
    give('part', [{'name': part['name'], 'kind': part['kind'], 'year': part['year'], 'picture': part['picture'],
                   'path': control.addon_url(f"play_movie/{part['id']}/" if part['kind'] == 'Movie' else f"animes/{part['id']}/"),
                   'seen': '1' if str(part['id']) in completed else '', 'here': '1' if str(part['id']) == str(mal_id) else ''}
                  for part in (parts[first:] if len(parts) > 1 else [])], PARTS)
    give('fact', [{'name': name, 'text': text} for name, text in _facts(anilist, mdblist, mal)], FACTS)
    found['film.about'] = _first_lines(mal.get('about') or '', 430)
    found['film.about.short'] = '1' if len(found['film.about']) <= SHORT else ''
    found.update({f'film.about.{lines}': on_card(mal.get('about') or '', lines, NOTES_WIDTH)[0] for lines in (2, 3, 4)})
    found['film.director'] = ', '.join(person['name'] for person in directors[:2])
    found['film.director.long'] = '1' if _wide(found['film.director']) > NAMES_WIDTH else ''
    found.update(_file(mal_id, film))
    found['film.badge.age'] = mal.get('age') if film else ''
    found['film.music'] = ', '.join(person['name'] for person in crew if 'Music' in person['role'].split(', '))
    found['film.based'] = _based_on(anilist)
    found.update({f'film.tag.{row}.{number}': tag for row, tags in enumerate(_in_rows(_tags(mal_id, anilist, mal)), 1) for number, tag in enumerate(tags, 1)})
    return {key: value for key, value in found.items() if value}
