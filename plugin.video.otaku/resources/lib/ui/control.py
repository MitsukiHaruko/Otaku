"""
control.py - Otaku Addon Control & Settings Layer
==================================================
Central hub for addon-wide constants, settings access, GUI helpers,
directory listing, and Kodi integration utilities.

Architecture
------------
Constants    - Addon ID, paths, database files, Kodi objects
Settings     - Cached getters/setters (window property → in-memory → Kodi API)
Logging      - Unified log() helper with level mapping
Debrid/WL    - Helper functions for enabled services
GUI/Dialogs  - Dialog wrappers, notifications, keyboard input
VideoTags    - ListItem metadata builder (set_videotags)
Directory    - draw_items / bulk_dir_list / xbmc_add_dir
View Types   - Container view mode helpers
Context Menu - process_context() for dynamic context menu caching
Utilities    - Misc helpers (clipboard, color, refresh, abort)
"""

import random
import xbmc
import xbmcgui
import xbmcaddon
import xbmcplugin
import xbmcvfs
import os
import sys
import json
import pickle
import re
import shutil
import threading
import unicodedata
import zlib

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from urllib import parse


# ═══════════════════════════════════════════════════════════════════════════
#  Constants - Addon Identity & Paths
# ═══════════════════════════════════════════════════════════════════════════

_artwork_cache = {}
max_threads = os.cpu_count()

try:
    HANDLE = int(sys.argv[1])
except IndexError:
    print('No handle found, using default 0')
    HANDLE = 0

addonInfo = xbmcaddon.Addon().getAddonInfo
ADDON_ID = addonInfo('id')
ADDON = xbmcaddon.Addon(ADDON_ID)
settings = ADDON.getSettings()
language = ADDON.getLocalizedString
addonInfo = ADDON.getAddonInfo
ADDON_NAME = addonInfo('name')
ADDON_VERSION = addonInfo('version')
ADDON_ICON = addonInfo('icon')
OTAKU_FANART = addonInfo('fanart')
ADDON_PATH = ADDON.getAddonInfo('path')
ADDONS_PATH = xbmcvfs.translatePath('special://home/addons/')
pathExists = xbmcvfs.exists
dataPath = xbmcvfs.translatePath(addonInfo('profile'))
kodi_version = float(xbmcaddon.Addon('xbmc.addon').getAddonInfo('version')[:4])

_settings_cache = {}

CONTEXT_ADDON_ID = 'context.otaku'
CONTEXT_ADDON = xbmcaddon.Addon(CONTEXT_ADDON_ID)
CONTEXT_ADDON_PATH = CONTEXT_ADDON.getAddonInfo('path')
infoDB = os.path.join(CONTEXT_ADDON_PATH, 'info.db')

# — External API endpoints —
# Jikan v4-schema-compatible MAL metadata provider. Centralized here so a
# future provider swap (e.g. Jikan -> Tenrai) is a one-line change instead
# of a multi-file find/replace.
MAL_API_BASE_URL = "https://api.tenrai.org/v1"

# — Database files —
cacheFile = os.path.join(dataPath, 'cache.db')
searchHistoryDB = os.path.join(dataPath, 'search.db')
malSyncDB = os.path.join(dataPath, 'malSync.db')
mappingDB = os.path.join(dataPath, 'mappings.db')

# — JSON data files —
maldubFile = os.path.join(dataPath, 'mal_dub.json')
downloads_json = os.path.join(dataPath, 'downloads.json')
completed_json = os.path.join(dataPath, 'completed.json')
sync_queue_json = os.path.join(dataPath, 'sync_queue.json')
genre_json = os.path.join(dataPath, 'genres.json')
sort_options_json = os.path.join(dataPath, 'sort_options.json')
watch_history_json = os.path.join(dataPath, 'watch_history.json')
embeds_json = os.path.join(dataPath, 'embeds.json')
animeschedule_calendar_json = os.path.join(dataPath, 'animeschedule_calendar.json')

# — Kodi system paths —
kodi_userdata_path = xbmcvfs.translatePath('special://userdata/')
kodi_advancedsettings_path = os.path.join(kodi_userdata_path, 'advancedsettings.xml')

# — Image / artwork paths —
IMAGES_PATH = os.path.join(ADDON_PATH, 'resources', 'images')
OTAKU_LOGO_PATH = os.path.join(ADDON_PATH, 'resources', 'images', 'trans-goku.png')
OTAKU_LOGO2_PATH = os.path.join(ADDON_PATH, 'resources', 'images', 'trans-goku-small.png')
OTAKU_LOGO3_PATH = os.path.join(ADDON_PATH, 'resources', 'images', 'trans-goku-large.png')
OTAKU_ICONS_PATH = os.path.join(CONTEXT_ADDON_PATH, 'resources', 'images', 'icons', ADDON.getSetting("interface.icons"))
OTAKU_GENRE_PATH = os.path.join(CONTEXT_ADDON_PATH, 'resources', 'images', 'genres')

# — Kodi GUI objects —
dialogWindow = xbmcgui.WindowDialog
homeWindow = xbmcgui.Window(10000)
menuItem = xbmcgui.ListItem
execute = xbmc.executebuiltin
get_region = xbmc.getRegion
trakt_gmt_format = '%Y-%m-%dT%H:%M:%S.000Z'
progressDialog = xbmcgui.DialogProgress()
playList = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
sleep = xbmc.sleep


# ═══════════════════════════════════════════════════════════════════════════
#  Logging
# ═══════════════════════════════════════════════════════════════════════════

def closeBusyDialog():
    if xbmc.getCondVisibility('Window.IsActive(busydialog)'):
        execute('Dialog.Close(busydialog)')
    if xbmc.getCondVisibility('Window.IsActive(busydialognocancel)'):
        execute('Dialog.Close(busydialognocancel)')


def log(msg, level="debug"):
    if level == 'info':
        level = xbmc.LOGINFO
    elif level == 'warning':
        level = xbmc.LOGWARNING
    elif level == 'error':
        level = xbmc.LOGERROR
    elif level == 'debug':
        level = xbmc.LOGDEBUG
    else:
        level = xbmc.LOGNONE
    xbmc.log(f'{ADDON_NAME.upper()} ({HANDLE}): {msg}', level)


def bin(s):
    return s.encode('latin-1')


# ═══════════════════════════════════════════════════════════════════════════
#  Debrid & Watchlist Helpers
# ═══════════════════════════════════════════════════════════════════════════

def enabled_debrid():
    debrids = ['realdebrid', 'debridlink', 'alldebrid', 'premiumize', 'torbox', 'easydebrid']
    return {x: getSetting(f'{x}.token') != '' and getBool(f'{x}.enabled') for x in debrids}


