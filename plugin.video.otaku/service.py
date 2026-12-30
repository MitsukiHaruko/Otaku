import time
import os
import json
import urllib.request
import shutil
import sqlite3
import threading
import xbmc

from resources.lib.ui import control, client, database_sync, needed_addons, ready_link, trailer_preview


def refresh_apis():
    control.log("### Refreshing API's")
    rd_token = control.getSetting('realdebrid.token')
    dl_token = control.getSetting('debridlink.token')

    kitsu_token = control.getSetting('kitsu.token')
    mal_token = control.getSetting('mal.token')

    # The debrid classes refresh their own token when it's close to expiring
    if rd_token != '':
        from resources.lib.debrid import real_debrid
        real_debrid.RealDebrid()

    if dl_token != '':
        from resources.lib.debrid import debrid_link
        debrid_link.DebridLink()

    if kitsu_token != '':
        kitsu_expiry = control.getInt('kitsu.expiry')
        if time.time() > (kitsu_expiry - 600):
            from resources.lib.WatchlistFlavor import Kitsu
            Kitsu.KitsuWLF().refresh_token()

    if mal_token != '':
        mal_expiry = control.getInt('mal.expiry')
        if time.time() > (mal_expiry - 600):
            from resources.lib.WatchlistFlavor import MyAnimeList
            MyAnimeList.MyAnimeListWLF().refresh_token()


def update_calendars():
    control.log("### Updating Calendars")
    # from resources.lib.endpoints import anilist, mal, simkl
    # simkl.Simkl().update_calendar()
    # anilist.Anilist().update_calendar()
    # mal.Mal().update_calendar()
    control.log("### Calendars updated successfully")


def _is_mappings_db(path):
    try:
        conn = sqlite3.connect(path)
        try:
            return conn.execute('SELECT COUNT(*) FROM anime').fetchone()[0] > 0
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def update_mappings_db():
    """Download the mappings DB and return True if it was replaced.

    The download goes to a temp file and only replaces mappings.db once it is a
    valid database, so a dropped connection or an error page can't break it.
    """
    control.log("### Updating Mappings")
    url = 'https://github.com/Goldenfreddy0703/Otaku-Mappings/raw/refs/heads/main/anime_mappings.db'
    tmp_path = control.mappingDB + '.tmp'
    try:
        response = urllib.request.urlopen(url, timeout=60)
        with open(tmp_path, 'wb') as file:
            file.write(response.read())
        if not _is_mappings_db(tmp_path):
            raise ValueError('download is not a valid mappings database')
        shutil.copyfile(tmp_path, control.mappingDB)
        control.log("### Mappings updated successfully")
        return True
    except Exception as e:
        control.log(f"### Failed to update mappings, keeping the current file: {e}", 'warning')
        return False
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def sync_watchlist(silent=False):
    if control.getBool('watchlist.sync.enabled'):
        control.log('### Updating Completed Sync')
        from resources.lib.WatchlistFlavor import WatchlistFlavor

        flavors = WatchlistFlavor.get_all_update_flavors()
        if flavors:
            synced = WatchlistFlavor.watchlist_sync_all()
            if synced:
                if not silent:
                    synced_names = ', '.join([n.capitalize() for n in synced])
                    notify_string = f'Completed Sync [B]{synced_names}[/B]'
                    return control.notify(control.ADDON_NAME, notify_string)
            else:
                if not silent:
                    control.ok_dialog(control.ADDON_NAME, "No Watchlist Enabled or Not Logged In")
        else:
            if not silent:
                control.ok_dialog(control.ADDON_NAME, "No Watchlist Enabled or Not Logged In")
    else:
        if not silent:
            control.ok_dialog(control.ADDON_NAME, "Watchilst Sync is Disabled")


def retry_pending_updates():
    """Replay watchlist updates that failed earlier."""
    if not control.getBool('watchlist.update.enabled'):
        return
    try:
        from resources.lib.WatchlistFlavor import WatchlistFlavor

        _, any_completed = WatchlistFlavor.retry_pending_updates()
        if any_completed:
            sync_watchlist(True)
    except Exception as e:
        control.log(f'Retry pending watchlist updates failed: {e}', 'error')


