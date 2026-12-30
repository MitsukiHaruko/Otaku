"""needed_addons.py - Offers to install the add-on a setting needs
==============================================================
Trailers behind widgets play through the YouTube add-on; cycling banners and the airing details on widgets are
shown by skins through TMDb Helper. When one of those settings is turned on while its add-on is missing, Otaku
asks right away with an Install button (service.Monitor.onSettingsChanged); in the settings an "Install ..." button
shows under the setting for as long as the add-on is missing (settings.xml, System.HasAddon).
"""

import xbmc

from resources.lib.ui import control

YOUTUBE = ('plugin.video.youtube', 'YouTube')
TMDB_HELPER = ('plugin.video.themoviedb.helper', 'TMDb Helper')

# setting: (add-on id, add-on name, what it is needed for)
NEEDS = {
    'trailer.preview': YOUTUBE + ('Trailers behind widgets play through the YouTube add-on.',),
    'banner.cycle': TMDB_HELPER + ('Skins cycle the banners through TMDb Helper.',),
    'widget.airing.info': TMDB_HELPER + ('Skins show the airing details through TMDb Helper.',),
}


def installed(addon_id):
    return xbmc.getCondVisibility(f'System.HasAddon({addon_id})')


def snapshot():
    """The current on/off state of the settings that need an add-on."""
    return {setting: control.getBool(setting) for setting in NEEDS}


def turned_on(before, after):
    """Settings switched on between two snapshots whose add-on is missing (one per add-on)."""
    found = {}
    for s in NEEDS:
        if after.get(s) and not before.get(s) and not installed(NEEDS[s][0]):
            found.setdefault(NEEDS[s][0], s)
    return list(found.values())


def offer(setting):
    """Asks to install the add-on the setting needs (yes: Kodi installs it from its repository)."""
    addon_id, name, why = NEEDS[setting]
    if installed(addon_id):
        return True
    if not control.yesno_dialog(control.ADDON_NAME, f'{why}\n\n{name} is not installed. Install it now?',
                                nolabel='Not now', yeslabel='Install'):
        return False
    return install(addon_id, name)


def install(addon_id, name):
    # Kodi asks to confirm and installs modally; the builtin returns when it is done, declined or not found
    xbmc.executebuiltin(f'InstallAddon({addon_id})', True)
    monitor = xbmc.Monitor()
    for _ in range(10):
        if installed(addon_id) or monitor.waitForAbort(0.5):
            break
    if installed(addon_id):
        control.notify(control.ADDON_NAME, f'{name} installed')
        return True
    control.ok_dialog(control.ADDON_NAME, f'{name} is not installed.\n\nIt comes from Kodi\'s add-on repository: '
                      f'Add-ons > Install from repository. If it is not listed there, add its own repository first.')
    return False
