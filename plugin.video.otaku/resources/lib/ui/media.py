"""media.py - What the video of a film is like
==============================================
The page of a film has a few words about its video, for a skin to show as badges (film.badge.*, about.py): how sharp the picture
is, how it keeps its colours, how it sounds. Which release it will be nobody knows before one was picked: it is what the player
has found in the one that was played last.
"""

import pickle

from resources.lib.ui import control, database, store

_FILE, _MOST = 'films.json', 300
_PLAYER = 1  # Kodi's number for the video player

_SHARP = (('SD', 960, 576), ('HD', 1920, 1440), ('UHD', 4096, 3072), ('8K', 8192, 6144))  # up to so many pixels, the way Kodi counts
_COLOURS = {'dolbyvision': 'Dolby Vision', 'hdr10plus': 'HDR10plus', 'hdr10': 'HDR', 'hlg': 'HLG'}  # no +: it would end the word in a skin's condition
_SOUNDS = (  # what Kodi calls a codec begins like this. The better ones come first
    ('dtshd_ma_x', 'DTS:X'), ('truehd_atmos', 'Atmos'), ('eac3_ddp_atmos', 'Atmos'), ('truehd', 'TrueHD'), ('dtshd_ma', 'DTS-HD MA'),
    ('flac', 'FLAC'), ('pcm', 'PCM'), ('alac', 'ALAC'), ('dtshd', 'DTS-HD'), ('eac3', 'Dolby Digital+'), ('dts', 'DTS'), ('dca', 'DTS'),
    ('ac3', 'Dolby Digital'), ('opus', 'Opus'), ('aac', 'AAC'), ('he_aac', 'AAC'), ('vorbis', 'Vorbis'), ('mp3', 'MP3'))
_CHANNELS = {3: '2.1', 5: '5.0', 6: '5.1', 7: '6.1', 8: '7.1'}  # any other number: so many without a subwoofer


def is_film(mal_id):
    """To this add-on every title with a single episode is one."""
    if show := database.get_show(mal_id):
        return pickle.loads(show['kodi_meta']).get('episodes') == 1
    row = database.get_mappings(mal_id, 'mal_id', fallback=False)
    return row.get('global_media_type') == 'movie' or row.get('anime_media_episodes') == '1 - 1' and row.get('anime_media_type') != 'TV'


def _described(videos, sounds, colour):
    """The best of several sounds counts: more channels, then the better codec. Mono and stereo are equal there"""
    picture = next(iter(videos), {})
    wide, high = picture.get('width') or 0, picture.get('height') or 0

    def place(sound):
        codec = (sound.get('codec') or '').lower()
        return next((n for n, (begins, _) in enumerate(_SOUNDS) if codec.startswith(begins)), len(_SOUNDS))
    best = max(sounds, key=lambda sound: (max(2, sound.get('channels') or 0), -place(sound)), default={})
    name = _SOUNDS[place(best)][1] if best and place(best) < len(_SOUNDS) else ''
    channels = best.get('channels') or 0
    return {'picture': next((name for name, across, down in _SHARP if 0 < wide <= across and 0 < high <= down), ''),
            'colour': _COLOURS.get(colour.lower(), ''),
            'sound': f"{name} {_CHANNELS.get(channels, f'{channels}.0')}" if name and channels else name}


def note(mal_id):
    """This title is playing. If it is a film, its page can say from now on what the video is like."""
    if not is_film(mal_id):
        return
    answer = control.jsonrpc({'jsonrpc': '2.0', 'id': 1, 'method': 'Player.GetProperties', 'params': {'playerid': _PLAYER, 'properties': ['videostreams', 'audiostreams']}})
    found, colour = answer.get('result') or {}, control.info_labels('VideoPlayer.HdrType')[0]
    said = _described(found.get('videostreams') or [], found.get('audiostreams') or [], colour)
    films, key = store.load(_FILE, {}), str(mal_id)
    if not said['picture'] or films.get(key) == said:
        return
    films.pop(key, None)  # the newest goes last, the oldest is dropped first
    store.save(_FILE, dict([*films.items(), (key, said)][-_MOST:]))


def badges(mal_id):
    """{'picture': 'HD', 'colour': '', 'sound': 'FLAC 2.0'}, empty as long as it was not played."""
    said = store.load(_FILE, {}).get(str(mal_id))
    return said if isinstance(said, dict) else {}
