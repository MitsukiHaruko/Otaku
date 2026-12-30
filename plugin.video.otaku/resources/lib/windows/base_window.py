import pickle
import random
import xbmcgui

from resources.lib.ui import artwork_sources, control, database

# Session-based cache for artwork selections to avoid repeated random.choice() calls
_artwork_cache = {}

# Playback overlays (skip intro, playing next) that are open right now
playback_windows = set()


def close_playback_windows():
    """Close only Otaku's own playback overlays, so other add-ons' dialogs (e.g. Trakt's rating prompt) stay open."""
    for window in list(playback_windows):
        window.closed = True
        window.actioned = True  # playback is over, so skip the overlay's default action (e.g. pause)
        xbmcgui.WindowXMLDialog.close(window)
    playback_windows.clear()


class BaseWindow(xbmcgui.WindowXMLDialog):
    """The base of most windows. Each window's file (resources/skins/Default/1080i) needs a closing animation: Kodi
    paints only what moves or changes, and a script's window that closes without one is often deleted before Kodi has
    noticed. Over a menu where nothing else moves its picture then stays on the screen."""

    def __init__(self, xml_file, location, actionArgs=None):
        super().__init__(xml_file, location)

        if not self.keeps_busy_dialog(actionArgs):
            control.closeBusyDialog()

        # Early exit for skip_intro to avoid unnecessary processing
        if actionArgs is None or actionArgs.get('item_type') == 'skip_intro':
            return

        # Cache mal_id for reuse
        self._mal_id = actionArgs.get('mal_id')
        item_type = actionArgs.get('item_type')

        # Initialize item_information
        if self._mal_id:
            show_data = database.get_show(self._mal_id)
            if show_data:
                self.item_information = pickle.loads(show_data['kodi_meta'])
                show_meta = database.get_show_meta(self._mal_id)
                if show_meta:
                    self.item_information.update(pickle.loads(show_meta.get('art')))
            else:
                self.item_information = {}
        elif item_type == 'playing_next':
            self.item_information = actionArgs
        else:
            self.item_information = {}

        # Set properties efficiently
        self._set_window_properties()

    @staticmethod
    def keeps_busy_dialog(actionArgs):
        """True for a window that shows nothing, so Kodi's busy spinner should stay up while it works."""
        return False

    def _banner_behind(self):
        """The banner of the page the window opens over, if that is about the same title: the background stays as it is
        then, instead of changing to another banner of the title and back again. A skin whose page shows another one than
        the list's entry has says which: property otaku.banner.<MAL id> of the home window."""
        if not self._mal_id:
            return ''
        shown = control.getGlobalProp(f'otaku.banner.{self._mal_id}')
        if not shown:
            selected, banner = control.info_labels('ListItem.UniqueID(mal_id)', 'ListItem.Art(fanart)')
            shown = banner if selected == str(self._mal_id) else ''
        return shown

    def _set_window_properties(self):
        """Set window properties in a single method to reduce overhead"""
        # Handle thumb with caching
        thumb = self.item_information.get('thumb')
        if thumb:
            if isinstance(thumb, list):
                cache_key = f"thumb_{self._mal_id}"
                if cache_key in _artwork_cache:
                    thumb = _artwork_cache[cache_key]
                else:
                    thumb = random.choice(thumb)
                    _artwork_cache[cache_key] = thumb
            self.setProperty('item.art.thumb', thumb)

        # Handle fanart with new artwork.fanart setting and caching
        artwork_fanart_enabled = control.getBool('artwork.fanart')
        fanart = self.item_information.get('fanart')
        if not fanart or not artwork_fanart_enabled:
            fanart = control.OTAKU_FANART
        elif behind := self._banner_behind():
            fanart = _artwork_cache[f"fanart_{self._mal_id}"] = behind  # for the next window as well: over this one it can't see the page
        else:
            if isinstance(fanart, list):
                cache_key = f"fanart_{self._mal_id}"
                if cache_key not in _artwork_cache:
                    chosen = artwork_sources.get_selection('fanart', self._mal_id) if self._mal_id else ''
                    _artwork_cache[cache_key] = artwork_sources.pick_selected(chosen, fanart)
                fanart = _artwork_cache[cache_key]
            # If fanart is already a string (pre-selected), use it directly

        # Handle clearlogo with new artwork.clearlogo setting
        artwork_clearlogo_enabled = control.getBool('artwork.clearlogo')
        clearlogo = self.item_information.get('clearlogo', control.OTAKU_LOGO2_PATH)
        if not artwork_clearlogo_enabled:
            clearlogo = control.OTAKU_LOGO2_PATH
        elif isinstance(clearlogo, list):
            # This shouldn't happen with new code, but handle legacy data
            cache_key = f"clearlogo_{self._mal_id}"
            if cache_key in _artwork_cache:
                clearlogo = _artwork_cache[cache_key]
            else:
                clearlogo = random.choice(clearlogo)
                _artwork_cache[cache_key] = clearlogo
        # If clearlogo is already a string (pre-selected), use it directly

        # Set properties in batch
        self.setProperty('item.art.fanart', fanart)
        self.setProperty('item.art.poster', artwork_sources.poster_of(self._mal_id, self.item_information.get('poster')))
        self.setProperty('item.art.clearlogo', clearlogo)
        self.setProperty('item.info.title', self.item_information.get('name'))

        # Movie-specific properties
        if self.item_information.get('format') in ['MOVIE', 'Movie']:
            self.setProperty('item.info.plot', self.item_information.get('plot'))
            self.setProperty('item.info.rating', str(self.item_information.get('rating')))
            self.setProperty('item.info.title', self.item_information.get('title_userPreferred'))

    def getControlList(self, control_id):
        """Get and check the control for the ControlList type.

        :param control_id: Control id to get and check for ControlList
        :type control_id: int
        :return: The checked control
        :rtype: xbmcgui.ControlList
        """
        try:
            ctrl = self.getControl(control_id)
        except RuntimeError as e:
            control.log(f'Control does not exist {control_id}', 'error')
            control.log(str(e), 'error')
            raise
        if not isinstance(ctrl, xbmcgui.ControlList):
            raise AttributeError(f"Control with Id {control_id} should be of type ControlList")
        return ctrl

    def close(self):
        """Override close to ensure cleanup"""
        # Clear references to prevent memory leaks
        self.item_information = None
        super().close()
