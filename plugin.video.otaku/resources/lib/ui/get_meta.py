"""get_meta.py - Artwork & Metadata Fetcher
==========================================
Collects artwork from Fanart.tv, TMDB, and TVDB in parallel,
then merges the results into a single metadata record per show.

Sections
--------
Metadata Collection   - collect_meta (batch), update_meta (single show)
Artwork Merging       - merge_artwork (multi-provider combine & dedupe)
"""

import concurrent.futures
import random
import re
import time

from resources.lib.endpoints import fanart, tmdb, tvdb
from resources.lib.ui import database, control


# ═══════════════════════════════════════════════════════════════════════════
#  Metadata Collection
# ═══════════════════════════════════════════════════════════════════════════

only_known = False  # True: the list is wanted at once. Titles never listed before come without their artwork


def collect_meta(anime_list):
    if only_known:
        return
    # Prepare list of anime that need metadata
    anime_to_fetch = []
    to_fill = []

    for anime in anime_list:
        if 'media' in anime.keys():
            anime = anime.get('media')

        if 'entry' in anime.keys():
            anime = anime.get('entry')

        mal_id = anime.get('idMal') or anime.get('mal_id')

        if not mal_id:
            continue

        if (anime.get('format') or anime.get('type')) in ['MOVIE', 'ONA', 'OVA', 'SPECIAL', 'Movie', 'Special'] and anime.get('episodes') == 1:
            mtype = 'movies'
        else:
            mtype = 'tv'
        if _needs_meta(mal_id):
            anime_to_fetch.append((mal_id, mtype, anime))
        elif _needs_backgrounds(mal_id):
            to_fill.append((mal_id, mtype))

    if to_fill:
        with concurrent.futures.ThreadPoolExecutor(max_workers=control.max_threads) as executor:
            concurrent.futures.wait([executor.submit(fill_stored_backgrounds, mal_id, mtype) for mal_id, mtype in to_fill])

    # Fetch metadata in parallel with controlled thread pool (max 8 workers)
    if anime_to_fetch:
        # Fetch AniList banners in batch if enabled
        banner_map = {}
        if control.getBool('artwork.banner'):
            mal_ids = [mal_id for mal_id, _, _ in anime_to_fetch]
            from resources.lib.endpoints.anilist import Anilist
            anilist = Anilist()
            banner_map = anilist.get_banners_batch(mal_ids)

        with concurrent.futures.ThreadPoolExecutor(max_workers=control.max_threads) as executor:
            futures = [executor.submit(update_meta, mal_id, mtype, banner_map.get(mal_id), anime) for mal_id, mtype, anime in anime_to_fetch]
            # Wait for all to complete
            concurrent.futures.wait(futures)


