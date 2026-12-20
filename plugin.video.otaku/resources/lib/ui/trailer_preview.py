"""Plays the trailer of the selected title in the background of the home screen and its widgets.

Runs in the service. Once the cursor has rested on a title of this addon for a few seconds, its YouTube trailer is
started windowed, so skins that show the playing video behind their menus (Arctic Fuse, Estuary, ...) show it in place of
the fanart. It stops as soon as the selection changes or a dialog or another window opens, and it only ever stops
playback it started itself.

The stream is looked up in the background by plugin.video.youtube's resolver module. Playing a plugin.video.youtube
link instead would block the menu with Kodi's busy dialog for several seconds. Of the manifest that addon writes, only
one video track (and the sound, if wanted) is kept, and it is served from here.
"""
import base64
import json
import os
import re
import sys
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.ui import control

YOUTUBE = 'plugin.video.youtube'
URL_PATH = '/otaku-trailer/'
PLUGIN_URL = f'plugin://{control.ADDON_ID}/'

POLL = 0.15             # seconds between looks at the selection
POLL_OFF = 5            # seconds between looks at the setting while this is off
LOOKUP_AHEAD = 2        # start looking up the stream this many seconds before the trailer is due
MAX_IDLE = 60           # no new trailer this many seconds after the last key press
START_TIMEOUT = 20      # seconds a trailer gets to show its first picture
RELOAD_GRACE = 2        # seconds a widget may be empty while it reloads
STREAM_AGE = 3600       # seconds a looked up stream is reused (the links work for about six hours)
FAILED_AGE = 6 * 3600   # seconds until a title without a working trailer is tried again
MAX_FAILURES = 3        # failures in a row before taking a break ...
BREAK = 1800            # ... of this many seconds
MAX_HEIGHT = 1080
MAX_VIDEOS = 3          # videos tried per title

# A missing menu video control or another window, dialog or the screensaver: no trailers
_BLOCKED = ('System.HasActiveModalDialog | System.ScreenSaverActive | Window.IsMedia | '
            'Skin.HasSetting(Background.DisableVideo)')
_REFRESH_SETTING = 'videoplayer.adjustrefreshrate'
_REFRESH_FILE = os.path.join(control.dataPath, 'trailer_refresh_rate.json')


def log(message, level='info'):
    control.log(f'### Trailer preview: {message}', level)


def youtube_id(url):
    match = re.search(r'(?:video_id=|youtu\.be/|[?&]v=|/embed/)([\w-]{11})(?![\w-])', url or '')
    return match.group(1) if match else None


def is_preview(path):
    return URL_PATH in (path or '')


def is_preview_playing(player):
    try:
        return player.isPlaying() and is_preview(player.getPlayingFile())
    except RuntimeError:
        return False


# ---------------------------------------------------------------- looking up the stream

def _add_module_paths(addon_id, done):
    """Make the resolver module of an addon and the modules it needs importable."""
    if addon_id in done:
        return
    done.add(addon_id)
    try:
        path = xbmcvfs.translatePath(xbmcaddon.Addon(addon_id).getAddonInfo('path'))
        root = ET.parse(os.path.join(path, 'addon.xml')).getroot()
    except Exception:
        return  # not installed or not enabled
    for extension in root.iter('extension'):
        if extension.get('point') == 'xbmc.python.module':
            folder = os.path.normpath(os.path.join(path, extension.get('library') or 'lib'))
            if folder not in sys.path:
                sys.path.append(folder)  # at the end, so nothing of this addon is replaced
    for needed in root.iter('import'):
        if needed.get('addon', '').startswith('script.module.'):
            _add_module_paths(needed.get('addon'), done)


