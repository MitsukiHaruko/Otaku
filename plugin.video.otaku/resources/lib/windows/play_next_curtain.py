"""play_next_curtain.py - Covers the change from an ended episode back to the menu (Play Next bar mode)
=====================================================================================================
After an episode Kodi closes the video, shows the menu window and only then fills its list; skins also fade
their background art back in once no video plays. On a slow box that shows as a blank screen and a background
that comes and goes for about half a second. The curtain fades in with the show's art just before the end and
fades out once the menu is ready (play_next_curtain.xml decides that, so nothing in Python runs while Kodi
switches windows); the Play Next bar sits on top of it.
"""

import threading
import time

import xbmc
import xbmcgui

PROPERTY = 'otaku.curtain'  # set while the curtain may show; play_next_curtain.xml hides it once the menu is ready
ART = 'otaku.curtain.art'
LEAD = 0.7  # seconds before the end of the episode the curtain starts to fade in
_CLOSE_AFTER_END = 3  # it hid itself long before (menu ready + 0.8 s fade); closed for good then
_GIVE_UP = 2.5  # no end that soon after it showed (paused, seeked back): the video is shown again


class Curtain(xbmcgui.WindowXMLDialog):
    def onAction(self, action):
        pass  # a moment over the video and the menu: keys are not for it


def show(addon_path, art, ended):
    """Shows the curtain and closes it again in a thread. ended() gives the time Kodi said playback ended (0 until then)."""
    home = xbmcgui.Window(10000)
    home.setProperty(ART, art or '')
    home.setProperty(PROPERTY, 'true')
    curtain = Curtain('play_next_curtain.xml', addon_path)
    curtain.show()
    threading.Thread(target=_close_later, args=(curtain, ended), daemon=True).start()
    return curtain


def _close_later(curtain, ended):
    """Only Python's own clock and Monitor.waitForAbort here: no question to Kodi while it switches windows."""
    monitor = xbmc.Monitor()
    shown = time.time()
    while not monitor.waitForAbort(0.1):
        end = ended()
        if end and time.time() - end > _CLOSE_AFTER_END:
            break
        if not end and time.time() - shown > _GIVE_UP:
            break
    home = xbmcgui.Window(10000)
    home.clearProperty(PROPERTY)
    monitor.waitForAbort(0.9)  # its fade out (delay and time in the XML)
    home.clearProperty(ART)
    curtain.close()