def prefetch_watchlist():
    """Prefetch all watchlist statuses in background for faster loading."""
    if not control.getBool('watchlist.prefetch.enabled'):
        return
    if not control.getBool('watchlist.update.enabled'):
        return

    from resources.lib.ui.database import is_watchlist_cache_valid

    enabled = control.enabled_watchlists()
    if not enabled:
        return

    # Map flavor to all its status names
    status_map = {
        'mal': ['watching', 'completed', 'on_hold', 'dropped', 'plan_to_watch'],
        'anilist': ['CURRENT', 'COMPLETED', 'PAUSED', 'DROPPED', 'PLANNING', 'REWATCHING'],
        'kitsu': ['current', 'completed', 'on_hold', 'dropped', 'planned'],
        'simkl': ['watching', 'completed', 'on_hold', 'dropped', 'plantowatch']
    }

    try:
        from resources.lib.WatchlistFlavor import WatchlistFlavor

        for flavor_name in enabled:
            statuses = status_map.get(flavor_name)
            if not statuses:
                continue

            flavor = WatchlistFlavor.get_flavor_by_name(flavor_name)
            if not flavor:
                continue

            for status in statuses:
                # Check if cache is still valid - skip this status
                if is_watchlist_cache_valid(flavor_name, status):
                    control.log(f'### Watchlist cache valid for {flavor_name}/{status}, skipping')
                    continue

                control.log(f'### Prefetching {flavor_name} watchlist ({status})')
                try:
                    # Only cache raw data — skip view processing (no AniList calls)
                    flavor.get_watchlist_status(status, next_up=False, offset=0, page=1, cache_only=True)
                    control.log(f'### Prefetch complete for {flavor_name}/{status}')
                except Exception as e:
                    control.log(f'### Prefetch failed for {status}: {e}', 'warning')

            control.log(f'### Watchlist prefetch finished for {flavor_name}')

        # Consolidated AniList enrichment: ONE API call for ALL watchlist MAL IDs
        try:
            from resources.lib.ui.database import get_all_watchlist_mal_ids, save_anilist_enrichment_batch
            all_mal_ids = get_all_watchlist_mal_ids()
            if all_mal_ids:
                control.log(f'### Prefetching AniList enrichment for {len(all_mal_ids)} MAL IDs')
                from resources.lib.endpoints.anilist import Anilist
                anilist_data = Anilist().get_anilist_by_mal_ids(all_mal_ids)
                if anilist_data:
                    save_anilist_enrichment_batch(anilist_data)
                    control.log(f'### AniList enrichment cached: {len(anilist_data)} items')
                else:
                    control.log('### AniList enrichment returned no data')
            else:
                control.log('### No MAL IDs found in watchlist cache for AniList enrichment')
        except Exception as e:
            control.log(f'### AniList enrichment prefetch failed: {e}', 'warning')

    except Exception as e:
        control.log(f'### Watchlist prefetch failed: {e}', 'warning')


WATCHLIST_CHECK_INTERVAL = 30  # seconds between checks; each watchlist also has its own minimum (_ACTIVITY_CHECK_SECONDS)
WATCHLIST_IDLE_CHECKS = 6  # checks without any user input before pausing until the user is back
WATCHLIST_POLL_INTERVAL = 10  # seconds between looks at the user's activity (local only, no API call)
# Home window property that changes with the watchlist. A skin widget reloads by itself with it in its path:
# plugin://<addon id>/next_up?reload=$INFO[Window(Home).Property(<addon id>.watchlist.reload)]
WATCHLIST_RELOAD_PROPERTY = f'{control.ADDON_ID}.watchlist.reload'


def check_watchlist_changes(seen):
    """Ask each enabled watchlist whether it changed (at most one small request each) and signal the widgets if so.

    seen holds the last known activity per watchlist. It is compared here instead of using the result
    of the check, because opening a list may have noticed the change first. Returns True on a change.
    """
    from resources.lib.WatchlistFlavor import WatchlistFlavor
    from resources.lib.ui.database import get_watchlist_activity

    changed = False
    for flavor in WatchlistFlavor.get_enabled_watchlists():
        name = flavor.flavor_name
        flavor._should_refresh_cache()
        stored = get_watchlist_activity(name)
        if not stored:
            continue
        activity = stored['activity_timestamp']
        if seen.get(name) not in (None, activity):
            changed = True
        seen[name] = activity
    if changed:
        control.log('### Watchlist changed, reloading widgets')
        control.homeWindow.setProperty(WATCHLIST_RELOAD_PROPERTY, str(int(time.time())))
    return changed