def _rate(frame_rate):
    """'24000/1001' -> 23.976"""
    try:
        number, _, divisor = (frame_rate or '').partition('/')
        return float(number) / float(divisor or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _direct_url(proxy_url):
    """Split a link to plugin.video.youtube's local server into (links to YouTube's own servers, headers).

    That server sleeps when it isn't used, and connecting to it can hang then.
    """
    query = parse_qsl(urlsplit(proxy_url).query, keep_blank_values=True)
    own = {}
    for key, value in query:
        if key.startswith('__'):
            own.setdefault(key, []).append(value)
    if not own.get('__host'):
        return [proxy_url], {}
    params = urlencode([(key, value) for key, value in query if not key.startswith('__')])
    path = (own.get('__path') or [''])[0] or '/videoplayback'
    headers = {}
    packed = (own.get('__headers') or [''])[0]
    if packed:
        headers = json.loads(base64.urlsafe_b64decode(packed + '=' * (-len(packed) % 4)))
        skip = ('range', 'host', 'accept-encoding', 'content-type', 'content-length')
        headers = {key: value for key, value in headers.items() if key.lower() not in skip}
    hosts = list(dict.fromkeys(own['__host']))
    return [f'https://{host}{path}?{params}' for host in hosts], headers


def _reachable(url, headers):
    """Kodi opens an error dialog for links that don't work, so check first."""
    try:
        with urlopen(Request(url, headers={**headers, 'Range': 'bytes=0-1'}), timeout=4) as response:
            return response.status in (200, 206)
    except Exception as e:
        log(f'video not reachable: {e}', 'warning')
        return False


def _codec_rank(codecs):
    for rank, name in enumerate(('avc1', 'vp9', 'vp09', 'av01')):
        if codecs.startswith(name):
            return rank
    return 9


def build_manifest(text, sound, reachable=_reachable):
    """Reduce plugin.video.youtube's manifest to the best video up to 1080p. Returns {'manifest', 'headers', 'fps'}.

    A single quality starts sharp and never switches, so the screen's refresh rate isn't touched halfway either.
    """
    namespace = 'urn:mpeg:dash:schema:mpd:2011'
    ET.register_namespace('', namespace)
    tag = f'{{{namespace}}}'
    root = ET.fromstring(text.encode('utf-8'))
    period = root.find(f'{tag}Period')
    videos, audios = [], []
    for group in list(period):
        kind = group.get('contentType') or (group.get('mimeType') or '').split('/')[0]
        for item in group.findall(f'{tag}Representation'):
            if item.find(f'{tag}BaseURL') is not None:
                {'video': videos, 'audio': audios}.get(kind, []).append((group, item))
        period.remove(group)

    def size(entry):
        # The short side, so upright videos count the same
        return min(int(entry[1].get('height') or 0), int(entry[1].get('width') or 0))

    fitting = [entry for entry in videos if size(entry) <= MAX_HEIGHT] or videos
    if not fitting:
        return None
    best = min(fitting, key=lambda entry: (-size(entry), _codec_rank(entry[1].get('codecs') or ''),
                                           _rate(entry[1].get('frameRate'))))
    chosen = [best]
    if sound and audios:
        original = [entry for entry in audios if entry[0].get('original') == 'true'] or audios
        aac = [entry for entry in original if (entry[1].get('codecs') or '').startswith('mp4a')] or original
        chosen.append(max(aac, key=lambda entry: int(entry[1].get('bandwidth') or 0)))
    headers = {}
    for group, item in chosen:
        base = item.find(f'{tag}BaseURL')
        links, headers = _direct_url(base.text or '')
        link = next((link for link in links if reachable(link, headers)), None)
        if not link:
            return None
        base.text = link
        for other in group.findall(f'{tag}Representation'):
            if other is not item:
                group.remove(other)
        period.append(group)
    return {'manifest': ET.tostring(root, encoding='utf-8', xml_declaration=True), 'headers': headers,
            'fps': _rate(best[1].get('frameRate'))}


def _resolve(video_id, sound):
    """Ask plugin.video.youtube for a video. Returns the result of build_manifest or None."""
    _add_module_paths(YOUTUBE, set())
    import youtube_resolver
    for stream in youtube_resolver.resolve(video_id, sort=False) or []:
        # Other kinds of streams (MPEG-DASH turned off in that addon) would need its local server or start with a dialog
        name = dict(parse_qsl(urlsplit(stream.get('url') or '').query)).get('file')
        if stream.get('container') != 'mpd' or not name:
            continue
        with xbmcvfs.File(f'special://temp/{YOUTUBE}/{os.path.basename(name)}') as file:
            text = file.read()
        return build_manifest(text, sound) if text else None
    log("no usable stream, is MPEG-DASH turned on in the YouTube addon's settings?", 'warning')
    return None


class Lookup:
    """Looks up the stream of one title at a time in the background and remembers the results."""

    def __init__(self):
        self.results = {}  # (key, sound) -> (time, stream or None)
        self.thread = None

    def get(self, key, sound):
        """Returns (finished, stream)."""
        stored = self.results.get((key, sound))
        if stored and time.monotonic() - stored[0] < (STREAM_AGE if stored[1] else FAILED_AGE):
            return True, stored[1]
        return False, None

    def failed(self, key, sound):
        self.results[(key, sound)] = (time.monotonic(), None)

    def start(self, item, sound):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, args=(dict(item), sound), daemon=True)
        self.thread.start()

    def _run(self, item, sound):
        stream = None
        try:
            for video_id in self._video_ids(item):
                try:
                    stream = _resolve(video_id, sound)
                except Exception as e:  # removed, private or region locked videos
                    log(f'{video_id}: {e}', 'warning')
                if stream:
                    stream['id'] = video_id
                    break
        except Exception as e:
            log(f'lookup failed: {e}', 'warning')
        if len(self.results) > 60:
            self.results.clear()
        self.results[(item['key'], sound)] = (time.monotonic(), stream)

    @staticmethod
    def _video_ids(item):
        """The trailer the item carries, then those from the trailer sources."""
        first = youtube_id(item['trailer'])
        if first:
            yield first
        if item['mal_id'].isdigit():
            from resources.lib.ui import trailers
            found = [video['id'] for video in trailers.fetch_videos(item['mal_id']) if video['id'] != first]
            yield from found[:MAX_VIDEOS - bool(first)]


