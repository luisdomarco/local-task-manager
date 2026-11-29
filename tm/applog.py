"""The app's log: what goes wrong, with its date, in a file the owner reads and copies from Settings → Diagnostics.

One file, `app.log`, rotated at MAX_BYTES with BACKUPS older ones beside it (the oldest goes). Its folder is
`~/Library/Logs/TaskManager` on a Mac and on an iPhone (the iOS app sets HOME to its container before it imports the
server, so `~` is that container), `$XDG_STATE_HOME/task-manager/logs` elsewhere, and `TM_LOG_DIR` when it is set (the
sample server, a test).

Nothing is written until `setup()` is called: `server.main()` calls it, and on an iPhone the server's import does
(`ios_main.py` never runs `main()`). So a test or a script that imports the server writes nowhere, unless it asks to.

What goes in: the server's start and stop, a request that failed with its method and path (never its query, which may
carry a search), the exception and its traceback, and the page's own errors (`page()`), rate-limited. No item's text:
a line names a route, an error and where in the code it happened, never what a vault holds.
"""
import logging
import logging.handlers
import os
import re
import sys
import threading
import time

FILE = 'app.log'
MAX_BYTES = 512 * 1024
BACKUPS = 3
TAIL = 200  # entries GET /api/log gives by default
PAGE_PER_MINUTE = 20  # the page's lines a minute; past it they are counted and said in one line
FIELD_MAX = 2000  # a page's field (message, stack) is cut there

LINE = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) ([A-Z]+) (.*)$')

_log = logging.getLogger('taskmanager.app')
_log.propagate = False  # never the root logger's: a library's basicConfig must not print our lines twice
_log.setLevel(logging.INFO)
_lock = threading.Lock()
_state = {'path': None, 'error': None, 'handler': None}


def default_folder(platform=None):
    """Where the log goes on this machine (see the module's docstring)."""
    env = os.environ.get('TM_LOG_DIR')
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if (platform or sys.platform) in ('darwin', 'ios'):
        return os.path.join(os.path.expanduser('~'), 'Library', 'Logs', 'TaskManager')
    state = os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(state, 'task-manager', 'logs')


def setup(folder=None):
    """Open the log in `folder` (default_folder() when None) and return its path, or None when it cannot be written —
    then `error()` says why, and the app runs as before, only without its log. Called again for the same folder it does
    nothing; for another, it moves there."""
    folder = folder or default_folder()
    path = os.path.join(folder, FILE)
    with _lock:
        if _state['path'] == path and _state['handler']:
            return path
        _close()
        try:
            os.makedirs(folder, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding='utf-8')
        except OSError as e:
            _state.update(path=path, error=f'{type(e).__name__}: {e}', handler=None)
            return None
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))
        _log.addHandler(handler)
        _state.update(path=path, error=None, handler=handler)
    return path


def close():
    """Stop writing (a test's cleanup)."""
    with _lock:
        _close()
        _state.update(path=None, error=None)


def _close():
    h = _state['handler']
    if h:
        _log.removeHandler(h)
        h.close()
        _state['handler'] = None


def path():
    return _state['path']


def error():
    """Why the log could not be opened, or None."""
    return _state['error']


def info(msg):
    _log.info(_one_line(msg))


def warning(msg):
    _log.warning(_one_line(msg))


def exception(msg):
    """`msg` and the exception being handled, its traceback under it. Call it from an `except` block."""
    _log.error(_one_line(msg), exc_info=True)


def started(version, commit, how):
    info(f'started: version {version or "unreleased"}, engine {(commit or "unknown")[:12]}, {how}')


def stopped(why):
    info(f'stopped: {why}')
    h = _state['handler']
    if h:
        h.flush()


def _one_line(text):
    return ' '.join(str(text).split('\n')).strip()