def watch_watchlist_changes():
    """Keep watchlist widgets up to date while Kodi is in use.

    Stops after a few checks without user input and continues once the user is active again.
    Also pauses during playback and the screensaver.
    """
    monitor = xbmc.Monitor()
    player = xbmc.Player()
    seen = {}
    idle_checks = 0
    last_check = None
    last_input = time.monotonic() - xbmc.getGlobalIdleTime()
    while not monitor.waitForAbort(WATCHLIST_POLL_INTERVAL):
        now = time.monotonic()
        # A later input time than before means new input (2 seconds to spare, idle time is in whole seconds)
        input_time = now - xbmc.getGlobalIdleTime()
        if input_time > last_input + 2:
            idle_checks = 0
            last_input = input_time
        if idle_checks >= WATCHLIST_IDLE_CHECKS:
            continue
        if last_check is not None and now - last_check < WATCHLIST_CHECK_INTERVAL:
            continue
        if not control.getBool('watchlist.autorefresh'):
            continue
        # The screensaver needs a minute without input: getCondVisibility keeps Python's lock while Kodi's screen is
        # busy, so it isn't asked when it can't be on anyway (a list loading then would wait for it)
        if (player.isPlaying() and not trailer_preview.is_preview_playing(player)) or (
                xbmc.getGlobalIdleTime() >= 60 and xbmc.getCondVisibility('System.ScreenSaverActive')):
            continue
        last_check = now
        idle_checks += 1
        try:
            check_watchlist_changes(seen)
        except Exception as e:
            control.log(f'### Watchlist change check failed: {e}', 'warning')


def prefetch_calendar(keep_fresh=False):
    """Warm the AnimeSchedule cache at Kodi startup. With keep_fresh (the service stays running),
    check hourly and refresh the calendar before it expires, so opening it rarely waits on a fetch."""
    if not control.getBool('calendar.prefetch.enabled'):
        return
    from resources.lib.AnimeSchedule import AnimeScheduleCalendar, REFRESH_AGE
    monitor = xbmc.Monitor() if keep_fresh else None
    while True:
        try:
            scheduler = AnimeScheduleCalendar()
            age = scheduler.cache_age()
            if age is None or age > REFRESH_AGE:
                control.log('### Prefetching airing calendar cache')
                scheduler.get_calendar_data(types=['sub', 'dub', 'raw'], force_refresh=age is not None)
                control.log('### Airing calendar prefetch complete')
        except Exception as e:
            control.log(f'### Calendar prefetch failed: {e}', 'warning')
        if not keep_fresh or monitor.waitForAbort(3600):
            break


def update_dub_json():
    control.log("### Updating Dub json")
    with open(control.maldubFile, 'w') as file:
        response = client.get('https://raw.githubusercontent.com/MAL-Dubs/MAL-Dubs/main/data/dubInfo.json')
        if response:
            mal_dub_list = response.json()["dubbed"]
            mal_dub = {str(item): {'dub': True} for item in mal_dub_list}
            json.dump(mal_dub, file)
            control.log("### Dubs updated successfully")
        else:
            control.log("### Failed to update Dubs")


def getChangeLog():
    changelog_path = os.path.join(control.ADDON_PATH, 'changelog.txt')
    news_path = os.path.join(control.ADDON_PATH, 'news.txt')

    with open(changelog_path, encoding='utf-8') as changelog_file, open(news_path, encoding='utf-8') as news_file:
        changelog_text = changelog_file.read()
        news_text = news_file.read()

    heading = '[B]%s -  v%s - ChangeLog & News[/B]' % (control.ADDON_NAME, control.ADDON_VERSION)
    from resources.lib.windows.textviewer import TextViewerXML
    windows = TextViewerXML('textviewer.xml', control.ADDON_PATH, heading=heading, changelog_text=changelog_text, news_text=news_text)
    windows.run()
    del windows


def getInstructions():
    instructions_path = os.path.join(control.ADDON_PATH, 'instructions.txt')

    with open(instructions_path, encoding='utf-8') as instructions_file:
        instructions_text = instructions_file.read()

    heading = '[B]%s -  v%s - Instructions[/B]' % (control.ADDON_NAME, control.ADDON_VERSION)
    from resources.lib.windows.textviewer import TextViewerXML
    windows = TextViewerXML('textviewer_1.xml', control.ADDON_PATH, heading=heading, instructions_text=instructions_text)
    windows.run()
    del windows