# ---------------------------------------------------------------- serving the manifest

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self, body=True):
        manifest = self.server.manifests.get(self.path)
        self.send_response(200 if manifest else 404)
        self.send_header('Content-Type', 'application/dash+xml')
        self.send_header('Content-Length', str(len(manifest or b'')))
        self.send_header('Connection', 'close')
        self.end_headers()
        if body and manifest:
            self.wfile.write(manifest)

    def do_HEAD(self):
        self.do_GET(body=False)

    def log_message(self, *args):
        pass


class Server:
    """inputstream.adaptive only takes manifests over http. Only reachable from this device."""

    def __init__(self):
        self.server = None

    def publish(self, stream):
        if not self.server:
            self.server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
            self.server.daemon_threads = True
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        path = f"{URL_PATH}{stream['id']}.mpd"
        self.server.manifests = {path: stream['manifest']}
        return f'http://127.0.0.1:{self.server.server_address[1]}{path}'

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


# ---------------------------------------------------------------- refresh rate

class RefreshRate:
    """Keeps Kodi from switching the screen to the trailer's frame rate, which turns the screen black for a moment.

    The setting is only changed while a trailer starts whose frame rate doesn't fit, and is remembered on disk until it
    is back, so it is also restored after a crash.
    """

    def __init__(self):
        self.held = False

    @staticmethod
    def _rpc(method, **params):
        answer = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})))
        return answer.get('result')

    def hold(self, fps):
        match = re.search(r'@\s*([\d.]+)', xbmc.getInfoLabel('System.ScreenResolution'))
        screen = float(match.group(1)) if match else 0
        if self.held or (screen and fps and abs(screen / fps - round(screen / fps)) < 0.002):
            return
        value = (self._rpc('Settings.GetSettingValue', setting=_REFRESH_SETTING) or {}).get('value')
        if not value:
            return
        with open(_REFRESH_FILE, 'w', encoding='utf-8') as file:
            json.dump(value, file)
        self.held = True
        self._rpc('Settings.SetSettingValue', setting=_REFRESH_SETTING, value=0)

    def release(self):
        if not self.held and not os.path.exists(_REFRESH_FILE):
            return
        try:
            with open(_REFRESH_FILE, encoding='utf-8') as file:
                value = json.load(file)
            if self._rpc('Settings.SetSettingValue', setting=_REFRESH_SETTING, value=value):
                os.remove(_REFRESH_FILE)
        except ValueError:
            os.remove(_REFRESH_FILE)
        except OSError as e:
            log(f'could not restore the refresh rate setting: {e}', 'warning')
        self.held = False


