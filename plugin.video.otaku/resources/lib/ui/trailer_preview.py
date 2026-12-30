"""Plays the trailer of the selected title in the background of the home screen and its widgets.

Runs in the service. Once the cursor has rested on a title of this addon for a few seconds, its YouTube trailer is
started windowed, so skins that show the playing video behind their menus (Arctic Fuse, Estuary, ...) show it in place of
the fanart. It stops as soon as the selection changes or a dialog or another window opens, and it only ever stops
playback it started itself.

The stream is looked up in the background by plugin.video.youtube's resolver module. Playing a plugin.video.youtube
link instead would block the menu with Kodi's busy dialog for several seconds. The HLS streams are used, because YouTube
cuts the others off after about a minute. Of their playlist only one quality (and the sound, if wanted) is kept.

Kodi gets everything through a small server in here and not from YouTube directly: when YouTube doesn't answer,
inputstream.adaptive tries six times for 30 seconds each, and Kodi can neither stop it nor react to keys until then.
"""
import http.client
import json
import os
import re
import socket
import sys
import threading
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.ui import control

YOUTUBE = 'plugin.video.youtube'
URL_PATH = '/otaku-trailer/'
MIME = 'application/x-mpegURL'
PLUGIN_URL = f'plugin://{control.ADDON_ID}/'

POLL = 0.15             # seconds between looks at the selection
POLL_OFF = 5            # seconds between looks at the setting while this is off
LOOKUP_AHEAD = 2        # start looking up the stream this many seconds before the trailer is due
MAX_IDLE = 60           # no new trailer this many seconds after the last key press
START_TIMEOUT = 20      # seconds a trailer gets to show its first picture
RELOAD_GRACE = 2        # seconds a widget may be empty while it reloads
STREAM_AGE = 3600       # seconds a looked up stream is reused (the links work for about six hours)
FAILED_AGE = 1800       # seconds until a title without a working trailer is tried again
MAX_FAILURES = 3        # failures in a row before taking a break ...
BREAK = 1800            # ... of this many seconds
MAX_HEIGHT = 1080
NET_TIMEOUT = 3         # seconds without data until a request to YouTube has failed
SEGMENT_TIME = 10       # seconds a segment (a few seconds of video) may take altogether
KEEP_SEGMENTS = 3       # looked up titles whose first segments are kept in memory
MAX_VIDEOS = 3          # videos tried per title

# A missing menu video control or another window, dialog or the screensaver: no trailers. Nor behind Kaleido Fuse's wall of
# covers: nobody would see them, and it has trailers of its own
_BLOCKED = ('System.HasActiveModalDialog | System.ScreenSaverActive | Window.IsMedia | '
            'Skin.HasSetting(Background.DisableVideo) | [Window.IsActive(home) + Skin.HasSetting(Kaleido.Wall)]')
_BUSY = 'Window.IsActive(busydialog) | Window.IsActive(busydialognocancel)'
_REFRESH_SETTING = 'videoplayer.adjustrefreshrate'
_REFRESH_FILE = os.path.join(control.dataPath, 'trailer_refresh_rate.json')


def log(message, level='info'):
    control.log(f'### Trailer preview: {message}', level)


def rpc(method, **params):
    answer = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})))
    return answer.get('result')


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


def _fetch(url, headers):
    with urlopen(Request(url, headers=headers), timeout=NET_TIMEOUT) as response:
        return response.read().decode('utf-8', 'replace')


def _attributes(line):
    """'#EXT-X-MEDIA:TYPE=AUDIO,URI="..."' -> {'TYPE': 'AUDIO', 'URI': '...'}"""
    return {key: value.strip('"') for key, value in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line.partition(':')[2])}


def _codec_rank(codecs):
    for rank, name in enumerate(('avc1', 'vp9', 'vp09', 'av01')):
        if name in codecs:
            return rank
    return 9