def toggle_reuselanguageinvoker(forced_state=None):
    def _store_and_reload(output):
        with open(file_path, "w+") as addon_xml_:
            addon_xml_.writelines(output)
        if not forced_state:
            control.ok_dialog(control.ADDON_NAME, 'Language Invoker option has been changed, reloading kodi profile')
            control.execute('LoadProfile({})'.format(control.xbmc.getInfoLabel("system.profilename")))
    file_path = os.path.join(control.ADDON_PATH, "addon.xml")
    with open(file_path) as addon_xml:
        file_lines = addon_xml.readlines()
    for i in range(len(file_lines)):
        line_string = file_lines[i]
        if "reuselanguageinvoker" in file_lines[i]:
            if forced_state == 'Disabled' or ("true" in line_string and forced_state is None):
                file_lines[i] = file_lines[i].replace("true", "false")
                control.setSetting("reuselanguageinvoker.status", "Disabled")
                _store_and_reload(file_lines)
            elif forced_state == 'Enabled' or ("false" in line_string and forced_state is None):
                file_lines[i] = file_lines[i].replace("false", "true")
                control.setSetting("reuselanguageinvoker.status", "Enabled")
                _store_and_reload(file_lines)
            break


def version_check():
    control.log(f'### {control.ADDON_ID} {control.ADDON_VERSION}')
    control.log(f'### Platform: {control.sys.platform}')
    control.log(f'### Python: {control.sys.version}')
    control.log(f'### SQLite: {database_sync.sqlite_version}')
    control.log(f'### Kodi Version: {control.kodi_version}')

    if control.getSetting('otaku.version') != control.ADDON_VERSION:
        reuselang = control.getSetting('reuselanguageinvoker.status')
        toggle_reuselanguageinvoker(reuselang)
        control.setSetting('otaku.version', control.ADDON_VERSION)
        control.log(f"### {reuselang} Re-uselanguageinvoker")


def migrate_release_title_filters():
    """Merge the old per-slot release title filters into the include/exclude keyword lists.

    Reads Kodi directly: the window-property cache can still hold values from before an update.
    """
    try:
        include = [k.strip() for k in control.settings.getString('general.release_title_filter.include').split(',') if k.strip()]
        exclude = [k.strip() for k in control.settings.getString('general.release_title_filter.exclude').split(',') if k.strip()]
        migrated = False
        for n in range(1, 6):
            value_id = f'general.release_title_filter.value{n}'
            exclude_id = f'general.release_title_filter.exclude{n}'
            value = control.settings.getString(value_id).strip()
            if value:
                target = exclude if control.settings.getBool(exclude_id) else include
                if value.lower() not in [k.lower() for k in target]:
                    target.append(value)
                migrated = True
            if value or control.settings.getBool(exclude_id):
                control.setSetting(value_id, '')
                control.setBool(exclude_id, False)
        if migrated:
            control.setSetting('general.release_title_filter.include', ', '.join(include))
            control.setSetting('general.release_title_filter.exclude', ', '.join(exclude))
            control.log('### Migrated release title filters to keyword lists')
    except Exception as e:
        control.log(f'Failed to migrate release title filters: {e}', 'warning')


def migrate_torbox_autodelete():
    """Once: TorBox auto delete off, now the default (kept torrents make the next episode start faster)."""
    marker = os.path.join(control.dataPath, 'torbox_autodelete_off.done')
    if os.path.exists(marker):
        return
    try:
        # Addon.setSettingBool saves at once; the Settings object of the service is not saved reliably
        control.ADDON.setSettingBool('torbox.autodelete', False)
        control.setBool('torbox.autodelete', False)  # and the cached value
        open(marker, 'w').close()
        control.log('### TorBox auto delete turned off (new default)')
    except Exception as e:
        control.log(f'Failed to turn off TorBox auto delete: {e}', 'warning')


def migrate_seadex_picks():
    try:
        from resources.lib.ui import release_memory
        release_memory.take_over_seadex_picks()
    except Exception as e:
        control.log(f'Failed to take over the SeaDex picks: {e}', 'warning')