def easynews_enabled():
    """Easynews: account toggle + provider toggle + HTTP Basic credentials (no pin OAuth)."""
    if not getBool('easynews.enabled'):
        return False
    if not getBool('provider.easynews'):
        return False
    return bool(getSetting('easynews.user') and getSetting('easynews.password'))


def enabled_cloud():
    clouds = ['realdebrid', 'alldebrid', 'premiumize', 'torbox']
    return {x: getSetting(f'{x}.token') != '' and getBool(f'{x}.cloudInspection') for x in clouds}


def enabled_watchlists():
    watchlists = ['anilist', 'kitsu', 'mal', 'simkl']
    return [x for x in watchlists if getSetting(f'{x}.token') != '' and getBool(f'{x}.enabled')]


def copy2clip(txt):
    platform = sys.platform
    if platform == 'win32':
        try:
            os.system('echo %s|clip' % txt)
            return True
        except AttributeError:
            pass
    return False


def colorstr(text, color='deepskyblue'):
    return f"[COLOR {color}]{text}[/COLOR]"


def refresh():
    execute('Container.Refresh')


# ═══════════════════════════════════════════════════════════════════════════
#  Settings - Cached Getters & Setters
# ═══════════════════════════════════════════════════════════════════════════

def getSetting(key):
    """Get setting as string - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{key}')
    if cache:
        return cache
    ck = f's_{key}'
    if ck in _settings_cache:
        return _settings_cache[ck]
    val = settings.getString(key)
    _settings_cache[ck] = val
    return val


def getBool(key):
    """Get setting as boolean - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{key}')
    if cache:
        return cache == 'true'
    ck = f'b_{key}'
    if ck in _settings_cache:
        return _settings_cache[ck]
    val = settings.getBool(key)
    _settings_cache[ck] = val
    return val


def getInt(key):
    """Get setting as integer - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{key}')
    if cache:
        try:
            return int(cache)
        except ValueError:
            pass
    ck = f'i_{key}'
    if ck in _settings_cache:
        return _settings_cache[ck]
    val = settings.getInt(key)
    _settings_cache[ck] = val
    return val


def getStr(key):
    """Get setting as string - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{key}')
    if cache:
        return cache
    ck = f'gs_{key}'
    if ck in _settings_cache:
        return _settings_cache[ck]
    val = settings.getString(key)
    _settings_cache[ck] = val
    return val


def getNumber(key):
    """Get setting as float/number - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{key}')
    if cache:
        try:
            return float(cache)
        except ValueError:
            pass
    ck = f'n_{key}'
    if ck in _settings_cache:
        return _settings_cache[ck]
    val = settings.getNumber(key)
    _settings_cache[ck] = val
    return val


def getStringList(settingid):
    """Get setting as list of strings - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{settingid}')
    if cache:
        try:
            return json.loads(cache)
        except (ValueError, TypeError):
            pass
    return settings.getStringList(settingid)


def getBoolList(settingid):
    """Get setting as list of booleans - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{settingid}')
    if cache:
        try:
            return json.loads(cache)
        except (ValueError, TypeError):
            pass
    return settings.getBoolList(settingid)


def getIntList(settingid):
    """Get setting as list of integers - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{settingid}')
    if cache:
        try:
            return json.loads(cache)
        except (ValueError, TypeError):
            pass
    return settings.getIntList(settingid)


def getNumberList(settingid):
    """Get setting as list of numbers - first checks window property cache, then Kodi API"""
    cache = homeWindow.getProperty(f'{ADDON_ID}_{settingid}')
    if cache:
        try:
            return json.loads(cache)
        except (ValueError, TypeError):
            pass
    return settings.getNumberList(settingid)


def _evict_setting(settingid):
    """Evict all cached variants of a setting key."""
    for prefix in ('s_', 'gs_', 'b_', 'i_', 'n_'):
        _settings_cache.pop(f'{prefix}{settingid}', None)


def setSetting(settingid, value):
    """Set setting as string - kept for backward compatibility"""
    settings.setString(settingid, str(value))
    _evict_setting(settingid)


def setBool(settingid, value):
    """Set setting as boolean"""
    settings.setBool(settingid, value)
    _evict_setting(settingid)


def setInt(settingid, value):
    """Set setting as integer"""
    settings.setInt(settingid, value)
    _evict_setting(settingid)


def setStr(settingid, value):
    """Set setting as string"""
    settings.setString(settingid, value)
    _evict_setting(settingid)


def setNumber(settingid, value):
    """Set setting as float/number"""
    settings.setNumber(settingid, value)
    _evict_setting(settingid)


def setStringList(settingid, value):
    """Set setting as list of strings"""
    settings.setStringList(settingid, value)
    cache = f'{ADDON_ID}_{settingid}'
    if homeWindow.getProperty(cache):  # the service renews it only after a moment: too late if it is read again at once
        homeWindow.setProperty(cache, json.dumps(value))


def setBoolList(settingid, value):
    """Set setting as list of booleans"""
    settings.setBoolList(settingid, value)


def setIntList(settingid, value):
    """Set setting as list of integers"""
    settings.setIntList(settingid, value)


def setNumberList(settingid, value):
    """Set setting as list of numbers"""
    settings.setNumberList(settingid, value)


def clearSettingsCache():
    """Clear the in-memory settings cache (call after settings change)."""
    _settings_cache.clear()
    _artwork_cache.clear()


# ═══════════════════════════════════════════════════════════════════════════
#  Context Menu - Dynamic Property Caching
# ═══════════════════════════════════════════════════════════════════════════

def process_context():
    """Cache context menu settings into window properties."""
    context_settings = [
        "context.otaku.findrecommendations",
        "context.otaku.findrelations",
        "context.otaku.getwatchorder",
        "context.otaku.viewreviews",
        "context.otaku.viewstatistics",
        "context.otaku.rescrape",
        "context.otaku.sourceselect",
        "context.otaku.logout",
        "context.otaku.deletefromdatabase",
        "context.otaku.watchlist",
        "context.otaku.markedaswatched",
        "context.otaku.fanartselect",
        "context.otaku.posterselect",
        "context.otaku.trailers"
    ]
    for s_id in context_settings:
        try:
            cache_val = homeWindow.getProperty(s_id)
            val = settings.getBool(s_id)
            if cache_val != str(val).lower():
                homeWindow.setProperty(s_id, str(val).lower())
        except:
            log(f'Failed to cache context setting: {s_id}', 'error')


# ═══════════════════════════════════════════════════════════════════════════
#  Window Properties & URL Helpers
# ═══════════════════════════════════════════════════════════════════════════

def setGlobalProp(property, value):
    homeWindow.setProperty(property, str(value))


