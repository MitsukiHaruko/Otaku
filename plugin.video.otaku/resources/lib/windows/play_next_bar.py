"""play_next_bar.py - The "Play Next" bar at the top of the screen near the end of an episode
==========================================================================================
Looks and works like JellyCon's (plugin.video.jellycon, playnext.py / PlayNextDialog.xml): the show on the
left, the next episode in the middle, "Play Next" and "Close" on the right. Play Next starts the next
episode at once; its stream link is usually fetched already (ready_link). Close only hides the bar: the
episode plays to its end and the next one follows as usual. The bar goes away when the episode ends.
"""

import xbmc

from resources.lib.windows.base_window import BaseWindow, playback_windows

PLAY_NEXT = 3013
CLOSE = 3014


def episode_label(number, title):
    """Middle text, as JellyCon writes it: Episode 04 - (Other People's Homes)."""
    try:
        number = '%02d' % int(number)
    except (TypeError, ValueError):
        number = str(number or '')
    return 'Episode %s - (%s)' % (number, title or 'n/a')


class PlayNextBar(BaseWindow):
    def __init__(self, xml_file, xml_location, actionArgs=None):
        super().__init__(xml_file, xml_location, actionArgs=actionArgs)
        self.player = xbmc.Player()
        self.playing_file = self.player.getPlayingFile()
        self.show_title = actionArgs.get('show_title') or ''
        self.episode_text = episode_label(actionArgs.get('episode'), actionArgs.get('episode_title'))
        self.closed = False

    def onInit(self):
        self.getControl(3011).setLabel(self.show_title)
        self.getControl(3012).setLabel(self.episode_text)
        self.setFocusId(PLAY_NEXT)
        try:
            while not self.closed and self.player.isPlaying() and self.player.getPlayingFile() == self.playing_file:
                xbmc.sleep(500)
        except RuntimeError:
            pass  # playback stopped
        self.close()

    def doModal(self):
        playback_windows.add(self)
        try:
            super().doModal()
        finally:
            playback_windows.discard(self)

    def close(self):
        self.closed = True
        super().close()

    def onClick(self, control_id):
        if control_id == PLAY_NEXT:
            self.close()
            # The next playlist item starts now; with a ready link it plays within about a second
            self.player.playnext()
        elif control_id == CLOSE:
            self.close()

    def onAction(self, action):
        if action.getId() in (10, 92):  # ACTION_PREVIOUS_MENU, ACTION_NAV_BACK
            self.close()