def update_meta(mal_id, mtype='tv', anilist_banner=None, anime=None):
    """
    Fetch and combine artwork from all providers (Fanart.tv, TMDB, TVDB)
    Respects artwork settings for provider preference and limits

    Args:
        mal_id: MyAnimeList ID
        mtype: Media type ('tv' or 'movies')
        anilist_banner: AniList banner URL (from batch fetch) or None
        anime: the AniList/MAL entry being listed, used to recognise adult titles
    """
    meta_ids = database.get_mappings(mal_id, 'mal_id')

    # Read artwork settings
    artwork_preference = control.getInt('artwork.preference')  # 0=Fanart-TV, 1=TMDb, 2=TVDB, 3=All
    artwork_fanart_count = control.getInt('artwork.fanart.count')
    artwork_fanart_enabled = control.getBool('artwork.fanart')
    artwork_clearlogo_enabled = control.getBool('artwork.clearlogo')
    artwork_clearart_enabled = control.getBool('artwork.clearart')
    artwork_banner_enabled = control.getBool('artwork.banner')
    artwork_landscape_enabled = control.getBool('artwork.landscape')

    # Fetch AniList banner individually if not provided from batch and banner is enabled
    if artwork_banner_enabled and not anilist_banner:
        from resources.lib.endpoints.anilist import Anilist
        anilist = Anilist()
        anilist_banner = anilist.get_banner(mal_id)

    # Check if ANY artwork is enabled - if all disabled, return empty
    if not (artwork_fanart_enabled or artwork_banner_enabled or artwork_landscape_enabled or artwork_clearlogo_enabled or artwork_clearart_enabled):
        database.update_show_meta(mal_id, meta_ids, {})
        return

    # Scrape art from providers based on preference (only if fanart is enabled)
    def fetch_fanart():
        return control.safe_call(fanart.getArt, meta_ids, mtype, limit=artwork_fanart_count, default={}, log_msg='Fanart.tv fetch failed')

    def fetch_tmdb():
        return control.safe_call(tmdb.getArt, meta_ids, mtype, limit=artwork_fanart_count, default={}, log_msg='TMDB fetch failed')

    def fetch_tvdb():
        return control.safe_call(tvdb.getArt, meta_ids, mtype, limit=artwork_fanart_count, default={}, log_msg='TVDB fetch failed')

    # Determine which providers to fetch from based on preference
    fanart_art = {}
    tmdb_art = {}
    tvdb_art = {}

    if artwork_preference == 0:  # Fanart-TV only
        fanart_art = fetch_fanart()
    elif artwork_preference == 1:  # TMDb only
        tmdb_art = fetch_tmdb()
    elif artwork_preference == 2:  # TVDB only
        tvdb_art = fetch_tvdb()
    else:  # All providers (3 or default)
        with concurrent.futures.ThreadPoolExecutor(max_workers=control.max_threads) as executor:
            fanart_future = executor.submit(fetch_fanart)
            tmdb_future = executor.submit(fetch_tmdb)
            tvdb_future = executor.submit(fetch_tvdb)

            # Wait for all to complete
            concurrent.futures.wait([fanart_future, tmdb_future, tvdb_future])

            fanart_art = fanart_future.result()
            tmdb_art = tmdb_future.result()
            tvdb_art = tvdb_future.result()

    # Combine art from providers with settings applied
    combined_art = merge_artwork(
        fanart_art, tmdb_art, tvdb_art,
        fanart_limit=artwork_fanart_count,
        clearlogo_enabled=artwork_clearlogo_enabled,
        clearart_enabled=artwork_clearart_enabled,
        banner_enabled=artwork_banner_enabled,
        landscape_enabled=artwork_landscape_enabled,
        anilist_banner=anilist_banner
    )

    adult = _adult_details(mal_id, meta_ids, anime)

    # Title-based artwork search fallback when ID lookups produced no useful artwork
    if not combined_art.get('fanart') and not combined_art.get('thumb') and not adult and control.getBool('artwork.titlesearch'):
        titles = _artwork_search_titles(mal_id, meta_ids)
        if titles:
            control.log(f"Artwork: ID lookup returned no art for mal_id={mal_id}, trying title search: {titles}")
            discovered = False
            if not meta_ids.get('themoviedb_id'):
                found_id = _search_title_ids(tmdb, titles, mtype, 'TMDB')
                if found_id:
                    meta_ids['themoviedb_id'] = found_id
                    discovered = True
            if not meta_ids.get('thetvdb_id'):
                found_id = _search_title_ids(tvdb, titles, mtype, 'TVDB')
                if found_id:
                    meta_ids['thetvdb_id'] = found_id
                    discovered = True
            if discovered:
                # Re-fetch artwork with newly discovered IDs (closures see updated meta_ids)
                f_art, t_art, tv_art = {}, {}, {}
                if artwork_preference == 0:
                    f_art = fetch_fanart()
                elif artwork_preference == 1:
                    t_art = fetch_tmdb()
                elif artwork_preference == 2:
                    tv_art = fetch_tvdb()
                else:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=control.max_threads) as executor:
                        f1 = executor.submit(fetch_fanart)
                        f2 = executor.submit(fetch_tmdb)
                        f3 = executor.submit(fetch_tvdb)
                        concurrent.futures.wait([f1, f2, f3])
                        f_art = f1.result()
                        t_art = f2.result()
                        tv_art = f3.result()
                combined_art = merge_artwork(
                    f_art, t_art, tv_art,
                    fanart_limit=artwork_fanart_count,
                    clearlogo_enabled=artwork_clearlogo_enabled,
                    clearart_enabled=artwork_clearart_enabled,
                    banner_enabled=artwork_banner_enabled,
                    landscape_enabled=artwork_landscape_enabled,
                    anilist_banner=anilist_banner
                )

    if artwork_fanart_enabled and combined_art.get('fanart'):
        combined_art['fanart'] = _add_backgrounds(combined_art['fanart'], meta_ids, mtype, artwork_fanart_count)
        combined_art[BACKGROUNDS_FILLED] = int(time.time())
    elif artwork_fanart_enabled:
        combined_art.update(_fallback_backgrounds(mal_id, mtype, artwork_fanart_count, fetch_series=lambda ids: merge_artwork(
            *_fetch_with_ids(ids, mtype, artwork_preference, artwork_fanart_count),
            fanart_limit=artwork_fanart_count,
            clearlogo_enabled=artwork_clearlogo_enabled,
            clearart_enabled=artwork_clearart_enabled,
            banner_enabled=artwork_banner_enabled,
            landscape_enabled=artwork_landscape_enabled,
        ), current=combined_art, adult=adult, meta_ids=meta_ids, banner=anilist_banner))
    combined_art[SERIES_CHECKED] = True

    database.update_show_meta(mal_id, meta_ids, combined_art)