def getGlobalProp(property):
    return homeWindow.getProperty(property)


def clearGlobalProp(property):
    homeWindow.clearProperty(property)


def lang(x):
    return language(x)


def addon_url(url):
    return f"plugin://{ADDON_ID}/{url}"


def folder_path():
    """Plugin path of the list that is open, without parameters and trailing slash."""
    return xbmc.getInfoLabel('Container.FolderPath').split('?')[0].rstrip('/')


def open_list(url):
    """Show one of Otaku's lists. Outside a media window (home screen) it opens in the Videos window."""
    if xbmc.getCondVisibility('Window.IsMedia'):
        execute(f'Container.Update({url})')
        return
    # Asked for the list the Videos window was entered with last time, Kodi shows the one it was left on instead (some
    # title you went on to from there). Skins that tell which ones those were get the list that was asked for
    entered, left = (homeWindow.getProperty(f'kaleido.{key}').rstrip('/') for key in ('startpath', 'leftat'))
    if entered == url.rstrip('/') and left not in ('', entered):
        url += ('&' if '?' in url else '?') + 'again=1'  # the same list to the add-on, another one to Kodi
    homeWindow.setProperty('kaleido.startpath', url)
    execute(f'ActivateWindow(Videos,{url},return)')


def end_without_list():
    """For routes that open a window: if Kodi is waiting for a list, tell it that none will come."""
    if HANDLE > 0:
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


