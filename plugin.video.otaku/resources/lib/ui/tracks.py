"""tracks.py - The sound and the subtitles an episode starts with
================================================================
The settings say which ones to take. Whoever chooses others in the player (another language, the signs only,
no subtitles at all) gets the same in the next episodes of that show, its other seasons included, until they
change it again. The choice is described, not numbered: another release has its streams in another order.

Kodi reads the stream again from the last keyframe when it is told to change the sound, and there is a gap to
hear. So it is only told if it plays something else already, and as soon as the streams are there.

For a skin's player menu: while an episode of a show plays, the property otaku.tracks of the home window is "kept"
or "free", and otaku.tracks.do = "toggle" keeps what plays now, or forgets it for the next episodes.
"""

import re
import threading
import xbmc

from resources.lib.ui import control, database, store

_FILE = 'tracks.json'
_MAX_SHOWS = 300
_PLAYER = 1  # Kodi's number for the video player
_LEAVE = -1  # this part stays as Kodi has it
_STATE, _DO = 'otaku.tracks', 'otaku.tracks.do'

_SOUNDS = ['jpn', 'eng']  # setting general.audio
_LANGUAGES = ['none', 'eng', 'jpn', 'spa', 'fre', 'ger', 'ita', 'dut', 'rus', 'por', 'kor', 'chi', 'ara', 'hin', 'tur',
              'pol', 'swe', 'nor', 'dan', 'fin']  # setting general.subtitles
_TYPES = ['isdefault', 'isforced', 'isimpaired']  # setting subtitles.types
_KEYWORDS = {1: ('dialogue',), 2: ('signs', 'songs')}  # setting subtitles.keywords; 3 is the user's own word

# What a stream is there for, as far as its name tells
_COMMENTARY = re.compile(r'comment|kommentar|comentario|commentaire|オーディオコメンタリ|コメンタリ', re.I)
_FULL = re.compile(r'\b(?:full|dialog(?:ue)?s?|complete)\b', re.I)
_SIGNS = re.compile(r'\b(?:signs?|songs?|forced|titles?|karaoke|lyrics)\b|s\s?&\s?s', re.I)
_FOR_THE_DEAF = re.compile(r'\b(?:sdh|cc|hearing|closed captions?)\b', re.I)
_DESCRIBED = re.compile(r'descri(?:bed|ptive|ption)|\bdvs\b', re.I)


def lang3(code):
    """Kodi reports track languages as 'jpn' or, in newer versions, 'ja' / 'ja-JP': compare
    them as ISO 639-2 ('jpn') so the preferred audio and subtitle settings keep matching."""
    code = (code or '').strip()
    for c in (code, code.split('-')[0].split('_')[0]):
        try:
            got = xbmc.convertLanguage(c, xbmc.ISO_639_2)
        except Exception:
            got = ''
        if got:
            return got
    return code


# ── What a stream is, and which one of another release comes closest ──────────────────────────────

def _role(stream, sound):
    name = stream.get('name') or ''
    if _COMMENTARY.search(name):
        return 'commentary'
    if sound:
        return 'described' if stream.get('isimpaired') or _DESCRIBED.search(name) else 'main'
    if _FULL.search(name):
        return 'full'
    if stream.get('isforced') or _SIGNS.search(name):
        return 'signs'
    return 'deaf' if stream.get('isimpaired') or _FOR_THE_DEAF.search(name) else 'full'


def _heard(sounds, sound):
    """The language of the sound with this number"""
    return next((lang3(s.get('language')) for s in sounds if s['index'] == sound), '')


def described(streams, index, sound):
    """What is kept of a stream, or None if there is none with this number"""
    stream = next((s for s in streams if s['index'] == index), None)
    if stream is None:
        return None
    language = lang3(stream.get('language'))
    same = [s['index'] for s in streams if lang3(s.get('language')) == language]
    kept = {'language': language, 'name': (stream.get('name') or '').strip(), 'role': _role(stream, sound), 'nth': same.index(index)}
    if sound:
        kept.update(codec=stream.get('codec') or '', channels=stream.get('channels') or 0)
    return kept


def closest(kept, streams, sound):
    """The number of the stream that is most like the one kept and what it is there for; twice None if none has its language"""
    def words(text):
        return set(re.findall(r'[^\W_]+', text.lower()))

    best, most, nth = None, -1, -1
    for stream in streams:
        if lang3(stream.get('language')) != kept.get('language'):
            continue
        nth += 1
        old, new = words(kept.get('name') or ''), words(stream.get('name') or '')
        points = 16 * (_role(stream, sound) == kept.get('role')) + 8 * len(old & new) / (len(old | new) or 1) + 2 * (nth == kept.get('nth'))
        if sound:
            points += (stream.get('codec') == kept.get('codec')) + (stream.get('channels') == kept.get('channels'))
        if points > most:
            best, most = stream, points
    return (best['index'], _role(best, sound)) if best else (None, None)


# ── The memory ─────────────────────────────────────────────────────────────────────────────────────