def _artwork_search_titles(mal_id, meta_ids):
    """Titles to try for the artwork title search, best first.

    The mappings title is romaji (e.g. 'Koukaku Kidoutai (TV)'), which TMDB/TVDB often list under
    the English name, so the English and other stored names follow, then each without a trailing
    '(TV)'-style qualifier.
    """
    titles = [meta_ids.get('mal_title')]
    show = database.get_show(mal_id)
    if show and show.get('kodi_meta'):
        try:
            import pickle
            km = pickle.loads(show['kodi_meta'])
            titles += [km.get('ename'), km.get('title_english'), km.get('title_userPreferred'), km.get('name'), km.get('title_romaji')]
        except Exception:
            pass
    titles += [re.sub(r'\s*\((?:TV|OVA|ONA|Movie|Special)\)$', '', t, flags=re.I) for t in titles if t]
    unique = []
    for title in titles:
        title = (title or '').strip()
        if title and title.lower() not in (u.lower() for u in unique):
            unique.append(title)
    return unique[:5]


def _search_title_ids(api, titles, mtype, name):
    """First ID that api.searchByTitle finds for any of the titles, or None."""
    for title in titles:
        try:
            found_id = api.searchByTitle(title, mtype)
        except Exception as e:
            control.log(f"Artwork: {name} title search error for '{title}': {e}")
            continue
        if found_id:
            control.log(f"Artwork: Discovered {name} ID {found_id} via title search: '{title}'")
            return found_id
    return None


# Marks show art that already went through the series/Kitsu fallback, so shows stored
# before the fallback existed are fetched once more instead of keeping the cover.
SERIES_CHECKED = 'wide_art_checked'
# When a show's backgrounds were last filled up from the other providers. Shows still short of the
# wanted number are tried again after a week, in case a provider was down or has new art.
BACKGROUNDS_FILLED = 'backgrounds_filled'
BACKGROUNDS_RETRY_SECONDS = 7 * 24 * 3600


def _needs_meta(mal_id):
    """Its artwork has never been looked for."""
    show_meta = database.get_show_meta(mal_id)
    if not show_meta:
        return True
    try:
        import pickle
        art = pickle.loads(show_meta['art']) or {}
    except Exception:
        return False
    return not art.get('fanart') and not art.get(SERIES_CHECKED)


def any_missing(mal_ids):
    """Whether it is worth asking for a list again without only_known."""
    return control.getBool('artwork.fanart') and any(_needs_meta(mal_id) for mal_id in mal_ids)


def _stored_art(mal_id):
    import pickle
    show_meta = database.get_show_meta(mal_id)
    return (control.safe_call(pickle.loads, show_meta['art'], default={}) or {}) if show_meta else {}


def _needs_backgrounds(mal_id):
    art = _stored_art(mal_id)
    return (bool(art.get('fanart')) and control.getBool('artwork.fanart')
            and time.time() - (art.get(BACKGROUNDS_FILLED) or 0) > BACKGROUNDS_RETRY_SECONDS
            and len(art['fanart']) < control.getInt('artwork.fanart.count'))