def wait_for_folder(path, timeout=5000):
    """True once the list at *path* is open in a media window, False if it isn't within *timeout* ms."""
    for _ in range(timeout // 100):
        if xbmc.getCondVisibility('Window.IsMedia') and folder_path() == path:
            return True
        xbmc.sleep(100)
    return False


def get_plugin_url(url):
    addon_base = addon_url('')
    return url[len(addon_base):]


def get_plugin_params(param):
    return dict(parse.parse_qsl(param.replace('?', '')))


def get_payload_params(url):
    url_list = url.rsplit('?', 1)
    if len(url_list) == 1:
        url_list.append('')
    payload, params = url_list
    return get_plugin_url(payload), get_plugin_params(params)


def exit_code():
    if getSetting('reuselanguageinvoker.status') == 'Enabled':
        exit_(0)


def keyboard(title, text=''):
    keyboard_ = xbmc.Keyboard(text, title, False)
    keyboard_.doModal()
    if keyboard_.isConfirmed():
        return keyboard_.getText()
    return keyboard_.getText() if keyboard_.isConfirmed() else ""


# ═══════════════════════════════════════════════════════════════════════════
#  GUI - Dialogs & Notifications
# ═══════════════════════════════════════════════════════════════════════════

def wait_loop(step: int, timeout: int, path: str, path2: str = '', *, require_item_count=False):
    """
    :param step: Step wait time in ms
    :param timeout: max timeout time in ms
    :param path: path to match Container.FolderPath
    :param path2: path2 to match Container.FolderPath
    :param require_item_count: if True, also wait until Container.NumItems parses as int > 0
    """
    step = max(1, step)
    max_loop = max(1, int(timeout / step))
    for i in range(max_loop):
        xbmc.sleep(step)
        if xbmcgui.getCurrentWindowId() == 10025:
            kodi_path = xbmc.getInfoLabel('Container.FolderPath')
            paths_ok = path in kodi_path or (path2 and path2 in kodi_path)
            if paths_ok:
                if xbmc.getCondVisibility("Container.IsUpdating"):
                    continue
                if require_item_count:
                    try:
                        n = int(xbmc.getInfoLabel('Container.NumItems'))
                    except ValueError:
                        continue
                    if n <= 0:
                        continue
                break
    else:
        log(f"Waited ({step * max_loop}ms) for path {xbmc.getInfoLabel('Container.FolderPath')}")


def closeAllDialogs():
    execute('Dialog.Close(all,true)')


def ok_dialog(title, text):
    return xbmcgui.Dialog().ok(title, text)


def textviewer_dialog(title, text):
    xbmcgui.Dialog().textviewer(title, text)


def yesno_dialog(title, text, nolabel=None, yeslabel=None):
    return xbmcgui.Dialog().yesno(title, text, nolabel, yeslabel)


def yesnocustom_dialog(title, text, customlabel='', nolabel='', yeslabel='', autoclose=0, defaultbutton=0):
    return xbmcgui.Dialog().yesnocustom(title, text, customlabel, nolabel, yeslabel, autoclose, defaultbutton)


def notify(title, text, icon=OTAKU_LOGO3_PATH, time=5000, sound=False):
    xbmcgui.Dialog().notification(title, text, icon, time, sound)


def input_dialog(title, input_='', option=0):
    return xbmcgui.Dialog().input(title, input_, option)


def multiselect_dialog(title, dialog_list, preselect=None):
    return xbmcgui.Dialog().multiselect(title, dialog_list, preselect=preselect)


def select_dialog(title, dialog_list):
    return xbmcgui.Dialog().select(title, dialog_list)


def context_menu(context_list):
    return xbmcgui.Dialog().contextmenu(context_list)


def browse(type_, heading, shares, mask=''):
    return xbmcgui.Dialog().browse(type_, heading, shares, mask)


# ═══════════════════════════════════════════════════════════════════════════
#  VideoTags - ListItem Metadata Builder
# ═══════════════════════════════════════════════════════════════════════════

def age_rating(text):
    """The age a title is rated for, as short as skins expect it: "PG-13 - Teens 13 or older" is PG-13, and so is "pg_13". Some sites
    were asked for the country instead (JP): that is no rating."""
    rating = (text or '').split(' - ')[0].strip().upper().replace('_', '-')
    return '' if rating == 'NONE' or len(rating) == 2 and rating.isalpha() and rating not in ('PG', 'RX') else rating


def set_videotags(li, info):
    vinfo: xbmc.InfoTagVideo = li.getVideoInfoTag()
    if title := info.get('title') or info.get('title_userPreferred'):
        vinfo.setTitle(title)
    if media_type := info.get('mediatype') or info.get('format'):
        vinfo.setMediaType(media_type)
    if tvshow_title := info.get('tvshowtitle'):
        vinfo.setTvShowTitle(tvshow_title)
    if plot := info.get('plot'):
        vinfo.setPlot(plot)
    if tagline := info.get('tagline'):
        vinfo.setTagLine(tagline)
    if year := info.get('year'):
        vinfo.setYear(int(year))
    if premiered := info.get('premiered'):
        vinfo.setPremiered(premiered)
    if status := info.get('status'):
        vinfo.setTvShowStatus(status)
    if genre := info.get('genre'):
        vinfo.setGenres(genre)
    if mpaa := age_rating(info.get('mpaa')):
        vinfo.setMpaa(mpaa)
    if rating := info.get('rating'):
        if isinstance(rating, dict):
            source = rating.get('source') or ''
            # Named rating (ListItem.Rating(mal) etc.) plus RatingSource, so skins can say where the score is from
            vinfo.setRating(rating.get('score', 0), rating.get('votes', 0), source.lower(), True)
            if source:
                li.setProperty('RatingSource', source)
        else:
            vinfo.setRating(0, 0)
    for source, score in (info.get('scores') or {}).items():
        li.setProperty(f'Rating.{source}', f'{float(score):.1f}' if score else '-')  # one per enabled score source
    if season := info.get('season'):
        vinfo.setSeason(int(season))
    if episode := info.get('episode'):
        vinfo.setEpisode(int(episode))
    if aired := info.get('aired'):
        vinfo.setFirstAired(aired)
    if playcount := info.get('playcount'):
        vinfo.setPlaycount(playcount)
    if lastplayed := info.get('lastplayed'):
        vinfo.setLastPlayed(lastplayed)
    if dateadded := info.get('dateadded'):
        vinfo.setDateAdded(dateadded)
    if duration := info.get('duration'):
        vinfo.setDuration(duration)
    if code := info.get('code'):
        vinfo.setProductionCode(code)
    if studio := info.get('studio'):
        vinfo.setStudios(studio)
    if cast := info.get('cast'):
        vinfo.setCast([xbmc.Actor(c['name'], c['role'], c['index'], c['thumbnail']) for c in cast])
    if country := info.get('country'):
        vinfo.setCountries(country)
    if originaltitle := info.get('OriginalTitle'):
        vinfo.setOriginalTitle(originaltitle)
    trailer = (info.get('trailer') or '').strip()  # some of the numbers the sites send end with a tab
    if trailer and not trailer.endswith('video_id=None'):  # stored before for titles that have none
        vinfo.setTrailer(trailer)

    if uniqueids := info.get('UniqueIDs'):
        # Only the ids that are known: 'None' as an IMDb number keeps skins and other add-ons from searching by title
        uniqueids = {key: str(value) for key, value in uniqueids.items() if value is not None}
        vinfo.setUniqueIDs(uniqueids)
        if 'imdb' in uniqueids:
            vinfo.setIMDBNumber(uniqueids['imdb'])
        for key, value in uniqueids.items():
            li.setProperty(key, value)

    if resume := info.get('resume'):
        vinfo.setResumePoint(float(resume), 1)


def jsonrpc(json_data):
    return json.loads(xbmc.executeJSONRPC(json.dumps(json_data)))


def info_labels(*names):
    """Kodi's info labels by JSON-RPC, in the order asked for: for everything about the entries of a list. xbmc.getInfoLabel
    reads those without Kodi's lock, and Kodi crashes if the list gets new entries at that very moment."""
    answer = jsonrpc({'jsonrpc': '2.0', 'id': 1, 'method': 'XBMC.GetInfoLabels', 'params': {'labels': list(names)}})
    found = answer.get('result') or {}
    return [found.get(name, '') for name in names]


# ═══════════════════════════════════════════════════════════════════════════
#  Directory Listing - draw_items / bulk_dir_list / xbmc_add_dir
# ═══════════════════════════════════════════════════════════════════════════

def xbmc_add_dir(name, url, art, info, draw_cm, bulk_add, isfolder, isplayable, bulk_prefs=None, properties=None):
    u = addon_url(url)
    liz = xbmcgui.ListItem(name, offscreen=True)
    if info:
        set_videotags(liz, info)
    for key, value in (properties or {}).items():
        liz.setProperty(key, str(value))
    if draw_cm:
        # An entry whose action is already a builtin (e.g. ActivateWindow(...)) is used as-is.
        cm = [(x[0], x[1] if '(' in x[1] else f'RunPlugin(plugin://{ADDON_ID}/{x[1]}/{url})') for x in draw_cm]
        liz.addContextMenuItems(cm)
    # Check new artwork.fanart setting (inverted logic from old fanart_disable)
    if bulk_prefs is not None:
        artwork_fanart_enabled = bulk_prefs['artwork_fanart_enabled']
        artwork_clearlogo_enabled = bulk_prefs['artwork_clearlogo_enabled']
        chosen = bulk_prefs['chosen']
    else:
        artwork_fanart_enabled = getBool('artwork.fanart')
        artwork_clearlogo_enabled = getBool('artwork.clearlogo')
        chosen = _chosen_artwork()
    mal_id = str((info or {}).get('UniqueIDs', {}).get('mal_id') or '')
    chosen_poster, chosen_fanart = (chosen[kind].get(mal_id, '') for kind in ('poster', 'fanart'))
    if chosen_poster or chosen_fanart:
        # For skins that keep a copy of a list: another value when something else has been chosen for the title
        liz.setProperty('artwork', f'{zlib.crc32(f"{chosen_poster} {chosen_fanart}".encode()):08x}')

    backgrounds = []
    if not (chosen_fanart or art.get('fanart')) or not artwork_fanart_enabled:
        art['fanart'] = OTAKU_FANART
    elif chosen_fanart or isinstance(art['fanart'], list):
        backgrounds = chosen_fanart.split() or art['fanart']
        banner_prefs = bulk_prefs or _banner_prefs()
        if (isfolder or (url or '').startswith('play_movie/')) and not banner_prefs.get('title_page'):
            # For skins that open the title page on the banner it will show: that of the next episode to watch
            # (watchlist rows carry the number watched in their url)
            watched = re.match(r'watchlist_to_ep/\d+/(\d+)', url or '')
            liz.setProperty('nextfanart', _next_banner(backgrounds, int(watched.group(1)) if watched else 0, banner_prefs))
        backgrounds = _arrange_backgrounds(backgrounds, url, info, banner_prefs, bool(chosen_fanart))
        art['fanart'] = backgrounds[0] if backgrounds else OTAKU_FANART
    # If fanart is already a string (pre-selected), use it directly
    # The others as fanart1, fanart2, ... for skins that cycle the backgrounds of the selected title
    for number, url_extra in enumerate(backgrounds[1:], 1):
        art[f'fanart{number}'] = url_extra

    # Check new artwork.clearlogo setting (inverted logic from old clearlogo_disable)
    if not artwork_clearlogo_enabled or not art.get('clearlogo'):
        # Leave it unset so skins fall back to the title instead of showing the icons folder
        art.pop('clearlogo', None)
    # If clearlogo is already a string (pre-selected), use it directly
    # No need for random.choice() since get_meta.py pre-selects it
    if chosen_poster:
        art['poster'] = chosen_poster
        if not isplayable:
            # Show rows: the thumbnail is the poster too.
            art['thumb'] = chosen_poster
            art['icon'] = chosen_poster
    # Some Fanart.tv file names contain spaces, which Kodi can't load unescaped
    for key, value in art.items():
        if isinstance(value, str) and value.startswith('http') and ' ' in value:
            art[key] = value.replace(' ', '%20')
    if isplayable:
        art['tvshow.poster'] = art.pop('poster')
        liz.setProperties({'Video': 'true', 'IsPlayable': 'true'})
    liz.setArt(art)
    return u, liz, isfolder if bulk_add else xbmcplugin.addDirectoryItem(HANDLE, u, liz, isfolder)


def _chosen_artwork():
    """What was chosen for titles to show (artwork_sources.choose): {kind: {MAL id: an address, or several with spaces between}}"""
    return {kind: dict(zip(getStringList(f'{kind}.mal_ids'), getStringList(f'{kind}.selections'))) for kind in ('poster', 'fanart')}


def _banner_prefs():
    return {
        'banner_cycle': getInt('banner.cycle.count') if getBool('banner.cycle') else 1,
        'banner_per_episode': getBool('banner.per.episode'),
    }


def _arrange_backgrounds(backgrounds, url, info, prefs, chosen=False):
    """The backgrounds an item gets: the one to show, followed by those to cycle through: as many as the settings say, but all of
    them if they were chosen for the title (artwork_sources.choose)."""
    backgrounds = list(dict.fromkeys(filter(None, backgrounds)))
    if not backgrounds:
        return []
    start = 0
    if prefs.get('title_page'):
        if prefs['banner_per_episode']:
            # Only this one: TMDb Helper shuffles what it cycles through, so the episode's own banner wouldn't come first
            return [backgrounds[max(safe_call(int, (info or {}).get('episode'), default=1) - 1, 0) % len(backgrounds)]]
    elif prefs['banner_cycle'] > 1:
        start = _artwork_cache.setdefault(f'fanart_{url}', random.randrange(len(backgrounds))) % len(backgrounds)
    most = len(backgrounds) if chosen and prefs['banner_cycle'] > 1 else prefs['banner_cycle']
    return (backgrounds[start:] + backgrounds[:start])[:most]


def _next_banner(backgrounds, watched, prefs):
    """The banner the title page gives the first episode after *watched*."""
    found = _arrange_backgrounds(backgrounds, '', {'episode': watched + 1}, {**prefs, 'title_page': True})
    return found[0].replace(' ', '%20') if found else ''


def item_looks_like_next_page_row(item):
    """True when *item* is the standard Next page folder row (next.png artwork)."""
    if not isinstance(item, dict):
        return False
    icon = (item.get('image') or {}).get('icon') or ''
    norm = icon.replace('\\', '/').lower()
    return norm.endswith('/next.png') or norm.endswith('next.png')


def schedule_next_page_prefetch(items, prefetch_callable):
    """Warm ``database.get`` / API cache for the following page after the directory is shown."""
    if not items or not callable(prefetch_callable):
        return
    if not item_looks_like_next_page_row(items[-1]):
        return

    def _run():
        try:
            prefetch_callable()
        except Exception as e:
            log(f'prefetch next page: {e}', level='debug')

    threading.Thread(target=_run, daemon=True).start()


def _is_hidden(item):
    """True for a hentai or ecchi title. Entries without genres are looked up in the stored shows."""
    from resources.lib.ui import database
    info = item.get('info') or {}
    genres = info.get('genre')
    if not genres:
        mal_id = (info.get('UniqueIDs') or {}).get('mal_id')
        if not mal_id:
            found = re.match(r'(?:animes|play|play_movie|watchlist_to_ep|watchlist_to_movie)/(\d+)', item.get('url') or '')
            mal_id = found.group(1) if found else None
        show = database.get_show(mal_id) if mal_id else None
        genres = pickle.loads(show['kodi_meta']).get('genre') if show else None
    names = {str(g.get('name') if isinstance(g, dict) else g).lower() for g in ([genres] if isinstance(genres, str) else genres or [])}
    return bool(names & {'hentai', 'ecchi'})


def _add_formats(video_data):
    """Property Format of show rows: TV, MOVIE, OVA, ONA or SPECIAL. Their media type can't tell: every title with one
    episode is a movie there, since it plays without a list of episodes"""
    from resources.lib.ui import database
    shows = {}
    for item in filter(None, video_data or []):
        info = item.get('info') or {}
        mal_id = str((info.get('UniqueIDs') or {}).get('mal_id') or '')
        if mal_id.isdigit() and info.get('mediatype') in ('tvshow', 'movie'):
            shows.setdefault(int(mal_id), []).append(item)
    for mal_id, media_format in database.get_formats(list(shows)).items():
        for item in shows[mal_id]:
            item['properties'] = {**(item.get('properties') or {}), 'Format': media_format}


def bulk_draw_items(video_data, title_page=False):
    if getBool('interface.hide.adult'):
        video_data = [item for item in video_data or [] if item and not safe_call(_is_hidden, item, default=False, log_msg='Adult check failed')]
    safe_call(_add_formats, video_data, log_msg='Formats failed')
    from resources.lib.ui import scores
    # Scores that need slow per-show lookups are fetched after the list is on screen (see draw_items)
    safe_call(scores.apply_preferred, video_data, False, log_msg='Score sources failed')
    if scores.enabled_sources():
        import copy
        data = safe_call(copy.deepcopy, [item for item in video_data or [] if item])  # before drawing changes the items
        if data:
            _after_directory.append(lambda: scores.warm_missing(data))
    list_items = bulk_dir_list(video_data, True, title_page)
    xbmcplugin.addDirectoryItems(HANDLE, list_items)
    return len(list_items)


_after_directory = []  # work for after endOfDirectory: Kodi shows the list while this runs


def _run_after_directory():
    while _after_directory:
        safe_call(_after_directory.pop(0), log_msg='Work after the list failed')


class _OnTheWay(threading.Thread):
    """Back pressed while Kodi waits for this list: Kodi stands still until the script has ended, which may take as long as the
    site it is asking. Skins can note the key instead (property kaleido.back of the home window; kaleido.going: the address of
    the list they wait for). The list is given up then, Kodi shows the one before at once, and the script ends at its next
    request."""

    def __init__(self):
        super().__init__(name='Otaku: Back on the way', daemon=True)
        self.address = ''.join(sys.argv[:3:2])
        self.given_up = False
        self.done = threading.Event()
        self.lock = threading.Lock()

    def run(self):
        while not self.done.wait(.05) and homeWindow.getProperty('kaleido.going') == self.address:
            if homeWindow.getProperty('kaleido.back'):
                with self.lock:
                    if not self.done.is_set():
                        self.given_up = True
                        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
                break

    def ends(self):
        """The list is there. False if nobody waits for it any more."""
        with self.lock:
            self.done.set()
        return not self.given_up


_on_the_way = _OnTheWay()
_ASKED_IN = xbmcgui.getCurrentWindowId()  # right at the start: until the list is ready somebody may have gone on to another window


def mind_back():
    if HANDLE > 0 and homeWindow.getProperty('kaleido.going') == _on_the_way.address:
        _on_the_way.start()


def stop_if_given_up():
    """Called before each request. Threads finish what they are doing: what they find is often stored together."""
    if _on_the_way.given_up and threading.current_thread() is threading.main_thread():
        sys.exit()


def _select(list_id, *rows, focus=True):
    """Selects these rows of a list, one after the other, and gives it the focus. Without "absolute" Kodi counts from the first row
    in view, and a list seen before opens where it was left."""
    if focus:
        for row in rows:
            xbmc.executebuiltin(f'Control.SetFocus({list_id},{row},absolute)')
    else:
        videos = xbmcgui.Window(10025)  # a control must not outlive the variable of its window: Kodi crashes then
        for row in rows:
            videos.getControl(list_id).selectItem(row)


def for_videos():
    """Whether the videos window asks for this list. The player's menu and widgets do so, too: what is open in the videos window
    (its selection, its cover) is none of their business."""
    return _ASKED_IN == 10025


_mark = ''  # this run's, while it is about a title page in the videos window
_overlaps = False  # another run was still busy with one when this one began


def begin_title_page():
    """Kodi loads the open list again whenever it has scanned the library, as it does after each start, even if that list is still
    on its way: two runs make the same page then. The one asked for last looks after the page on the screen (its cover, its
    selection, what it tells beside its list), the others only hand over their list.
    Skins can cover the page as long as Otaku is busy with it (kaleido.tpbusy), until everything is in place (kaleido.tpready)."""
    global _mark, _overlaps
    if for_videos():
        _mark, _overlaps = str(HANDLE), bool(homeWindow.getProperty('kaleido.tprun'))
        homeWindow.setProperty('kaleido.tprun', _mark)
        homeWindow.setProperty('kaleido.tpbusy', '1')  # a listing Kodi serves from its cache never gets here


def end_title_page():
    if is_newest():
        homeWindow.clearProperty('kaleido.tprun')
        homeWindow.clearProperty('kaleido.tpbusy')


def is_newest():
    """Whether this run looks after the title page on the screen (begin_title_page)."""
    return bool(_mark) and homeWindow.getProperty('kaleido.tprun') == _mark


def _page_is_open():
    return (xbmcgui.getCurrentWindowId() == 10025 and not xbmc.getCondVisibility('Container.IsUpdating')
            and xbmc.getInfoLabel('Container.FolderPath') == f'{sys.argv[0]}{sys.argv[2]}')


def _came_through(count, content_type):
    """Whether the page has its list although another run overlapped with this one. Kodi collects the entries of both in one place
    and hands out what is there once the first of them is ready, to whoever is faster: the page may have got none of them, or
    some of them twice. It is loaded once more then. And Kodi may have kept a copy, though it was told not to (that gets lost
    there, too): it would show that one the next time the title is opened, without asking for the list."""
    page = f'{sys.argv[0]}{sys.argv[2]}'
    for _ in range(200):
        if not xbmc.getCondVisibility('Window.IsActive(busydialog)') and _page_is_open():
            break
        xbmc.sleep(50)
    address, _, parameters = page.partition('?')
    name = xbmc.getCacheThumbName('?'.join(filter(None, (address.rstrip('/'), parameters)))).partition('.')[0]
    xbmcvfs.delete(f'special://temp/archive_cache/10025-{name}.fi')
    for _ in range(10):
        if info_labels('Container.NumItems', 'Container.Content') == [str(count), content_type]:
            return True
        xbmc.sleep(50)
    if not _page_is_open():
        return True
    homeWindow.clearProperty('kaleido.tprun')  # it is the next run's page then, and that one overlaps with nobody
    xbmc.executebuiltin('Container.Refresh')
    return False


def holds_properties():
    """Whether the skin keeps what a title page tells beside its list (hold_properties)."""
    return bool(xbmcgui.Window(10025).getProperty('kaleido.held'))


def hold_properties(properties, tries=150):
    """What a title page tells beside its list, for skins that keep it: as the properties of the one entry of a list whose number
    they name (property kaleido.held of the videos window), page being the address it belongs to. Kodi empties the properties
    of the container the moment it loads the list again, after every video, and what is made of them would be gone until then."""
    window = xbmcgui.Window(10025)
    held = window.getProperty('kaleido.held')
    if not held:
        return
    for _ in range(tries):  # until this page is on the screen: the one before has its own
        if _page_is_open():
            entry = xbmcgui.ListItem(offscreen=True)
            entry.setProperties({**properties, 'page': f'{sys.argv[0]}{sys.argv[2]}'})
            window.getControl(int(held)).addItems([entry])  # not without the variable: Kodi crashes if the window is gone by then
            return
        xbmc.sleep(30)


def draw_items(video_data, content_type='', title_page=False, about=None, more=None):
    """about: the properties of a title page, set for the container as well. more: gives the ones that were not known yet when the
    list was ready, or None as long as that is so"""
    if _on_the_way.given_up:
        return
    steps_on = False  # Kodi began to load the page again when the selection was about to move on from the last episode watched
    if title_page and is_newest():
        # For skins. kaleido.tpfrom: the number of the last episode watched, while the page moves on from it.
        # kaleido.tpto: the number of the episode an opened page (kaleido.open.path) stays on if that is not the next
        # one to watch (all watched, or smart scroll off); the skin can't know its banner in advance
        steps_on = bool(homeWindow.getProperty('kaleido.tpfrom')) and not homeWindow.getProperty('kaleido.open.path')
        for name in ('tpready', 'tpglide', 'tpfrom', 'tpto'):
            homeWindow.clearProperty(f'kaleido.{name}')
    count = bulk_draw_items(video_data, title_page)
    placed = None  # the list and the row its selection was sent to
    slide = False  # that is the last episode watched: the selection moves on to the next one
    upcoming = None  # the list, the index of the first episode not watched yet in it, and the number watched
    offset = 0  # 1 if Kodi's entry for the folder above comes first: it is a row, but the numbers Kodi tells leave it out
    note = ''  # the page and how many of its episodes are watched, for a skin that keeps it as long as the page is open
    if content_type:
        xbmcplugin.setContent(HANDLE, content_type)
    if content_type == 'episodes':
        xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE, "%H. %T", "%R | %P")
    elif content_type == 'tvshows':
        xbmcplugin.addSortMethod(HANDLE, xbmcplugin.SORT_METHOD_NONE, "%L", "%R")
    # A title page is never kept in Kodi's cache: Kodi would show the cached copy when the title is opened again
    # in the session, with old watched marks and without the jump to the next episode
    if not _on_the_way.ends():
        return
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=not title_page)
    #closeAllDialogs()
    if getBool('interface.viewtype'):
        xbmc.sleep(100)  # Delay so the directory is painted before changing view mode
        if getBool('interface.viewidswitch'):
            if content_type == '' or content_type == 'addons':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % getInt('interface.addon.view.id'))
            elif content_type == 'tvshows':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % getInt('interface.show.view.id'))
            elif content_type == 'episodes':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % getInt('interface.episode.view.id'))
        else:
            if content_type == '' or content_type == 'addons':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % get_view_type(getSetting('interface.addon.view')))
            elif content_type == 'tvshows':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % get_view_type(getSetting('interface.show.view')))
            elif content_type == 'episodes':
                xbmc.executebuiltin('Container.SetViewMode(%d)' % get_view_type(getSetting('interface.episode.view')))

    if not for_videos() or title_page and not is_newest():
        _run_after_directory()
        return
    if title_page:
        safe_call(hold_properties, about or {}, log_msg='Title details')
        if _overlaps and not safe_call(_came_through, count, content_type, default=True, log_msg='Overlapping lists'):
            _run_after_directory()
            return
    # Not under the Play Next bar: the jump's builtins go to the dialog on top and take its focus
    if content_type == "episodes" and getBool('general.smart.scroll.enable') and not homeWindow.getProperty('otaku.playnextbar.open'):
        if getBool('interface.viewtype'):
            xbmc.sleep(150)  # View mode change can repaint the list; let infolabels settle
        wait_loop(50, 4500, f"plugin://{ADDON_ID}/animes", f'plugin://{ADDON_ID}/watchlist_to_ep',
                  require_item_count=True)
        for _ in range(16):
            window = xbmcgui.getCurrentWindowId()
            if window != 10025:
                xbmc.sleep(80)
                continue
            current_window = xbmcgui.Window(window)
            # Opened from another title page, what was clicked there may still have the focus: skins can name the page's list
            named = title_page and current_window.getProperty('kaleido.list')
            active_id = int(named) if named and xbmc.getCondVisibility(f'Control.IsVisible({named})') else current_window.getFocusId()
            if not active_id:
                xbmc.sleep(80)
                continue
            try:
                num_watched = int(xbmc.getInfoLabel("Container.TotalWatched"))
                total_ep = int(xbmc.getInfoLabel('Container.NumItems'))
                all_items = int(xbmc.getInfoLabel('Container.NumAllItems'))
            except ValueError:
                xbmc.sleep(80)
                continue
            if all_items <= 0:
                xbmc.sleep(80)
                continue
            offset = 1 if all_items > total_ep else 0
            target_index = num_watched + offset
            if target_index < all_items:
                upcoming = (active_id, target_index, num_watched)
            note = f'{sys.argv[0]}{sys.argv[2]} {num_watched}'
            steps_on = steps_on and xbmc.getInfoLabel(f'Container({active_id}).CurrentItem') == str(num_watched)  # and it is still there
            if title_page and not steps_on and current_window.getProperty('kaleido.placed') == note and not homeWindow.getProperty('kaleido.open.path'):
                break  # loaded again, and nothing watched since: Kodi keeps the selection where it was
            if not (0 < target_index < all_items):
                if homeWindow.getProperty('kaleido.open.path') and target_index == 0 and all_items > 1:
                    _select(active_id, 0)  # nothing watched yet: an opened page starts at the top, not where it was left
                    placed = (active_id, 0)
                break
            # Loaded again while something else of the page has the focus, its tabs for one, or is about to get it from a Back that
            # was noted meanwhile: that keeps it
            focus = (not named or bool(homeWindow.getProperty('kaleido.open.path'))
                     or not homeWindow.getProperty('kaleido.back') and current_window.getFocusId() in (0, active_id))
            if title_page and num_watched:
                # Start on the last watched episode, and move on to the next one once the page shows. The next one has
                # to be in view already, or the list would scroll instead of the selection moving. By way of the first
                # one and one further down the list always stands the same, with a few more episodes below the next one
                if not steps_on:
                    _select(active_id, 0, min(target_index + 4, all_items - 1), target_index - 1, focus=focus)
                placed, slide = (active_id, target_index - 1), True
                homeWindow.setProperty('kaleido.tpfrom', str(num_watched))  # its number, counted from 1
            else:
                _select(active_id, 0, target_index, focus=focus)
                placed = (active_id, target_index)
            break
    if title_page and is_newest():
        if placed:
            # Kodi carries out SetFocus on its own thread: wait until the selection really is there (a slow box
            # takes longer), then for the list's scroll animation to end before the page is shown
            list_id, position = placed
            for _ in range(40):
                if xbmc.getInfoLabel(f'Container({list_id}).CurrentItem') == str(position + 1 - offset):
                    break
                xbmc.sleep(50)
        if upcoming:
            _remember_next_banner(*upcoming)
        rests_on = xbmc.getInfoLabel('Container.CurrentItem')
        if homeWindow.getProperty('kaleido.open.path') and not slide and not (upcoming and rests_on == str(upcoming[1] + 1 - offset)):
            homeWindow.setProperty('kaleido.tpto', rests_on)
        xbmc.sleep(350)
        if rest := safe_call(more, log_msg='Title details') if more else None:  # in time: the page appears with them
            safe_call(hold_properties, {**about, **rest}, log_msg='Title details')
        if not is_newest():  # Kodi has just begun to load the page again: that run goes on from here
            _run_after_directory()
            return
        if placed and homeWindow.getProperty('kaleido.open.path') and xbmc.getInfoLabel(f'Container({list_id}).CurrentItem') != str(position + 1 - offset):
            _select(list_id, position)  # moved under the cover: by a key, or by a second copy of the list that came in late
            xbmc.sleep(350)
        if slide:
            # The list position the step below leads to. Skins can animate that one step while this is set; if the
            # list scrolls instead, the position stays and there is nothing to animate
            row = safe_call(int, xbmc.getInfoLabel(f'Container({list_id}).Position'), default=-2)
            homeWindow.setProperty('kaleido.tpglide', str(row + 1))
        homeWindow.setProperty('kaleido.tpready', '1')
        homeWindow.clearProperty('kaleido.tpbusy')
        videos = xbmcgui.Window(10025)  # a control must not outlive the variable of its window: Kodi crashes then
        if slide:
            # A moment on the last episode watched once the page has faded in, then on to the next one, unless
            # the selection was moved meanwhile
            xbmc.sleep(750)
            for _ in range(200):  # is Kodi loading the page again? The run for that goes on from here, once it has begun
                if not xbmc.getCondVisibility('Window.IsActive(busydialog)'):
                    break
                xbmc.sleep(50)
            slide = (is_newest() and xbmcgui.getCurrentWindowId() == 10025
                     and xbmc.getInfoLabel(f'Container({list_id}).CurrentItem') == str(position + 1 - offset))
            if slide:
                videos.getControl(list_id).selectItem(position + 1)  # that one, wherever the selection is once Kodi gets round to it
        if note and is_newest() and holds_properties():
            videos.setProperty('kaleido.placed', note)  # such a skin forgets it when the page is left
        if slide:
            xbmc.sleep(700)  # the skin's animation of the step
        if is_newest():
            homeWindow.clearProperty('kaleido.tpglide')
            homeWindow.clearProperty('kaleido.tpfrom')
    _run_after_directory()