def build_playlist(text, sound):
    """Reduce an HLS playlist to the best quality up to 1080p.

    A single quality starts sharp and never switches, so the screen's refresh rate isn't touched halfway either.
    """
    lines = text.splitlines()
    audios = [line for line in lines if line.startswith('#EXT-X-MEDIA:') and 'TYPE=AUDIO' in line]
    best = None
    for line, url in zip(lines, lines[1:]):
        if not line.startswith('#EXT-X-STREAM-INF:') or not url.startswith('https://'):
            continue
        info = _attributes(line)
        sides = [int(side) for side in re.findall(r'\d+', info.get('RESOLUTION', ''))]
        size = min(sides) if len(sides) == 2 else 0  # the short side, so upright videos count the same
        fits = 0 < size <= MAX_HEIGHT
        rank = (fits, size if fits else -size, -_codec_rank(info.get('CODECS', '')), int(info.get('BANDWIDTH') or 0))
        if size and (best is None or rank > best[0]):
            best = rank, info, url
    if not best:
        return None
    info, url = best[1:]
    codecs = [codec for codec in info.get('CODECS', '').split(',') if sound or not codec.startswith(('mp4a', 'opus', 'ac-3', 'ec-3'))]
    stream = f"#EXT-X-STREAM-INF:BANDWIDTH={info.get('BANDWIDTH', '1')},CODECS=\"{','.join(codecs)}\",RESOLUTION={info['RESOLUTION']}"
    if info.get('FRAME-RATE'):
        stream += f",FRAME-RATE={info['FRAME-RATE']}"
    result = ['#EXTM3U', '#EXT-X-INDEPENDENT-SEGMENTS']
    if sound and info.get('AUDIO'):
        group = [line for line in audios if _attributes(line).get('GROUP-ID') == info['AUDIO']]
        # Dubbed trailers: the original is the default one
        result += [line for line in group if 'DEFAULT=YES' in line][:1] or group[:1]
        stream += f",AUDIO=\"{info['AUDIO']}\""
    return '\n'.join(result + [stream, url, ''])


def localize(video_id, playlist, headers):
    """Route a playlist of build_playlist through our server. Returns (files, segments), by name, or None.

    The sound segments are plain AAC but YouTube calls them .ts. inputstream.adaptive goes by the ending, looks for TS
    data in the first 64 KB and only then tries AAC. When the first segment is shorter, the trailer stays silent.
    """
    files, segments = {}, {}
    for kind, pattern in (('sound', r'^#EXT-X-MEDIA:.*?URI="([^"]+)"'), ('video', r'^(https://\S+)$')):
        match = re.search(pattern, playlist, re.MULTILINE)
        if not match:
            continue
        lines = _fetch(match.group(1), headers).splitlines()
        if any(line.startswith(('#EXT-X-MAP', '#EXT-X-KEY', '#EXT-X-BYTERANGE')) for line in lines):
            return None
        count = 0
        for index, line in enumerate(lines):
            if line and not line.startswith('#'):
                name = f"{video_id}-{kind}{count}.{'aac' if kind == 'sound' else 'ts'}"
                segments[name] = urljoin(match.group(1), line)
                lines[index] = name
                count += 1
        if not count:
            return None
        files[f'{video_id}-{kind}.m3u8'] = '\n'.join(lines + ['']).encode('utf-8')
        playlist = playlist.replace(match.group(1), f'{video_id}-{kind}.m3u8')
    files[f'{video_id}.m3u8'] = playlist.encode('utf-8')
    return files, segments


