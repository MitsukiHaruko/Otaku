"""play_next_bar.py - The "Play Next" bar shown over the menu once an episode has ended
====================================================================================
Looks and works like JellyCon's (plugin.video.jellycon: PlayNextDialog.xml, dialogs.PlayNextDialog and
play_utils.prompt_for_stop_actions): when playback stops after the episode was watched (at its end, or
stopped by the user after the watched percentage), Kodi goes back to the menu and this bar appears at the
top with the show on the left, the next episode in the middle and "Play Next" and "Close" on the right.
Play Next starts the next episode, usually at once because its stream link was fetched while the episode
before played (ready_link). Close only closes the bar.
"""

import threading

import xbmc
import xbmcgui

from resources.lib.windows.base_window import BaseWindow

PLAY_NEXT = 3013
CLOSE = 3014
_SPINNER = 'Window.IsActive(busydialog) | Window.IsActive(busydialognocancel)'
OPEN_PROPERTY = 'otaku.playnextbar.open'  # set while the bar is open: the episode list behind leaves the focus alone


def episode_label(number, title):
    """Middle text, as JellyCon writes it: Episode 04 - (Other People's Homes)."""
    try:
        number = '%02d' % int(number)
    except (TypeError, ValueError):
        number = str(number or '')
    return 'Episode %s - (%s)' % (number, title or 'n/a')


class PlayNextBar(BaseWindow):
    def __init__(self, xml_file, xml_location, actionArgs=None):
        # Not BaseWindow.__init__: it closes Kodi's loading spinner, asking getCondVisibility while Kodi lists the
        # menu behind the bar (see Player._offer_next_episode)
        xbmcgui.WindowXMLDialog.__init__(self, xml_file, xml_location)
        self.show_title = actionArgs.get('show_title') or ''
        self.episode_text = episode_label(actionArgs.get('episode'), actionArgs.get('episode_title'))
        self.play_called = False
        self.open = False

    def onInit(self):
        self.getControl(3011).setLabel(self.show_title)
        self.getControl(3012).setLabel(self.episode_text)
        self.setFocusId(PLAY_NEXT)
        self.open = True
        xbmcgui.Window(10000).setProperty(OPEN_PROPERTY, 'true')
        xbmc.log('Play Next bar: shown', xbmc.LOGINFO)
        threading.Thread(target=self._keep_focus, daemon=True).start()

    def _keep_focus(self):
        """The menu behind the bar reloads right after an episode (watched marks, widgets); when Kodi's loading
        spinner closes, the focus doesn't come back to the bar. Put it back on the button it was on, fast
        enough not to be seen (a check is one info label)."""
        monitor = xbmc.Monitor()
        last = PLAY_NEXT
        while self.open and not monitor.waitForAbort(0.05):
            # getFocusId() and Control.HasFocus keep naming the button after the focus went; this is empty then
            focused = xbmc.getInfoLabel('System.CurrentControlId')
            if focused in (str(PLAY_NEXT), str(CLOSE)):
                last = int(focused)
            elif self.open and not xbmc.getCondVisibility(_SPINNER):
                try:
                    self.setFocusId(last)
                except RuntimeError:
                    pass

    def close(self):
        self.open = False
        xbmcgui.Window(10000).clearProperty(OPEN_PROPERTY)
        super().close()

    def onClick(self, control_id):
        if control_id == PLAY_NEXT:
            self.play_called = True
            self.close()
        elif control_id == CLOSE:
            self.close()

    def onAction(self, action):
        if action.getId() in (10, 92):  # ACTION_PREVIOUS_MENU, ACTION_NAV_BACK
            self.close()
