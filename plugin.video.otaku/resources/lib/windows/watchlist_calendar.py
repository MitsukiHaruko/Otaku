import datetime
import time

import xbmc
import xbmcgui

from resources.lib import WatchlistCalendar
from resources.lib.ui import airing_info, control

# Control ids: lists 101-107 (Monday to Sunday), previous/next week buttons
FIRST_LIST = 101
PREVIOUS, NEXT = 201, 202
WEEKS_BACK, WEEKS_AHEAD = -4, 8


class WatchlistCalendarWindow(xbmcgui.WindowXMLDialog):
    """Week view of the episodes on the user's watchlists. run() returns the chosen MAL id or None."""

    def __init__(self, *args):
        super().__init__(*args)
        self.offset = 0
        self.shows = None
        self.days = [[] for _ in range(7)]
        self.selected = None
        self.last = None  # the day last focused, for Down from the buttons above the days

    def run(self):
        self.doModal()
        return self.selected

    def onInit(self):
        if self.shows is None:
            self.setProperty('calendar.heading', control.lang(30558))
            self.setProperty('calendar.hint', control.lang(30559))
            self.setProperty('calendar.loading_text', control.lang(30573))
            self.setProperty('calendar.legend_new', control.lang(30561))
            self.setProperty('calendar.legend_planned', control.lang(30562))
            self.setProperty('calendar.loading', 'true')
            self.shows = WatchlistCalendar.watchlist_shows()
            self._show_week(0)

    # ── Drawing ──────────────────────────────────────────────────────────

    def _show_week(self, offset, focus='today'):
        self.offset = offset
        self.last = None
        self.setProperty('calendar.loading', 'true')
        self.setProperty('calendar.message', '')
        self._draw_header()
        for day in range(7):
            self.getControl(FIRST_LIST + day).reset()
        if focus != 'stay':
            self.setFocusId(PREVIOUS if focus == 'last' else NEXT)  # an empty list can't hold the focus
        days = WatchlistCalendar.get_week(offset, self.shows)
        self.days = days or [[] for _ in range(7)]
        now = time.time()
        for day, episodes in enumerate(self.days):
            self.getControl(FIRST_LIST + day).addItems([self._list_item(e, now) for e in episodes])
        self.setProperty('calendar.loading', '')
        if days is None:
            self.setProperty('calendar.message', control.lang(30557))
        elif not any(days):
            self.setProperty('calendar.message', control.lang(30563))
        elif focus != 'stay':
            self._focus_day(focus, now)

    def _draw_header(self):
        monday = WatchlistCalendar.week_start(self.offset)
        today = datetime.date.today()
        sunday = monday + datetime.timedelta(days=6)
        first = f'{monday.day}' if monday.month == sunday.month else f'{monday.day} {self._month(monday)}'
        self.setProperty('calendar.week', f'{first} – {sunday.day} {self._month(sunday)} {sunday.year}')
        for day in range(7):
            date = monday + datetime.timedelta(days=day)
            self.setProperty(f'calendar.day{day}', xbmc.getLocalizedString(11 + day))  # Kodi strings 11-17: Monday..Sunday
            self.setProperty(f'calendar.short{day}', xbmc.getLocalizedString(41 + day))  # 41-47: Mon..Sun
            self.setProperty(f'calendar.date{day}', str(date.day))
            self.setProperty(f'calendar.today{day}', 'true' if date == today else '')
        self.setProperty('calendar.previous', 'true' if self.offset > WEEKS_BACK else '')
        self.setProperty('calendar.next', 'true' if self.offset < WEEKS_AHEAD else '')

    @staticmethod
    def _month(date):
        return xbmc.getLocalizedString(20 + date.month)  # Kodi strings 21-32 are January..December

    def _list_item(self, episode, now):
        aired = episode['airing_at'] <= now
        watched = episode['progress'] >= episode['episode']
        item = xbmcgui.ListItem(episode['title'], offscreen=True)
        art = WatchlistCalendar.show_art(episode['mal_id'])
        wide = episode.get('banner') or ''
        item.setArt({'poster': art.get('poster') or episode['poster'], 'fanart': art.get('fanart') or wide or episode['poster'],
                     'landscape': art.get('thumb') or wide, 'clearlogo': art.get('clearlogo', '')})
        tag = item.getVideoInfoTag()
        tag.setPlot(episode.get('plot') or '')
        tag.setStudios([episode['studio']] if episode.get('studio') else [])
        number = control.lang(30564) % episode['episode']
        if watched:
            state, label = 'watched', control.lang(30560)
        elif episode['planned']:
            state, label = 'planned', control.lang(30562)
        elif aired:
            state, label = 'new', control.lang(30561)
        else:
            state, label = 'upcoming', ''
        text, amount = WatchlistCalendar.countdown(episode['airing_at'], now)
        air_time = airing_info.format_air_time(episode['airing_at'])
        date = datetime.datetime.fromtimestamp(episode['airing_at'])
        of_total = control.lang(30565) % (episode['episode'], episode['episodes']) if episode['episodes'] else number
        day = f'{xbmc.getLocalizedString(11 + date.weekday())}, {date.day} {self._month(date)}, {air_time}'
        item.setProperties({
            'time': air_time,
            'episode': control.lang(30574) % episode['episode'],
            'state': state,
            'state_label': label,
            'details': '  •  '.join(filter(None, (of_total, day, control.lang(text) % amount, label))),
            # For skins that show the parts separately
            'countdown': control.lang(text) % amount,
            'day_label': WatchlistCalendar._day_label(episode['airing_at']),
            'of_total': of_total,
        })
        return item

    # ── Navigation ───────────────────────────────────────────────────────

    def _focus_day(self, focus, now):
        """Focus the next episode to air ('today'), or the first or last day that has episodes."""
        filled = [d for d in range(7) if self.days[d]]
        if focus == 'first':
            return self._focus(filled[0], 0)
        if focus == 'last':
            return self._focus(filled[-1], 0)
        today = datetime.date.today().weekday()
        day = next((d for d in filled if d >= today), filled[-1])
        episodes = self.days[day]
        self._focus(day, next((i for i, e in enumerate(episodes) if e['airing_at'] > now), len(episodes) - 1))

    def _focus(self, day, position):
        day_list = self.getControl(FIRST_LIST + day)
        day_list.selectItem(min(position, len(self.days[day]) - 1))
        self.setFocus(day_list)

    def _change_week(self, step, focus):
        if WEEKS_BACK <= self.offset + step <= WEEKS_AHEAD:
            self._show_week(self.offset + step, focus)

    def _move(self, step):
        day = self.getFocusId() - FIRST_LIST
        if not any(self.days):
            return self._change_week(step, 'first' if step > 0 else 'last')
        if not 0 <= day < 7:
            return
        position = self.getControl(FIRST_LIST + day).getSelectedPosition()
        day += step
        while 0 <= day < 7 and not self.days[day]:
            day += step
        if 0 <= day < 7:
            self._focus(day, position)
        else:
            self._change_week(step, 'first' if step > 0 else 'last')

    def onAction(self, action):
        action_id = action.getId()
        if action_id in (xbmcgui.ACTION_NAV_BACK, xbmcgui.ACTION_PREVIOUS_MENU):
            self.close()
        elif self.getProperty('calendar.loading'):
            return
        elif action_id == xbmcgui.ACTION_MOVE_LEFT:
            self._move(-1)
        elif action_id == xbmcgui.ACTION_MOVE_RIGHT:
            self._move(1)
        elif action_id == xbmcgui.ACTION_MOVE_DOWN and not 0 <= self.getFocusId() - FIRST_LIST < 7 and any(self.days):
            # From the week buttons, or any other button a skin puts above the days: back where the user was
            if self.last is not None and self.days[self.last]:
                self._focus(self.last, self.getControl(FIRST_LIST + self.last).getSelectedPosition())
            else:
                self._focus_day('today' if self.offset == 0 else 'first', time.time())


    def onFocus(self, control_id):
        # onAction runs after Kodi has moved the focus, so the day is noted when it gets the focus;
        # its list keeps the selected row when the focus moves up
        if 0 <= control_id - FIRST_LIST < 7:
            self.last = control_id - FIRST_LIST

    def onClick(self, control_id):
        if self.getProperty('calendar.loading'):
            return
        if control_id == PREVIOUS:
            self._change_week(-1, 'stay')
        elif control_id == NEXT:
            self._change_week(1, 'stay')
        elif 0 <= control_id - FIRST_LIST < 7:
            position = self.getControl(control_id).getSelectedPosition()
            self.selected = self.days[control_id - FIRST_LIST][position]['mal_id']
            self.close()