def _show(mal_id):
    """Its key, and whether it is a film. The seasons of a show are entries of their own on MyAnimeList, but one show on TMDB"""
    ids = database.get_mappings(mal_id, 'mal_id', fallback=False)
    film = ids.get('anime_media_type') == 'MOVIE'
    return f'tv{ids["themoviedb_id"]}' if ids.get('themoviedb_id') and not film else str(mal_id), film


def recall(show):
    kept = store.load(_FILE, {}).get(show)
    return kept if isinstance(kept, dict) else {}


def remember(show, choice):
    shows = store.load(_FILE, {})
    if shows.get(show, {}) == choice:
        return
    shows.pop(show, None)  # the newest goes last, the oldest is dropped first
    if choice:
        shows[show] = choice
    store.save(_FILE, dict(list(shows.items())[-_MAX_SHOWS:]))
    control.log(f'Tracks: {show}: {choice or "as in the settings again"}')


def forget(mal_id):
    remember(_show(mal_id)[0], {})


def clear():
    store.remove(_FILE)


# ── An episode ─────────────────────────────────────────────────────────────────────────────────────

class Tracks:
    def __init__(self, mal_id, by_settings=True):
        """Everything is read before the video starts: when it does, only Kodi has to be asked.
        *by_settings*: False for streams whose sound and subtitles are left as they are, unless one was chosen."""
        self.by_settings, self.show, self.film, self.choice = False, '', False, {}
        self.wanted = None  # the sound and the subtitles this episode was started with
        self.just_now = False  # the user doesn't want anything kept: what they change is for this episode only
        self.player = xbmc.Player()
        self._over, self._watching = threading.Event(), False
        try:
            self._prepare(mal_id, by_settings)
        except Exception as error:  # an episode never fails for its subtitles
            control.log(f'Tracks: {type(error).__name__}: {error}', 'warning')

    def _prepare(self, mal_id, by_settings):
        self.sound = _SOUNDS[control.getInt('general.audio')]
        self.language = _LANGUAGES[control.getInt('general.subtitles')]
        self.type = _TYPES[control.getInt('subtitles.types')] if control.getBool('general.subtitles.type') else ''
        self.words = ()
        if control.getBool('general.subtitles.keyword'):
            own = control.getSetting('subtitles.customkeyword').strip().lower()
            self.words = _KEYWORDS.get(control.getInt('subtitles.keywords'), (own,) if own else ())
        self.with_dub = control.getBool('general.dubsubtitles')
        self.by_settings = by_settings and not control.getBool('general.kodi_language')
        if control.getBool('tracks.remember'):
            self.show, self.film = _show(mal_id)
            self.choice = recall(self.show)

    # What there is, and what plays

    @staticmethod
    def _read():
        """The streams, the number of the sound and that of the subtitles that are shown (None: none), or None if nothing plays"""
        answer = control.jsonrpc({'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GetProperties', 'params': {
            'playerid': _PLAYER, 'properties': ['audiostreams', 'subtitles', 'currentaudiostream', 'currentsubtitle', 'subtitleenabled']}})
        found = answer.get('result')
        if not found or not (found.get('audiostreams') or found.get('subtitles')):
            return None
        sounds, subtitles = found.get('audiostreams') or [], found.get('subtitles') or []
        shown = (found.get('currentsubtitle') or {}).get('index') if found.get('subtitleenabled') and subtitles else None
        return sounds, subtitles, (found.get('currentaudiostream') or {}).get('index'), shown

    @staticmethod
    def _undecided(now):
        """There are sounds, but Kodi doesn't say which one plays: in the first moments, and while it changes to another one"""
        return bool(now and now[0] and now[2] is None)

    # What the settings ask for

    def _sound_by_settings(self, sounds):
        own = [s for s in sounds if lang3(s.get('language')) == self.sound]
        first = next((s for s in own if _role(s, True) == 'main'), None) or next(iter(own), None)
        first = first or next((s for s in sounds if s.get('isdefault')), None) or next(iter(sounds), None)
        return first and first['index']

    def _subtitles_by_settings(self, subtitles, sounds, sound):
        if self.language == 'none' or not subtitles:
            return None
        heard = _heard(sounds, sound)
        if heard == 'eng' and not self.with_dub:
            return None
        own = [s for s in subtitles if lang3(s.get('language')) == self.language]
        if heard != 'eng' and self.type != 'isforced' and 'signs' not in self.words:
            # Releases with a dub often mark its signs and songs as the ones to take: too little for the original sound
            own = [s for s in own if _role(s, False) in ('full', 'deaf')] or own
        for sub in own:
            if self.type and sub.get(self.type) or any(word in (sub.get('name') or '').lower() for word in self.words):
                return sub['index']
        first = next(iter(own), None) or next((s for s in subtitles if s.get('isdefault')), None) or subtitles[0]
        return first['index']

    # What this episode gets

    def _choose(self, sounds, subtitles, sound, _shown):
        want, kept = _LEAVE, self.choice.get('sound')
        found = closest(kept, sounds, True)[0] if kept else None
        if found is not None:
            want = sound = found
        elif self.by_settings and sounds:
            want = sound = self._sound_by_settings(sounds)

        kept = self.choice.get('subtitles', {}).get(_heard(sounds, sound))
        if kept == 'none':
            return want, None
        found, role = closest(kept, subtitles, False) if kept else (None, None)
        if found is not None:
            # Only the signs were wanted, and this release has none on their own: none then, not everything
            too_much = kept.get('role') == 'signs' and role != 'signs'
            return want, None if too_much else found
        return want, self._subtitles_by_settings(subtitles, sounds, sound) if want != _LEAVE else _LEAVE

    def _set(self, sound, shown):
        """Tells Kodi what isn't as wanted; False if everything is"""
        change = [now not in (want, _LEAVE) and want != _LEAVE for want, now in zip(self.wanted, (sound, shown))]
        if change[0]:
            self.player.setAudioStream(self.wanted[0])
        if change[1]:
            if self.wanted[1] is None:
                self.player.showSubtitles(False)
            else:
                self.player.setSubtitleStream(self.wanted[1])
                self.player.showSubtitles(True)
        return any(change)

    def begin(self):
        """Call it as soon as the video plays. True once the streams were there"""
        try:
            now = self._read()
            for _ in range(8):
                if not self._undecided(now):
                    break
                xbmc.sleep(40)
                now = self._read()
            if now:
                self.wanted = self._choose(*now)
                self._set(*now[2:])
            if self.show and not self.film:  # at once: a skin that remembers this for other sources leaves the episode to Otaku
                control.setGlobalProp(_STATE, 'kept' if self._kept(now) else 'free')
        except Exception as error:
            control.log(f'Tracks: {type(error).__name__}: {error}', 'warning')
        return self.wanted is not None

    # What the user makes of it

    def watch(self):
        """While the episode plays, what is changed in the player is kept for the show"""
        self._watching = True
        threading.Thread(target=self._watch, daemon=True).start()

    def stop(self):
        self._over.set()
        if not self._watching:  # it didn't come to that
            control.clearGlobalProp(_STATE)

    def _watch(self):
        try:
            file = self.player.getPlayingFile()
            known = self._settle()
            while known and self.show and not self._over.wait(1):
                if self.player.getPlayingFile() != file:
                    break
                now = self._read()
                if self._undecided(now):
                    continue
                if now and now[2:] != known:
                    if not self.just_now:
                        self._changed(known, now)
                    known = now[2:]
                if not self.film:
                    self._show_state(now)
        except RuntimeError:
            pass  # playback stopped
        except Exception as error:
            control.log(f'Tracks: {type(error).__name__}: {error}', 'warning')
        finally:
            control.clearGlobalProp(_STATE)

    def _kept(self, now):
        """Something is kept for this show that counts for what plays now"""
        return bool(self.choice.get('sound') or now and _heard(now[0], now[2]) in self.choice.get('subtitles', {}))

    def _show_state(self, now):
        if control.getGlobalProp(_DO):
            control.clearGlobalProp(_DO)
            if now:
                self.just_now = self._kept(now)
                self.choice = {} if self.just_now else self._all_of(*now)
                remember(self.show, self.choice)
        state = 'kept' if self._kept(now) else 'free'
        if control.getGlobalProp(_STATE) != state:
            control.setGlobalProp(_STATE, state)

    def _all_of(self, sounds, subtitles, sound, shown):
        """What plays now, kept because the user says so and not because something was changed"""
        read = {**self.choice.get('subtitles', {}), _heard(sounds, sound): described(subtitles, shown, False) or 'none'}
        return {'sound': described(sounds, sound, True), 'subtitles': read}

    def _settle(self):
        """Kodi carries out a change a little later, and after a change of the sound it chooses other forced subtitles itself: look
        whether all is as wanted, and say it once more if not. Returns what plays then: up to here it wasn't the user's doing"""
        now = None
        for n in range(4):
            if self._over.wait(1.5):
                return None
            now = self._read()
            if not now:
                continue
            if self.wanted is None:  # the streams came late
                self.begin()
            elif not self._set(*now[2:]) and (n or _LEAVE not in self.wanted):
                break
        return now and now[2:]

    def _changed(self, known, now):
        """Kept is only what the settings would do otherwise; the subtitles belong to the language they are read with"""
        sounds, subtitles, sound, shown = now
        choice, read = dict(self.choice), dict(self.choice.get('subtitles', {}))
        if sound != known[0]:
            choice['sound'] = described(sounds, sound, True)
            if self.by_settings and sound == self._sound_by_settings(sounds):
                del choice['sound']
        heard = _heard(sounds, sound)
        read[heard] = described(subtitles, shown, False) or 'none'
        if self.by_settings and shown == self._subtitles_by_settings(subtitles, sounds, sound):
            del read[heard]
        choice['subtitles'] = read
        self.choice = {part: kept for part, kept in choice.items() if kept}
        remember(self.show, self.choice)