# ---------------------------------------------------------------- watching the selection

def selected():
    """The selected title of this addon in a widget: {'key', 'mal_id', 'trailer', 'title', 'control'}.

    None when trailers can't play here (dialogs, media windows, ...), {} when another kind of item is selected.
    """
    if xbmc.getCondVisibility(_BLOCKED):
        return None
    control_id = xbmc.getInfoLabel('System.CurrentControlID')
    if not control_id.isdigit():
        return {}
    prefix = f'Container({control_id}).ListItem.'
    path = xbmc.getInfoLabel(f'{prefix}FileNameAndPath') or xbmc.getInfoLabel(f'{prefix}FolderPath')
    if not path.startswith(PLUGIN_URL):
        # A widget that is reloading is empty for a moment
        return {'control': control_id} if xbmc.getCondVisibility(f'Container({control_id}).IsUpdating') else {}
    mal_id = xbmc.getInfoLabel(f'{prefix}Property(mal_id)')
    trailer = xbmc.getInfoLabel(f'{prefix}Trailer')
    if not mal_id and not youtube_id(trailer):
        return {}
    return {
        # The same title in another row or after a reload is still the same trailer
        'key': f'{xbmcgui.getCurrentWindowId()}/{mal_id or youtube_id(trailer)}',
        'mal_id': mal_id,
        'trailer': trailer,
        'title': xbmc.getInfoLabel(f'{prefix}TVShowTitle') or xbmc.getInfoLabel(f'{prefix}Label'),
        'control': control_id,
    }