class Download:
    """One request to YouTube that another thread can end at any time."""

    def __init__(self, url, headers):
        self.url = url
        self.headers = headers
        self.connection = self.sock = None
        self.aborted = False

    def open(self):
        self.deadline = time.monotonic() + SEGMENT_TIME
        url = self.url
        for _ in range(3):  # redirects
            parts = urlsplit(url)
            self.connection = http.client.HTTPSConnection(parts.netloc, timeout=NET_TIMEOUT)
            try:
                self.connection.connect()
                self.sock = self.connection.sock
                if self.aborted:
                    raise OSError('aborted')
                self.connection.request('GET', f'{parts.path}?{parts.query}' if parts.query else parts.path, headers=self.headers)
                self.response = self.connection.getresponse()
            except Exception:
                self.connection.close()
                raise
            if self.response.status not in (301, 302, 303, 307):
                break
            url = urljoin(url, self.response.getheader('Location') or '')
            self.connection.close()
        if self.response.status != 200:
            self.close()
            raise OSError(f'HTTP {self.response.status}')
        self.length_at_start = self.response.length

    def chunks(self):
        while True:
            data = self.response.read(65536)
            if not data:
                break
            yield data
            if time.monotonic() > self.deadline:
                raise OSError('too slow')
        if self.response.length:
            raise OSError('incomplete')

    def abort(self):
        self.aborted = True
        if self.sock:
            _hang_up(self.sock)

    def close(self):
        if self.connection:
            self.connection.close()


def _hang_up(sock):
    """Unlike close() this also wakes a thread that is waiting for data."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass


def _load(url, headers):
    download = Download(url, headers)
    try:
        download.open()
        return b''.join(download.chunks())
    finally:
        download.close()


def _streams(video_id):
    import youtube_resolver
    try:
        _, _, client = youtube_resolver._get_core_components()
        return client.load_stream_info(video_id=video_id, ask_for_quality=False, audio_only=False, incognito=True, use_mpd=False)[0]
    except (AttributeError, TypeError):  # another version, whose result depends on its settings
        return youtube_resolver.resolve(video_id, sort=False)


def _resolve(video_id, sound):
    """Ask plugin.video.youtube for a video. Returns {'files', 'segments', 'headers', 'first'} or None."""
    _add_module_paths(YOUTUBE, set())
    for stream in _streams(video_id) or []:
        if stream.get('container') != 'hls' or stream.get('live'):
            continue
        headers = {key: value for key, value in (stream.get('headers') or {}).items() if key.lower() != 'accept-encoding'}
        playlist = build_playlist(_fetch(stream['url'], headers), sound)
        if playlist:
            local = localize(video_id, playlist, headers)
            if local:
                files, segments = local
                # Ready before it starts, so it starts fast, and not at all while YouTube doesn't deliver
                first = {name: _load(url, headers) for name, url in segments.items() if re.search(r'-(sound|video)0\.', name)}
                return {'files': files, 'segments': segments, 'headers': headers, 'first': first}
    log(f'{video_id}: no usable stream', 'warning')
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
        for _, older in sorted((found for found in list(self.results.values()) if found[1]), key=lambda found: found[0])[:-KEEP_SEGMENTS]:
            older['first'] = {}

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


# ---------------------------------------------------------------- serving the trailer

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self, body=True):
        owner = self.server.owner
        stream = owner.stream or {}
        name = self.path[len(URL_PATH):] if self.path.startswith(URL_PATH) else ''
        data = stream.get('files', {}).get(name) or stream.get('first', {}).get(name)
        if data or not body:
            self._head(200 if data or name in stream.get('segments', {}) else 404, len(data or b''), name)
            if body:
                self.wfile.write(data)
        elif name in stream.get('segments', {}) and not owner.stopped:
            self._relay(owner, stream, name)
        else:
            self._head(404, 0, name)

    def _relay(self, owner, stream, name):
        """Pass a segment on. After two failures in a row everything else is refused, which ends the trailer."""
        started = False
        for _ in range(2):
            download = Download(stream['segments'][name], stream['headers'])
            request = (self.connection, download)
            owner.requests.add(request)
            try:
                if owner.stopped or owner.stream is not stream:
                    return
                download.open()
                for chunk in download.chunks():
                    if not started:
                        started = True
                        self._head(200, download.length_at_start, name)
                    try:
                        self.wfile.write(chunk)
                    except OSError:
                        return  # Kodi doesn't want it any more
                if owner.stream is stream:
                    owner.failures = 0
                return
            except Exception as e:
                if not download.aborted:
                    log(f'{name}: {type(e).__name__} {e}', 'warning')
            finally:
                owner.requests.discard(request)
                download.close()
            if download.aborted or owner.stream is not stream:
                return  # this trailer is over
            owner.failures += 1
            if owner.failures >= 2:
                owner.stopped = True
            if started or owner.stopped:
                break  # once started, only Kodi can ask again
        if not started:
            self._head(404, 0, name)

    def _head(self, status, length, name):
        self.send_response(status)
        self.send_header('Content-Type', {'m3u8': MIME, 'aac': 'audio/aac'}.get(name.rpartition('.')[2], 'video/mp2t'))
        if length is not None:
            self.send_header('Content-Length', str(length))
        self.send_header('Connection', 'close')
        self.end_headers()

    def do_HEAD(self):
        self.do_GET(body=False)

    def log_message(self, *args):
        pass


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def handle_error(self, request, client_address):
        pass  # Kodi closing a connection early is normal


class Server:
    """Hands the trailer to Kodi. Only reachable from this device."""

    def __init__(self):
        self.server = None
        self.stream = None
        self.stopped = False    # refuse everything that isn't in memory
        self.failures = 0
        self.requests = set()   # (connection to Kodi, download)

    def publish(self, stream):
        if not self.server:
            self.server = _HTTPServer(('127.0.0.1', 0), _Handler)
            self.server.owner = self
            threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stream = stream
        self.stopped = False
        self.failures = 0
        return f"http://127.0.0.1:{self.server.server_address[1]}{URL_PATH}{stream['id']}.m3u8"

    def stop(self):
        """End all downloads, so Kodi doesn't have to wait for them when it stops."""
        self.stopped = True
        for connection, download in list(self.requests):
            _hang_up(connection)  # even if YouTube can't be interrupted right now, Kodi gets its answer
            download.abort()

    def close(self):
        self.stop()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