def fill_stored_backgrounds(mal_id, mtype):
    """Add missing backgrounds to a show stored with fewer than wanted, keeping all its other art."""
    import pickle
    art = _stored_art(mal_id)
    meta_ids = control.safe_call(pickle.loads, database.get_show_meta(mal_id)['meta_ids'], default={}) or {}
    art['fanart'] = _add_backgrounds(art['fanart'], meta_ids, mtype, control.getInt('artwork.fanart.count'))
    art[BACKGROUNDS_FILLED] = int(time.time())
    database.update_show_meta(mal_id, meta_ids, art)


def _add_backgrounds(urls, meta_ids, mtype, limit):
    """The backgrounds, filled up to the limit from the providers that weren't the preferred one."""
    urls = list(urls) if isinstance(urls, list) else [urls]
    for getter in (tmdb.getArt, tvdb.getArt, fanart.getArt):
        if len(urls) >= limit:
            break
        art = control.safe_call(getter, meta_ids, mtype, limit=limit, default={}, log_msg='Artwork fetch failed') or {}
        urls += [url for url in art.get('fanart') or [] if url not in urls]
    return urls[:limit]


def _fetch_with_ids(ids, mtype, preference, limit):
    """Fanart.tv, TMDb and TVDB art for the given IDs, following the provider preference."""
    calls = {
        0: (fanart.getArt,),
        1: (tmdb.getArt,),
        2: (tvdb.getArt,),
    }.get(preference, (fanart.getArt, tmdb.getArt, tvdb.getArt))
    results = {getter: control.safe_call(getter, ids, mtype, limit=limit, default={}, log_msg='Series artwork fetch failed') or {}
               for getter in calls}
    return results.get(fanart.getArt, {}), results.get(tmdb.getArt, {}), results.get(tvdb.getArt, {})


def _adult_details(mal_id, meta_ids, anime=None):
    """(titles, year) for an adult title, else None. Uses the listed entry and the stored show."""
    from resources.lib.ui import artwork_sources
    entries = [anime or {}]
    show = database.get_show(mal_id)
    if show and show.get('kodi_meta'):
        import pickle
        entries.append(control.safe_call(pickle.loads, show['kodi_meta'], default={}) or {})
    if not any(artwork_sources.is_adult(entry) for entry in entries):
        return None
    title = entries[0].get('title')
    titles = [title.get('romaji'), title.get('english')] if isinstance(title, dict) else [title]
    titles += _artwork_search_titles(mal_id, meta_ids or {})
    year = next(filter(None, map(artwork_sources.release_year, entries)), None)
    return list(dict.fromkeys(t for t in titles if t))[:5], year


def adult_backgrounds(mal_id):
    """(url, label) of TMDb's backgrounds for an adult title, [] for any other show."""
    adult = _adult_details(mal_id, database.get_mappings(mal_id, 'mal_id'))
    urls = control.safe_call(tmdb.search_adult_backdrops, *adult, default=[], log_msg='TMDB adult search failed') if adult else []
    return [(url, 'TMDb (adult)') for url in urls or []]


def adult_episode_details(mal_id):
    """{episode: (title, plot, image, air date)} from TMDb for an adult title, {} for any other show."""
    adult = _adult_details(mal_id, database.get_mappings(mal_id, 'mal_id'))
    return tmdb.search_adult_episodes(*adult) if adult else {}


def _fallback_backgrounds(mal_id, mtype, limit, fetch_series, current, adult=None, meta_ids=None, banner=None):
    """Backgrounds for a show without any from the preferred provider: the other providers, TMDb's
    adult titles, the series' art from an earlier season, Simkl, Kitsu's wide banner and last
    AniList's banner. Returns art keys to add (never overwrites)."""
    from resources.lib.ui import artwork_sources
    added = {}
    for getter in (tmdb.getArt, tvdb.getArt):
        art = control.safe_call(getter, meta_ids or {}, mtype, limit=limit, default={}, log_msg='Artwork fetch failed') or {}
        # Only backgrounds: the thumbs of these providers are posters
        if art.get('fanart'):
            return {'fanart': art['fanart']}
    if adult:
        urls = control.safe_call(tmdb.search_adult_backdrops, *adult, default=[], log_msg='TMDB adult search failed')
        if urls:
            return {'fanart': urls[:limit] if limit else urls}
    series_ids = control.safe_call(artwork_sources.find_series_ids, mal_id, default={}, log_msg='Series ID lookup failed')
    if series_ids:
        series_art = fetch_series(series_ids) or {}
        for key, value in series_art.items():
            if value and not current.get(key):
                added[key] = value
    if not added.get('fanart'):
        simkl = control.safe_call(artwork_sources.simkl_background, mal_id, log_msg='Simkl image fetch failed')
        if simkl:
            added['fanart'] = [simkl]
    if not added.get('fanart'):
        kitsu = control.safe_call(artwork_sources.kitsu_images, mal_id, default={}, log_msg='Kitsu image fetch failed') or {}
        if kitsu.get('cover'):
            added['fanart'] = [kitsu['cover'][0]]
    if not added.get('fanart') and banner:
        added['fanart'] = [banner]
    return added