def _remember_next_banner(list_id, index, watched):
    """Keeps the banner of the open title page's next episode for the skin: after an episode, the watchlist row the
    title is opened from is behind for a while."""
    title = re.search(r'/(?:animes|watchlist_to_ep)/(\d+)', folder_path())
    fanart, = info_labels(f'Container({list_id}).ListItemAbsolute({index}).Art(fanart)')
    if title and fanart:
        homeWindow.setProperty(f'kaleido.next.{title.group(1)}', f'{watched} {fanart}')


def _dir_list_item_worker(item, bulk_add, bulk_prefs):
    return xbmc_add_dir(
        item['name'], item['url'], item['image'], item['info'], item['cm'],
        bulk_add, item['isfolder'], item['isplayable'], bulk_prefs,
        properties=item.get('properties'),
    )


def bulk_dir_list(video_data, bulk_add=True, title_page=False):
    bulk_prefs = {
        'artwork_fanart_enabled': getBool('artwork.fanart'),
        'artwork_clearlogo_enabled': getBool('artwork.clearlogo'),
        'title_page': title_page,
        **_banner_prefs(),
        'chosen': _chosen_artwork(),  # whether or not the menu entries to choose it with are shown
    }
    mapfunc = partial(_dir_list_item_worker, bulk_add=bulk_add, bulk_prefs=bulk_prefs)
    with ThreadPoolExecutor(max_workers=max_threads) as executor:
        list_items = list(executor.map(mapfunc, filter(None, video_data)))
    return list_items


