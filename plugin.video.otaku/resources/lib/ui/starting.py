"""starting.py - From OK on an episode or a movie to its first picture
======================================================================
When it is clear what will play (SeaDex auto select, the next episode's ready link), nobody has to look
at a search or a resolver window: the menu stays as it is, with Kodi's small busy sign, until the video
opens. Back cancels, at any moment before the first picture.

The sign is a dialog of Kodi's (busydialognocancel): every skin draws its own, and it keeps the keys from
the menu, where a second OK would start the episode again. While it is up the home window's property
otaku.starting is set, so a skin can show the start in its own way.
"""

import threading
import time

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.ui import control

PROPERTY = 'otaku.starting'
_SIGN = 'busydialognocancel'
_SIGN_ID = 10160
_KODIS_SIGN = 10138  # busydialog, which Kodi opens itself while it waits for a link or opens a video
_NO_STREAMS_YET = 'Player.HasMedia + !Player.HasVideo + !Player.HasAudio'
_STREAMS = 'Player.HasVideo | Player.HasAudio'
_PLAYS = 'Player.FilenameAndPath'


class Starting:
    """One start, used with `with`. Whatever happens inside, the sign is gone afterwards, and Kodi knows when
    nothing was played. Only show() brings up the sign: a start with windows of its own goes without it."""

    def __init__(self):
        self.canceled = False
        self._opening = False  # Kodi has the link: its player is opening the video
        self._before = ''  # what still played then
        self._lock = threading.Lock()
        self._over = None  # set once this sign isn't wanted any more (None: there is no sign)
        self._opened = ''  # when the sign was opened last

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.hide()
        if not (self._opening or self.canceled):
            self._not_played()

    def show(self):
        """The sign, unless it is up already."""
        if self._over or self.canceled:
            return
        self._over = threading.Event()
        self._open(self._over)
        threading.Thread(target=self._watch, args=(self._over,), daemon=True).start()

    def hide(self):
        """The video is there, there is nothing to play, or a window has a question first."""
        with self._lock:
            over, self._over = self._over, None
            if over:
                over.set()
                self._close()

    @staticmethod
    def _close():
        control.execute(f'Dialog.Close({_SIGN},true)')  # at once: it would fade out over the first picture
        control.execute(f'ClearProperty({PROPERTY},home)')

    def _open(self, over):
        """Puts the sign on top. Kodi does these three in turn, when it gets round to it: once the property has the
        new value, the sign has been opened."""
        with self._lock:
            if not over.is_set():
                self._opened = f'{time.time():.3f}'
                control.execute(f'Dialog.Close({_SIGN},true)')
                control.execute(f'ActivateWindow({_SIGN})')
                control.execute(f'SetProperty({PROPERTY},{self._opened},home)')

    def begin(self):
        """Call it right before the link goes to Kodi. False when the start was canceled: don't play then."""
        self._before = xbmc.getInfoLabel(_PLAYS)
        with self._lock:
            self._opening = not self.canceled
        return self._opening

    def _watch(self, over):
        """Back closes the sign, and that is all there is to notice it by."""
        above = came_back = False
        while not over.wait(0.05 if self._opening else 0.1):
            if control.getGlobalProp(PROPERTY) != self._opened:
                continue  # Kodi hasn't opened it yet
            # The dialog on top is asked for first: keys only reach that one, so this sign can't be closed any more
            # when Kodi's own is above it
            top = xbmcgui.getCurrentWindowDialogId()
            if top == _SIGN_ID:
                # Kodi leaves its own sign up until the video starts. Gone before the streams are there: Back closed it
                if above and xbmc.getCondVisibility(_NO_STREAMS_YET + ' + !Window.IsActive(busydialog)'):
                    return self._cancel()
                if above and not xbmc.getCondVisibility(_NO_STREAMS_YET):
                    return self._wait_for_picture(over)
                continue
            if not xbmc.getCondVisibility(f'Window.IsActive({_SIGN})'):
                # Back, or another add-on: without a key pressed just now it comes back once
                if came_back or xbmc.getGlobalIdleTime() <= 1:
                    return self._cancel()
                came_back = True
            elif top == _KODIS_SIGN:
                # A quick link: the streams are there already when Kodi's sign comes, and the picture is a moment away
                if self._opening and xbmc.getCondVisibility(_STREAMS) and xbmc.getInfoLabel(_PLAYS) != self._before:
                    return self._wait_for_picture(over)
                # Kodi's own sign opened later and lies above this one: Back would only close that
                above = self._opening and xbmc.getCondVisibility(_NO_STREAMS_YET)
            else:
                continue
            self._open(over)

    def _wait_for_picture(self, over):
        """The streams are there. Kodi's sign goes with the first picture, this one would lie over it for a moment:
        it goes now."""
        with self._lock:
            if over.is_set():
                return
            self._close()
        while not over.wait(0.05):
            if xbmc.getCondVisibility('Window.IsActive(busydialog)'):
                continue
            # Full screen opens before Kodi's sign goes. Not open: Back closed the sign, unless this is a video that
            # starts in a window (hide() comes right after it then)
            if not xbmc.getCondVisibility('Window.IsActive(fullscreenvideo)') and not over.wait(0.3):
                self._cancel()
            return

    def _cancel(self):
        """The menu is free again at once; a request still under way ends by itself in the background."""
        with self._lock:
            self.canceled = True
        control.log('Canceled before the video was there', 'info')
        self.hide()
        control.playList.clear()
        if self._opening:
            xbmc.Player().stop()
        else:
            self._not_played()

    @staticmethod
    def _not_played():
        """Tell Kodi that no link will come. For Kodi that is a failure, and at the second one more than 20 seconds
        after the first it says "Playback failed" in a window, even if the user went back both times: close it."""
        if control.HANDLE <= 0:
            return  # started without Kodi waiting for a link
        xbmcplugin.setResolvedUrl(control.HANDLE, False, xbmcgui.ListItem())
        failed = xbmc.getLocalizedString(16026)
        monitor = xbmc.Monitor()
        for _ in range(20):
            if xbmc.getCondVisibility('Window.IsActive(okdialog)') and xbmc.getInfoLabel('Control.GetLabel(1)') == failed:
                return control.execute('Dialog.Close(okdialog,true)')
            if monitor.waitForAbort(0.05):
                return
