"""extras.py - What a list shows besides its entries, asked for while the entries are."""

import ast
import threading
import time

from resources.lib.ui import control, database

NOT_ALL = 'not all'  # an answer with this lacks something: it isn't kept, so it is asked for again next time


class Answer:
    """Called with a time (as of time.monotonic) it waits until then at most, and gives what is known: a dict, empty if that is nothing."""

    def __init__(self, known, thread=None):
        self.known, self.thread = known, thread

    def there(self):
        return not self.thread or not self.thread.is_alive()

    def __call__(self, until):
        if self.thread:
            self.thread.join(max(0, until - time.monotonic()))
        return dict(self.known)


def ask(key, find, mal_id, hours):
    """The Answer to what find(mal_id) finds out: a dict, or None when it got no answer; then it is asked again next time. It is
    asked for while the entries are, so a list doesn't take longer; once known, a list never waits for a newer one."""
    row = control.safe_call(database.cache_get, key)
    known = control.safe_call(ast.literal_eval, row['value']) if row else None
    if known and database.is_cache_valid(row['date'], hours):
        return Answer(known)
    answer = start(find, mal_id, key)
    return Answer(known) if known else answer


def within(seconds, function, *args):
    """What function(*args) gives, None if that takes longer. It goes on meanwhile: what database.get finds is known the next time."""
    found = []

    def run():
        found.append(control.safe_call(function, *args, log_msg=f'{function.__name__}{args} failed'))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    return found[0] if found else None


def start(find, mal_id, key=''):
    """The same without an answer from before; this one is only kept if it gets a key."""
    found = {}

    def run():
        if answer := control.safe_call(find, mal_id, log_msg=f'{find.__name__} failed for MAL {mal_id}'):
            found.update(answer)
            if key and not answer.get(NOT_ALL):
                database.cache_insert(key, repr(answer))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return Answer(found, thread)
