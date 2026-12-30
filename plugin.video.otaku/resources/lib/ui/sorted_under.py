"""sorted_under.py - What titles have in common with others
==========================================================
Genres, who directed them, their studio: of many titles at once, for a skin that gathers all titles of a list which have in common
what it says on the page of one of them (about.py: film.tag, film.director). AniList answers for 50 titles with one question, and
that is kept for a month.

On a page stand MyAnimeList's words besides AniList's genres (themes, and whom it is made for), and nobody can ask MyAnimeList
for more than one title at a time. AniList has the same things among its tags under names of its own: here they are called what
MyAnimeList calls them. What MyAnimeList itself has said about a title is known if its page was opened.
"""

import ast

from resources.lib.ui import about, control, database

HOURS = 30 * 24
AT_ONCE = 50  # titles in one question, AniList's most
SURE = 60  # %: how many of AniList's members agree with a tag, at least

_TITLES = '''
query ($ids: [Int]) {
  Page(perPage: 50) { media(idMal_in: $ids, type: ANIME) {
    idMal genres
    tags { name rank category isGeneralSpoiler isMediaSpoiler }
    studios(isMain: true) { nodes { name } }
    staff(sort: [RELEVANCE], perPage: 10) { edges { role node { name { userPreferred } } } }
  } }
}'''

_SAME = ('Crossdressing', 'Delinquents', 'Detective', 'Educational', 'Gore', 'Historical', 'Isekai', 'Iyashikei', 'Josei', 'Kids', 'Martial Arts',
         'Military', 'Mythology', 'Otaku Culture', 'Parody', 'Reincarnation', 'Samurai', 'School', 'Seinen', 'Shoujo', 'Shounen', 'Space',
         'Super Power', 'Survival', 'Urban Fantasy', 'Vampire', 'Villainess')
_WORDS = {  # MyAnimeList's word: AniList's tags
    **{word: (word,) for word in _SAME},
    'Adult Cast': ('Primarily Adult Cast',), 'Anthropomorphic': ('Anthropomorphism',), 'Boys Love': ("Boys' Love",), 'Girls Love': ('Yuri',),
    'CGDCT': ('Cute Girls Doing Cute Things',), 'Childcare': ('Parenthood',), 'Combat Sports': ('Boxing', 'Wrestling', 'Judo', 'Sumo'),
    'Gourmet': ('Food',), 'Harem': ('Female Harem', 'Mixed Gender Harem'), 'Reverse Harem': ('Male Harem',),
    'High Stakes Game': ('Gambling', 'Death Game'), 'Love Polygon': ('Love Triangle',), 'Magical Sex Shift': ('Gender Bending',),
    'Medical': ('Medicine',), 'Organized Crime': ('Gangs', 'Mafia', 'Yakuza', 'Triads', 'Criminal Organization'),
    'Performing Arts': ('Acting', 'Ballet', 'Musical Theater', 'Kabuki', 'Rakugo', 'Dancing'),
    'Strategy Game': ('Board Game', 'Card Battle', 'Go', 'Karuta', 'Mahjong', 'Poker', 'Shogi'),
    'Team Sports': ('Volleyball', 'Basketball', 'Baseball', 'Football', 'American Football', 'Rugby', 'Handball', 'Lacrosse'),
    'Time Travel': ('Time Manipulation', 'Time Loop'), 'Video Game': ('Video Games', 'E-Sports'), 'Visual Arts': ('Drawing', 'Photography', 'Calligraphy'),
    'Workplace': ('Work', 'Office')}
_WORD_OF = {tag: word for word, tags in _WORDS.items() for tag in tags}


def _words(tags):
    """MyAnimeList's words for the tags of a title. Whom it is made for counts however few have voted, there is only one of those"""
    return [_WORD_OF[tag['name']] for tag in tags if tag['name'] in _WORD_OF and not tag.get('isGeneralSpoiler') and not tag.get('isMediaSpoiler')
            and ((tag.get('rank') or 0) >= SURE or tag.get('category') == 'Demographic')]


def _asked(ids):
    """{MAL id: what AniList says}, None without an answer. A title it doesn't have is there, too: nobody asks for it again so soon"""
    page = (about.graphql(_TITLES, ids=ids) or {}).get('Page')
    if not page:
        return None
    found = {mal_id: {} for mal_id in ids}
    for media in page.get('media') or []:
        found[media['idMal']] = {
            'genres': media.get('genres') or [], 'words': _words(media.get('tags') or []),
            'studios': [node['name'] for node in (media.get('studios') or {}).get('nodes') or []],
            'directors': list(dict.fromkeys(about.name_of(who) for job in about.DIRECTORS for did, who in about.staff_of(media) if did == job))}
    return found


def of_titles(ids):
    """{MAL id: {'genres': [], 'directors': [], 'studios': []}} for the titles something is known of."""
    names = {mal_id: f'sorted_{mal_id}' for mal_id in dict.fromkeys(map(int, ids))}
    rows = database.cache_get_many([*names.values(), *(f'about_myanimelist_{mal_id}' for mal_id in names)])

    def kept(name, hours=None):
        row = rows.get(name)
        fresh = row and (hours is None or database.is_cache_valid(row['date'], hours))
        return control.safe_call(ast.literal_eval, row['value']) if fresh else None

    known = {mal_id: said for mal_id, name in names.items() if (said := kept(name, HOURS)) is not None}
    unknown = [mal_id for mal_id in names if mal_id not in known]
    for start in range(0, len(unknown), AT_ONCE):
        found = control.safe_call(_asked, unknown[start:start + AT_ONCE], log_msg='What titles have in common')
        if not found:
            break  # it wants to be left alone for a while, or there is no network
        database.cache_insert_many({names[mal_id]: repr(said) for mal_id, said in found.items()})
        known.update(found)
    titles = {}
    for mal_id in names:
        said, mal = known.get(mal_id) or {}, kept(f'about_myanimelist_{mal_id}')
        # what MyAnimeList itself says is on the page of the title, however old it is
        words = [*(mal.get('genres') or []), *(mal.get('themes') or [])] if mal else said.get('words') or []
        if said or words:
            titles[mal_id] = {'genres': list(dict.fromkeys([*said.get('genres', []), *words])), 'directors': said.get('directors') or [], 'studios': said.get('studios') or []}
    return titles