# ═══════════════════════════════════════════════════════════════════════════
#  Artwork Merging
# ═══════════════════════════════════════════════════════════════════════════

def merge_artwork(fanart_art, tmdb_art, tvdb_art, fanart_limit=1,
                  clearlogo_enabled=True, clearart_enabled=True, banner_enabled=True, landscape_enabled=True, anilist_banner=None):
    """
    Merge artwork from multiple providers, combining lists and preferring quality sources.
    Applies limits and respects enable/disable settings.
    Pre-selects single items for clearart/clearlogo/landscape/banner to optimize performance.

    Args:
        fanart_art: Artwork from Fanart-TV
        tmdb_art: Artwork from TMDb
        tvdb_art: Artwork from TVDB
        fanart_limit: Maximum number of fanart images to keep
        clearlogo_enabled: Whether to include clearlogo
        clearart_enabled: Whether to include clearart
        banner_enabled: Whether to include banner
        landscape_enabled: Whether to include landscape/thumb
        anilist_banner: AniList banner URL (prioritized over provider banners)
    """
    merged = {}

    # Merge fanart (backgrounds) and apply limit
    fanart_images = []
    fanart_images.extend(fanart_art.get('fanart', []))
    fanart_images.extend(tmdb_art.get('fanart', []))
    fanart_images.extend(tvdb_art.get('fanart', []))
    if fanart_images:
        merged['fanart'] = fanart_images[:fanart_limit]  # Apply limit

    # Merge thumbs/landscape if enabled - always limit to 1 (users only need one thumbnail)
    if landscape_enabled:
        thumb_images = []
        thumb_images.extend(fanart_art.get('thumb', []))
        thumb_images.extend(tmdb_art.get('thumb', []))
        thumb_images.extend(tvdb_art.get('thumb', []))
        if thumb_images:
            merged['thumb'] = thumb_images[:1]  # Always use first/best thumbnail

    # Merge clearart if enabled - pre-select single item for performance
    if clearart_enabled:
        clearart_images = []
        clearart_images.extend(fanart_art.get('clearart', []))
        clearart_images.extend(tmdb_art.get('clearart', []))
        clearart_images.extend(tvdb_art.get('clearart', []))
        if clearart_images:
            # Pre-select one random clearart and store as single string
            merged['clearart'] = random.choice(clearart_images)

    # Merge clearlogo with language preference - pre-select single item
    if clearlogo_enabled:
        clearlogo_images = []
        clearlogo_images.extend(fanart_art.get('clearlogo', []))
        clearlogo_images.extend(tmdb_art.get('clearlogo', []))
        clearlogo_images.extend(tvdb_art.get('clearlogo', []))
        if clearlogo_images:
            # Remove duplicates while preserving order
            seen = set()
            unique_logos = []
            for logo in clearlogo_images:
                if logo not in seen:
                    seen.add(logo)
                    unique_logos.append(logo)
            # Pre-select one random clearlogo and store as single string
            merged['clearlogo'] = random.choice(unique_logos)

    # Merge banner if enabled - prioritize AniList banner (highest quality, official)
    if banner_enabled:
        if anilist_banner:
            # Use AniList banner if available (highest priority)
            merged['banner'] = anilist_banner
        else:
            # Fallback to artwork provider banners if AniList banner not available
            banner_images = []
            banner_images.extend(fanart_art.get('banner', []))
            banner_images.extend(tmdb_art.get('banner', []))
            banner_images.extend(tvdb_art.get('banner', []))
            if banner_images:
                # Pre-select one random banner from providers
                merged['banner'] = random.choice(banner_images)

    return merged