# ═══════════════════════════════════════════════════════════════════════════
#  View Types
# ═══════════════════════════════════════════════════════════════════════════

def get_view_type(viewtype):
    viewTypes = {
        'Default': 50,
        'Poster': 51,
        'Icon Wall': 52,
        'Shift': 53,
        'Info Wall': 54,
        'Wide List': 55,
        'Wall': 500,
        'Banner': 501,
        'Fanart': 502,
        'List': 0
    }
    return viewTypes[viewtype]


# ═══════════════════════════════════════════════════════════════════════════
#  Utilities
# ═══════════════════════════════════════════════════════════════════════════

def clear_settings(silent=False):
    from resources.lib.ui.database_sync import SyncDatabase
    if not silent:
        confirm = yesno_dialog(ADDON_NAME, lang(30090))
        if confirm == 0:
            return

    if os.path.exists(dataPath):
        shutil.rmtree(dataPath)

    os.mkdir(dataPath)
    refresh()

    if getSetting('version') != '0.5.43':
        SyncDatabase().re_build_database(True)


def exit_(code):
    sys.exit(code)


def is_addon_visible():
    return xbmc.getInfoLabel('Container.PluginName') == 'plugin.video.otaku'


def abort_requested():
    monitor = xbmc.Monitor()
    abort_requested_ = monitor.abortRequested()
    del monitor
    return abort_requested_