# ── the page's errors (POST /api/log) ──
class _Limit:
    """At most `per_minute` lines in a minute; the rest counted, and said in one line when the next minute lets one
    through. A loop in the page fills a minute's lines, never the file."""

    def __init__(self, per_minute=PAGE_PER_MINUTE, clock=time.monotonic):
        self.per_minute = per_minute
        self.clock = clock
        self.window = None
        self.used = 0
        self.dropped = 0
        self.lock = threading.Lock()

    def take(self):
        """(allowed, how many were dropped before this one and are now to be said)."""
        with self.lock:
            now = self.clock()
            if self.window is None or now - self.window >= 60:
                self.window, self.used = now, 0
            if self.used >= self.per_minute:
                self.dropped += 1
                return False, 0
            self.used += 1
            dropped, self.dropped = self.dropped, 0
            return True, dropped


PAGE_LIMIT = _Limit()
PAGE_KINDS = ('error', 'rejection', 'api')


def _field(value, limit=FIELD_MAX):
    text = str(value if value is not None else '').strip()
    return text if len(text) <= limit else text[:limit] + '…'


def _no_query(where):
    """A path or a page's address without what follows ? (a search, a filter): only where it was."""
    return re.split(r'[?]', _field(where, 300), 1)[0]


def page(entry, limit=PAGE_LIMIT):
    """One error of the page, as static/js/pagelog.js sends it: {kind, message, source, line, col, stack, where,
    status, method}. → {'written': bool}. Past the minute's lines it is only counted."""
    if not isinstance(entry, dict):
        raise ValueError('a log entry is an object')
    kind = entry.get('kind') if entry.get('kind') in PAGE_KINDS else 'error'
    ok, dropped = limit.take()
    if not ok:
        return {'written': False}
    if dropped:
        warning(f'page: {dropped} more of its errors were not written (at most {limit.per_minute} a minute)')
    msg = _one_line(_field(entry.get('message')) or '(no message)')
    if kind == 'api':
        line = f"page: {_field(entry.get('method'), 10)} {_no_query(entry.get('source'))} answered {_field(entry.get('status'), 5)}: {msg}"
    else:
        at = _no_query(entry.get('source'))
        if at and entry.get('line'):
            at += f":{_field(entry.get('line'), 8)}" + (f":{_field(entry.get('col'), 8)}" if entry.get('col') else '')
        label = 'unhandled rejection' if kind == 'rejection' else 'error'
        line = f'page: {label}: {msg}' + (f' at {at}' if at else '')
    where = _no_query(entry.get('where'))
    if where:
        line += f' (on {where})'
    stack = _field(entry.get('stack'))
    text = line + ''.join(f'\n    {s.strip()}' for s in stack.splitlines() if s.strip()) if stack else line
    _log.error(text)
    return {'written': True}


# ── reading it back (GET /api/log) ──
def tail(limit=TAIL, folder=None):
    """The last `limit` entries, newest first: {path, error, entries: [{at, level, text}]}. An entry is a dated line and
    the lines under it (a traceback). Read from app.log, then the rotated files while more are wanted."""
    base = os.path.join(folder, FILE) if folder else _state['path']
    out = {'path': base, 'error': _state['error'] if not folder else None, 'entries': []}
    if not base:
        out['error'] = out['error'] or 'the log is not open in this process'
        return out
    h = _state['handler']
    if h and not folder:
        h.flush()
    want = max(1, int(limit))
    for n in range(0, BACKUPS + 1):
        name = base if n == 0 else f'{base}.{n}'
        try:
            with open(name, encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            break
        except OSError as e:
            out['error'] = f'{type(e).__name__}: {e}'
            break
        out['entries'].extend(reversed(_entries(lines)))
        if len(out['entries']) >= want:
            break
    out['entries'] = out['entries'][:want]
    return out


def _entries(lines):
    """Oldest first. A line before the first dated one (a file cut by rotation) is an entry of its own, undated."""
    entries = []
    for raw in lines:
        m = LINE.match(raw)
        if m:
            entries.append({'at': m.group(1), 'level': m.group(2), 'text': m.group(3)})
        elif entries:
            entries[-1]['text'] += '\n' + raw
        elif raw.strip():
            entries.append({'at': '', 'level': '', 'text': raw})
    return entries