def load_settings():
    """Load settings into Kodi window properties by parsing settings.xml."""
    import xml.etree.ElementTree as ET

    settings_path = os.path.join(control.ADDON_PATH, 'resources', 'settings.xml')
    try:
        tree = ET.parse(settings_path)
        root = tree.getroot()
    except Exception as e:
        control.log(f'Failed to parse settings.xml: {e}', 'error')
        return

    for setting in root.iter('setting'):
        s_id = setting.get('id')
        s_type = setting.get('type')
        if not s_id or s_type == 'action':
            continue

        prop_name = f"{control.ADDON_ID}_{s_id}"
        try:
            if s_type == 'boolean':
                val_str = str(control.settings.getBool(s_id)).lower()
            elif s_type == 'integer':
                val_str = str(control.settings.getInt(s_id))
            elif s_type == 'number':
                val_str = str(control.settings.getNumber(s_id))
            elif s_type in ('string', 'path', 'folder', 'file', 'addon'):
                val_str = control.settings.getString(s_id)
            elif s_type == 'list[boolean]':
                val_str = json.dumps(control.settings.getBoolList(s_id))
            elif s_type == 'list[integer]':
                val_str = json.dumps(control.settings.getIntList(s_id))
            elif s_type == 'list[string]':
                val_str = json.dumps(control.settings.getStringList(s_id))
            elif s_type == 'list[number]':
                val_str = json.dumps(control.settings.getNumberList(s_id))
            else:
                continue

            if control.homeWindow.getProperty(prop_name) != val_str:
                control.homeWindow.setProperty(prop_name, val_str)
        except:
            pass


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.needs = needed_addons.snapshot()

    def onSettingsChanged(self):
        control.log('Setting Changed - Updating Settings Cache')
        load_settings()
        control.process_context()
        # A setting that needs an add-on was turned on and the add-on is missing: offer to install it
        before, self.needs = self.needs, needed_addons.snapshot()
        for setting in needed_addons.turned_on(before, self.needs):
            needed_addons.offer(setting)


if __name__ == "__main__":
    control.log('##################  RUNNING MAINTENANCE  ######################')
    migrate_release_title_filters()
    migrate_torbox_autodelete()
    migrate_seadex_picks()
    if control.getBool('general.kodi.cache'):
        load_settings()
    control.process_context()
    version_check()
    database_sync.SyncDatabase()
    refresh_apis()
    if control.getInt('update.time.30') == 0 or control.getInt('update.time.7') == 0:
        mappings_updated = update_mappings_db()
        update_dub_json()
        sync_watchlist(True)
        # 1 instead of now on failure, so the next start retries the mappings download
        control.setInt('update.time.30', int(time.time()) if mappings_updated else 1)
        control.setInt('update.time.7', int(time.time()))
        control.setInt('update.time.1', int(time.time()))
    else:
        if time.time() > control.getInt('update.time.30') + 2_592_000:   # 30 days
            if update_mappings_db():
                control.setInt('update.time.30', int(time.time()))
        if time.time() > control.getInt('update.time.7') + 604_800:   # 7 days
            update_dub_json()
            sync_watchlist(True)
            control.setInt('update.time.7', int(time.time()))
        if time.time() > control.getInt('update.time.1') + 86_400:   # 1 day
            # update_calendars()
            sync_watchlist(True)
            control.setInt('update.time.1', int(time.time()))
    # Retry failed watchlist updates after the syncs above, so they don't run at the same time
    threading.Thread(target=retry_pending_updates, daemon=True).start()
    # Prefetch watchlist in background thread (non-blocking)
    threading.Thread(target=prefetch_watchlist, daemon=True).start()
    # Prefetch airing calendar in background thread (non-blocking)
    threading.Thread(target=prefetch_calendar, args=(control.getBool('general.kodi.cache'),), daemon=True).start()
    control.log('##################  MAINTENANCE COMPLETE ######################')
    # Weekly: next-episode links of shows no longer watched are removed (wakes hourly, no network between)
    threading.Thread(target=ready_link.cleanup_loop, daemon=True).start()
    if control.getBool('general.kodi.cache'):
        threading.Thread(target=watch_watchlist_changes, daemon=True).start()
        previews = threading.Thread(target=trailer_preview.run, daemon=True)
        previews.start()
        Monitor().waitForAbort()
        previews.join(5)  # stops a running trailer and puts its changes back
    else:
        if control.getBool('watchlist.autorefresh'):
            threading.Thread(target=watch_watchlist_changes, daemon=True).start()
        if control.getBool('watchlist.autorefresh') or control.getBool('trailer.preview'):
            trailer_preview.run()
        else:
            Monitor().waitForAbort()  # the weekly cleanup thread keeps running