class TrailerPreview:
    def __init__(self):
        self.player = xbmc.Player()
        self.lookup = Lookup()
        self.server = Server()
        self.refresh = RefreshRate()
        self.item = None          # the selected title
        self.since = 0            # selected since
        self.seen = 0             # last time the selected title was there
        self.done = None          # title whose trailer was already shown while it stayed selected
        self.url = None           # the trailer that was started
        self.key = None           # ... and its place in the lookup results
        self.started = 0
        self.first_picture = 0
        self.shown = False        # its picture has appeared
        self.cancelled = False    # stop it as soon as Kodi allows
        self.failures = 0
        self.break_until = 0

    def step(self):
        now = time.monotonic()
        if self.url:
            self._watch(now)
            return
        item = selected()
        if item is None:
            self.item = self.done = None
            return
        self._select(item, now)
        if not self.item or self.done == self.item['key'] or now < self.break_until:
            return
        if self.player.isPlaying() or xbmc.getGlobalIdleTime() > MAX_IDLE:
            return
        delay = control.getInt('trailer.preview.delay')
        sound = control.getBool('trailer.preview.sound')
        waited = now - self.since
        if waited < max(delay - LOOKUP_AHEAD, 0.6):
            return
        finished, stream = self.lookup.get(self.item['key'], sound)
        if not finished:
            self.lookup.start(self.item, sound)
        elif not stream:
            self.done = self.item['key']
        elif waited >= delay and now - self.seen < POLL * 2:
            self._start(stream, sound, now)

    def _select(self, item, now):
        """Remember the selected title. Returns False once it is no longer selected."""
        if item.get('key'):
            if not self.item or item['key'] != self.item['key']:
                self.item = item
                self.since = now
                self.done = None
            else:
                self.item['control'] = item['control']
            self.seen = now
            return True
        if self.item and item.get('control') == self.item['control'] and now - self.seen < RELOAD_GRACE:
            return True
        self.item = self.done = None
        return False

    def _start(self, stream, sound, now):
        self.done = self.item['key']
        self.key = self.done, sound
        url = self.server.publish(stream)
        item = xbmcgui.ListItem(self.item['title'], path=url, offscreen=True)
        item.setMimeType('application/dash+xml')
        item.setContentLookup(False)
        item.setProperty('inputstream', 'inputstream.adaptive')
        if control.kodi_version < 21:
            item.setProperty('inputstream.adaptive.manifest_type', 'mpd')
        headers = urlencode(stream['headers'], quote_via=quote)
        item.setProperty('inputstream.adaptive.stream_headers', headers)
        self.refresh.hold(stream['fps'])
        self.url, self.started, self.shown, self.cancelled = url, now, False, False
        log(f"{self.item['title']} ({stream['id']})")
        self.player.play(url, item, True)

    def _mine(self):
        """None: nothing is playing, True: the trailer, False: something else."""
        try:
            return self.player.getPlayingFile() == self.url if self.player.isPlaying() else None
        except RuntimeError:
            return None

    def _watch(self, now):
        """Look after the started trailer."""
        mine = self._mine()
        if mine is False:  # an episode or something else was started
            self._finish()
            return
        if mine is None and not self.shown and self._error_dialog():
            self._failed()
            return
        if not self.cancelled:
            self.cancelled = self._unwanted(now)
        if mine is None:
            if self.shown or (self.cancelled and now - self.started > START_TIMEOUT):
                self._finish()  # watched to the end, or never got that far
            elif now - self.started > START_TIMEOUT:
                self._failed()
            return
        if not self.shown and xbmc.getCondVisibility('Player.HasVideo') and xbmc.getInfoLabel('Player.Process(VideoFPS)') not in ('', '0', '0.000'):
            self.shown = True
            self.failures = 0
            self.first_picture = now
        if self.shown and now - self.first_picture > 1:
            self.refresh.release()
        if self.cancelled:
            self.player.stop()
            self._finish()
        elif not self.shown and now - self.started > START_TIMEOUT:
            self.player.stop()
            self._failed()

    @staticmethod
    def _error_dialog():
        """Close Kodi's 'Playback failed' message, nobody asked for this video."""
        if xbmc.getCondVisibility('Window.IsActive(okdialog)') and xbmc.getInfoLabel('Control.GetLabel(1)') == xbmc.getLocalizedString(16026):
            control.execute('Dialog.Close(okdialog,true)')
            return True
        return False

    def _unwanted(self, now):
        """Whether the trailer should stop: another title, a dialog, another window."""
        if xbmc.getCondVisibility('VideoPlayer.IsFullscreen'):
            # In Arctic Fuse the Back key opens a playing video in full screen, and Back there returns to the menu, so
            # Back would never leave the widget. Stop instead: the first Back ends the trailer, the next one goes back.
            return xbmc.getSkinDir().startswith('skin.arctic.fuse')
        if not self.shown and xbmc.getCondVisibility('Window.IsActive(busydialog) | Window.IsActive(busydialognocancel)'):
            return False  # shown by Kodi while the trailer starts
        key = self.item['key']
        item = selected()
        if item is None:
            self.item = None
            return True
        return not self._select(item, now) or self.item['key'] != key

    def _failed(self):
        log(f'{self.url} did not start', 'warning')
        if self.key:
            self.lookup.failed(*self.key)
        self.failures += 1
        if self.failures >= MAX_FAILURES:
            self.failures = 0
            self.break_until = time.monotonic() + BREAK
            log(f'{MAX_FAILURES} failures in a row, pausing for {BREAK // 60} minutes', 'warning')
        self._finish()

    def _finish(self):
        self.url = None
        self.refresh.release()

    def close(self):
        if self.url and self._mine():
            self.player.stop()
        self._finish()
        self.server.close()


def run():
    """Runs until Kodi ends. Does next to nothing while the setting is off."""
    monitor = xbmc.Monitor()
    preview = TrailerPreview()
    preview.refresh.release()  # left over from a crash
    active = False
    while not monitor.waitForAbort(POLL if active else POLL_OFF):
        try:
            wanted = control.getBool('trailer.preview') and xbmc.getCondVisibility(f'System.AddonIsEnabled({YOUTUBE})')
            if wanted:
                preview.step()
            elif active:
                preview.close()
                preview = TrailerPreview()
            active = bool(wanted)
        except Exception as e:
            log(f'{type(e).__name__}: {e}', 'warning')
            preview.break_until = time.monotonic() + 60
    preview.close()