def wait_for_abort(timeout=1.0):
    monitor = xbmc.Monitor()
    abort_requested_ = monitor.waitForAbort(timeout)
    del monitor
    return abort_requested_


def arc4(t, n):
    u = 0
    h = ''
    s = list(range(256))
    for e in range(256):
        x = t[e % len(t)]
        u = (u + s[e] + (x if isinstance(x, int) else ord(x))) % 256
        s[e], s[u] = s[u], s[e]

    e = u = 0
    for c in range(len(n)):
        e = (e + 1) % 256
        u = (u + s[e]) % 256
        s[e], s[u] = s[u], s[e]
        h += chr((n[c] if isinstance(n[c], int) else ord(n[c])) ^ s[(s[e] + s[u]) % 256])
    return h


def safe_call(func, *args, default=None, log_msg='', **kwargs):
    """Call func(*args, **kwargs), returning default on any exception.
    Optionally logs the error via control.log() if log_msg is provided."""
    try:
        return func(*args, **kwargs)
    except Exception as e:
        if log_msg:
            log(f'{log_msg}: {e}', 'error')
        return default


def safe_json(response, default=None):
    """Safely parse a response as JSON, returning default on failure."""
    if default is None:
        default = {}
    if not response:
        return default
    try:
        return response.json()
    except (ValueError, AttributeError, TypeError):
        return default


_ALIKE = str.maketrans('〈〉《》「」『』【】・｡', '‹›«»“”“”[]·.')


def readable(text):
    """Text from the web as Kodi's fonts can show it: plain letters for those in fancy dress, a star for the star emoji, no other
    pictures."""
    text = re.sub('[\uff01-\uff5e\U0001d400-\U0001d7ff]+', lambda found: unicodedata.normalize('NFKC', found.group()), text)
    return re.sub('[\U00010000-\U0010ffff\ufe0f\u200b-\u200d]', '', text.replace('\u2b50', '★').replace('\u2764', '♥')).replace('\xa0', ' ').translate(_ALIKE)


def safe_next(iterable, default=None):
    """Safe wrapper around next() that returns default on StopIteration."""
    try:
        return next(iterable)
    except StopIteration:
        return default


def print(string, *args):
    for i in list(args):
        string = f'{string} {i}'
    textviewer_dialog('print', f'{string}')
    del args, string


def timeIt(func):
    # Thanks to 123Venom
    def wrap(*args, **kwargs):
        import time
        started_at = time.perf_counter()
        result = func(*args, **kwargs)
        log(f">> {__name__}.{func.__name__} <<: {time.perf_counter() - started_at}")
        return result

    return wrap