# ---------------------------------------------------------------- refresh rate

class RefreshRate:
    """Keeps Kodi from switching the screen to the trailer's frame rate, which turns the screen black for a moment.

    The setting is only changed while a trailer starts, and is remembered on disk until it is back, so it is also
    restored after a crash.
    """

    def __init__(self):
        self.held = False

    def hold(self):
        if self.held:
            return
        value = (rpc('Settings.GetSettingValue', setting=_REFRESH_SETTING) or {}).get('value')
        if not value:
            return
        with open(_REFRESH_FILE, 'w', encoding='utf-8') as file:
            json.dump(value, file)
        self.held = True
        rpc('Settings.SetSettingValue', setting=_REFRESH_SETTING, value=0)

    def release(self):
        if not self.held and not os.path.exists(_REFRESH_FILE):
            return
        try:
            with open(_REFRESH_FILE, encoding='utf-8') as file:
                value = json.load(file)
            if rpc('Settings.SetSettingValue', setting=_REFRESH_SETTING, value=value):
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
    path, folder, mal_id, trailer, show, name = control.info_labels(*(
        f'Container({control_id}).ListItem.{label}'
        for label in ('FileNameAndPath', 'FolderPath', 'Property(mal_id)', 'Trailer', 'TVShowTitle', 'Label')))
    if not (path or folder).startswith(PLUGIN_URL):
        # A widget that is reloading is empty for a moment
        return {'control': control_id} if xbmc.getCondVisibility(f'Container({control_id}).IsUpdating') else {}
    if not mal_id and not youtube_id(trailer):
        return {}
    return {
        # The same title in another row or after a reload is still the same trailer
        'key': f'{xbmcgui.getCurrentWindowId()}/{mal_id or youtube_id(trailer)}',
        'mal_id': mal_id,
        'trailer': trailer,
        'title': show or name,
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
        self.cancelled = False    # to be stopped
        self.asked_to_stop = 0
        self.failures = 0
        self.break_until = 0

    def step(self):
        now = time.monotonic()
        if self.url:
            self._watch(now)
            return
        if xbmc.getGlobalIdleTime() > MAX_IDLE:
            return
        item = selected()
        if item is None:
            self.item = self.done = None
            return
        self._select(item, now)
        if not self.item or self.done == self.item['key'] or now < self.break_until:
            return
        if self.player.isPlaying():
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
        item.setMimeType(MIME)
        item.setContentLookup(False)
        # Kodi notes what was played in its library; this way that is one entry and not one for every trailer
        item.setProperty('original_listitem_url', f'{PLUGIN_URL}trailer_preview')
        item.setProperty('inputstream', 'inputstream.adaptive')
        if control.kodi_version < 21:
            item.setProperty('inputstream.adaptive.manifest_type', 'hls')
        self.refresh.hold()
        self.url, self.started, self.shown, self.cancelled = url, now, False, False
        self.first_picture = self.asked_to_stop = 0
        log(f"{self.item['title']} ({stream['id']})")
        self.player.play(url, item, True)

    def _mine(self):
        """None: nothing is playing, True: the trailer, False: something else."""
        try:
            return self.player.getPlayingFile() == self.url if self.player.isPlaying() else None
        except RuntimeError:
            return None

    def _stop(self, now):
        """Ask Kodi to stop the trailer, again after a second if it is still playing.

        Not with Player.stop(): that keeps this addon's other threads waiting until Kodi has stopped. Kodi asks our
        server once more while it stops, so both would wait for each other until that request times out. And not with
        a built-in function, dialogs swallow those.
        """
        self.server.stop()
        if now - self.asked_to_stop > 1:
            self.asked_to_stop = now
            rpc('Player.Stop', playerid=1)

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
            if self.shown or self.asked_to_stop or (self.cancelled and now - self.started > START_TIMEOUT):
                self._finish()  # over, stopped, or never got that far
            elif now - self.started > START_TIMEOUT:
                self._failed()
            return
        if not self.shown and xbmc.getCondVisibility('Player.HasVideo') and xbmc.getInfoLabel('Player.Process(VideoFPS)') not in ('', '0', '0.000'):
            self.first_picture = self.first_picture or now
            # Kodi's busy dialog can stay a little longer than that. After two seconds it belongs to something else.
            if not xbmc.getCondVisibility(_BUSY) or now - self.first_picture > 2:
                self.shown = True
                self.failures = 0
        if self.shown and now - self.first_picture > 1:
            self.refresh.release()
        if self.cancelled:
            self._stop(now)
        elif self.server.stopped or (not self.shown and now - self.started > START_TIMEOUT):
            log(f'{self.url} got stuck', 'warning')
            self._count_failure()
            self.cancelled = True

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
        if not self.shown and xbmc.getCondVisibility(_BUSY):
            return False  # shown by Kodi while the trailer starts
        key = self.item['key']
        item = selected()
        if item is None:
            self.item = None
            return True
        return not self._select(item, now) or self.item['key'] != key

    def _failed(self):
        log(f'{self.url} did not start', 'warning')
        self._count_failure()
        self._finish()

    def _count_failure(self):
        if self.key:
            self.lookup.failed(*self.key)
        self.failures += 1
        if self.failures >= MAX_FAILURES:
            self.failures = 0
            self.break_until = time.monotonic() + BREAK
            log(f'{MAX_FAILURES} failures in a row, pausing for {BREAK // 60} minutes', 'warning')

    def _finish(self):
        self.url = None
        self.server.stop()
        self.refresh.release()

    def close(self):
        if self.url and self._mine():
            self._stop(time.monotonic())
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
