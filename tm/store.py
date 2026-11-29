"""Item store over a directory tree of .md files.

Any `.md` under the configured root whose frontmatter has a known `type` is an item.
Location does not matter for reading (the whole tree is scanned); new items are
written to the per-type folder from the config. Relations use stable IDs
(`parent: INI-0003`), never paths, so files can be renamed or moved freely.
"""

import functools
import hashlib
import json
import os
import re
import shutil
import threading
import unicodedata
from datetime import datetime

from . import agentsmd
from . import attachments
from . import bases
from . import boards
from . import comments as tm_comments
from . import frontmatter as fm
from . import graph as tm_graph
from . import history
from . import people
from . import reminders
from . import versions
from . import vaultsettings
from . import vaultshim
from .fsutil import VaultBusy, atomic_write, vault_lock
from .index import ACTOR, VaultIndex, link_keys
from .structures.agents import vocabulary as agents_vocabulary
from .index import fold as index_fold
from .launch import SESSION_RE
from .structures import GROUPS, StatusConfigError, kinds, relations
from .structures import get as get_structure
from .structures.folders import (FOLDER_PER_TYPE, CLOSED, DEFAULT_FOLDERS, ID_RE, ITEM_TYPES, PARENT_TYPES, PRIORITIES,  # noqa: F401
                                STATUSES, TYPE_FIELDS)
from .structures.check import IGNORED_FILES
from .structures.check import check as check_structure
from .structures.ticketing import wikilinks
from .structures.traits import RENAMED_KEYS

# ITEM_TYPES, DEFAULT_FOLDERS, STATUSES, CLOSED, PRIORITIES, TYPE_FIELDS, PARENT_TYPES and ID_RE are the folder-per-type
# structure's (tm/structures/folders.py), under the names they have always had here: the server, the tools and the
# tests import them. A Store reads its own structure (Store.structure) instead.

DEFAULT_WORK_KINDS = ['Analysis', 'Definition', 'Testing', 'Meeting', 'Management']
# Default board: one list per status. Lists are user-editable; each maps to a status.
DEFAULT_LISTS = [{'id': s.lower(), 'name': s, 'status': s} for s in STATUSES]
# Today's board and every Custom grouping: columns of your own, never a status (tm/boards.py, Store.board).
# Where an activity (a pasted email, Slack message, comment…) came from.
ACTIVITY_SOURCES = ['Email', 'Slack', 'Comment', 'Other']
# `sidebar`: a favourite (listed under Favourites). A new or converted item is not one until starred; an initiative's
# file without the key, from before, still is (the page reads `sidebar !== false`); a project's is not (projects got
# the star later: `sidebar === true`, static/js/favourites.js). So the key is never left out of a new item: here for a
# folder-per-type structure (every declared field takes its default) and in `_create_coded` for one with a codec,
# which writes only the keys it is given — creation and conversion alike go through that one.
FIELD_DEFAULTS = {'status': 'Backlog', 'priority': 'Normal', 'links': [], 'relations': [], 'archived': False, 'sidebar': False,
                  'labels': [], 'attendees': [], 'comments': []}
# Comments: [{at: 'YYYY-MM-DDTHH:MM', text}] in the frontmatter, oldest first.
# Claude sessions: [{id, at, cwd, instruction, model?, effort?}] in the frontmatter, oldest first — one per
# "work on it with Claude" launch, so the conversation can be resumed (`claude --resume <id>`, from `cwd`).
# Launches made from the top bar (no item) go to <root>/.task-manager/claude-sessions.md instead.
CLAUDE_SESSIONS_FILE = 'claude-sessions.md'
CLAUDE_SESSION_KEYS = ('id', 'at', 'cwd', 'instruction', 'model', 'effort')
CLAUDE_INSTRUCTION_MAX = 120  # chars kept of the instruction: a label for the list, not the prompt itself
STORY_KEYS = ('id', 'subject', 'redmine_url', 'local_path', 'status')
PROTECTED = {'id', 'type', 'created_at', 'completed_at', 'resolved_at'}
# Everything a type may carry (Structure.allowed_fields). A value for any other field (a task's `list` sent
# for a note, a `status` left in a form switched to Prompt) is dropped without an error, as PROTECTED ones are:
# refusing it would break forms that send more than the type needs. Beyond each type's own fields:
# `title` (how old files named the subject), `converted_from` (set by convert), and the legacy ones of
# tm/structures/folders.py (EXTRA_FIELDS).
ALLOWED_FIELDS = {t: FOLDER_PER_TYPE.allowed_fields(t) for t in FOLDER_PER_TYPE.types}
IDS_FILE = 'ids.json'  # in META_DIR: the highest number ever handed out per prefix
NUMBER_MARK = 'number'  # its key for short ids: the highest number handed out in the vault (a prefix is in capitals)
TENTATIVE = 'tentative'  # a work-log entry's `status` while it is only proposed: not counted until confirmed
META_DIR = '.task-manager'
ORDER_FILE = '.order'  # in a Docs folder: its entries' names in the order dragged (Store.set_order)
STATUSES_FILE = 'statuses.json'  # in META_DIR: how this vault arranged its types' statuses (TSK-037)
TRANSITIONS_FILE = 'transitions.json'  # in META_DIR: this vault's moves over its structure's (STY-5352), and its gates off (STY-5353)
DEFAULT_TEXTS_DIR = 'templates'  # in META_DIR: <type>.md, the body a new item of that type starts with (Projects)
SKIP_DIRS = {'node_modules', '__pycache__', attachments.DIR, tm_comments.DIR}  # Attachments/, Comments/: files, never items
# What "work on it with Claude" sends: the item as plain text. The user sees it in full before it goes out.
CLAUDE_MAX_PROMPT = 100_000  # bytes of prompt; the body is cut (and says so) beyond this
CLAUDE_ITEM_CONTEXT_MAX = 16_000  # bytes of an item's description attached to a chat message
CLAUDE_DEFAULT_INSTRUCTION = ('Read this item, tell me in a few lines what you understand it asks for and what you would do first, '
                              'and wait for my go-ahead before changing anything.')
LEGACY_COMMENT = 'frontmatter-'  # the id of a comment still in its item's frontmatter, where comments are files
TRASH_STAMP_RE = re.compile(r'^(\d{8})-(\d{6})-(.+)$')  # <deleted-at>-<original file name>
CHECK_RE = re.compile(r'^\s*[-*+]\s+\[([ xX])\]', re.MULTILINE)
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
TIME_RE = re.compile(r'^(\d{1,3}):([0-5]\d)$')


def clean_people(value):
    """A list of people: names trimmed, blanks dropped, repeats (ignoring case) removed.
    A bare string is one person."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    out, seen = [], set()
    for v in value:
        name = ' '.join(str(v if v is not None else '').split())
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _frontmatter_of(text):
    """A file's frontmatter keys and values ({} when it has none): what the index keeps for Store.properties."""
    head = fm.split(text)[0]
    return fm.parse(head) if head is not None else {}


def _prop_text(v):
    """A frontmatter value as the Properties section shows and matches it: true/false, a number, the text; '' for
    nothing (None, empty) or for a map (not a value it renames)."""
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if v is None or isinstance(v, (dict, list)):
        return ''
    return str(v).strip()


def clean_label(value):
    """A label as stored: no '#', no commas, single spaces."""
    return ' '.join(str(value if value is not None else '').replace(',', ' ').split()).lstrip('#').strip()


def clean_labels(values):
    """A list of labels without blanks or repeats (labels are case-sensitive)."""
    out = []
    for v in values if isinstance(values, (list, tuple)) else [values] if values else []:
        label = clean_label(v)
        if label and label not in out:
            out.append(label)
    return out


def normalize_time(value):
    """Time spent as HH:MM ('1:5' is not a time; '1:05' becomes '01:05'); blank means 00:00."""
    value = str(value if value is not None else '').strip()
    if not value:
        return '00:00'
    m = TIME_RE.match(value)
    if not m:
        raise StoreError(400, 'time must be HH:MM (for example 01:30)')
    return f'{int(m.group(1)):02d}:{m.group(2)}'


# Fields an inbox item carries over when converted (besides subject and body).
CARRY_OVER = ('url', 'url_label', 'links', 'labels', 'archived', 'created_at')
URL_RE = re.compile(r'^(https?://|mailto:|obsidian://|file://)\S+$', re.IGNORECASE)
# A bare host ("dominio.com", "www.x.io/path", "localhost:3000") is taken as https.
BARE_HOST_RE = re.compile(r'^(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?$|^localhost(?::\d+)?(?:[/?#]\S*)?$', re.IGNORECASE)


def normalize_url(value, what):
    """'dominio.com' → 'https://dominio.com'; real links pass through; anything else is a 400."""
    v = str(value or '').strip()
    if URL_RE.match(v):
        return v
    if BARE_HOST_RE.match(v):
        return f'https://{v}'
    raise StoreError(400, f'{what} is not a link: {value}')


def as_number(v, key):
    """A place (plan_order, goal_order…) as it is kept: a number, or None for none. Text that reads as a number is one
    (the CLI hands every value over as text: `goal_order=1`, `001`, `+1`, `1.0`); a whole number is kept as an int, so
    the file says `1`, never `1.0`. Anything else (a word, true, nan, inf) is a 400 that says what it got."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    n = v
    if isinstance(v, str):
        try:
            n = float(v.strip())
        except ValueError:
            n = None
    if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n or n in (float('inf'), float('-inf')):
        raise StoreError(400, f'{key} must be a number, got {v!r}')
    return int(n) if isinstance(n, float) and n.is_integer() else n


def number_fields(structure, item_type=None):
    """The keys kept as numbers: the app's own places, and the fields `item_type` declares with `kind='number'`."""
    t = structure.types.get(item_type) if item_type else None
    return {'plan_order', 'week_order', 'goal_order'} | {p['key'] for p in (t.props if t else ()) if p.get('kind') == 'number'}


def list_fields(structure, item_type=None):
    """The keys kept as a list of links: the fields `item_type` declares with `kind='links'` (`depends_on`, a spec's
    `stories`). Read from the structure, never a list of its own, for the same reason as `number_fields`: a type that
    declares one more is covered the day it declares it."""
    t = structure.types.get(item_type) if item_type else None
    return {p['key'] for p in (t.props if t else ()) if p.get('kind') == 'links'}


def as_list(v, key):
    """A list field handed ONE bare value is handed that value, not its characters (SUP-5291). A `str` is iterable,
    so every `list(v)` and `[f(x) for x in v]` below this point takes a string apart one character per element without
    ever raising: `labels='agentic-system'` used to reach the disk as nine labels. Guarded here, at the one door every
    caller goes through (the page, the server, tools/vault.py, a script, a future adapter), and not in the writer that
    showed the damage — the CLI's own fix left every other caller exposed, which is the ticket.

    Anything that is not a string is left exactly as it was: `None` is not `[]` for every field (`reminders` None means
    the vault's default, `[]` means no reminder), so coercing it here would change what nothing asked about."""
    if not isinstance(v, str):
        return v
    one = v.strip()
    return [one] if one else []


def validate(values, structure=FOLDER_PER_TYPE, item_type=None):
    """Reject values the app relies on being well-formed; normalize links. Statuses and priorities are the
    structure's (those of `item_type`, when given)."""
    statuses = list(structure.statuses_of(item_type))
    priorities = list(structure.priorities)
    if 'status' in values and values['status'] not in statuses:
        raise StoreError(400, f'status must be one of {statuses}')
    if 'priority' in values and values['priority'] not in priorities:
        raise StoreError(400, f'priority must be one of {priorities}')
    if values.get('source') and values['source'] not in ACTIVITY_SOURCES:
        raise StoreError(400, f'source must be one of {ACTIVITY_SOURCES}')
    # A card's place on Today and Week (TSK-053), the Free board and its goal, and every field its type draws as a
    # number (a project's premise max age): kept as a number, or none. Read from the structure, never a list of its
    # own — the page and tools/vault.py both hand every value over as text.
    for key in number_fields(structure, item_type):
        if key in values:
            values[key] = as_number(values[key], key)
    # The labels and the link lists: a bare string is one value, not its characters (SUP-5291). Wrapped, not cleaned:
    # `clean_labels` would also strip the commas and the '#' from the value saved, which is a second defect (the label
    # history already strips them, so the two disagree) and not this one — `labels=["with, comma"]` is the documented
    # way to keep a comma (tools/vault.py, SUP-5288), and settling that is the owner's call, not a side effect here.
    for key in {'labels'} | list_fields(structure, item_type):
        if key in values:
            values[key] = as_list(values[key], key)
    if 'sidebar' in values:  # whether an initiative or a project is listed under the sidebar's Favourites
        values['sidebar'] = bool(values['sidebar'])
    if 'resolved' in values:  # an action, never stored: see Store.update
        values['resolved'] = bool(values['resolved'])
    for key in ('from', 'attendees', 'watchers'):  # people: always a list; an activity's sender may be empty, the rest default to []
        if key in values:
            raw = values[key]
            if key in ('attendees', 'watchers') and isinstance(raw, str):
                raw = raw.split(',')
            names = clean_people(raw)
            values[key] = names if names or key != 'from' else None
    if 'responsible' in values:  # who the work is handed to: one person of Contacts, by name; blank for nobody
        names = clean_people(values['responsible'])
        values['responsible'] = names[0] if names else ''
    if 'time' in values:  # when a meeting starts or an activity came, HH:MM on a 24 h clock; blank means "not known"
        raw = str(values['time'] if values['time'] is not None else '').strip()
        m = TIME_RE.match(raw)
        if raw and not (m and int(m.group(1)) < 24):
            raise StoreError(400, 'time must be HH:MM, from 00:00 to 23:59 (for example 09:30)')
        values['time'] = normalize_time(raw) if raw else None
    if 'duration' in values:  # a meeting's length, HH:MM; blank means "not known"
        raw = str(values['duration'] if values['duration'] is not None else '').strip()
        if raw and not TIME_RE.match(raw):
            raise StoreError(400, 'duration must be HH:MM (for example 00:45)')
        values['duration'] = normalize_time(raw) if raw else None
    if 'plan_time' in values:  # when a task planned for a day starts, HH:MM on a 24 h clock; blank means "any time that day"
        raw = str(values['plan_time'] if values['plan_time'] is not None else '').strip()
        m = TIME_RE.match(raw)
        if raw and not (m and int(m.group(1)) < 24):
            raise StoreError(400, 'plan_time must be HH:MM, from 00:00 to 23:59 (for example 13:30)')
        values['plan_time'] = normalize_time(raw) if raw else None
    if 'plan_duration' in values:  # how long it takes, HH:MM; blank means the vault's default (Settings → Reminders)
        raw = str(values['plan_duration'] if values['plan_duration'] is not None else '').strip()
        if raw and not (TIME_RE.match(raw) and normalize_time(raw) != '00:00'):
            raise StoreError(400, 'plan_duration must be HH:MM, longer than 00:00 (for example 00:45)')
        values['plan_duration'] = normalize_time(raw) if raw else None
    if 'reminders' in values:  # before when it starts (tm/reminders.py OFFSETS); none = the vault's default, [] = no reminder
        try:
            values['reminders'] = reminders.clean_offsets(values['reminders'])
        except ValueError as e:
            raise StoreError(400, str(e)) from None
    if 'reminder_urgent' in values:  # rings as an alarm; none = the vault's default
        values['reminder_urgent'] = None if values['reminder_urgent'] in (None, '') else bool(values['reminder_urgent'])
    tracker =structure.external_ref.get('tracker_key')  # the external ticket's tracker (Story, Epic…)
    for key in ('resolution', 'session_name', 'url_label', 'event_id', 'priority_reason', *([tracker] if tracker else [])):  # free text: blank means "none"
        if key in values:
            values[key] = (str(values[key]).strip() if values[key] is not None else '') or None
    for key in ('url', structure.external_ref['url_key']):
        if values.get(key):
            values[key] = normalize_url(values[key], key)
    if 'user_stories' in values:
        stories, seen = [], set()
        for st in values['user_stories'] or []:
            st = {k: st.get(k) for k in STORY_KEYS if st.get(k) not in (None, '')}
            if not st.get('id') or not st.get('subject'):
                raise StoreError(400, 'a user story needs an id and a subject')
            if st['id'] in seen:
                raise StoreError(400, f"duplicate user story id: {st['id']}")
            seen.add(st['id'])
            st.setdefault('status', 'Backlog')
            if st['status'] not in structure.statuses:
                raise StoreError(400, f'user story status must be one of {list(structure.statuses)}')
            if st.get('redmine_url'):
                st['redmine_url'] = normalize_url(st['redmine_url'], 'user story redmine_url')
            stories.append(st)
        values['user_stories'] = stories
    if 'attachments' in values:  # vault-relative paths inside Attachments/ (tm/attachments.py)
        try:
            values['attachments'] = attachments.clean_list(values['attachments'])
        except ValueError as e:
            raise StoreError(400, str(e)) from None
    if 'links' in values:
        links = []
        for l in values['links'] or []:
            l = {'url': l} if isinstance(l, str) else dict(l)
            l['url'] = normalize_url(l.get('url'), 'link')
            links.append({k: l[k] for k in ('label', 'url') if l.get(k)})
        values['links'] = links
    if 'relations' in values:  # ids, each once; checked against the vault by Store._check_relations
        raw = values['relations'] if isinstance(values['relations'], (list, tuple)) else [values['relations']] if values['relations'] else []
        values['relations'] = list(dict.fromkeys(str(r).strip() for r in raw if str(r or '').strip()))
    if 'relation_kinds' in values:  # {related id: kind} of the structure's relation kinds; `relates`, the default, is not kept
        raw = values['relation_kinds'] if values['relation_kinds'] is not None else {}
        if not isinstance(raw, dict):
            raise StoreError(400, 'relation_kinds must be a map of item id to kind')
        kinds = [k for k, _ in (structure.extras.get('relation_kinds') or {}).get('kinds', [])]
        out = {}
        for rid, kind in raw.items():
            rid, kind = str(rid or '').strip(), str(kind or 'relates').strip()
            if kind not in kinds:
                raise StoreError(400, f'a relation kind must be one of {kinds}')
            if rid and kind != 'relates':
                out[rid] = kind
        values['relation_kinds'] = out
    if 'docs' in values:
        values['docs'] = clean_docs(values['docs'])
    if 'archived' in values:
        values['archived'] = bool(values['archived'])
    if 'comments' in values:
        comments = []
        for c in values['comments'] or []:
            c = {'text': c} if isinstance(c, str) else dict(c)
            text = str(c.get('text') or '').strip()
            if not text:
                raise StoreError(400, 'a comment needs text')
            kept = {'at': str(c.get('at') or now_stamp()), 'text': text}
            if c.get('edited'):
                kept['edited'] = str(c['edited'])
            comments.append(kept)
        values['comments'] = comments
    if 'claude_sessions' in values:
        values['claude_sessions'] = clean_claude_sessions(values['claude_sessions'])
    return values


def clean_docs(raw):
    """What an item links in the vault's Docs (TSK-039 §3.4), each once: a doc as its wikilink, [[Name]] (Obsidian finds
    it wherever it moves; a bare name or "Name.md" becomes that), a folder as its path from the vault with a final "/"
    (the app rewrites it when the folder moves or is renamed)."""
    if raw in (None, ''):
        return []
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise StoreError(400, 'docs must be a list of [[docs]] and folders/')
    out = []
    for x in raw:
        s = x.strip()
        if not s:
            continue
        if s.startswith('[[') and s.endswith(']]'):
            s = f'[[{s[2:-2].strip()}]]'
        elif s.endswith('/'):
            s = s.strip('/') + '/'
        else:
            s = f'[[{re.sub(r"[.]md$", "", s, flags=re.I)}]]'
        if s in ('[[]]', '/') or '..' in s.strip('[]/').split('/'):
            raise StoreError(400, f'not a doc or a folder: {x}')
        out.append(s)
    return list(dict.fromkeys(out))


def clean_instruction(text):
    """An instruction as a session's record keeps it: its first line, spaces collapsed, cut to CLAUDE_INSTRUCTION_MAX."""
    return ' '.join(str(text or '').strip().split('\n')[0].split())[:CLAUDE_INSTRUCTION_MAX]


def clean_claude_sessions(raw):
    """Claude sessions as stored: id (a UUID, or the entry is refused), at, cwd (required: a resume runs there),
    the first line of the instruction, the model / effort flags if any, where one added by hand came from (source)
    and whether it is the main one. Anything else is dropped."""
    out = []
    for s in raw or []:
        if not isinstance(s, dict):
            raise StoreError(400, 'a Claude session must be an object')
        sid = str(s.get('id') or '').strip().lower()
        if not SESSION_RE.match(sid):
            raise StoreError(400, f'not a Claude session id: {sid or "(empty)"}')
        cwd = str(s.get('cwd') or '').strip()
        if not cwd:
            raise StoreError(400, 'a Claude session needs the folder it ran in')
        entry = {'id': sid, 'at': str(s.get('at') or now_stamp()), 'cwd': cwd, 'instruction': clean_instruction(s.get('instruction'))}
        for k in ('model', 'effort', 'source'):  # source: where one added by hand was started (launch.SESSION_SOURCES)
            if s.get(k):
                entry[k] = str(s[k]).strip()[:40]
        if s.get('main') is True:  # the one the AI tab stars: at most one (set_main_claude_session)
            entry['main'] = True
        out.append(entry)
    return out


def allowed_values(item_type, values, structure=FOLDER_PER_TYPE):
    """Only what this type may carry, and never a PROTECTED field (see ALLOWED_FIELDS). Runs before
    validate() and before any side effect (completed_at, resolved_at, today_list…), so a foreign
    field can neither fail the request nor trigger a rule meant for another type.

    One exception, kept from before: asking to relate an inbox item or a prompt to something is an
    explicit request that cannot be honoured, so it is a 400, not a silent no-op (an empty one is fine)."""
    keep = structure.allowed_fields(item_type)
    # A key asked for under its first name (a script still sending `redmine_id`) is the new one's.
    values = {(RENAMED_KEYS[k] if k in RENAMED_KEYS and RENAMED_KEYS[k] in keep else k): v for k, v in (values or {}).items()}
    for key in ('related_to', 'relations'):
        if (values or {}).get(key) and key not in keep:
            raise StoreError(400, f'a {item_type} cannot be related to anything')
    return {k: v for k, v in (values or {}).items() if k in keep and k not in PROTECTED}


class StoreError(Exception):
    def __init__(self, status, msg, **extra):
        super().__init__(msg)
        self.status = status
        self.extra = extra  # sent next to `error` in the JSON answer (a 409 carries the current revs)


# How deep this thread is inside @writes / @writes_files methods: create() calls _mark_ids() and _remember(), and the
# vault's structure is checked once, by the outermost one, which leaves here whether it matched for the inner ones.
_writing = threading.local()

# How long a write waits for another process (tools/vault.py, a sync) to finish its own before giving up (503).
VAULT_LOCK_TIMEOUT = 10.0

READ_ONLY_MESSAGE = 'This vault does not match its structure, so it is read-only until it does (see the notice in the app).'


def _write_guard(method, refuse_unmatched):
    @functools.wraps(method)
    def guarded(self, *args, **kwargs):
        depth = getattr(_writing, 'depth', 0)
        if depth:  # an inner call: the outermost one holds both locks and checked the vault
            if refuse_unmatched and not _writing.matched:
                raise StoreError(409, READ_ONLY_MESSAGE, check=self.check())
            _writing.depth = depth + 1
            try:
                return method(self, *args, **kwargs)
            finally:
                _writing.depth = depth
        _writing.depth = 1
        try:
            # One writer at a time: this process's threads (the RLock), then every other process on the vault (the
            # app, tools/vault.py, a sync: the flock). Always in that order, so two threads never wait on each other.
            with self._lock:
                try:
                    with vault_lock(os.path.join(self.root, META_DIR), VAULT_LOCK_TIMEOUT):
                        # The index (tm/index.py): what changed before is somebody else's, what changes now is the
                        # writer's (the tab of the request), and every read meanwhile walks the folder fresh.
                        self.index.before_write(keep=self._no_items)
                        try:
                            # The vault checked after that walk, and through it: what each item file says is read
                            # again only when its stat key changed (check, _load_walked).
                            result = self.check(docs=False) if self.enforce_structure else None
                            _writing.matched = result is None or result['ok']
                            if refuse_unmatched and not _writing.matched:
                                raise StoreError(409, READ_ONLY_MESSAGE, check=result)
                            return method(self, *args, **kwargs)
                        finally:
                            self.index.after_write(getattr(ACTOR, 'tab', None), keep=self._no_items)
                except VaultBusy as e:
                    raise StoreError(503, f'{e}. Try again in a moment.') from None
        finally:
            _writing.depth = depth
    return guarded


def writes(method):
    """Marks a Store method that writes items (their files, ids, relations, the vault's own records). On a store that
    enforces its structure (the server's), the outermost such call checks the vault first and refuses (409) when it
    does not match: a write into a vault in an unexpected shape is how a file lands in the wrong place or an id is
    handed out twice."""
    return _write_guard(method, refuse_unmatched=True)


def writes_files(method):
    """Marks a Store method that works on the vault as plain files (the Explorer's: a folder, a rename, a move, a
    delete to the files' trash). Those stay allowed while the vault does not match its structure — they are how it is
    put right — and keep it matching when it did (_keeping_structure). An item write they call (deleting an item's
    file is deleting the item) is still refused on a vault that does not match."""
    return _write_guard(method, refuse_unmatched=False)


def now_stamp():
    return datetime.now().strftime('%Y-%m-%dT%H:%M')


def now_moment():
    """now_stamp() to the second: when a comment was added or a field changed, so that two in the same minute keep
    their order in Activity, which interleaves both."""
    return datetime.now().strftime('%Y-%m-%dT%H:%M:%S')


def shown_body(body):
    """The body as read() returns it: the blank line after the frontmatter is not part of it."""
    return body[1:] if body.startswith('\n') else body


def _copy_item(it):
    """An item of Store._items_memo, for one caller: its own fields (a codec's resolve fills them in), aliases and
    checklist; the values inside are shared, as they always were with the file cache's parse."""
    return {**it, 'fields': dict(it['fields']), 'aliases': list(it['aliases']), 'checklist': dict(it['checklist'])}


def body_rev(body):
    """A short hash of the body alone (as shown). Saving a field changes the file but not this, so the
    description editor only conflicts when the description itself changed on disk."""
    return hashlib.sha1(shown_body(body).encode('utf-8')).hexdigest()[:16]


def file_rev(key):
    """The whole file's version, from the cache key (inode, mtime_ns, size): any change to it, made here or not."""
    return '-'.join(f'{n:x}' for n in key)


def _same_file(a, b):
    """Whether two paths name one file or folder: a rename that only changes the case of a name, on a disk that does
    not tell cases apart (a Mac's), finds its own source at the destination."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def slugify(text, max_len=50):
    # Accents are stripped (é → e) but letters of other scripts stay: a title in Chinese or Greek keeps a readable file name.
    out = []
    for c in unicodedata.normalize('NFKD', text):
        if unicodedata.combining(c) and out and out[-1].isascii():
            continue  # the accent of a Latin letter goes; the voicing mark of が or the vowel sign of a Hindi letter stays
        out.append(c)
    text = unicodedata.normalize('NFC', ''.join(out))
    text = re.sub(r'[^\w]+|_+', '-', text).strip('-').lower()
    return text[:max_len].rstrip('-') or 'untitled'


class Store:
    def __init__(self, root, folders=None, structure=FOLDER_PER_TYPE, enforce_structure=False, disabled_types=()):
        self.root = os.path.realpath(root)
        # What the vault's files must look like and what its items are (tm/structures): types, fields,
        # statuses, ids. Given as the Structure or its id. `full_structure` is all of it: what the vault's folder is
        # checked against and every id is counted from. `structure` is what this vault turned on (Settings →
        # Vaults, disabled_types): the types the app shows, lists, creates and links. A type turned off only hides
        # its files; they stay on disk, valid, and come back when it is turned on again.
        self.full_structure = get_structure(structure) if isinstance(structure, str) else structure
        # `structure` also carries how the vault arranged its statuses in the three groups (statuses.json, Settings →
        # Statuses); `base_structure` is it before that, what an arrangement is checked against.
        self.base_structure = self.full_structure.without(disabled_types)
        self.status_error = ''  # why statuses.json was set aside (shown in Settings), '' when it was not
        self.transitions_error = ''  # why transitions.json was set aside (shown in Settings), '' when it was not
        self._transitions_seen = None  # (the file's (inode, mtime, size), the table it was read over, (moves, gates off))
        self.structure = self._arranged(self.base_structure)
        self.folders = {**self.full_structure.default_folders, **(folders or {})}
        # The server's stores refuse to write items while the vault does not match its structure (see @writes); its
        # plain files they still move about (@writes_files).
        # Off by default: a Store built by a test or a tool over a bare folder keeps working as before.
        self.enforce_structure = enforce_structure
        # abs path -> ((st_ino, mtime_ns, size), parsed). The inode is in the key because every write
        # here replaces the file (a new inode): ToDo→Done keeps the size, and on a coarse-clock file
        # system it can keep the mtime too, so (mtime, size) alone would hand back the old content.
        self._cache = {}
        # What is in the vault's folder and what its files say, between requests (tm/index.py): every walk of the
        # vault goes through it (_entries).
        self.index = VaultIndex(self.root)
        # A leaf lock: held only around the dict operations, never during I/O and never while taking
        # another lock. Order is always _lock → _cache_lock. Not around scan's loop: it calls _load.
        self._cache_lock = threading.Lock()
        self._md_memo = None  # (walk, docs, [(path, stat key)]): _md_entries of the last walk, while it is the same
        self._memo = None  # Store._items_memo: the items of the last walk, while it is the same
        self._walks = 0  # how many walks were read: each memo's number (its 'walk'), what items_of hands out
        self._decoded_files = {}  # abs path -> (stat key, structure, type, item or (date, fields) or None): _read_items

        # Reentrant: add_comment/delete_comment read the item and call update() under one hold, so
        # no other writer can slip in between the read and the write.
        self._lock = threading.RLock()

    # ── paths ────────────────────────────────────────────────────────────────
    def abs(self, rel):
        p = os.path.realpath(os.path.join(self.root, rel))
        if p != self.root and not p.startswith(self.root + os.sep):
            raise StoreError(400, 'path escapes root')
        return p

    def rel(self, path):
        # A path the walk made (root + '/' + a clean rel) is cut, not worked out again: os.path.relpath is most of a
        # read of every item otherwise. Anything else (a '..', a '.', a double slash, another root) goes the long way.
        head = self.root + os.sep
        if path.startswith(head):
            rest = path[len(head):]
            if rest and all(p not in ('', '.', '..') for p in rest.split(os.sep)):
                return rest
        return os.path.relpath(path, self.root)

    def _scannable(self, rel):
        """Whether _walk_md would find an item at `rel`: a .md, under no hidden (.task-manager…) or skipped folder,
        and not in a Docs folder."""
        parts = [p for p in re.split(r'[\\/]+', rel) if p not in ('', '.')]
        if not parts or not parts[-1].endswith('.md'):
            return False
        return not any(p.startswith('.') or p in SKIP_DIRS for p in parts) and not self.full_structure.in_docs('/'.join(parts))

    def _entries(self, items_only=False):
        """The vault's folders and files ({rel: Entry}, tm/index.py): walked now, or the index's last walk while a page
        polls it. A write in progress always walks: it must see what it just wrote. `items_only`: what is read is only
        where items may be, so a write walks again only those folders — Docs/ and Attachments/ are taken from the last
        walk (a write reads its items several times, and a vault may hold thousands of documents and pictures)."""
        writing = getattr(_writing, 'depth', 0) > 0
        return self.index.entries(fresh=writing, by=getattr(ACTOR, 'tab', None) if writing else None,
                                  keep=self._no_items if items_only else None)

    def _no_items(self, rel_dir):
        """A folder that holds no items, and nothing under it does: a Docs folder, Attachments/, a skipped one. Not
        Comments/ (tm/comments.py): no items, but walked with them, so a comment is seen at the next quick poll and one
        this tab wrote is known as its own."""
        name = rel_dir.rsplit('/', 1)[-1]
        if self.structure.comments_folder and rel_dir.split('/', 1)[0] == self.structure.comments_folder:
            return False
        return name.startswith('.') or name in SKIP_DIRS or bool(self.full_structure.docs_container(rel_dir))

    def _md_entries(self, docs=False):
        """(abs path, stat key) of every .md where an item may be — under no hidden or skipped folder (SKIP_DIRS);
        `docs` too, those in the Docs folders (TSK-039): documents, never items, but their [[links]] are rewritten like
        any other's."""
        yield from self._md_of(self._entries(items_only=not docs), docs)

    def _md_of(self, entries, docs=False):
        """_md_entries of the walk `entries`: worked out once per walk (a write's reads share one)."""
        memo = self._md_memo
        if memo and memo[0] is entries and memo[1] == docs:
            return memo[2]
        top_docs = f'{self.full_structure.docs_folder}/' if not docs and self.full_structure.docs_folder else None
        out = []
        for rel, e in entries.items():
            if e.kind != 'file' or not rel.endswith('.md'):
                continue
            if top_docs and rel.startswith(top_docs):  # most documents, said fast (a vault may hold thousands)
                continue
            if any(p.startswith('.') or p in SKIP_DIRS for p in rel.split('/')):
                continue
            if not docs and self.full_structure.in_docs(rel):
                continue
            out.append((os.path.join(self.root, rel), (e.ino, e.mtime_ns, e.size)))
        self._md_memo = (entries, docs, out)
        return out

    def _walk_md(self, docs=False):
        """The paths of _md_entries."""
        return [path for path, _ in self._md_entries(docs)]

    def _load(self, path):
        """→ (cache key, fields, body, body_rev). The key comes from fstat on the open file, so it
        describes exactly the content read, even if the file is replaced in between. The body's
        hash is part of the cached parse: the list payload carries it without re-hashing every scan."""
        with open(path, encoding='utf-8', errors='replace') as f:
            st = os.fstat(f.fileno())
            key = (st.st_ino, st.st_mtime_ns, st.st_size)
            with self._cache_lock:
                hit = self._cache.get(path)
            if hit and hit[0] == key:
                return (key, *hit[1])
            text = f.read()
        fm_text, body = fm.split(text)
        parsed = (fm.parse(fm_text), body, body_rev(body))
        with self._cache_lock:
            self._cache[path] = (key, parsed)
        return (key, *parsed)

    def _read(self, path):
        return self._load(path)[1:3]

    def _load_walked(self):
        """A file's fields like _load, for a write's check: from the cache, without opening the file, when the write's
        walk of the item folders (fresh: tm/index.py before_write) has it with the stat key the cache read it at. A file
        that walk does not look at again (a Docs folder, Attachments/, a hidden one) is opened, as before."""
        entries = self._entries(items_only=True)
        head = self.root + os.sep

        def load(path):
            rel = path[len(head):] if path.startswith(head) else None
            e = entries.get(rel) if rel and self._walked_fresh(rel) else None
            if e is not None:
                with self._cache_lock:
                    hit = self._cache.get(path)
                if hit and hit[0] == (e.ino, e.mtime_ns, e.size):
                    return hit[1][0]
            return self._load(path)[1]
        return load

    def _walked_fresh(self, rel):
        """Whether a walk of the item folders (index keep=_no_items) looks at the file `rel` again: one under no hidden
        or skipped folder, and in no Docs folder."""
        parts = rel.split('/')
        return not any(p.startswith('.') or p in SKIP_DIRS for p in parts[:-1]) and not self.full_structure.in_docs(rel)

    def _body_links(self, rel):
        """The stems a file's body links to (wikilinks.targets), from the index: read again only when the file changed,
        and kept between runs. [] for a file that cannot be read (or iCloud has not downloaded)."""
        return self.index.value(rel, 'targets', lambda text: wikilinks.targets(fm.split(text)[1])) or []

    def graph(self):
        """The vault as a graph (tm/graph.py): its items and docs, and every link between them — their fields, their
        typed relations and the wikilinks in their bodies. → {nodes, edges}."""
        items = self.items()
        docs, mentions = [], {}
        for it in items:
            mentions[tm_graph.node_id(it)] = self._body_links(it['path'].replace(os.sep, '/'))
        for path in self._walk_md(docs=True):
            rel = self.rel(path).replace(os.sep, '/')
            if self.full_structure.in_docs(rel):
                docs.append(rel)
                mentions[rel] = self._body_links(rel)
        return tm_graph.build(items, self.structure, docs=docs, mentions=mentions)

    # ── the vault's guide for agents (tm/agentsmd.py) ────────────────────────
    def agents_info(self):
        """What AGENTS.md is written from: the structure's types (their ref, folder, statuses, parents, link fields),
        the projects, the relation kinds and the docs folders, as this vault has them."""
        items = self.items()
        pub = self.structure.public()
        scoped = set(pub.get('project_scoped') or ())
        numbered = self.numbered()
        types = []
        for name, t in self.structure.types.items():
            links = [(p['key'], list(p.get('types') or [])) for p in t.props or () if p.get('kind') in ('link', 'links')]
            types.append({'name': name, 'label': t.label, 'folder': t.folder or '', 'statuses': list(t.statuses),
                          'closed': list(self.structure.closed_of(name)), 'parents': list(t.parents), 'links': links,
                          'example': agentsmd._example_ref(items, name, t.prefix if t.has_id else '', numbered)})
        projects = [{'key': it['id'] or it['fields'].get('project_key') or it['title'], 'name': it['title'],
                     'folder': os.path.dirname(it['path']) if scoped else ''}
                    for it in items if it['type'] == 'project']
        bases_list, bases_count = self._bases_info()
        own = self.vault_settings()
        features_off = vaultsettings.features_off(own.get('disabled_features'), own.get('disabled_types'),
                                                  list(self.full_structure.types), own.get('enabled_features'))
        return {'structure': self.structure.id, 'label': self.structure.label, 'types': types, 'projects': projects,
                'responsible': 'responsible' not in features_off,
                'project_scoped': sorted(scoped), 'relation_kinds': self.structure.extras.get('relation_kinds') or {},
                'docs': [r['path'] for r in self.docs_roots() if r.get('exists')], 'default_texts': self.has_default_texts(),
                'bases': bases_list, 'bases_count': bases_count, 'boards': self._boards_info(),
                'comments_folder': self.structure.comments_folder,
                'agentic': agents_vocabulary() if {'agent', 'entity'} <= set(self.structure.types) else None,
                **self._gates_info(), 'workflow_guide': ' '.join(str(own.get('workflow_guide') or '').split())}

    def _gates_info(self):
        """What the guide says of the structure's gates (codec.transitions, codec.conditions), for the types this vault
        has on: {transitions: {type: {from: [to…]}}, conditions: [(types, reached, needs)]}. {} when its codec keeps
        none (the folder-per-type structures): their guide says nothing of gates, as before."""
        codec = self.structure.codec
        if not getattr(codec, 'transitions', None):
            return {}
        moves, off = self._vault_rules()  # this vault's moves and gates, not the factory's
        rows = getattr(codec, 'gate_rows', None)
        conds = [(ts, reached, needs) for g, ts, reached, needs in rows if g not in off] if rows else getattr(codec, 'conditions', None)
        on = self.structure.types
        return {'transitions': {t: {s: sorted(to) for s, to in moves[t].items()} for t in on if t in moves},
                'conditions': [(tuple(t for t in ts if t in on), reached, needs) for ts, reached, needs in conds or ()
                               if any(t in on for t in ts)]}

    AGENTS_BASES_MAX = 30  # bases the guide names one by one (it says how many more there are)

    def _bases_info(self):
        """([what each .base asks of a note: {path, views, properties, folders, tags, excludes, group_by, shows,
        error}], how many there are), sorted by path: what the vault's guide says about its indexes (bases.describe)."""
        rels = sorted((rel for rel, e in self._entries().items()
                       if e.kind == 'file' and rel.lower().endswith('.base') and self._listable(rel)), key=str.casefold)
        out = []
        for rel in rels[:self.AGENTS_BASES_MAX]:
            try:
                data = bases.parse_yaml(self.index.text(rel) or '')
                bases.Base(data, None)  # what the app would refuse to draw, the guide says it cannot read
                d = bases.describe(data)
            except bases.BaseError as e:
                d = bases.describe_empty(str(e))
            out.append({'path': rel, **d})
        return out, len(rels)

    def _boards_info(self):
        """[{name, columns: [names]}] of the custom boards this vault keeps (.task-manager/boards/*.json), by name; a
        file that cannot be read is left out."""
        folder = os.path.join(self.root, META_DIR, boards.DIR)
        try:
            names = sorted(f[:-5] for f in os.listdir(folder) if f.endswith('.json') and boards.NAME_RE.match(f[:-5]))
        except OSError:
            return []
        out = []
        for name in names:
            try:
                out.append({'name': name, 'columns': [c['name'] for c in self.custom_board(name)['columns']]})
            except StoreError:
                continue
        return out

    def agents_status(self):
        """Whether this vault keeps its guide for agents (AGENTS.md with the generated block), its CLAUDE.md, and the
        workflow guide it points to (Settings → Vaults)."""
        return {'on': agentsmd.is_on(self.root), 'file': agentsmd.FILE,
                'claude': os.path.exists(os.path.join(self.root, agentsmd.CLAUDE_FILE)),
                'workflow_guide': str(self.vault_settings().get('workflow_guide') or '')}

    def _guide_path(self, name):
        """AGENTS.md or CLAUDE.md at the vault's top, or None when it is a link: atomic_write writes through links (an
        item's file may be one, on purpose), and a guide merged into whatever a link points at could land outside the
        vault. A linked guide is the owner's own business: never read, written, merged or trashed here."""
        path = os.path.join(self.root, name)
        return None if os.path.islink(path) else path

    def _read_root_file(self, name):
        path = self._guide_path(name)
        if path is None:
            return ''
        try:
            with open(path, encoding='utf-8') as f:
                return f.read()
        except FileNotFoundError:
            return ''

    # ── default texts: what a new item's body starts as, per type (Settings → Vaults → Item types) ──
    def _default_texts_dir(self):
        return os.path.join(self.root, META_DIR, DEFAULT_TEXTS_DIR)

    def has_default_texts(self):
        """Whether this structure lets a vault set the body each type starts with (Projects: its codec's)."""
        return bool(self.structure.codec and hasattr(self.structure.codec, 'default_texts'))

    def default_texts(self):
        """{type: text} of every type this vault shows: the vault's own (.task-manager/templates/<type>.md) once it has
        them; before that, the ones it will be given (the structure's, seeded at its first write). '' is empty."""
        if not self.has_default_texts():
            return {}
        folder = self._default_texts_dir()
        if not os.path.isdir(folder):
            seeds = self.structure.codec.default_texts()
            return {t: seeds.get(t, '') for t in self.structure.types}
        out = {}
        for t in self.structure.types:
            try:
                with open(os.path.join(folder, f'{t}.md'), encoding='utf-8') as f:
                    out[t] = f.read()
            except FileNotFoundError:
                out[t] = ''
        return out

    def default_text(self, item_type):
        return self.default_texts().get(item_type, '')

    def has_kind_texts(self):
        """Whether a type's default text may differ by the kind of initiative the item is (Projects)."""
        return self.has_default_texts() and bool(self.structure.kinds) and hasattr(self.structure.codec, 'default_kind_texts')

    def default_kind_texts(self):
        """{type: {kind: text}} of every type this vault shows that may have a text per initiative kind
        (`kinds.text_kinds`): the vault's own (.task-manager/templates/<type>.<kind>.md), else the structure's it will
        be given at its next write. '' is none: an item of that kind starts with its type's text."""
        if not self.has_kind_texts():
            return {}
        folder = self._default_texts_dir()
        seeds = self.structure.codec.default_kind_texts()
        out = {}
        for t in self.structure.types:
            for k in kinds.text_kinds(t):
                try:
                    with open(os.path.join(folder, f'{t}.{k}.md'), encoding='utf-8') as f:
                        text = f.read()
                except FileNotFoundError:
                    text = seeds.get(t, {}).get(k, '')
                out.setdefault(t, {})[k] = text
        return out

    def _seed_default_texts(self):
        """The vault's default texts, from the structure's. A type's: once per vault, with its folder, never again once
        it exists, so a text the owner emptied or deleted stays so. A kind's: each one the folder lacks (a vault from
        before texts per kind gets them too); emptied, it stays, and an empty one means its type's text. Caller holds
        the write lock. → whether it wrote."""
        if not self.has_default_texts():
            return False
        folder = self._default_texts_dir()
        wrote = False
        if not os.path.isdir(folder):
            os.makedirs(folder, exist_ok=True)
            for t, text in self.structure.codec.default_texts().items():
                atomic_write(os.path.join(folder, f'{t}.md'), text)
            wrote = True
        if self.has_kind_texts():
            for t, by_kind in self.structure.codec.default_kind_texts().items():
                for k, text in by_kind.items():
                    path = os.path.join(folder, f'{t}.{k}.md')
                    if not os.path.exists(path):
                        atomic_write(path, text)
                        wrote = True
        return wrote

    def _body_or_default(self, item_type, body, kind=None):
        """A new item's body: the one sent ('' included), or, with None sent, the vault's text for its type and the
        initiative kind it is or is in (`kind`: `_text_kind`), else for its type (seeded at its first write). Caller
        holds the write lock."""
        if body is not None:
            return body
        self._seed_default_texts()
        own = self.default_kind_texts().get(item_type, {}).get(kind, '') if kind else ''
        return own if own.strip() else self.default_text(item_type)

    def _text_kind(self, item_type, vals, parent, r):
        """The initiative kind whose default text a new item starts with: an initiative's own (`vals`, as the rules
        settled it), or that of the initiative a story, a PRD or a plan hangs from (up its parents). None when the type
        has no texts per kind or the item is in no initiative."""
        if not self.has_kind_texts() or not kinds.text_kinds(item_type):
            return None
        fields = vals if item_type == 'initiative' else None
        it, hops = parent, 0
        while fields is None and it and hops < 6:
            if it['type'] == 'initiative':
                fields = it['fields']
                break
            up, it, hops = it['fields'].get('related_to'), None, hops + 1
            if up:
                try:
                    it = self.find(up)
                except StoreError:
                    it = None
        if fields is None:
            return None
        pf = (r.projects.get(fields.get('project')) or {}).get('fields') or {}
        return kinds.initiative_kind_of(fields, pf).id

    @writes_files
    def seed_default_texts(self):
        """The vault's default texts, written into it if it has none yet (server start, App.migrate). → whether it wrote."""
        return self._seed_default_texts()

    @writes_files
    def set_default_text(self, item_type, text, kind=None):
        """Settings → Vaults → Default texts: the body a new item of `item_type` starts with in this vault; with `kind`,
        the one it starts with when it is, or is in, an initiative of that kind. '' empties it (the file stays, empty,
        so the structure's text never comes back; an empty kind's text means its type's). → every type's text now."""
        if not self.has_default_texts():
            raise StoreError(400, f'a {self.structure.label} vault has no default texts to set')
        if item_type not in self.full_structure.types:
            raise StoreError(400, f'unknown type: {item_type}')
        if not isinstance(text, str):
            raise StoreError(400, 'text must be a string')
        name = item_type
        if kind:
            if not self.has_kind_texts() or kind not in kinds.text_kinds(item_type):
                raise StoreError(400, f'a {item_type} has no default text for initiatives of kind {kind}')
            name = f'{item_type}.{kind}'
        self._seed_default_texts()
        text = text.replace('\r\n', '\n').strip('\n')
        atomic_write(os.path.join(self._default_texts_dir(), f'{name}.md'), text + '\n' if text else '')
        return self.default_texts()

    def vault_settings(self):
        """What this vault keeps about itself (tm/vaultsettings.py): {} when it keeps nothing yet."""
        return vaultsettings.read(self.root) or {}

    @writes_files
    def save_vault_settings(self, changes):
        """Write the vault's own settings: `changes` replaces those keys (tm/vaultsettings.KEYS), and every other key the
        file holds is kept as it is. A plain file of .task-manager, so it is allowed on a vault that does not match its
        structure too (it is how what it shows is put right). → the settings now."""
        now = {**self.vault_settings(), **{k: v for k, v in changes.items() if k in vaultsettings.KEYS}}
        path = vaultsettings.path(self.root)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(path, json.dumps(now, indent=2, ensure_ascii=False) + '\n')
        return now

    @writes
    def set_agents_md(self, on):
        """Turn the guide on (AGENTS.md gets the generated block, its own text kept; CLAUDE.md gets `@AGENTS.md` when
        the vault has none, and .task-manager/ gets the CLI's shim the block names) or off (the block goes, and the
        shim with it; a file left empty goes to the files' trash, and so does a CLAUDE.md that only pointed at it)."""
        path = self._guide_path(agentsmd.FILE)
        if path is None:  # not the vault's own file: on is refused, off has nothing of ours to take away
            if on:
                raise StoreError(409, f'{agentsmd.FILE} at the top of this vault is a link: the app does not write through it')
            return self.agents_status()
        existing = self._read_root_file(agentsmd.FILE)
        if on:
            vaultshim.write(self.root)  # the CLI the block names: in the vault, so its path is the same everywhere
            text = agentsmd.merge(existing, agentsmd.render(self.agents_info()))
            if text != existing:
                atomic_write(path, text)
            claude = os.path.join(self.root, agentsmd.CLAUDE_FILE)
            # lexists, not exists: a link whose target is missing counts too. atomic_write resolves the path first, so
            # such a link would make it create the target, wherever it points (outside the vault).
            if not os.path.lexists(claude):
                try:
                    atomic_write(claude, agentsmd.CLAUDE_LINE + '\n', exclusive=True)
                except FileExistsError:
                    pass  # made by someone else in between: theirs, never touched
        elif agentsmd.block_of(existing) is not None:
            rest = agentsmd.strip(existing)
            if rest.strip():
                atomic_write(path, rest)
            else:
                self.delete_path(agentsmd.FILE)
            if self._guide_path(agentsmd.CLAUDE_FILE) and self._read_root_file(agentsmd.CLAUDE_FILE).strip() == agentsmd.CLAUDE_LINE:
                self.delete_path(agentsmd.CLAUDE_FILE)
        if not on:
            vaultshim.remove(self.root)  # of .task-manager/, so not through the files' trash
        return self.agents_status()

    @writes
    def refresh_agents_md(self):
        """Write the guide again when what it says changed (a project, a type, a status). Nothing when the vault keeps
        none, or nothing changed. → whether it wrote the guide.

        The shim is put back first, whether or not the block changed: that is how a vault written by an older version,
        or one that lost the file, gets the CLI the block names."""
        path = self._guide_path(agentsmd.FILE)
        existing = self._read_root_file(agentsmd.FILE)
        old = agentsmd.block_of(existing)
        if path is None or old is None:
            return False
        vaultshim.write(self.root)
        new = agentsmd.render(self.agents_info())
        if new == old:
            return False
        atomic_write(path, agentsmd.merge(existing, new))
        return True

    # ── structure ────────────────────────────────────────────────────────────
    def check(self, docs=True):
        """Whether the vault matches its structure (tm/structures/check.py, or the structure's own checker), read
        through this store's cache. `docs` False (the check before every write): what is in the Docs folders is not
        read, as it only gives warnings — the answer's `ok` is the same."""
        load = self._load_walked() if getattr(_writing, 'depth', 0) > 0 else (lambda path: self._load(path)[1])
        full = self.full_structure  # a type turned off is still a valid file on disk: never a mismatch
        if full.checker:
            return full.checker(self.root, load=load, docs=docs)
        return check_structure(self.root, full.check_spec(self.folders, SKIP_DIRS), load=load)

    # ── a structure with its own file format (Structure.codec) ───────────────
    def _type_of(self, rel, fields):
        """The item type of a file (or 'worklog'), from its `type:` or, in a structure with a codec, its own way."""
        codec = self.structure.codec
        return codec.classify(rel, fields) if codec else fields.get('type')

    def _decoded(self, rel, fields):
        """A file's fields as the app's: as they are, or through the structure's codec (links still unresolved). A
        folder-per-type file still naming a key by its first name (`redmine_id`) is read under its new one
        (traits.RENAMED_KEYS); the file is renamed on its next save, or by tools/migrate_ticket_keys.py."""
        codec = self.structure.codec
        if codec:
            return codec.decode(rel, fields)
        old = [k for k in RENAMED_KEYS if k in fields and RENAMED_KEYS[k] not in fields]
        if not old:
            return fields
        fields = dict(fields)
        for k in old:
            fields[RENAMED_KEYS[k]] = fields.pop(k)
        return fields

    def _resolver(self):
        """Who is who in the vault right now (the codec's stems ↔ keys, projects): of the last walk's items, worked out
        once per walk (nothing changes a Resolver once made)."""
        return self._resolver_of(self._items_memo())

    def _resolver_of(self, memo):
        if 'resolver' not in memo:
            memo['resolver'] = self.structure.codec.resolve([_copy_item(it) for it in memo['items']])
        return memo['resolver']

    def _resolved(self, it, memo):
        """One item of the memo `memo` (_items_memo) as find returns it: a copy, its links resolved like a scan's."""
        out = _copy_item(it)
        if self.structure.codec:
            self.structure.codec.apply(out['fields'], self._resolver_of(memo))
        return out

    def items_raw(self):
        """The items of a scan, before a codec resolves their links (scan() resolves them itself)."""
        return self._scan(resolve=False)[0]

    def _disk_values(self, it, values, text, stamp=None, resolver=None):
        """`values` as the keys to write into the item's file: as they are, or through the structure's codec."""
        codec = self.structure.codec
        if not codec:
            return values
        raw = fm.parse(fm.split(text)[0])
        return codec.encode(it['type'], values, raw, resolver or self._resolver(), stamp=stamp, current=it['fields'])

    def create_missing_folders(self):
        """Create the folders the structure is missing, and nothing else: only when they are the vault's only
        problem, only the ones the check names (never a path from the request), one level at a time, and never
        over something that appeared there meanwhile. No file is written, moved or removed. → the new check."""
        with self._lock:
            result = self.check()
            if result['ok']:
                return result
            if not result['can_create_folders']:
                raise StoreError(409, 'Creating folders would not fix this vault: see what else does not match.', check=result)
            for rel in result['missing_folders']:
                target = self.abs(rel)  # stays inside the root
                parts = os.path.relpath(target, self.root).split(os.sep)
                for i in range(1, len(parts) + 1):
                    path = os.path.join(self.root, *parts[:i])
                    if os.path.isdir(path) and not os.path.islink(path):
                        continue
                    if os.path.lexists(path):
                        raise StoreError(409, f'Something that is not a folder is in the way: {self.rel(path)}', check=result)
                    os.mkdir(path)
            return self.check()

    def _defaults(self, item_type, defaults):
        """`defaults` for a new `item_type`: a status it may have (an agent starts as an Idea, not in the Backlog)."""
        statuses = self.structure.statuses_of(item_type)
        if defaults.get('status') and statuses and defaults['status'] not in statuses:
            defaults = {**defaults, 'status': statuses[0]}
        return defaults

    def _valid(self, item_type, values):
        """`values` as a `item_type` of this structure may carry them, checked (allowed_values, then validate)."""
        return validate(allowed_values(item_type, values, self.structure), self.structure, item_type)

    def _default_lists(self):
        """The board before it is edited: one list per status of the structure."""
        return DEFAULT_LISTS if self.full_structure is FOLDER_PER_TYPE else [{'id': s.lower(), 'name': s, 'status': s} for s in self.structure.statuses]

    # ── scan ─────────────────────────────────────────────────────────────────
    def _item(self, path, key, fields, body, brev):
        marks = CHECK_RE.findall(body)
        stem = os.path.splitext(os.path.basename(path))[0]
        # A project without an id of its own (Ticketing: its note has none) is known by its key (ACME): its work log,
        # its relations and its pins name it by that. Its item key stays its path, as before.
        ident = fields.get('id') or (str(fields.get('project_key') or '').strip() or None if fields['type'] == 'project' else None)
        aliases = fields.get('aliases')
        return {
            'id': ident,
            'key': fields.get('id') or self.rel(path),
            # How the page draws the id: a short id with its type's prefix (TSK-482), any other as it is.
            'ref': self.structure.ref(fields['type'], ident),
            # Its ids from before (short ids, a structure's migration): an old link or branch still finds it (find).
            'aliases': [str(a) for a in aliases if a] if isinstance(aliases, list) else [],
            'type': fields['type'],
            'title': str(fields.get('subject') or fields.get('title') or fields.get('url') or stem),
            'path': self.rel(path),
            'rev': file_rev(key),
            # When its file last changed (epoch seconds), here or in Obsidian: the time a day-only `updated_date` lacks.
            'mtime': key[1] // 1_000_000_000,
            'body_rev': brev,
            'fields': fields,
            'checklist': {'done': sum(1 for m in marks if m != ' '), 'total': len(marks)},
        }

    def scan(self):
        """Return (items, worklog_days). Worklog days are {date: (path, fields)}."""
        return self._scan()

    def _scan(self, resolve=True, hidden_too=False):
        """`hidden_too`: also the items of the types this vault turned off, for what must see every file (ids, and
        the children a delete unlinks); never for what is shown."""
        memo = self._items_memo(hidden_too)
        items = [_copy_item(it) for it in memo['items']]  # resolving fills in their fields: never the memo's
        codec = self.structure.codec
        if resolve and codec:  # links among what was read (with hidden_too, the hidden items too)
            if hidden_too:
                codec.resolve(items)
            else:  # the walk's resolver (_resolver), made from these same items
                r = self._resolver_of(memo)
                for it in items:
                    codec.apply(it['fields'], r)
        return items, dict(memo['days'])

    def _items_memo(self, hidden_too=False):
        """The items of the vault's last walk, read once: {'items' (decoded, links unresolved), 'days', and, worked
        out when first asked, 'resolver' and 'by_key'}. The index hands out the same walk object for as long as nothing
        in the item folders changed (tm/index.py refresh), so a write's five or six reads of every item — find, the
        resolver, next_id… — are one, and so are a page's reads between two changes."""
        entries = self._entries(items_only=True)
        structure = self.full_structure if hidden_too else self.structure
        memo = self._memo
        if memo and memo['entries'] is entries and memo['structure'] is structure:
            return memo
        items, days = self._read_items(structure.types, entries)
        memo = {'entries': entries, 'structure': structure, 'items': items, 'days': days}
        if not hidden_too:
            self._walks += 1
            memo['walk'] = self._walks
            self._memo = memo
        return memo

    def _read_items(self, types, entries):
        """(decoded items of `types`, worklog days) of the walk `entries`. A file is opened only when its stat key
        changed, and decoded only then too: after a write, a new walk decodes the one file the write changed."""
        items, days = [], {}
        live = set()
        structure, full = self.structure, self.full_structure
        for path, stat_key in self._md_of(entries):
            live.add(path)
            with self._cache_lock:
                done = self._decoded_files.get(path)
            if done and done[0] == stat_key and done[1] is structure:
                t, value = done[2], done[3]
            else:
                with self._cache_lock:
                    hit = self._cache.get(path)
                try:  # unchanged since it was read (its stat key, from the index's walk): no need to open it again
                    key, fields, body, brev = (stat_key, *hit[1]) if hit and hit[0] == stat_key else self._load(path)
                except OSError:
                    continue
                rel = self.rel(path)
                t = self._type_of(rel, fields)
                if t in full.types:  # a type turned off too: hidden_too reads it
                    value = self._item(path, key, self._decoded(rel, fields), body, brev)
                elif t == 'worklog' and DATE_RE.match(str(fields.get('date') or '')):
                    value = (str(fields['date']), fields)
                else:
                    value = None
                with self._cache_lock:
                    self._decoded_files[path] = (key, structure, t, value)
            if value is None:
                continue
            if t in types:
                items.append(value)
            elif t == 'worklog':
                days[value[0]] = (path, value[1])
        with self._cache_lock:  # pop, not del: another scan may have dropped it already
            for stale in [p for p in self._cache if p not in live]:
                self._cache.pop(stale, None)
            for stale in [p for p in self._decoded_files if p not in live]:
                self._decoded_files.pop(stale, None)
        return items, days

    def _type_off(self, item_type):
        """Why an item of that type cannot be made here: turned off in this vault, or not a type of its structure."""
        if item_type in self.full_structure.types:
            return f"{self.full_structure.types[item_type].plural} are turned off in this vault (Settings → Vaults)"
        return f'unknown type: {item_type}'

    def _hidden_ids(self):
        """The ids of the items of the types this vault turned off: still used, so never handed out again."""
        if set(self.structure.types) == set(self.full_structure.types):
            return []
        shown = {it['key'] for it in self._scan(resolve=False)[0]}
        return [it['fields'].get('id') for it in self._scan(resolve=False, hidden_too=True)[0] if it['key'] not in shown]

    def items(self):
        return self.scan()[0]

    def items_of(self, types):
        """(the items of `types` only, the number of the walk they were read in): the page loads a vault a stage at a
        time (TSK-128, boot_order), each item's links resolved against the whole walk as items() resolves them, so
        a task still names its initiative before the initiatives come. Two stages that got two numbers read two walks
        (a write came between): the page then reads every item again."""
        memo = self._items_memo()
        wanted = set(types)
        return [self._resolved(it, memo) for it in memo['items'] if it['type'] in wanted], memo['walk']

    @staticmethod
    def _sole_alias(it, clash):
        """An alias of `it` that no other item answers to — the prefixed form a migration writes
        (`ACME/ERR-001`) — or None when every one of its aliases is shared."""
        return next((a for a in it['aliases'] if a not in clash), None)

    def find(self, key):
        """The item of `key`: its id or path (its key); else its ref as drawn (TSK-482), else one of its old ids
        (aliases: ACME-INI-001). A ref whose prefix is not its type's is a 404 that names the right one.

        That order is the precedence, and each step of it is a decision, not an accident of lookup:

        - an id or a path is exact;
        - a **live ref wins over an old id**. A vault that absorbed several id series has items whose ref is
          another item's former name (`INI-7` can be an initiative of its own AND what a story used to be
          called): the thing that is called that today answers;
        - an old id answers **only when it names one item**. Folding several series into one vault makes old
          ids collide — `ERR-001` was both `ACME/ERR-001` and `OTHER/ERR-001` — and there the table used to keep
          whichever item the walk reached first. That answered confidently with an arbitrary item, which is
          worse than not answering: nobody checks an answer. So a shared old id raises 409 and lists the
          candidates by a name that is unique.
        """
        memo = self._items_memo()
        if 'by_key' not in memo:  # the three passes find always made, each a lookup: the first item to claim a key keeps it
            exact, refs, olds, clash = {}, {}, {}, {}
            for it in memo['items']:
                for name, table in ((it['id'], exact), (it['path'], exact), (it['ref'], refs)):
                    if name is not None:
                        table.setdefault(name, it)
                for name in it['aliases']:  # an old id is the one key two items can legitimately carry
                    if name is None:
                        continue
                    first = olds.setdefault(name, it)
                    if first is not it:
                        clash.setdefault(name, [first]).append(it)
            memo['by_key'] = (exact, refs, olds, clash)
        exact, refs, olds, clash = memo['by_key']
        k = str(key or '').strip()
        try:
            it = exact.get(key) or refs.get(k)  # its id or path as given; else its ref
        except TypeError:  # a key that is no string (a list from a request): no item has it
            it = None
        if it is None and k in clash:
            raise StoreError(409, f'{k} is an old id that {len(clash[k])} items answer to: '
                                  + '; '.join(f"{c['ref']} (as {self._sole_alias(c, clash) or c['ref']})"
                                              for c in clash[k])
                                  + '. Name one of those: an old id that means two things cannot pick for you.')
        it = it or olds.get(k)  # else an old id, when it names a single item
        if it:
            return self._resolved(it, memo)
        number = self.structure.number_of(k)
        same = next((it for it in memo['items'] if number and it['id'] == number), None)
        if same:
            raise StoreError(404, f"item not found: {k} ({number} is {same['ref']})")
        raise StoreError(404, f'item not found: {key}')

    def next_id(self, item_type, items=None, days=None, project=None):
        """One past the highest number this prefix has ever used. An id is never handed out twice: old
        work-log entries would attach to the new item. So besides the live items it counts the ids
        kept in converted_from (a converted inbox item), the trash (a restore must find its id free),
        the work log, and the high-water mark in ids.json, which remembers what was purged from the
        trash or deleted by hand. Callers hold the lock and record the new id with _mark_ids."""
        if items is None:
            items, days = self.scan()
        elif days is None:
            days = self.scan()[1]
        used = [*(it['id'] for it in items), *(it['fields'].get('converted_from') for it in items), *self._trashed_ids(), *self._hidden_ids(),
                *(e.get('id') for _, f in days.values() for e in f.get('entries') or [] if isinstance(e, dict))]
        if self._numbered(used):  # short ids: one counter for the whole vault, whatever the type
            top = self._id_marks().get(NUMBER_MARK, 0)
            for u in used:
                if self.structure.is_number(u):
                    top = max(top, int(u))
            return str(top + 1)
        prefix = self.structure.prefix_for(item_type, project)  # HB-SUP in a Ticketing project, TSK otherwise
        top = self._id_marks().get(prefix, 0)
        for u in used:
            parsed = self.structure.parse_id(u)
            if parsed and parsed[0] == prefix:
                top = max(top, parsed[1])
        return self.structure.format_id(prefix, top + 1)

    def _ids_path(self):
        return os.path.join(self.root, META_DIR, IDS_FILE)

    def numbered(self):
        """Whether this vault gives short ids (a number per item, plans/short-ids.md)."""
        items, days = self.scan()
        return self._numbered([*(it['id'] for it in items), *self._trashed_ids(),
                               *(e.get('id') for _, f in days.values() for e in f.get('entries') or [] if isinstance(e, dict))])

    def _numbered(self, used):
        """Short ids or long ones, from `used` (every id the vault has handed out). A vault numbers its items when its
        structure does and: ids.json keeps the number's mark, or it already has a numbered item, or it is new (no
        ids.json, no long id anywhere). A vault with long ids keeps them until tools/migrate_short_ids.py moves it."""
        if not self.structure.numbered:
            return False
        marks, _ = self._read_id_marks()
        if NUMBER_MARK in marks or any(self.structure.is_number(u) for u in used):
            return True
        return not os.path.exists(self._ids_path()) and not any(self.structure.parse_id(u) for u in used)

    def _id_marks(self):
        """{prefix: highest number used}. Missing or unreadable means {}: next_id still counts every
        other source, and the next _mark_ids writes a good file again."""
        marks, _ = self._read_id_marks()
        return marks

    def _read_id_marks(self):
        """({prefix: number}, readable). A file that is missing is fine (nothing recorded yet); one that is there but
        cannot be read is not: the caller must not write it back with a single prefix in it."""
        try:
            with open(self._ids_path(), encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            return {}, True
        except (OSError, ValueError):
            return {}, False
        if not isinstance(data, dict):
            return {}, False
        return {k: v for k, v in data.items() if isinstance(v, int) and not isinstance(v, bool) and v > 0}, True

    def _rebuild_id_marks(self):
        """The marks as every other source remembers them: live items, converted_from, the trash and the work log."""
        items, days = self.scan()
        used = [*(it['id'] for it in items), *(it['fields'].get('converted_from') for it in items), *self._trashed_ids(), *self._hidden_ids(),
                *(e.get('id') for _, f in days.values() for e in f.get('entries') or [] if isinstance(e, dict))]
        marks = {}
        for u in used:
            parsed = (NUMBER_MARK, int(u)) if self.structure.is_number(u) else self.structure.parse_id(u)
            if parsed and parsed[1] > marks.get(parsed[0], 0):
                marks[parsed[0]] = parsed[1]
        return marks

    @writes
    def _mark_ids(self, ids):
        """Raise the high-water mark to cover `ids` (callers hold the lock). Done before the item is
        written: if the write then fails, a number is skipped, which is harmless; the other order could
        leave an item on disk that ids.json does not know about."""
        marks, readable = self._read_id_marks()
        changed = False
        if not readable:  # a damaged ids.json: start from what everything else knows, for every prefix, and keep the bad file
            marks, changed = self._rebuild_id_marks(), True
            try:
                os.replace(self._ids_path(), self._ids_path() + '.damaged')
            except OSError:
                pass
        for used in ids:
            parsed = (NUMBER_MARK, int(used)) if self.structure.is_number(used) else self.structure.parse_id(used)
            if parsed and parsed[1] > marks.get(parsed[0], 0):
                marks[parsed[0]] = parsed[1]
                changed = True
        if changed:
            os.makedirs(os.path.dirname(self._ids_path()), exist_ok=True)
            atomic_write(self._ids_path(), json.dumps(marks, indent=2, sort_keys=True) + '\n')

    # ── items ────────────────────────────────────────────────────────────────
    def read(self, key):
        it = self.find(key)
        # Fields, revs and body from one read of the file: a body newer than its rev would let a
        # stale editor overwrite it without a conflict. (Same path as the scan: a cache hit.)
        path = os.path.join(self.root, it['path'])
        k, fields, body, brev = self._load(path)
        if self._type_of(it['path'], fields) not in self.structure.types:  # changed into something else since the scan
            raise StoreError(404, f'item not found: {key}')
        fields = self._decoded(it['path'], fields)
        if self.structure.codec:
            fields = self.structure.codec.apply(fields, self._resolver())
        return {**self._item(path, k, fields, body, brev), 'body': shown_body(body)}

    @writes
    def create(self, item_type, subject, values=None, body=None):
        """A new item. `body` None: the vault's default text for its type (Projects: Settings → Vaults → Item types;
        a folder-per-type structure: the type's own sections); '' or any text: that, as given."""
        if item_type not in self.structure.types:
            raise StoreError(400, self._type_off(item_type))
        subject = (subject or '').strip()
        given = dict(values or {})  # a Ticketing project is created from fields its card never edits (its key)
        values = self._valid(item_type, values)
        # A link shared with no title of its own (Inbox → share) is kept with none: its link says what it is, and the
        # lists draw that until it gets a subject. Only for a type with a link, in a structure that names a file by its
        # ref (Projects).
        if not subject and not (self.structure.codec and str(values.get('url') or '').strip()):
            raise StoreError(400, 'subject is required')
        if self.structure.codec:
            return self._first_version(self._create_coded(item_type, subject, values, body, given))
        with self._lock:
            self._check_project(item_type, values, new=True)
            if values.get('related_to'):
                self._check_relation({'id': None, 'type': item_type}, values['related_to'])
            if values.get('relations'):
                self._check_relations({'id': None}, values['relations'])
            self._settle_relation_kinds({'id': None, 'type': item_type, 'fields': {}}, values)
            item_id = self.next_id(item_type)
            self._mark_ids([item_id])
            stamp = now_stamp()
            fields = {'id': item_id, 'type': item_type, 'subject': subject}
            defaults = self._defaults(item_type, {**FIELD_DEFAULTS, **self.structure.defaults})
            for k in self.structure.types[item_type].fields:
                fields[k] = values.get(k, defaults.get(k))
            fields.update({k: v for k, v in values.items() if k not in fields})
            if fields.get('status') in self.structure.closed_of(item_type):
                fields['completed_at'] = stamp
            if fields.get('resolution'):
                fields['resolved_at'] = stamp
            fields['created_at'] = stamp
            fields['updated_at'] = stamp
            self._remember_people(fields)
            self._remember_labels(fields.get('labels'))
            folder = self.abs(self.folders[item_type])
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f'{item_id}-{slugify(subject)}.md')
            # Nothing typed: the type's own sections, if it has them (an agent's Purpose, Inputs…).
            body = body if (body or '').strip() else self.structure.types[item_type].body
            atomic_write(path, fm.build(fields, body), exclusive=True)
        return self._first_version(self.read(item_id))

    # ── writes in a structure with its own file format (Structure.codec) ─────
    def _create_coded(self, item_type, subject, values, body, given=None, number=None, lead=None):
        """A new item as its structure's template, filled in (a Ticketing ticket: `<ID> <Title>.md` in its project).
        `number`: the short id it keeps (an inbox item converted), instead of a new one. `lead`: text that goes before
        its default text (what an inbox item captured), with `body` None."""
        codec = self.structure.codec
        tdef = self.structure.types[item_type]
        with self._lock:
            r = self._resolver()
            if 'sidebar' in tdef.fields:
                # Written either way, never left out: a file without the key is a favourite (one from before the
                # default changed, store.py FIELD_DEFAULTS), and a codec writes only the keys it is given. Here rather
                # than in `create`, so that every way in is covered: an inbox item converted (`_convert_coded`) too.
                values = {'sidebar': False, **values}
            if item_type == 'project':
                return self._create_project(subject, given or {}, r, body, values)
            project = values.get('project') or None
            scoped = item_type in self.structure.extras.get('project_scoped', ())
            # A ticket may be in no project (its type's folder at the vault's top); a sub-document (a plan, an analysis…)
            # is in its item's, none included, or, hanging from nothing, in one it is given.
            leaves = item_type in self.structure.extras.get('leaves_project', ())
            parent = None
            if values.get('related_to'):
                self._check_relation({'id': None, 'type': item_type}, values['related_to'])
                parent = self.find(values['related_to'])
                if scoped and (not project or not leaves):
                    project = parent['fields'].get('project') or None
            if values.get('relations'):
                self._check_relations({'id': None}, values['relations'])
            if project and project not in r.projects:
                raise StoreError(400, f'unknown project: {project}')
            if scoped and not project and not leaves and not parent:
                known = ', '.join(sorted(r.projects)) or 'none yet: create one first'
                raise StoreError(400, f'a {tdef.label.lower()} lives in its item\'s project, or in one: choose either ({known})')
            self._check_initiative_has(item_type, parent, r)
            if scoped and project:
                self._check_project_has(item_type, project, r)
            elif scoped:
                self._check_root_home(item_type, r)
            if item_type in self.structure.extras.get('needs_parent', ()) and not parent:
                raise StoreError(400, f'a {tdef.label.lower()} hangs from {self._parents_text(item_type)}: choose it in Parent')
            values = {**values, 'project': project} if project or scoped else values
            dup = self._rule('duplicate_of', item_type, values, self.items())
            if dup:  # the same problem again (an open support ticket with this signature): one more occurrence
                return self.read(self._rule('add_occurrence', dup, lead if body is None else body, r, now_stamp()))
            item_id = (number or self.next_id(item_type, project=project)) if tdef.has_id else None
            if item_id:
                self._mark_ids([item_id])
            stamp = now_stamp()
            vals = {k: v for k, v in self._defaults(item_type, self.structure.defaults).items() if k in tdef.fields and k not in values}
            vals.update(values)
            vals = self._ticket_rules_on_create(item_type, vals, r, stamp)
            vals['created_at'] = vals['updated_at'] = stamp
            body = self._body_or_default(item_type, body, self._text_kind(item_type, vals, parent, r))
            if lead and lead.strip():
                body = '\n\n'.join(x.strip() for x in (lead, body) if x and x.strip())
            rel, text = codec.new_file(item_type, subject, vals, body, r, item_id, stamp, parent=parent)
            path = self.abs(rel)
            if os.path.exists(path):
                raise StoreError(409, f'already exists: {rel}')
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self._remember_people(vals)
            self._remember_labels(vals.get('labels'))
            atomic_write(path, text, exclusive=True)
        return self.read(item_id or rel)

    def _parents_text(self, item_type):
        """What a type may hang from, in words: 'an initiative', 'an initiative, a story or a support'."""
        names = [self.structure.types[t].label.lower() for t in self.structure.types[item_type].parents if t in self.structure.types]
        named = [f"{'an' if n[0] in 'aeiou' else 'a'} {n}" for n in names] or ['another item']
        return named[0] if len(named) == 1 else f"{', '.join(named[:-1])} or {named[-1]}"

    def _create_project(self, name, given, r, body=None, values=None):
        """A project: its folder and its note (`00 <Name>.md`, fileClass Ticket Project). What the create form filled
        in (its settings, sessions, labels, links…: `values`, validated) is written in its note. Its type folders are
        made each with its first file: what it holds follows from its initiatives' kinds (tm/structures/kinds.py)."""
        codec = self.structure.codec
        key = str(given.get('project_key') or '').strip().upper()
        if not re.match(r'^[A-Z]{2,4}$', key):
            raise StoreError(400, 'a project needs a key of 2 to 4 capital letters (project_key)')
        if key in r.projects:
            raise StoreError(409, f'the key {key} is taken by the project {r.projects[key]["name"]}')
        # The kind its initiatives read when they say none, as a project said it before kinds moved to initiatives:
        # never asked by the page, kept for a script (tools/vault.py) that still names one.
        legacy = self.structure.extras.get('legacy_kind_key')
        said = str(given.get(legacy) or '').strip() if legacy else ''
        if said and said not in self.structure.kinds:
            raise StoreError(400, f"{legacy} must be {' or '.join(self.structure.kinds)}")
        stamp = now_stamp()
        vals = {k: v for k, v in (values or {}).items() if k not in ('project', 'project_key', legacy)}
        vals = self._ticket_rules_on_create('project', vals, r, stamp)
        self._remember_labels(vals.get('labels'))
        rel, text = codec.new_file('project', name, vals, self._body_or_default('project', body), r, None, stamp)
        top = os.path.dirname(rel)
        self._check_project_folder(top)
        folder = self.abs(top)
        text = fm.patch(text, {'project_key': key, **({legacy: said} if said else {})})
        os.mkdir(folder)
        atomic_write(self.abs(rel), text, exclusive=True)
        return self.read(rel)

    def _check_project_folder(self, top, was=None):
        """A project's folder may be named `top`: not a top folder of the structure's own (Tasks/, Docs/, or where the
        tickets in no project live: Initiatives/…) — refused whether it is there yet or not, in any case (a Mac's disk
        does not tell them apart) — and not a folder already there, unless it is `was` itself (a rename that only
        changes its case)."""
        own = {*self.structure.docs_not_projects, self.structure.docs_folder}
        if top.casefold() in {f.casefold() for f in own}:
            raise StoreError(400, f'"{top}" is one of the vault\'s own folders (the tickets in no project and the app\'s '
                                  'own types are kept in them): give the project another name')
        if os.path.lexists(self.abs(top)) and not (was and _same_file(self.abs(was), self.abs(top))):
            raise StoreError(409, f'already exists: {top}')

    def _filed_under(self, key, new_type, values):
        """An inbox item's own "Related to" (`file_under`) becomes the converted item's parent (`related_to`) when the
        new type can hang from it. A value given with the conversion wins; one the new type cannot take is dropped."""
        values = dict(values or {})
        inbox = self.structure.types.get('inbox')
        if values.get('related_to') or not inbox or 'file_under' not in inbox.fields:
            return values
        under = self.find(key)['fields'].get('file_under')
        if not under:
            return values
        try:
            target = self.find(under)
        except StoreError:
            return values  # it was deleted since: the item converts unrelated
        if target['type'] in self.structure.types[new_type].parents:
            values['related_to'] = target['id']
        return values

    def _convert_coded(self, key, new_type, values):
        """An inbox item becomes a ticket: a new file from the type's template (title, body, links and labels
        carried over, `converted_from` keeping the inbox id), then the inbox file goes."""
        with self._lock:
            it = self.find(key)
            if it['type'] != 'inbox':
                raise StoreError(400, f"only inbox items convert, not a {it['type']}")
            src = self.abs(it['path'])
            _, body = self._read(src)
            old = it['fields']
            carried = {k: old[k] for k in ('url', 'url_label', 'links', 'labels', 'attachments') if old.get(k)}
            body = '\n'.join(line for line in body.strip().split('\n') if line.strip() not in ('## Related', '-', '- ')).strip()
            if body == it['title']:
                body = ''  # an inbox note's body was its title once (the old template): nothing more was written
            # What was captured goes first, then the new type's default text in this vault (a story's sections…, its
            # initiative kind's if it has one): `lead`.
            if it['id']:
                self._mark_ids([it['id']])
            if self.structure.is_number(it['id']):  # a short id stays: INB-482 becomes TSK-482, its old ref an alias
                aside = src + '.converting'  # out of the scan while its number moves to the new file; back if that fails
                os.replace(src, aside)
                try:
                    new = self._create_coded(new_type, it['title'], {**carried, **values, 'aliases': [it['ref']]}, None, number=it['id'], lead=body)
                except BaseException:
                    os.replace(aside, src)
                    raise
                os.remove(aside)
            else:
                new = self._create_coded(new_type, it['title'], {**carried, **values, 'converted_from': it['id']}, None, lead=body)
                os.remove(src)
            self._move_comments(it, new)
        return new

    def _check_project_has(self, item_type, project, r, items=None, bringing=()):
        """A ticket of a project's own folders is made (or moved in) only where its type has a home
        (tm/structures/kinds.py): a support ticket or a hotfix in a project with a delivering initiative, counting
        `bringing` (the fields of initiatives moving in with it). A 400 that says which."""
        if not self.structure.kinds:
            return
        items = items if items is not None else self.items()
        inis = [i['fields'] for i in items if i['type'] == 'initiative' and i['fields'].get('project') == project]
        if kinds.project_has(item_type, r.projects[project]['fields'], [*inis, *bringing]):
            return
        plural = self.structure.types[item_type].plural
        raise StoreError(400, f'project {project} takes no new {plural}: they come with a product or agentic system '
                              f'initiative (Kind of one of its initiatives)')

    def _check_initiative_has(self, item_type, parent, r):
        """A story, a PRD or a plan hangs from an initiative only if it delivers (its kind: product or agentic system).
        A 400 that says which."""
        if not self.structure.kinds or not parent or parent['type'] != 'initiative':
            return
        pf = (r.projects.get(parent['fields'].get('project')) or {}).get('fields') or {}
        if not kinds.initiative_has(item_type, parent['fields'], pf):
            label = self.structure.types[item_type].label.lower()
            raise StoreError(400, f"{parent.get('ref') or parent['key']} is a simple initiative: a {label} hangs from a product or agentic "
                                  f"system one (widen its Kind first)")

    def _check_root_home(self, item_type, r):
        """A ticket in no project lives in its type's folder at the vault's top (Initiatives/): never inside a project
        from before that rule whose folder has that name (a 409 that says which)."""
        top = self.structure.codec.folder_of(item_type, None, r).split('/')[0]
        if top in r.project_by_dir:
            raise StoreError(409, f'"{top}" is the folder of project {r.project_by_dir[top]}: a '
                                  f'{self.structure.types[item_type].label.lower()} in no project cannot be kept there')

    def _rule(self, name, *args):
        """Run one of the structure's own rules (its codec's hook `name`), if it has it; a rule that says no is a 400."""
        codec = self.structure.codec
        hook = getattr(codec, name, None)
        if not hook:
            return None
        try:
            return hook(self, *args)
        except codec.rule_error as e:
            raise StoreError(400, str(e))

    def _ticket_rules_on_create(self, item_type, values, r, stamp):
        """The structure's own rules for a new item (a support ticket's level and due date…): its codec's, if any."""
        out = self._rule('on_create', item_type, values, r, stamp)
        return values if out is None else out

    def _ticket_rules_on_update(self, it, values, r, stamp, by='agent'):
        """The structure's own rules for a change (allowed transitions and gates for an agent's; a level that only goes
        up…)."""
        out = self._rule('on_update', it, values, r, stamp, by)
        return values if out is None else out

    @writes
    def close_by_rule(self, it, status, stamp, extra=None):
        """A status set by one of the structure's rules (a support ticket closing with what it became, a promoted
        one going on hold…): written as any change, logged `by: rule`, without the transition checks a person's
        change goes through."""
        stamp = stamp or now_stamp()
        with self._lock:
            path = self.abs(it['path'])
            with open(path, encoding='utf-8') as f:
                text = f.read()
            raw = fm.parse(fm.split(text)[0])
            values = {**(extra or {}), 'status': status, 'updated_at': stamp}
            disk = self.structure.codec.encode(it['type'], values, raw, self._resolver(), stamp=stamp, by='rule', current=it['fields'])
            atomic_write(path, fm.patch(text, disk, None))
        out = self.read(it['key'])
        self._record_history(it['fields'], out, stamp, 'rule')
        return out

    @writes
    def item_action(self, name, key):
        """One of the structure's actions on an item (Ticketing: promote, escalate)."""
        codec = self.structure.codec
        action = (getattr(codec, 'actions', None) or {}).get(name)
        if not action:
            raise StoreError(404, f'no action {name} in this structure')
        try:
            return action(self, key)
        except codec.rule_error as e:
            raise StoreError(400, str(e))

    def _write_coded(self, it, values, body, text, path, stamp, by='agent'):
        """Patch the item's file through the codec; a new title renames the file (and every link to it). → its key."""
        r = self._resolver()
        scoped = it['type'] in self.structure.extras.get('project_scoped', ())
        moving = []
        if values.get('related_to') and values['related_to'] != it['fields'].get('related_to'):
            self._check_initiative_has(it['type'], self.find(values['related_to']), r)
        if 'project' in values and (values['project'] or None) != (it['fields'].get('project') or None):
            if values['project'] and values['project'] not in r.projects:
                raise StoreError(400, f"unknown project: {values['project']}")
            if it['type'] == 'initiative' and self.structure.kinds and not values.get(self.structure.kind_key):
                # One that says no kind read its old project's: it says it now, so it stays what it was.
                own = str(it['fields'].get(self.structure.kind_key) or '').strip()
                if own not in self.structure.kinds:
                    pf = (r.projects.get(it['fields'].get('project')) or {}).get('fields') or {}
                    values = {**values, self.structure.kind_key: kinds.initiative_kind_of(it['fields'], pf).id}
            if scoped:  # its folder is its project's: the file moves, and what hangs from it in that project with it
                moving = self._project_move_plan(it, values['project'], r, bringing=[{**it['fields'], **values}]
                                                 if it['type'] == 'initiative' else ())
        if it['type'] == 'project':  # its key names every id of the project
            values = {k: v for k, v in values.items() if k not in ('project_key', 'project')}
        values = self._ticket_rules_on_update(it, values, r, stamp, by)
        raw = fm.parse(fm.split(text)[0])
        disk = self.structure.codec.encode(it['type'], values, raw, r, stamp=stamp, by=by, current=it['fields'])
        atomic_write(path, fm.patch(text, disk, body))
        key = it['key']
        if moving:
            self._move_to_project(moving, values['project'], r, stamp, text)
            it = {**it, 'path': moving[0][1]}
        if 'subject' in values and values['subject'] != it['title']:
            key = self._rename_coded(it, values['subject'], stamp)
        self._rule('after_update', it, values, stamp)
        return key

    def _project_move_plan(self, it, to, r, bringing=()):
        """A ticket going to project `to` (None: to no project): the files that move, [(from, to)] relative to the
        vault, the ticket first, then what hangs from it (`related_to`, all the way down) in its current home — its
        project's own folders, or the vault's top folders of its types when it is in none — : an initiative takes its
        stories, plans and analyses. A ticket in no project lives in its type's folder at the vault's top (Initiatives/).
        Only a type that may leave its project (LEAVES_PROJECT: a sub-document's follows its item's), only with short ids
        (a long id carries its project's key), only into a project that holds each type, and never over a file already
        there. Nothing is moved here."""
        label = self.structure.types[it['type']].label.lower()
        if it['type'] not in self.structure.extras.get('leaves_project', ()):
            if not to:
                raise StoreError(400, f'a {label} is in the project of the item it hangs from, or in one: pick another project')
            if it['fields'].get('related_to'):
                raise StoreError(400, f'a {label} is in the project of the item it hangs from: move that item, and it goes with it')
        if not self.structure.is_number(it['fields'].get('id') or it.get('id') or ''):
            raise StoreError(400, f'a ticket with a long id cannot move to {"another project" if to else "no project"}: its id '
                                  'carries the project key (docs/migrate-short-ids.md moves the vault to short ids)')
        scoped = set(self.structure.extras.get('project_scoped', ()))
        items, _ = self.scan()
        under = {}
        for x in items:
            under.setdefault(x['fields'].get('related_to'), []).append(x)
        home = it['fields'].get('project') or None
        plan, todo, seen = [], [it], set()
        while todo:
            x = todo.pop(0)
            if x['key'] in seen or x['type'] not in scoped or (x['fields'].get('project') or None) != home:
                continue
            seen.add(x['key'])
            if to:
                self._check_project_has(x['type'], to, r, items, bringing)
            else:
                self._check_root_home(x['type'], r)
            dst = f"{self.structure.codec.folder_of(x['type'], to, r)}/{os.path.basename(x['path'])}"
            if os.path.lexists(self.abs(dst)):
                raise StoreError(409, f'another file already has that name: {dst}')
            plan.append((x['path'], dst))
            todo.extend(under.get(x['key'], []))
        return plan

    def _move_to_project(self, plan, to, r, stamp, was):
        """Move the files of `plan` (_project_move_plan), patching the `project:` of each one after the first (the
        ticket's own was written with its change; `was`, its text before, puts it back). Undone, and refused, when it
        would leave the vault out of its structure."""
        codec = self.structure.codec
        texts = {}
        for src, _ in plan[1:]:
            with open(self.abs(src), encoding='utf-8') as f:
                texts[src] = f.read()

        def do():
            for src, text in texts.items():
                raw = fm.parse(fm.split(text)[0])
                if 'project' in raw:
                    atomic_write(self.abs(src), fm.patch(text, codec.encode(codec.classify(src, raw), {'project': to}, raw, r, stamp=stamp), None))
            for src, dst in plan:
                os.makedirs(os.path.dirname(self.abs(dst)), exist_ok=True)
                shutil.move(self.abs(src), self.abs(dst))

        def undo():
            for src, dst in reversed(plan):
                shutil.move(self.abs(dst), self.abs(src))
            for src, text in {plan[0][0]: was, **texts}.items():
                atomic_write(self.abs(src), text)
        self._keeping_structure(do, undo)

    def _rename_coded(self, it, subject, stamp):
        """The title is the file name: rename the file and rewrite every `[[old]]` in the vault to `[[new]]`. Each
        file touched is copied first to .task-manager/backup/<stamp>-rename/; the edits are planned before any is
        written, and the rename comes last. A project's folder is named after it as well: it is renamed with its note,
        and the `docs` that link something in it follow. → the item's key (its path, for one without an id)."""
        codec = self.structure.codec
        new_rel = codec.renamed(it, subject, stamp)
        if not new_rel or new_rel == it['path']:
            return it['key']
        old_dir, new_dir = os.path.dirname(it['path']), os.path.dirname(new_rel)
        src, dst = self.abs(it['path']), self.abs(new_rel)
        if old_dir != new_dir:
            self._check_project_folder(new_dir, was=old_dir)
        elif os.path.lexists(dst) and not _same_file(src, dst):
            raise StoreError(409, f'another file already has that name: {new_rel}')
        old_stem, new_stem = [os.path.splitext(os.path.basename(p))[0] for p in (it['path'], new_rel)]
        self._relink(old_stem, new_stem, stamp, also=[src])
        if old_dir == new_dir:
            os.rename(src, dst)
            return it['id'] or new_rel
        # The note first, inside its folder; then the folder. A folder that cannot move puts the note's name back.
        inside = os.path.join(os.path.dirname(src), os.path.basename(dst))
        os.rename(src, inside)
        try:
            os.rename(self.abs(old_dir), self.abs(new_dir))
        except OSError:
            os.rename(inside, src)
            raise
        self._relink_docs_folder(old_dir, new_dir)
        return it['id'] or new_rel

    def _relink(self, old_stem, new_stem, stamp, also=()):
        """Rewrite every `[[old_stem]]` of the vault to `[[new_stem]]` (Obsidian names a note by its stem). Each file
        touched, and those in `also` (the one being renamed), is copied first to .task-manager/backup/<stamp>-rename/;
        the edits are planned before any is written. → how many files changed."""
        rewrite = self.structure.codec.relink if self.structure.codec else wikilinks.rewrite
        edits = []
        # The trash too: a deleted item keeps linking its project by its name now, so a restore still finds it. And the
        # comments' files (Comments/, out of the walk): each names its item by its file's name.
        for path in [*self._walk_md(docs=True), *self._trash_mds(), *self._comment_mds()]:
            with open(path, encoding='utf-8') as f:
                before = f.read()
            after = rewrite(before, old_stem, new_stem)
            if after != before:
                edits.append((path, after))
        backup = os.path.join(self.root, META_DIR, 'backup', f"{stamp.replace(':', '').replace('T', '-')}-rename")
        for path in dict.fromkeys([*also, *(p for p, _ in edits)]):
            copy = os.path.join(backup, self.rel(path))
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            shutil.copy2(path, copy)
        for path, after in edits:
            atomic_write(path, after)
        return len(edits)

    def _unchanged_since(self, it, base_rev):
        """The lost-update guard of `update`, for the writes that are not one (a relation, an attachment, a delete):
        with `base_rev` (the file's rev as `show` or read() gave it) a 409 when the item's file changed since. Called
        inside the write, under its locks, so nothing can change between the look and the write. None: no guard."""
        if base_rev is None:
            return
        st = os.stat(self.abs(it['path']))
        now = file_rev((st.st_ino, st.st_mtime_ns, st.st_size))
        if base_rev != now:
            raise StoreError(409, 'the item changed on disk since you opened it', rev=now)

    @writes
    def update(self, key, values=None, body=None, base_rev=None, base_body_rev=None, by='agent'):
        """Patch fields and, when `body` is given, replace the body. `base_body_rev` (the body_rev the
        editor loaded) makes a body write a 409 if the body changed on disk since; `base_rev` (the
        file's rev) does the same for any change to the file. Both optional: without them, last write wins.
        `by` is who makes the change: 'agent' (a script, a command: the structure's transitions and gates apply) or
        'owner' (a person in the app: free to move a status anywhere). The server says 'owner' for the page."""
        values = dict(values or {})
        resolved = values.pop('resolved', None)  # explicit "mark resolved / reopen"; the resolution text is left alone
        renamed = 'subject' in values
        subject = str(values.pop('subject', None) or '').strip()
        if renamed and not subject:  # an item without a subject has nothing to show for it in any list
            raise StoreError(400, 'subject is required')
        with self._lock:
            it = self.find(key)
            # Filtered by the item's own type, before any rule below reads a value.
            values = self._valid(it['type'], values)
            if renamed:
                values['subject'] = subject
            path = self.abs(it['path'])
            with open(path, encoding='utf-8') as f:
                st = os.fstat(f.fileno())
                text = f.read()
            # Lost-update guard, for clients that say what they started from. The file may have been
            # edited outside the app (Claude, Obsidian) since: writing on top would erase that edit.
            now_rev, now_body_rev = file_rev((st.st_ino, st.st_mtime_ns, st.st_size)), body_rev(fm.split(text)[1])
            if base_rev is not None and base_rev != now_rev:
                raise StoreError(409, 'the item changed on disk since you opened it', rev=now_rev, body_rev=now_body_rev)
            if body is not None and base_body_rev is not None and base_body_rev != now_body_rev:
                raise StoreError(409, 'the description changed on disk since you opened it', rev=now_rev, body_rev=now_body_rev)
            stamp = now_stamp()
            if 'status' in values:  # completed_at follows status; never set by hand
                closed = self.structure.closed_of(it['type'])
                was = it['fields'].get('status')
                # A status this vault no longer has (renamed in Settings → Statuses): its completed_at says
                # whether it was closed, so a renamed Done keeps the day it was done.
                was_closed = was in closed or (was not in self.structure.statuses_of(it['type']) and bool(it['fields'].get('completed_at')))
                if values['status'] in closed and not was_closed:
                    values['completed_at'] = stamp
                elif values['status'] not in closed:
                    values['completed_at'] = None
            # writing the first resolution resolves; clearing it reopens (only where resolved_at exists: an activity;
            # a Ticketing support ticket's `resolution` is how it ended, not whether)
            if 'resolution' in values and 'resolved_at' in self.structure.types[it['type']].fields:
                if values['resolution'] and not it['fields'].get('resolution') and not it['fields'].get('resolved_at'):
                    values['resolved_at'] = stamp
                elif not values['resolution']:
                    values['resolved_at'] = None
            if resolved is not None:  # the explicit action wins over the text rules above
                if it['type'] != 'activity':
                    raise StoreError(400, f"only activities can be resolved, not a {it['type']}")
                values['resolved_at'] = (it['fields'].get('resolved_at') or stamp) if resolved else None
            if 'related_to' in values and values['related_to']:
                self._check_relation(it, values['related_to'])
            elif 'related_to' in values and it['fields'].get('related_to') and it['type'] in self.structure.extras.get('needs_parent', ()):
                # One that always hangs from another item (a plan) moves to another, never to none.
                raise StoreError(400, f"a {self.structure.types[it['type']].label.lower()} hangs from "
                                      f"{self._parents_text(it['type'])}: pick another one instead of none")
            if values.get('relations'):
                self._check_relations(it, values['relations'])
            self._settle_relation_kinds(it, values)
            # Moving the day resets its Today column: each day starts in Uncategorized (Today's board file).
            if 'plan_day' in values and values['plan_day'] != it['fields'].get('plan_day'):
                self._unplace('today', it['id'])
            # A time is a time of its planned day: planned for a week, a month or nothing, it has none.
            if 'plan_day' in values and not values['plan_day'] and it['fields'].get('plan_time') and 'plan_time' not in values:
                values['plan_time'] = None
            values['updated_at'] = stamp
            self._remember_people(values)
            self._remember_labels(values.get('labels'))
            before = dict(it['fields'])
            if self.structure.codec:
                key = self._write_coded(it, values, body, text, path, stamp, by)
            else:
                self._check_project(it['type'], values)
                text = fm.rename_keys(text, RENAMED_KEYS)[0]  # a key under its first name gets its new one (redmine_id)
                atomic_write(path, fm.patch(text, values, body))
                key = it['key']
        out = self.read(key)
        self._record_history(before, out, stamp, by)
        return out

    def _record_history(self, before, after, stamp, by):
        """What a change did to the fields an item's Activity follows, in its history (tm/history.py). A history that
        cannot be written loses that line, never the change."""
        try:
            found = history.changes(before, after['fields'], history.tracked(self.structure))
            if found:
                history.record(os.path.join(self.root, META_DIR), after.get('id') or after['key'], found, now_moment(), by)
        except Exception:  # noqa: BLE001 — the change is made; only its line in the history is lost
            pass

    def item_history(self, key):
        """An item's history, oldest first: [{at, by, field, from, to}] (tm/history.py)."""
        it = self.find(key)
        return history.read(os.path.join(self.root, META_DIR), it.get('id') or it['key'])

    # ── versions (tm/versions.py): a definition's, cut by hand ───────────────
    def _has_versions(self, item_type):
        """Whether a type is versioned: it has a `version` field (read only: cut, never typed)."""
        return any(p.get('key') == 'version' for p in self.structure.types[item_type].props or ())

    def _versioned(self, it):
        if not self._has_versions(it['type']):
            raise StoreError(400, f"a {self.structure.types[it['type']].label.lower()} has no versions")
        return os.path.join(self.root, META_DIR), it.get('id') or it['key']

    def _first_version(self, out):
        """A new versioned item starts at 1.0, kept as its first snapshot ("Created"). Losing it loses the snapshot,
        never the item."""
        if not self._has_versions(out['type']):
            return out
        try:
            meta, name = self._versioned(out)
            with self._lock:
                if str(out['fields'].get('version') or '') != versions.FIRST:
                    self._patch_fields(out, {'version': versions.FIRST})
                with open(self.abs(out['path']), encoding='utf-8') as f:
                    text = f.read()
                versions.record(meta, name, self._version_entry(out, versions.FIRST, 'Created', 'owner'), text)
            return self.read(out['key'])
        except Exception:  # noqa: BLE001 — the item is made; only its first snapshot is lost
            return out

    def _version_entry(self, it, version, note, by):
        entry = {'version': version, 'at': now_moment(), 'by': by, 'note': str(note or '').strip(), 'title': it['title']}
        if it['type'] == 'agent' and it.get('id'):  # an architecture: the version each of its entities was at then
            entry['entities'] = {c['ref']: str(c['fields'].get('version') or '') for c in self.items()
                                 if c['type'] == 'entity' and c['fields'].get('related_to') == it['id']}
        return entry

    def item_versions(self, key):
        """An item's versions, newest first, and whether it changed since the last one (`edited`): {version, edited,
        versions: [{version, at, by, note, title, entities?}]}."""
        it = self.find(key)
        meta, name = self._versioned(it)
        found = versions.listing(meta, name)
        edited = False
        if found:
            with open(self.abs(it['path']), encoding='utf-8') as f:
                edited = f.read() != versions.text_of(meta, name, found[-1]['version'])
        return {'version': str(it['fields'].get('version') or '') or None, 'edited': edited, 'versions': found[::-1]}

    def item_version(self, key, version):
        """One version: its line, its file as it was, and a unified diff from it to the file now."""
        it = self.find(key)
        meta, name = self._versioned(it)
        old = versions.text_of(meta, name, version)
        entry = next((e for e in versions.listing(meta, name) if e['version'] == version), None)
        if old is None or entry is None:
            raise StoreError(404, f'no version {version} of {it["ref"] or key}')
        with open(self.abs(it['path']), encoding='utf-8') as f:
            now = f.read()
        return {**entry, 'text': old, 'diff': versions.diff(old, now, version)}

    @writes
    def cut_version(self, key, major=False, note='', by='owner'):
        """Name what the item is now as its next version: a minor one, or a major one (it changes a contract). Its
        `version` is written (only that key) and the file is kept as that version's snapshot."""
        with self._lock:
            it = self.find(key)
            meta, name = self._versioned(it)
            found = versions.listing(meta, name)
            new = versions.bump(found[-1]['version'] if found else it['fields'].get('version'), major=bool(major))
            self._patch_fields(it, {'version': new})
            with open(self.abs(it['path']), encoding='utf-8') as f:
                text = f.read()
            versions.record(meta, name, self._version_entry(self.read(it['key']), new, note, by), text)
        return self.item_versions(key)

    @writes
    def restore_version(self, key, version, base_rev=None, by='owner'):
        """Put an item back as it was at `version`: its file as kept then, its title too, and cut a new version
        "Restored <version>" from it. An edit not cut yet is kept first as its own version ("Before restoring …"), so
        nothing is lost. `base_rev` (the file's rev the page loaded) makes it a 409
        when the file changed on disk since."""
        with self._lock:
            it = self.find(key)
            meta, name = self._versioned(it)
            old = versions.text_of(meta, name, version)
            entry = next((e for e in versions.listing(meta, name) if e['version'] == version), None)
            if old is None or entry is None:
                raise StoreError(404, f'no version {version} of {it["ref"] or key}')
            path = self.abs(it['path'])
            with open(path, encoding='utf-8') as f:
                st = os.fstat(f.fileno())
            if base_rev is not None and base_rev != file_rev((st.st_ino, st.st_mtime_ns, st.st_size)):
                raise StoreError(409, 'the item changed on disk since you opened it')
            if self.item_versions(it['key'])['edited']:  # what it is now, never cut: kept first, so nothing is lost
                self.cut_version(it['key'], note=f'Before restoring {version}', by=by)
            atomic_write(path, old)
            title = str(entry.get('title') or '').strip()
            self.update(it['key'], {'subject': title} if title and title != it['title'] else {}, by=by)
            return self.cut_version(self.find(it['id'] or it['key'])['key'], note=f'Restored {version}', by=by)

    @writes
    def convert(self, key, new_type, values=None):
        """Turn an inbox item into a task/initiative/note/meeting.

        The item gets the new type's id and moves to that type's folder; subject,
        content, links, labels and created_at carry over, and `converted_from`
        keeps the old id. Only inbox items convert: nothing can point at them,
        while ids of the other types are referenced by relations and the work log.
        """
        if new_type in self.full_structure.types and new_type not in self.structure.types:
            raise StoreError(400, self._type_off(new_type))
        if new_type not in self.structure.types or new_type == 'inbox' or (self.structure.codec and not self.structure.types[new_type].convertible):
            raise StoreError(400, f'cannot convert to: {new_type}')
        values = self._filed_under(key, new_type, values)
        values = self._valid(new_type, values)  # what the new type may carry, not the inbox's
        if self.structure.codec:
            return self._convert_coded(key, new_type, values)
        with self._lock:
            it = self.find(key)
            if it['type'] != 'inbox':
                raise StoreError(400, f"only inbox items convert, not a {it['type']}")
            self._check_project(new_type, values)
            if values.get('related_to'):
                self._check_relation({**it, 'type': new_type}, values['related_to'])
            if values.get('relations'):
                self._check_relations({'id': None}, values['relations'])
            src = self.abs(it['path'])
            _, body = self._read(src)
            old = it['fields']
            new_id = self.next_id(new_type)
            self._mark_ids([new_id, it['id']])
            stamp = now_stamp()
            fields = {'id': new_id, 'type': new_type, 'subject': it['title']}
            defaults = {**FIELD_DEFAULTS, **self.structure.defaults}
            for k in self.structure.types[new_type].fields:
                fields[k] = values.get(k, old.get(k, defaults.get(k)) if k in CARRY_OVER else defaults.get(k))
            if old.get('attachments'):  # its files go with it (a field of every type, so not in the loop above)
                fields['attachments'] = old['attachments']
            fields.update({k: v for k, v in values.items() if k not in fields})
            if fields.get('status') in self.structure.closed_of(new_type):
                fields['completed_at'] = stamp
            if fields.get('resolution'):
                fields['resolved_at'] = stamp
            fields['converted_from'] = it['id']
            self._remember_people(fields)
            self._remember_labels(fields.get('labels'))
            fields['created_at'] = old.get('created_at') or stamp
            fields['updated_at'] = stamp
            folder = self.abs(self.folders[new_type])
            os.makedirs(folder, exist_ok=True)
            dst = os.path.join(folder, f'{new_id}-{slugify(it["title"])}.md')
            atomic_write(dst, fm.build(fields, body[1:] if body.startswith('\n') else body), exclusive=True)
            os.remove(src)
        return self.read(new_id)

    # ── comments: files of their own where the structure keeps them so (tm/comments.py), else in the item's file ──
    def _comment_files(self):
        """Whether this vault keeps each comment as a file (Projects), not in its item's frontmatter (`comments:`)."""
        return bool(self.structure.comments_folder)

    def _comments_dir(self, it):
        return os.path.join(self.root, self.structure.comments_folder, tm_comments.folder_name(it))

    def _comments_trash(self, it):
        return os.path.join(self.root, META_DIR, tm_comments.TRASH, tm_comments.folder_name(it))

    def _discussed(self, it):
        if 'comments' not in self.structure.allowed_fields(it['type']):  # update() would drop it without a word
            raise StoreError(400, f"a {it['type']} has no comments")

    def _comment_file(self, it, ident):
        """The path of the comment `ident` (its file's name) of `it`. One still in the item's frontmatter, from before
        comments were files, is read only (tools/migrate_comments.py moves them): a 409 that says so."""
        ident = str(ident or '')
        if ident.startswith(LEGACY_COMMENT):
            raise StoreError(409, "that comment is still in the item's file: move this vault's comments to files "
                                  '(tools/migrate_comments.py) to change it')
        if not tm_comments.STEM_RE.match(ident):
            raise StoreError(404, 'comment not found')
        return os.path.join(self._comments_dir(it), ident + '.md')

    def _move_comments(self, old, new):
        """An item known by another ref or file now (an inbox item converted, INB-482 → TSK-482): its comments' folder
        goes with it, each comment naming it by its new file. A comment the new folder already has keeps its place."""
        if not self._comment_files():
            return
        src, dst = self._comments_dir(old), self._comments_dir(new)
        names = tm_comments.names(src)
        if not names:
            return
        os.makedirs(dst, exist_ok=True)
        link = tm_comments.item_link(new)
        for name in names:
            with open(os.path.join(src, name), encoding='utf-8') as f:
                text = f.read()
            target = os.path.join(dst, name)
            if src != dst and os.path.exists(target):
                continue
            atomic_write(target, fm.patch(text, {'item': link}))
            if src != dst:
                os.remove(os.path.join(src, name))
        if src != dst:
            try:
                os.rmdir(src)
            except OSError:  # something else in it: left as it is
                pass

    def _drop_comments(self, paths):
        """Items purged for good (their trashed files, `paths`): their comments go with them, and those deleted from them.
        A ref a live item has (a project's key used again) keeps its folder."""
        if not self._comment_files():
            return
        live = {tm_comments.folder_name(it) for it in self._items_memo(hidden_too=True)['items']}
        for path in paths:
            try:
                key, fields, body, brev = self._load(path)
            except OSError:
                continue
            rel = self.rel(path)
            if self._type_of(rel, fields) not in self.full_structure.types:
                continue
            it = self._item(path, key, self._decoded(rel, fields), body, brev)
            if tm_comments.folder_name(it) in live:
                continue
            for folder in (self._comments_dir(it), self._comments_trash(it)):
                if os.path.isdir(folder):
                    shutil.rmtree(folder)

    def with_comments(self, items):
        """`items` (a list, or one item) as the page gets them: where comments are files, each item that has some with
        `comment_ats` (when they were written, oldest first) and `comments_rev` (changes with any of them added, edited
        or removed), from the folders' listings: no comment is opened. Elsewhere as they are (`fields.comments`)."""
        if not self._comment_files():
            return items
        summary = tm_comments.summary(os.path.join(self.root, self.structure.comments_folder))
        for it in items if isinstance(items, list) else [items]:
            found = summary.get(tm_comments.folder_name(it))
            if found:
                it['comment_ats'], it['comments_rev'] = found['ats'], found['rev']
        return items

    def item_comments(self, key):
        """An item's comments, oldest first: {comments: [{id, at, text, by?, edited?, legacy?}]}. Where they are files:
        those (`id` their file's name), and any still in its frontmatter from before, read only (`legacy`). Elsewhere
        its frontmatter's, each with its place in the list as its `id`."""
        it = self.find(key)
        kept = [{**(c if isinstance(c, dict) else {'text': str(c)}), 'id': i} for i, c in enumerate(it['fields'].get('comments') or [])]
        if not self._comment_files():
            return {'comments': kept}
        old = [{**c, 'id': f"{LEGACY_COMMENT}{c['id']}", 'legacy': True} for c in kept]
        files = tm_comments.read_folder(self._comments_dir(it))
        return {'comments': sorted([*old, *files], key=lambda c: str(c.get('at') or ''))}

    @writes
    def add_comment(self, key, text, by='agent'):
        """A new comment on an item. Where comments are files, a file of its own (its item's file untouched): → the
        item, and the `comment`. `by`: 'owner' (a person in the app) or 'agent'."""
        text = str(text or '').strip()
        if not text:
            raise StoreError(400, 'a comment needs text')
        # Read and write under one hold of the (reentrant) lock: two comments sent at once both land,
        # instead of each rewriting the list it read before the other was saved.
        with self._lock:
            it = self.find(key)
            self._discussed(it)
            if self._comment_files():
                comment = tm_comments.write_new(self._comments_dir(it), tm_comments.item_link(it), text, by)
                return {**self.read(it['key']), 'comment': comment}
            comments = list(it['fields'].get('comments') or []) + [{'at': now_moment(), 'text': text}]
            return self.update(it['key'], {'comments': comments})

    @writes
    def delete_comment(self, key, ident):
        """Delete a comment: by its file's name where comments are files (it goes to .task-manager/trash/comments/,
        whence restore_comment brings it back), else by its place in the frontmatter list. → the item, and what went
        (`removed`, for the page's Undo)."""
        with self._lock:  # the index points into the list as it is now, not as some other request left it
            it = self.find(key)
            if self._comment_files():
                path = self._comment_file(it, ident)
                try:
                    with open(path, encoding='utf-8') as f:
                        removed = tm_comments.parse(f.read(), str(ident))
                except FileNotFoundError:
                    raise StoreError(404, 'comment not found') from None
                trash = self._comments_trash(it)
                os.makedirs(trash, exist_ok=True)
                os.replace(path, os.path.join(trash, os.path.basename(path)))
                return {**self.read(it['key']), 'removed': removed}
            index = int(ident)
            comments = list(it['fields'].get('comments') or [])
            if not 0 <= index < len(comments):
                raise StoreError(404, 'comment not found')
            removed = comments.pop(index)
            # What went, for the page's Undo (restore_comment puts this same comment back)
            return {**self.update(it['key'], {'comments': comments}), 'removed': removed}

    @writes
    def restore_comment(self, key, ident, comment, by='agent'):
        """Put back a comment delete_comment took off (its Undo): the same comment — its `at`, its text, `edited`. As a
        file, from the trash (or written again from `comment` when the trash no longer has it), never over another; in
        the frontmatter, at its place, or last when the list has shortened meanwhile. update() keeps only a comment's
        own keys."""
        if not isinstance(comment, (dict, str)):
            raise StoreError(400, 'a comment needs text')
        with self._lock:
            it = self.find(key)
            self._discussed(it)
            if self._comment_files():
                path = self._comment_file(it, ident)
                if os.path.exists(path):
                    raise StoreError(409, 'that comment is already there')
                os.makedirs(os.path.dirname(path), exist_ok=True)
                kept = os.path.join(self._comments_trash(it), os.path.basename(path))
                if os.path.isfile(kept):
                    os.replace(kept, path)
                else:
                    c = comment if isinstance(comment, dict) else {'text': comment}
                    if not str(c.get('text') or '').strip():
                        raise StoreError(400, 'a comment needs text')
                    at = tm_comments.at_of(ident)
                    atomic_write(path, tm_comments.render(tm_comments.item_link(it), at, c['text'], str(c.get('by') or by),
                                                          c.get('edited')), exclusive=True)
                return self.read(it['key'])
            comments = list(it['fields'].get('comments') or [])
            comments.insert(min(max(int(ident), 0), len(comments)), comment)
            return self.update(it['key'], {'comments': comments})

    @writes
    def edit_comment(self, key, ident, text, was=None):
        """New text for a comment, which keeps its place and its `at` and gains `edited`. `was`, when given, is the text
        the client edited: a comment changed meanwhile (or, in the frontmatter, an index another request has shifted —
        a delete in between) is a 409, not someone else's comment overwritten. As a file, only its `edited` and its
        text change; every other byte stays."""
        text = str(text or '').strip()
        if not text:
            raise StoreError(400, 'a comment needs text')
        with self._lock:
            it = self.find(key)
            if self._comment_files():
                path = self._comment_file(it, ident)
                try:
                    with open(path, encoding='utf-8') as f:
                        before = f.read()
                except FileNotFoundError:
                    raise StoreError(404, 'comment not found') from None
                now = tm_comments.parse(before, str(ident))
                if was is not None and now['text'] != str(was).strip():
                    raise StoreError(409, 'the comment changed meanwhile: reload and try again')
                if now['text'] != text:
                    atomic_write(path, fm.patch(before, {'edited': now_moment()}, f'\n{text}\n'))
                return self.read(it['key'])
            index = int(ident)
            comments = [dict(c) if isinstance(c, dict) else {'text': c} for c in it['fields'].get('comments') or []]
            if not 0 <= index < len(comments):
                raise StoreError(404, 'comment not found')
            if was is not None and str(comments[index].get('text')) != str(was).strip():
                raise StoreError(409, 'the comments changed meanwhile: reload and try again')
            if comments[index].get('text') == text:
                return it
            comments[index].update(text=text, edited=now_stamp())
            return self.update(it['key'], {'comments': comments})

    # ── Claude sessions: one entry per launch, on the item (or in the global file) ──
    @writes
    def add_claude_session(self, key, entry):
        """Record a launch on the item, so its conversation can be resumed from the card. → the item."""
        with self._lock:  # read and write under one hold: two launches at once both land
            it = self.find(key)
            if 'claude_sessions' not in self.structure.allowed_fields(it['type']):  # update() would drop it without a word
                raise StoreError(400, f"a {it['type']} keeps no Claude sessions")
            sessions = list(it['fields'].get('claude_sessions') or []) + [entry]  # validate() checks its shape
            return self.update(it['key'], {'claude_sessions': sessions})

    @writes
    def add_existing_claude_session(self, key, entry):
        """A conversation started elsewhere (Terminal, Claude Desktop, Cursor…), added to the item's list by hand so it
        is resumed from the card like one launched here. Once per item. → the item."""
        with self._lock:
            listed = self.find(key)['fields'].get('claude_sessions') or []
            if any(s.get('id') == entry.get('id') for s in listed):
                raise StoreError(409, 'that session is already listed here')
            return self.add_claude_session(key, entry)

    @writes
    def set_main_claude_session(self, key, session_id):
        """Star one of the item's sessions as its main one (the others lose it). → the item."""
        with self._lock:
            it = self.find(key)
            sessions = [dict(s) for s in it['fields'].get('claude_sessions') or []]
            if not any(s.get('id') == session_id for s in sessions):
                raise StoreError(404, 'Claude session not found')
            for s in sessions:
                s.pop('main', None)
                if s.get('id') == session_id:
                    s['main'] = True
            return self.update(it['key'], {'claude_sessions': sessions})

    @writes
    def forget_claude_session(self, key, index):
        """Drop one entry from the item's list. The session itself stays on disk (Claude Code owns it)."""
        with self._lock:
            it = self.find(key)
            sessions = list(it['fields'].get('claude_sessions') or [])
            if not 0 <= index < len(sessions):
                raise StoreError(404, 'Claude session not found')
            sessions.pop(index)
            return self.update(it['key'], {'claude_sessions': sessions})

    @writes
    def move_claude_session(self, session_id, from_key, to_key, fallback=None):
        """Move a session's entry from an item (or the global list: key None) to another, by id, so the session is
        listed where it now belongs. One on record in neither (its launch was never recorded) is recorded from
        `fallback`, the live session's own entry. The new place is written before the old one is cleared: a
        failure leaves it listed twice, never lost. → the entry."""
        sid = str(session_id or '').strip().lower()
        with self._lock:
            source = self.find(from_key) if from_key else None
            target = self.find(to_key) if to_key else None
            if target and 'claude_sessions' not in self.structure.allowed_fields(target['type']):
                raise StoreError(400, f"a {target['type']} keeps no Claude sessions")
            listed = (source['fields'].get('claude_sessions') if source else self.global_claude_sessions()['sessions']) or []
            entry = next((s for s in listed if s.get('id') == sid), None)
            if (source and source['key']) == (target and target['key']):
                if entry:
                    return entry
                listed = []  # not on record where it says it is: recorded there from the fallback below
            if not entry and not fallback:
                raise StoreError(404, 'Claude session not found')
            entry = entry or clean_claude_sessions([dict(fallback, id=sid)])[0]
            if target:
                self.add_claude_session(target['key'], entry)
            else:
                self.add_global_claude_session(entry)
            if any(s.get('id') == sid for s in listed):
                rest = [s for s in listed if s.get('id') != sid]
                if source:
                    self.update(source['key'], {'claude_sessions': rest})
                else:
                    self._save_global_claude_sessions(rest)
            return entry

    def set_claude_session_settings(self, key, session_id, model, effort):
        """The model and effort a session now runs with (changed from the chat), on its entry in the item's list or
        the global one: what its history shows and a resume starts from. Unchanged → nothing written. → the entry,
        or None when it is not on record there."""
        def patch(entry):
            entry = {k: v for k, v in entry.items() if k not in ('model', 'effort')}
            return {**entry, **{k: v for k, v in (('model', model), ('effort', effort)) if v}}
        return self._patch_claude_session(key, session_id, patch)

    def set_claude_session_instruction(self, key, session_id, text):
        """What a session started with nothing was first asked (the first line of its first message), on its entry, as
        a launch's instruction is: its history says what it was about. → the entry, or None when not on record."""
        return self._patch_claude_session(key, session_id, lambda entry: {**entry, 'instruction': clean_instruction(text)})

    @writes
    def _patch_claude_session(self, key, session_id, patch):
        """A session's entry in the item's list (or the global one, key None), changed by `patch(entry) → entry`.
        Unchanged → nothing written. → the entry, or None when it is not on record there."""
        sid = str(session_id or '').strip().lower()
        with self._lock:
            it = self.find(key) if key else None
            sessions = list((it['fields'].get('claude_sessions') if it else self.global_claude_sessions()['sessions']) or [])
            at = next((i for i, s in enumerate(sessions) if s.get('id') == sid), None)
            if at is None:
                return None
            entry = patch(dict(sessions[at]))
            if entry == sessions[at]:
                return entry
            sessions[at] = entry
            if it:
                self.update(it['key'], {'claude_sessions': sessions})
            else:
                self._save_global_claude_sessions(sessions)
            return entry

    def claude_session(self, key, session_id):
        """The recorded entry a resume starts from (its cwd is what the shell gets). 404 if it is not on record."""
        sessions = self.find(key)['fields'].get('claude_sessions') if key else self.global_claude_sessions()['sessions']
        found = next((s for s in sessions or [] if s.get('id') == str(session_id or '').strip().lower()), None)
        if not found:
            raise StoreError(404, 'Claude session not found')
        return found

    def _check_relations(self, item, ids):
        """Each id of a `relations` list is another item that can be related to (not an inbox item nor a prompt)."""
        by_id = {i['id']: i for i in self.items() if i['id']}
        for target_id in ids:
            target = by_id.get(target_id)
            if not target:
                raise StoreError(400, f'relations: {target_id} not found')
            if target_id == item.get('id'):
                raise StoreError(400, 'an item cannot be related to itself')
            if 'relations' not in self.structure.allowed_fields(target['type']):
                raise StoreError(400, f"nothing can be related to a {target['type']}")

    def _field_relations(self, item, items):
        """The relations a structure keeps in a field of their own (Projects: "Blocked by" in `depends_on`), both
        ways: [(other, what `item` is to it)] — `item` is the kind when `other` is in its field, the inverse when
        `item` is in `other`'s."""
        rk = self.structure.extras.get('relation_kinds') or {}
        out = []
        mine = {item['id'], item.get('key')} - {None}
        for kind, field in (rk.get('fields') or {}).items():
            own = set(item['fields'].get(field) or [])
            for i in items:
                if not i['id'] or i['id'] == item['id']:
                    continue
                if i['id'] in own or i.get('key') in own:
                    out.append((i, kind))
                elif mine & set(i['fields'].get(field) or []):
                    out.append((i, rk['inverse'].get(kind, 'relates')))
        return out

    def related_of(self, item, items=None):
        """The items linked to `item` as equals, both ways: the ones it lists and the ones that list it, in
        `relations` or in a kind's own field (`depends_on`)."""
        items = self.items() if items is None else items
        own = set(item['fields'].get('relations') or [])
        listed = [i for i in items if i['id'] and i['id'] != item['id']
                  and (i['id'] in own or item['id'] in (i['fields'].get('relations') or []))]
        seen = {i['id'] for i in listed}
        return listed + [i for i, _ in self._field_relations(item, items) if not (i['id'] in seen or seen.add(i['id']))]

    @writes
    def relate(self, key, kind, other_key, by='agent', base_rev=None):
        """Make the item `key` be `kind` to `other_key` (a relation kind of the structure: relates, blocked, precedes…),
        or no longer related with `kind` None, wherever the structure keeps it (relations.relation_writes: the panel's
        relationWrites, so it lands where the app would put it; Projects keeps Blocked by in `depends_on`). Every item
        that changes is written under one hold. → the items written, as read() returns them."""
        rk = self.structure.extras.get('relation_kinds') or {}
        if kind is not None and kind not in (rk.get('inverse') or {}):
            known = ', '.join(rk.get('inverse') or {}) or 'none'
            raise StoreError(400, f'unknown relation kind: {kind} (this vault has: {known})')
        with self._lock:
            item, other = self.find(key), self.find(other_key)
            self._unchanged_since(item, base_rev)
            if item['key'] == other['key']:
                raise StoreError(400, 'an item cannot be related to itself')
            if not item['id'] or not other['id']:
                raise StoreError(400, 'only items with an id can be related as equals')
            writes = relations.relation_writes(item, other, kind, rk, self._can_link)
            for holder, values, _ in writes:
                allowed = self.structure.allowed_fields(holder['type'])
                missing = [k for k in values if k not in allowed]
                if missing:  # update() would drop the key without a word
                    raise StoreError(400, f"a {holder['type']} cannot keep this relation ({', '.join(missing)})")
            return [self.update(holder['key'], values, by=by) for holder, values, _ in writes]

    def _can_link(self, item_type, field, other_type):
        """Whether an item of `item_type` can name one of `other_type` in its link field `field` (the panel's canLink)."""
        t = self.structure.types.get(item_type)
        prop = next((p for p in (t.props if t else ()) if p['key'] == field), None)
        return prop is not None and (not prop.get('types') or other_type in prop['types'])

    def relation_kind(self, item, other):
        """What `item` is to `other` (a relation kind of the structure, 'relates' by default), whichever of the two
        keeps the relation: its own kind when `item` keeps it, the inverse of `other`'s when `other` does; a kind kept
        in its own field (`depends_on`) first."""
        for _, kind in self._field_relations(item, [other]):
            return kind
        if other['id'] in (item['fields'].get('relations') or []):
            return (item['fields'].get('relation_kinds') or {}).get(other['id'], 'relates')
        kind = (other['fields'].get('relation_kinds') or {}).get(item['id'], 'relates')
        return (self.structure.extras.get('relation_kinds') or {}).get('inverse', {}).get(kind, 'relates')

    def _settle_relation_kinds(self, item, values):
        """The `relation_kinds` an item is left with when `values` change its relations or their kinds: only those of
        relations it keeps (a relation removed takes its kind with it), and a kind other than `relates` only towards a
        type whose relations have kinds (every type that can be related, relations.py)."""
        if 'relation_kinds' not in self.structure.types[item['type']].fields:
            values.pop('relation_kinds', None)
            return
        if 'relations' not in values and 'relation_kinds' not in values:
            return
        had = item['fields'].get('relation_kinds') or {}
        relations = values.get('relations', item['fields'].get('relations') or [])
        kinds = values.get('relation_kinds', had)
        kept = {rid: kind for rid, kind in kinds.items() if rid in relations}
        if kept:
            types = set((self.structure.extras.get('relation_kinds') or {}).get('types', ()))
            by_id = {i['id']: i for i in self.items() if i['id']}
            for rid in kept:
                if by_id.get(rid, {}).get('type') not in types or item['type'] not in types:
                    raise StoreError(400, f'{rid}: a relation with a {by_id.get(rid, {}).get("type", "missing item")} can only be "relates"')
        if kept != had or 'relation_kinds' in values:
            values['relation_kinds'] = kept

    def _check_project(self, item_type, values, new=False):
        """A structure of one folder per type with projects (Tasks), in place in `values`: a new project's key, 2 to 4
        capital letters no other project has, fixed once made (every item of it names it: a later one is dropped);
        and an item's `project`, the key of a project of the vault, or none."""
        fields = self.structure.types[item_type].fields
        if 'project_key' not in fields and 'project' not in fields:
            return
        keys = {i['fields'].get('project_key') for i in self.items() if i['type'] == 'project'}
        if 'project_key' in fields:
            if not new:
                values.pop('project_key', None)
                return
            key = str(values.get('project_key') or '').strip().upper()
            if not re.match(r'^[A-Z]{2,4}$', key):
                raise StoreError(400, 'a project needs a key of 2 to 4 capital letters (project_key)')
            if key in keys:
                raise StoreError(409, f'the key {key} is taken by another project')
            values['project_key'] = key
        if 'project' in values:
            values['project'] = str(values['project'] or '').strip() or None
            if values['project'] and values['project'] not in keys:
                raise StoreError(400, f"unknown project: {values['project']}")

    def _check_relation(self, item, target_id):
        allowed = self.structure.types[item['type']].parents
        by_id = {i['id']: i for i in self.items() if i['id']}
        target = by_id.get(target_id)
        if not target:
            raise StoreError(400, f'related_to: {target_id} not found')
        if target['type'] not in allowed:
            raise StoreError(400, f"a {item['type']} cannot be related to a {target['type']}")
        seen, cur = set(), target
        while cur:  # walk up: refusing cycles (A → B → A)
            if cur['id'] == item['id'] or cur['id'] in seen:
                raise StoreError(400, 'related_to would create a cycle')
            seen.add(cur['id'])
            cur = by_id.get(cur['fields'].get('related_to'))

    @writes
    def migrate_user_stories(self):
        """One-off, safe to repeat: user stories that used to live inside an initiative's frontmatter
        (`user_stories: [...]`) become story items, related to that initiative. The initiative file is copied
        to .task-manager/backup/ first, and a story remembers where it came from (`legacy_id`) so a second
        run never duplicates it."""
        moved = []
        if self.full_structure is not FOLDER_PER_TYPE or 'story' not in self.structure.types:  # folder per type only; kept embedded while stories are off
            return moved
        # By id: the scan comes in the file system's order, sorted on macOS but not on Linux.
        for ini in sorted((i for i in self.items() if i['type'] == 'initiative'), key=lambda i: i['id'] or ''):
            legacy = ini['fields'].get('user_stories') or []
            if not legacy or not ini['id']:
                continue
            backup = os.path.join(self.root, META_DIR, 'backup')
            os.makedirs(backup, exist_ok=True)
            shutil.copy2(self.abs(ini['path']), os.path.join(backup, f"{datetime.now():%Y%m%d-%H%M%S}-{os.path.basename(ini['path'])}"))
            done = {s['fields'].get('legacy_id') for s in self.items()
                    if s['type'] == 'story' and s['fields'].get('related_to') == ini['id']}
            for st in legacy:
                if not isinstance(st, dict) or not st.get('subject') or st.get('id') in done:
                    continue
                # An embedded story kept its ticket as `redmine_url`: the story item has it as `ticket_url`.
                values = {RENAMED_KEYS.get(k, k): st[k] for k in ('status', 'redmine_url', 'local_path') if st.get(k)}
                try:
                    made = self.create('story', st['subject'], {**values, 'related_to': ini['id'], 'legacy_id': st.get('id')})
                except StoreError:  # an old value the validator now refuses (a broken URL): keep the story, drop that value
                    made = self.create('story', st['subject'], {**{k: v for k, v in values.items() if k != 'ticket_url'},
                                                                'related_to': ini['id'], 'legacy_id': st.get('id')})
                moved.append({'initiative': ini['id'], 'story': made['id'], 'was': st.get('id')})
            with self._lock:  # the stories now live as items; the list stays, empty, for old readers
                self._patch_fields(ini, {'user_stories': []})
        return moved

    # ── "work on it with Claude": the prompt and the folder it runs in ───────
    def claude_prompt(self, key, instruction=''):
        """The item as a prompt: its facts, its relation, its links, its description, then what to do."""
        it = self.read(key)
        f = it['fields']
        facts = self._claude_facts(it)
        body = (it.get('body') or '').strip()
        comments = [c.get('text') for c in self.item_comments(it['key'])['comments']]  # its files' or its frontmatter's
        tail_people = self.watchers_note(f.get('watchers')) + self.mentions_note(body, *comments, instruction)
        head = f"I want to work on this item from my task manager.\n\n# {it.get('ref') or it['id'] or it['type']} · {it['title']}\n\n" + '\n'.join(facts)
        tail = f"{tail_people}\n\n## What I want\n\n{(instruction or '').strip() or CLAUDE_DEFAULT_INSTRUCTION}\n"
        room = CLAUDE_MAX_PROMPT - len((head + tail).encode('utf-8')) - 200
        if body:
            raw = body.encode('utf-8')
            if len(raw) > room:
                body = raw[:max(room, 0)].decode('utf-8', 'ignore') + '\n\n[…the description was cut here: it is longer than the prompt allows]'
            head += f'\n\n## Description\n\n{body}'
        return head + tail

    def claude_item_context(self, key, room=CLAUDE_ITEM_CONTEXT_MAX):
        """An item attached to a chat message: what claude_prompt says of it (its facts, its description, cut to `room`
        bytes) without the request around it — the message is the request."""
        it = self.read(key)
        out = f"# {it.get('ref') or it['id'] or it['type']} · {it['title']}\n\n" + '\n'.join(self._claude_facts(it))
        body = (it.get('body') or '').strip()
        if body:
            raw = body.encode('utf-8')
            if len(raw) > room:
                body = raw[:room].decode('utf-8', 'ignore') + '\n\n[…the description was cut here]'
            out += f'\n\n## Description\n\n{body}'
        return out

    def _claude_facts(self, it):
        """The item's facts for claude, one `- Label: value` line each: type, status, dates, relations, links, its file."""
        f = it['fields']
        parent = next((i for i in self.items() if i['id'] and i['id'] == f.get('related_to')), None)
        facts = []

        def add(label, value):
            if value not in (None, '', []):
                facts.append(f'- {label}: {value}')

        add('Type', it['type'])
        add('Status', f.get('status'))
        add('Priority', f.get('priority'))
        add('Priority reason', f.get('priority_reason'))
        add('Planned', f.get('plan_day') or f.get('plan_week') or f.get('plan_month'))
        add('Start', f.get('start'))
        add('Due', f.get('due'))
        add('Date', f.get('date'))
        add('Time', f.get('time'))
        add('Attendees', ', '.join(f.get('attendees') or []))
        add('Source', f.get('source'))
        add('From', ', '.join(f.get('from') or []) if isinstance(f.get('from'), list) else f.get('from'))
        add('Related to', f"{parent.get('ref') or parent['id']} · {parent['title']}" if parent else f.get('related_to'))
        kind_names = dict((self.structure.extras.get('relation_kinds') or {}).get('kinds', []))  # Redmine's names

        def related(r):
            kind = self.relation_kind(it, r)
            return f"{r.get('ref') or r['id']} · {r['title']}" + (f' — {kind_names.get(kind, kind)}' if kind != 'relates' else '')
        add('Related', ', '.join(related(r) for r in self.related_of(it)) if it['id'] else None)
        add('Labels', ', '.join(f.get('labels') or []))
        add('Watchers', ', '.join(f.get('watchers') or []))
        ext = self.structure.external_ref  # the outside ticket: Redmine's, in the folder-per-type structure
        add(ext['label'], ' '.join(x for x in (f.get(ext['id_key']) and f"#{f[ext['id_key']]}", f.get(ext['url_key'])) if x))
        add('Tracker', f.get(ext['tracker_key']) if ext.get('tracker_key') else None)
        add('Local path', f.get('local_path'))
        add('Item file', self.abs(it['path']))
        links = ([{'label': f.get('url_label') or 'Link', 'url': f['url']}] if f.get('url') else []) + list(f.get('links') or [])
        if links:
            facts.append('- Links:')
            facts += [f"  - {l.get('label') or 'Link'}: {l.get('url')}" for l in links]
        return facts

    def _contact_lines(self, names):
        known = {r['name'].lower(): r for r in self._people_records()}
        groups = {g['name'].lower(): g for g in self._group_records()}
        return '\n'.join(people.contact_line(n, known.get(n.lower()), groups.get(n.lower())) for n in names)

    def watchers_note(self, names):
        """For a prompt: the item's watchers (TSK-051) and how to reach each, to tell them when its status changes.
        '' when it has none."""
        names = clean_people(names)
        if not names:
            return ''
        return '\n\n## Watchers\n\nTell them when its status changes, as each one says:\n\n' + self._contact_lines(names)

    def mentions_note(self, *texts):
        """For a prompt: the people the texts mention (@[Name]) and how to reach them, so that "send this to
        @[Ana]" carries Ana's email, Slack and Redmine user. '' when nobody is mentioned."""
        names = people.mentions(*texts)
        if not names:
            return ''
        return '\n\n## People mentioned\n\n' + self._contact_lines(names)

    def claude_cwd(self, key, fallback=''):
        """Where Claude should start: the item's Local path, else its parent's (up to five levels), else its
        project's (Ticketing), else the default folder from the settings, else the home folder. → {path, source, from_id}.
        With no key (a launch from the top bar) only the last two apply."""
        def good(raw):
            p = os.path.expanduser(str(raw or '').strip())
            return os.path.realpath(p) if p and os.path.isabs(p) and os.path.isdir(p) else None

        cur, seen, project = (self.find(key) if key else None), set(), None
        for depth in range(6 if cur else 0):
            path = good(cur['fields'].get('local_path'))
            if path:
                return {'path': path, 'source': 'item' if depth == 0 else 'parent', 'from_id': cur['id']}
            seen.add(cur['id'])
            project = project or (cur['fields'].get('project') if cur['type'] != 'project' else None)
            parent = cur['fields'].get('related_to')
            cur = next((i for i in self.items() if i['id'] == parent), None) if parent and parent not in seen else None
            if cur is None:
                break
        # Ticketing: a ticket belongs to its project through `project` (its key), not `related_to`: the project last
        if project:
            home = next((i for i in self.items() if i['type'] == 'project' and i['fields'].get('project_key') == project), None)
            path = good(home['fields'].get('local_path')) if home else None
            if path:
                return {'path': path, 'source': 'parent', 'from_id': home['id']}
        path = good(fallback)
        if path:
            return {'path': path, 'source': 'settings', 'from_id': None}
        return {'path': os.path.expanduser('~'), 'source': 'home', 'from_id': None}

    # ── trash: <root>/.task-manager/trash/ ───────────────────────────────────
    # A deleted item is moved here, next to a `<file>.meta.json` that remembers where it came from,
    # when it went and which related items were detached from it. Nothing leaves the trash unless
    # the user restores it or empties it. A file taken off an item goes to trash/attachments/; a deleted
    # item's own files stay in Attachments/ (a restore finds them) until the item is purged.
    def _trash_dir(self):
        return os.path.join(self.root, META_DIR, 'trash')

    def _attachments_trash(self):
        return os.path.join(self._trash_dir(), 'attachments')

    def _in_trash(self, trashed):
        src = self.abs(trashed)
        if not src.startswith(self._trash_dir() + os.sep) or not os.path.isfile(src):
            raise StoreError(404, f'not in the trash: {trashed}')
        return src

    @staticmethod
    def _trash_meta(path):
        for suffix in ('.meta.json', '.relations.json'):  # the second is how older deletes were recorded
            try:
                with open(path + suffix, encoding='utf-8') as f:
                    return json.load(f)
            except (OSError, ValueError):
                continue
        return {}

    def _drop_sidecars(self, path):
        for suffix in ('.meta.json', '.relations.json'):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)

    def _trash_files(self):
        folder = self._trash_dir()
        if not os.path.isdir(folder):
            return []
        return [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith('.md') and not n.startswith('.')]

    @staticmethod
    def _file_ids(path):
        """The ids a trashed file holds: its own and, for a converted item, the inbox id it came from."""
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                fields = fm.parse(fm.split(f.read())[0])
        except OSError:
            return []
        return [fields.get('id'), fields.get('converted_from')]

    @staticmethod
    def _bundle(path):
        """Where a trashed project keeps the rest of its folder: beside its note, `<note>.folder/`."""
        return path + '.folder'

    def _with_bundle(self, path):
        """A trashed file and, for a project, every .md of its folder that went with it."""
        out = [path]
        for dirpath, dirnames, filenames in os.walk(self._bundle(path)):
            dirnames.sort()
            out.extend(os.path.join(dirpath, n) for n in sorted(filenames) if n.endswith('.md') and not n.startswith('.'))
        return out

    def _comment_mds(self):
        """Every comment's file (Comments/<ref>/<at>.md), where comments are files: out of the walk (SKIP_DIRS)."""
        if not self._comment_files():
            return []
        top = os.path.join(self.root, self.structure.comments_folder)
        try:
            folders = sorted(os.listdir(top))
        except OSError:
            return []
        return [os.path.join(top, d, n) for d in folders if not d.startswith('.') and os.path.isdir(os.path.join(top, d))
                for n in tm_comments.names(os.path.join(top, d))]

    def _trash_mds(self):
        """Every .md in the trash that is (or was) an item: a deleted item's file, and those in a deleted project's folder."""
        return [p for path in self._trash_files() for p in self._with_bundle(path)]

    def _trashed_ids(self):
        return [i for path in self._trash_mds() for i in self._file_ids(path)]

    @staticmethod
    def _file_attachments(path):
        """The files a trashed item lists in its `attachments` (none when unreadable or not attachment paths)."""
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                return attachments.clean_list(fm.parse(fm.split(f.read())[0]).get('attachments'))
        except (OSError, ValueError):
            return []

    def _listed_attachments(self, purging=()):
        """Every attachment path some item lists: the live ones (hidden types too) and the deleted ones still in the
        trash, but those in `purging` (trashed files on their way out)."""
        listed = {p for it in self._scan(resolve=False, hidden_too=True)[0] for p in it['fields'].get('attachments') or []}
        purging = {os.path.realpath(p) for p in purging}
        listed.update(p for path in self._trash_files() if os.path.realpath(path) not in purging
                      for md in self._with_bundle(path) for p in self._file_attachments(md))
        return listed

    def _orphaned_by(self, purging):
        """The files the trashed items in `purging` list that no other item does: what goes with them."""
        listed = self._listed_attachments(purging)
        return list(dict.fromkeys(p for path in purging for md in self._with_bundle(path) for p in self._file_attachments(md)
                                  if p not in listed))

    def _drop_attachments(self, rels):
        """Delete for good these files of Attachments/, and their item's folder once it is empty. Only what
        attachment_file would serve: a path through a symlink out of the folder is left alone, and a symlinked file
        loses the link, never its target. → how many went."""
        top = os.path.join(self.root, attachments.DIR)
        n = 0
        for rel in rels:
            try:
                self.attachment_file(rel)
            except StoreError:
                continue
            path = os.path.join(self.root, *rel.split('/'))
            os.remove(path)
            n += 1
            folder = os.path.dirname(path)
            while folder != top and folder.startswith(top + os.sep):
                try:
                    os.rmdir(folder)  # only when empty: a file nobody lists stays, for the check to point at
                except OSError:
                    break
                folder = os.path.dirname(folder)
        return n

    def unlisted_attachments(self):
        """Warnings, never blocking: files in Attachments/ that no item lists, live or in the trash. A pass of its own,
        not part of check(): that one runs before every write, and both checkers skip the folder on purpose."""
        top = os.path.join(self.root, attachments.DIR)
        if not os.path.isdir(top):
            return []
        listed, out = self._listed_attachments(), []
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            for name in sorted(filenames):
                if name.startswith('.') or name in IGNORED_FILES:
                    continue
                rel = self.rel(os.path.join(dirpath, name)).replace(os.sep, '/')
                if rel not in listed:
                    out.append({'kind': 'unlisted_attachment', 'path': rel,
                                'detail': f'In {attachments.DIR}/, but no item lists it: the app never shows it.'})
        return out

    def removed_attachments(self):
        """How many files taken off an item wait in trash/attachments/: emptying the trash deletes them."""
        return sum(len(names) for _, _, names in os.walk(self._attachments_trash()))

    def trash(self):
        """What is in the trash, most recently deleted first."""
        out = []
        for path in self._trash_files():
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    fields, _ = fm.split(f.read())
                fields = fm.parse(fields)
            except OSError:
                continue
            name = os.path.basename(path)
            stamp = TRASH_STAMP_RE.match(name)
            meta = self._trash_meta(path)
            kind = self._type_of(self.rel(path), fields)
            deleted_at = meta.get('deleted_at')
            if not deleted_at and stamp:
                deleted_at = datetime.strptime(stamp.group(1) + stamp.group(2), '%Y%m%d%H%M%S').strftime('%Y-%m-%dT%H:%M:%S')
            original = meta.get('path') or os.path.join(self.folders.get(kind, ''), stamp.group(3) if stamp else name)
            # A project's note has no id: its key, which the trash kept, stands for one (as in the app).
            project = bool(meta.get('folder')) or self._owns_folder(kind)
            tid = next((str(v) for v in (fields.get('id'), meta.get('id') if project else None) if v not in (None, '')), None)
            out.append({
                'trashed': self.rel(path), 'id': tid, 'ref': self.structure.ref(kind, tid), 'type': kind,
                # A project's name is its folder's (its note has no subject).
                'title': str(fields.get('subject') or fields.get('title') or self._trashed_subject(original, fields)
                             or (project and os.path.dirname(original))
                             or os.path.splitext(stamp.group(3) if stamp else name)[0]),
                'original_path': original, 'deleted_at': deleted_at or '',
                'related_to': fields.get('related_to'),
                'unlinked': len(meta.get('children') or []) + len(meta.get('detached') or []) + len(meta.get('project_members') or []),
                'holds': len(self._with_bundle(path)) - 1,  # a project: the items of its folder that went with it
            })
        return sorted(out, key=lambda e: e['deleted_at'], reverse=True)

    def _trashed_subject(self, original, fields):
        """The subject of a trashed file, read as its structure reads it where it was: a Projects ticket keeps it in its
        file name (`STY-482 Pay with a card.md`), not in a key. None when the structure cannot tell."""
        codec = self.structure.codec
        if not codec:
            return None
        try:
            return codec.decode(original, fields).get('subject') or None
        except (KeyError, ValueError, TypeError, AttributeError):  # a file its structure does not classify
            return None

    # ── attachments (tm/attachments.py) ─────────────────────────────────────────
    @writes
    def add_attachment(self, key, filename, data, base_rev=None):
        """Keep `data` as one of the item's files — Attachments/<its folder>/<name>, "name-2.png" when the name is
        taken — and add it to its `attachments`. → the item."""
        if len(data) > attachments.MAX_BYTES:
            raise StoreError(413, f'an attachment is at most {attachments.MAX_BYTES // (1024 * 1024)} MB')
        try:
            name = attachments.safe_name(filename)
        except ValueError as e:
            raise StoreError(400, str(e)) from None
        with self._lock:
            it = self.find(key)
            self._unchanged_since(it, base_rev)
            folder = f'{attachments.DIR}/{attachments.owner_folder(it)}'
            os.makedirs(self.abs(folder), exist_ok=True)
            stem, ext = os.path.splitext(name)
            rel, n = f'{folder}/{name}', 1
            while os.path.lexists(self.abs(rel)):
                n += 1
                rel = f'{folder}/{stem}-{n}{ext}'
            atomic_write(self.abs(rel), data, exclusive=True)
            return self.update(key, {'attachments': [*(it['fields'].get('attachments') or []), rel]})

    @writes
    def remove_attachment(self, key, path, base_rev=None):
        """Take one file off the item: out of its `attachments`, and the file to .task-manager/trash/attachments/
        (never unlinked). → {item, trashed} (trashed: where it went, for restore_attachment; None when it was gone)."""
        with self._lock:
            it = self.find(key)
            self._unchanged_since(it, base_rev)
            current = list(it['fields'].get('attachments') or [])
            if path not in current:
                raise StoreError(404, f'{it.get("ref") or it["id"] or it["title"]} has no attachment {path}')
            src = self.abs(path)
            dst = None
            if os.path.isfile(src):
                trash = self._attachments_trash()
                os.makedirs(trash, exist_ok=True)
                dst, n = None, 0
                while dst is None or os.path.lexists(dst):
                    dst = os.path.join(trash, f"{datetime.now():%Y%m%d-%H%M%S}{'' if not n else f'-{n}'}-{os.path.basename(src)}")
                    n += 1
                shutil.move(src, dst)
            item = self.update(key, {'attachments': [p for p in current if p != path]})
            return {'item': item, 'trashed': self.rel(dst) if dst else None}

    @writes
    def restore_attachment(self, key, trashed, path):
        """Undo remove_attachment: the file back from the trash to `path`, and onto the item's list again. → the item."""
        with self._lock:
            it = self.find(key)
            try:
                path = attachments.clean_list([path])[0]
            except (ValueError, IndexError):
                raise StoreError(400, f'not an attachment: {path}') from None
            src = self.abs(trashed)
            if not src.startswith(os.path.realpath(self._attachments_trash()) + os.sep) or not os.path.isfile(src):
                raise StoreError(404, f'not in the trash: {trashed}')
            dst = self.abs(path)
            if os.path.lexists(dst):
                raise StoreError(409, f'{path} exists again: not overwritten')
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            return self.update(key, {'attachments': [*(it['fields'].get('attachments') or []), path]})

    def attachment_file(self, path):
        """The file on disk of an attachment path, for serving: inside Attachments/ (symlinks followed) and a file."""
        try:
            rel = attachments.clean_list([path])[0]
        except (ValueError, IndexError):
            raise StoreError(400, f'not an attachment: {path}') from None
        full = self.abs(rel)
        if not full.startswith(os.path.realpath(os.path.join(self.root, attachments.DIR)) + os.sep) or not os.path.isfile(full):
            raise StoreError(404, f'no such attachment: {rel}')
        return full

    # ── the vault as files (the sidebar's Explorer) ──────────────────────────
    # Nothing here caps what is *walked*: files() lists every folder and file of the vault, and search_files and
    # backlinks read every file. FILES_MAX caps only what one answer of files() carries, and it cuts the tail **after
    # sorting**, so what is left out is predictable (the last paths by name) and the page says so (`truncated`). A
    # file past it is still opened by its address, found by a search and listed as a backlink: Store.file_entry
    # answers for one path on its own. It used to be 5,000 and to cut before sorting, which dropped whatever the walk
    # reached last — a whole folder of a 5,700-entry vault went missing with no sign of it anywhere on the page.
    FILES_MAX = 20000
    FILES_SKIP = {'node_modules', '__pycache__'}  # unlike SKIP_DIRS, Attachments/ is listed: it holds real files
    # Hidden folders the Explorer never opens nor touches, shown or not: the app's own (ids, trash, the lock) and git's.
    # Matched case aside: on a Mac's disk `.GIT` is `.git`.
    FILES_PROTECTED = ('.git', '.task-manager')

    @classmethod
    def _protected(cls, name):
        return name.casefold() in cls.FILES_PROTECTED

    @classmethod
    def _listable(cls, rel, hidden=False):
        """Whether the Explorer shows `rel`: nothing skipped in it (node_modules…), and no hidden part (.obsidian,
        .DS_Store…) — or, with `hidden` (Show hidden files), none protected (.git, .task-manager)."""
        parts = [p for p in re.split(r'[\\/]+', str(rel or '')) if p not in ('', '.')]
        if not parts or any(p in cls.FILES_SKIP for p in parts):
            return False
        return not any(cls._protected(p) if hidden else p.startswith('.') for p in parts)

    def _walked(self, hidden=False, entries=None):
        """(rel, Entry) of every folder and file the Explorer shows — the whole vault, with no cap — in the index's
        walk order (each folder's subfolders, then its files, by name). Hidden ones (a name starting with '.') only
        with `hidden`. `entries`: a walk already in hand (files() reads it for the folder orders too)."""
        for rel, e in (self._entries() if entries is None else entries).items():
            if not hidden and any(p.startswith('.') for p in rel.split('/')):
                continue
            yield rel, e

    def _walked_files(self, hidden=False):
        """The files of _walked (no folders), by path: every text file a search or a backlink has to read, however
        many there are. Not files()['entries']: that one answer is capped, and a search of only the files the page
        happens to be showing finds nothing in the rest of the vault."""
        return sorted(((rel, e) for rel, e in self._walked(hidden) if e.kind == 'file'), key=lambda p: p[0])

    def files(self, hidden=False):
        """Every folder and file of the vault, as a flat list of {path, kind: dir|file, size, mtime, item?}, sorted
        by path. A file that is an item carries {key, type, status, title}. Hidden ones (a name starting with '.') only
        with `hidden`; then .git and .task-manager are listed as folders `sealed`, never walked into. At most
        FILES_MAX of them, the first by name: a vault with more says so (`truncated`), and file_entry opens one of the
        rest."""
        items = {it['path'].replace(os.sep, '/'): it for it in self.items()}
        entries = self._entries()  # the index's walk (tm/index.py): each folder's subfolders, then its files, by name
        out = []
        for rel, e in self._walked(hidden, entries):
            entry = {'path': rel, 'kind': e.kind, 'mtime': e.mtime}
            if e.sealed:
                entry['sealed'] = True
            if e.kind == 'dir' and self.full_structure.in_docs(rel) and f'{rel}/{ORDER_FILE}' in entries:
                order = self._read_order(rel)
                if order:
                    entry['order'] = order
            if e.kind == 'file':
                entry['size'] = e.size
                it = items.get(rel)
                if it:
                    entry['item'] = {'key': it['key'], 'type': it['type'], 'title': it['title'],
                                     'status': it['fields'].get('status'), 'rename': self._renames(it['type'])}
            out.append(entry)
        out.sort(key=lambda e: e['path'])
        truncated = len(out) > self.FILES_MAX  # the tail by name is left out, never a folder the walk reached late
        return {'entries': out[:self.FILES_MAX], 'truncated': truncated, 'total': len(out)}

    def file_entry(self, path):
        """What files() would list for the one path `path`, read from the disk now — and, for a folder, what it holds
        (one level). → {entry, children: [...] | None}; 404 when there is nothing there. This is how an address
        (#/files/<path>, #/docs/<path>) is answered without the whole list: the page's list may not hold the path yet
        (a file written in Obsidian a moment ago, or one past FILES_MAX), and "not in the list" is not "not in the
        vault"."""
        rel = self._rel_path(path)  # no '..', nothing under .git or .task-manager; a hidden file is fine
        full = self.abs(rel)
        kind = 'dir' if os.path.isdir(full) else 'file' if os.path.isfile(full) else None
        if not kind:
            raise StoreError(404, f'no such file: {rel}')
        items = {it['path'].replace(os.sep, '/'): it for it in self.items()}
        entry = self._disk_entry(rel, kind, items)
        children = None
        if kind == 'dir':
            children = []
            with os.scandir(full) as inside:  # one stat per child, from the dirent: a Docs folder may hold thousands
                for d in inside:
                    child = f'{rel}/{d.name}' if rel else d.name
                    if not self._listable(child, hidden=True):
                        continue
                    at_kind = 'dir' if d.is_dir() else 'file' if d.is_file() else None
                    if at_kind:
                        children.append(self._disk_entry(child, at_kind, items, d.stat()))
            children.sort(key=lambda e: e['path'])
        return {'entry': entry, 'children': children}

    def _disk_entry(self, rel, kind, items, st=None):
        """One entry of file_entry, from a stat of `rel` itself (not from the index's last walk)."""
        st = st if st is not None else os.stat(self.abs(rel))
        entry = {'path': rel, 'kind': kind, 'mtime': st.st_mtime}
        if kind == 'file':
            entry['size'] = st.st_size
            it = items.get(rel)
            if it:
                entry['item'] = {'key': it['key'], 'type': it['type'], 'title': it['title'],
                                 'status': it['fields'].get('status'), 'rename': self._renames(it['type'])}
        return entry

    SEARCH_MAX = 200     # lines answered, at most
    SEARCH_PER_FILE = 20  # of them from one file

    def search_files(self, query):
        """The lines of the vault's text files that hold `query` (case and accents aside), file by file, by path
        (hidden folders out). → {query, results: [{path, line, text}], files, truncated}. A file that is not text (not
        UTF-8, a NUL in it) or larger than SAVE_MAX is skipped. Every file of the vault is read: `truncated` says the
        *answer* was cut at SEARCH_MAX lines, never that part of the vault went unread."""
        q = index_fold(str(query or '').strip())
        if len(q) < 2:
            raise StoreError(400, 'search for 2 characters or more')
        results, files, truncated = [], 0, False
        for rel, e in self._walked_files():
            if e.size > self.SAVE_MAX:
                continue
            read = self.index.lines(rel)  # read and folded once per version of the file (tm/index.py)
            if read is None:
                continue
            hits = 0
            for n, (line, folded) in enumerate(zip(*read), 1):
                if q in folded:
                    if len(results) >= self.SEARCH_MAX:
                        truncated = True
                        break
                    results.append({'path': rel, 'line': n, 'text': line.strip()[:300]})
                    hits += 1
                    if hits >= self.SEARCH_PER_FILE:
                        break
            files += bool(hits)
            if truncated:
                break
        return {'query': query, 'results': results, 'files': files, 'truncated': truncated}

    def backlinks(self, path):
        """The Markdown files that link to `path` with a wikilink ([[name]], [[name|alias]], [[name#heading]] — by its
        name without .md, as Obsidian resolves them, case aside), each with its first such line. → {path, links:
        [{path, line, text, count}]}."""
        rel = self._rel_path(path)
        stem = os.path.splitext(os.path.basename(rel))[0]
        link = re.compile(r'\[\[\s*' + re.escape(stem) + r'\s*(?:[#|][^\]\n]*)?\]\]', re.IGNORECASE)
        # What each file links to is known from the index (and kept between runs): only those naming this stem are read
        # line by line. A stem with # or | in it cannot be told apart from a heading or an alias that way: every file then.
        wanted = None if ('#' in stem or '|' in stem) else stem.strip().lower()
        out = []
        # Every Markdown file of the vault, not only the ones one answer of files() carries: a backlink list that
        # quietly left out the files past a cap looked right and was wrong.
        for at, e in self._walked_files():
            if at == rel or not at.lower().endswith('.md') or e.size > self.SAVE_MAX:
                continue
            if wanted is not None and wanted not in (self.index.value(at, 'link_keys', link_keys, utf8=True) or ()):
                continue
            text = self.index.text(at)
            if text is None:
                continue
            hits = [(n, line) for n, line in enumerate(text.splitlines(), 1) if link.search(line)]
            if hits:
                n, line = hits[0]
                out.append({'path': at, 'line': n, 'text': line.strip()[:300], 'count': len(hits)})
        return {'path': rel, 'links': out}

    def _renames(self, item_type):
        """How the Explorer renames an item's file: 'file' (its name is free: the folder-per-type structure keys items by id), 'title' (the
        file is named after the title: change that), or None (the structure fixes its name)."""
        codec = self.structure.codec
        if not codec:
            return 'file'
        return 'title' if codec.title_is_name(item_type) else None

    def vault_file(self, path):
        """The file on disk of a vault-relative path, for serving: inside the vault (symlinks followed), under no
        protected folder (a hidden one is fine: .obsidian/app.json), and a file."""
        rel = str(path or '').strip().replace('\\', '/').lstrip('/')
        if not self._listable(rel, hidden=True) or any(p == '..' for p in rel.split('/')):
            raise StoreError(400, f'not a vault file: {path}')
        full = self.abs(rel)
        if not os.path.isfile(full) or not self._listable(self.rel(full), hidden=True):
            raise StoreError(404, f'no such file: {rel}')
        return full

    # ── the Explorer's operations: new folder, rename, move, delete ──────────
    # Every one is checked against the vault's structure after it is done, and undone when it would leave the vault
    # out of it (a type's folder renamed, an item moved where its type does not live…): one guard for every structure,
    # instead of rules per structure. An item's own file is never edited here: a delete goes through delete() (the
    # items' trash, its relations), and in a structure whose files are named after their title, a rename is a change of
    # title (update). A file some item lists as an attachment is managed from that item. Nothing is ever unlinked:
    # a deleted file or folder waits in .task-manager/trash/files/ until it is restored or the trash is emptied.

    def _files_trash(self):
        return os.path.join(self._trash_dir(), 'files')

    def _rel_path(self, path, allow_root=False):
        """A vault-relative path the Explorer may touch, as given (no '..', nothing under .git or .task-manager; a hidden
        file or folder is fine: Show hidden files edits them); '' only with allow_root."""
        rel = str(path or '').strip().replace('\\', '/').strip('/')
        if not rel and allow_root:
            return ''
        if not self._listable(rel, hidden=True) or any(p in ('', '.', '..') for p in rel.split('/')):
            raise StoreError(400, f'not a vault path: {path}')
        self.abs(rel)  # stays inside the root
        return rel

    @classmethod
    def _new_name(cls, name):
        """A name for a file or folder: one part, nothing a disk or Obsidian refuses, never .git or .task-manager (a
        hidden name is fine: .gitignore, .obsidian)."""
        name = unicodedata.normalize('NFC', str(name or '')).strip()
        if not name or set(name) == {'.'} or cls._protected(name) or re.search(r'[\x00-\x1f\x7f/\\:*?"<>|]', name):
            raise StoreError(400, f'not a usable name: {name or "(empty)"}')
        return name

    def _item_at(self, rel):
        return next((it for it in self._scan(resolve=False, hidden_too=True)[0] if it['path'] == rel), None)

    def _items_under(self, rel):
        return [it for it in self._scan(resolve=False, hidden_too=True)[0] if it['path'].startswith(rel + '/')]

    def _refuse_items_into_docs(self, rel, new_rel):
        """An item never goes into a Docs folder: nothing there is scanned, so it would vanish from the app (TSK-039)."""
        if not self.full_structure.in_docs(new_rel) or self.full_structure.in_docs(rel):
            return
        hit = [self._item_at(rel)] if os.path.isfile(self.abs(rel)) else self._items_under(rel)
        hit = [it for it in hit if it]
        if hit:
            raise StoreError(409, f'{hit[0]["ref"] or hit[0]["path"]} is an item: a Docs folder holds documents, and the app would '
                             'stop seeing it there' + (f' (and {len(hit) - 1} more)' if len(hit) > 1 else ''))

    def _refuse_items_into_hidden(self, rel, new_rel):
        """An item never goes under a hidden name: hidden files are not scanned, so it would vanish from the app."""
        if not any(p.startswith('.') for p in new_rel.split('/')) or any(p.startswith('.') for p in rel.split('/')):
            return
        hit = [self._item_at(rel)] if os.path.isfile(self.abs(rel)) else self._items_under(rel)
        hit = [it for it in hit if it]
        if hit:
            raise StoreError(409, f'{hit[0]["ref"] or hit[0]["path"]} is an item: under a hidden name the app would stop '
                             'seeing it' + (f' (and {len(hit) - 1} more)' if len(hit) > 1 else ''))

    # ── canvases ─────────────────────────────────────────────────────────────
    CANVAS_SUFFIX = '.excalidraw.md'
    _CANVAS_HOST = re.compile(r'^[A-Za-z][A-Za-z0-9 _-]{0,40}$')

    def canvas_folder(self, host):
        """Where a page's canvases live: `<Docs>/Canvases/<host>` (inside Docs, so no scan or check takes them for
        items, and they show in Docs and the Explorer as the files they are)."""
        host = str(host or '').strip()
        if not self._CANVAS_HOST.match(host):
            raise StoreError(400, f'not a canvas host: {host!r}')
        return f'{self.full_structure.docs_folder}/Canvases/{host}'

    def canvases(self, host):
        """A page's canvases (Goals', later others'): each an Obsidian Excalidraw file `<name>.excalidraw.md` in
        canvas_folder(host), read and written as any vault file (/api/files/raw, /api/files/save with its rev).
        → {folder, canvases: [{name, path, rev, mtime}]} by name; none while the folder does not exist."""
        folder = self.canvas_folder(host)
        full = self.abs(folder)
        out = []
        if os.path.isdir(full):
            for name in sorted(os.listdir(full), key=str.lower):
                path = os.path.join(full, name)
                if name.startswith('.') or not name.endswith(self.CANVAS_SUFFIX) or not os.path.isfile(path):
                    continue
                out.append({'name': name[:-len(self.CANVAS_SUFFIX)], 'path': f'{folder}/{name}',
                            'rev': self.disk_rev(path), 'mtime': int(os.stat(path).st_mtime)})
        return {'folder': folder, 'canvases': out}

    def all_canvases(self):
        """Every canvas of the vault, whoever's (the Canvas page, views/canvases.js): {folder, canvases: [{host, name,
        path, rev, mtime}]} by host, then name. A host is a folder of <Docs>/Canvases: `General` for those of no page,
        `Goals`, an item's ref (`STY-482`) or a project's key. A file in no host's folder, or not a canvas, is left out."""
        folder = f'{self.full_structure.docs_folder}/Canvases'
        root = self.abs(folder)
        out = []
        if os.path.isdir(root):
            for host in sorted(os.listdir(root), key=str.lower):
                if self._CANVAS_HOST.match(host) and os.path.isdir(os.path.join(root, host)):
                    out.extend(dict(c, host=host) for c in self.canvases(host)['canvases'])
        return {'folder': folder, 'canvases': out}

    def canvas_index(self):
        """How many canvases each host has: {host: n}, hosts without one left out. An item's are kept by its ref
        (`STY-482`, a project's by its key): its Canvas tab counts them from here (panel.js canvasTab)."""
        root = self.abs(f'{self.full_structure.docs_folder}/Canvases')
        out = {}
        if os.path.isdir(root):
            for host in os.listdir(root):
                full = os.path.join(root, host)
                if not self._CANVAS_HOST.match(host) or not os.path.isdir(full):
                    continue
                n = sum(1 for name in os.listdir(full)
                        if not name.startswith('.') and name.endswith(self.CANVAS_SUFFIX) and os.path.isfile(os.path.join(full, name)))
                if n:
                    out[host] = n
        return out

    # ── docs (TSK-039) ───────────────────────────────────────────────────────
    def docs_roots(self):
        """Where this vault's documents are: [{project, title, path, exists, archived, roots}] — one per project when the
        structure keeps docs in them (Ticketing: `<Project>/Docs`), by title, then the vault's own (`project` None). A
        folder that is not there yet is listed too (`exists` false): the page offers to start it. `roots`: the folders
        in it, each the top of a tree of docs."""
        s = self.full_structure

        def entry(project, title, rel, archived=False):
            full = os.path.join(self.root, rel)
            exists = os.path.isdir(full)
            roots = sorted(d for d in os.listdir(full) if not d.startswith('.') and os.path.isdir(os.path.join(full, d))) if exists else []
            return {'project': project, 'title': title, 'path': rel, 'exists': exists, 'archived': archived, 'roots': roots}
        out = []
        if s.docs_in_projects:
            projects = [it for it in self._scan(resolve=False, hidden_too=True)[0] if it['type'] == 'project']
            for it in sorted(projects, key=lambda i: i['title'].lower()):
                key = str(it['fields'].get('project_key') or it['fields'].get('project') or '')
                out.append(entry(key or None, it['title'], f"{os.path.dirname(it['path'])}/{s.docs_folder}", bool(it['fields'].get('archived'))))
        out.append(entry(None, '', s.docs_folder))
        return out

    DOC_STATUSES = ('draft', 'published')  # a doc's doc_status (plans/TSK-039 §3.6)

    @writes_files
    def set_order(self, folder, names):
        """The order a Docs folder shows its entries in (TSK-039 phase 2): `names` as dragged, kept in its `.order` — a
        hidden file in the folder, so it travels with it whatever moves it. Names not in the folder are dropped; an
        empty list removes it (the folder sorts as everywhere else). Only in a Docs folder. → {folder, order}."""
        with self._lock:
            rel = self._rel_path(folder, allow_root=True)
            if not rel or not self.full_structure.in_docs(rel) or not os.path.isdir(self.abs(rel)):
                raise StoreError(400, f'not a Docs folder: {rel or "(the vault)"}')
            return {'folder': rel, 'order': self._write_order(rel, names)}

    def _read_order(self, folder_rel):
        try:
            with open(os.path.join(self.abs(folder_rel), ORDER_FILE), encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return []
        return [n for n in data if isinstance(n, str)] if isinstance(data, list) else []

    def _write_order(self, folder_rel, names):
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise StoreError(400, 'names must be a list of names')
        full = self.abs(folder_rel)
        there = set(os.listdir(full))
        order = [n for n in dict.fromkeys(names) if n in there and not n.startswith('.')]
        path = os.path.join(full, ORDER_FILE)
        if order:
            atomic_write(path, json.dumps(order, ensure_ascii=False, indent=1) + '\n')
        elif os.path.exists(path):
            os.remove(path)
        return order

    @writes_files
    def update_doc(self, path, values, base_rev=None):
        """A doc's own properties (plans/TSK-039 §3.6): `doc_status`, `owner` (a person, written as [[Name]]), `tags` —
        and `project` (a key, or None/'' for the vault's own Docs), which moves it to that project's Docs folder, at
        the same place under it, since a doc's project is where it is. `updated_date` becomes today; a doc with no
        frontmatter yet gets `fileClass: Doc`. Refused (409) when the file changed since `base_rev`. → {path, rev}."""
        if not isinstance(values, dict):
            raise StoreError(400, 'values must be an object')
        with self._lock:
            rel = self._rel_path(path)
            container = self.full_structure.docs_container(rel)
            full = self.abs(rel)
            if not container or not rel.lower().endswith('.md') or not os.path.isfile(full):
                raise StoreError(404, f'not a doc: {rel}')
            if base_rev and self.disk_rev(full) != base_rev:
                raise StoreError(409, f'{rel} changed on disk since it was opened', rev=self.disk_rev(full))
            with open(full, encoding='utf-8') as f:
                text = f.read()
            updates = {}
            if 'doc_status' in values:
                if values['doc_status'] not in self.DOC_STATUSES:
                    raise StoreError(400, f"doc_status is one of {', '.join(self.DOC_STATUSES)}")
                updates['doc_status'] = values['doc_status']
            if 'owner' in values:
                name = str(values['owner'] or '').strip().removeprefix('[[').removesuffix(']]').strip()
                updates['owner'] = f'[[{name}]]' if name else ''
            if 'tags' in values:
                tags = values['tags']
                if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                    raise StoreError(400, 'tags must be a list of text')
                updates['tags'] = list(dict.fromkeys(t.strip().lstrip('#') for t in tags if t.strip().lstrip('#')))
            new_rel = rel
            if 'project' in values:
                key = values['project'] or None
                target = next((c for c in self.docs_roots() if c['project'] == key), None)
                if target is None:
                    raise StoreError(400, f'no such project: {key}')
                new_rel = f"{target['path']}/{rel[len(container) + 1:]}"
                updates['project'] = f"[[00 {target['path'].split('/')[0]}]]" if key else ''
            if not str(fm.parse(fm.split(text)[0]).get('fileClass') or '').strip():
                updates = {'fileClass': 'Doc', **updates}
            updates['updated_date'] = datetime.now().strftime('%Y-%m-%d')
            dst = full
            if new_rel != rel:
                dst = self.abs(new_rel)
                if os.path.lexists(dst):
                    raise StoreError(409, f'already exists: {new_rel}')
            atomic_write(full, fm.patch(text, updates))
            if dst != full:
                made = []
                up = os.path.dirname(dst)
                while not os.path.isdir(up):
                    made.append(up)
                    up = os.path.dirname(up)

                def do():
                    for d in reversed(made):
                        os.mkdir(d)
                    shutil.move(full, dst)

                def undo():
                    shutil.move(dst, full)
                    for d in made:
                        os.rmdir(d)
                self._keeping_structure(do, undo)
            return {'path': new_rel, 'rev': self.disk_rev(dst)}

    @writes
    def note_to_doc(self, key, folder):
        """A note becomes a doc (TSK-039 phase 4). Its text goes to the Docs `folder` as "<its title>.md" with the Doc
        frontmatter: its labels as tags, its creation date, and the project of that folder. Every [[link]] to the note
        is rewritten to the doc (backed up, _relink); the item it hung from links the doc in its `docs` when it can;
        and the note goes to the trash, where it can be restored. → {path}."""
        with self._lock:
            it = self.read(key)
            if it['type'] != 'note':
                raise StoreError(400, f"only a note becomes a doc, not a {it['type']}")
            rel = self._rel_path(folder, allow_root=True)
            container = self.full_structure.docs_container(rel)
            if not rel or not container:
                raise StoreError(400, f'not a Docs folder: {rel or "(the vault)"}')
            os.makedirs(self.abs(rel), exist_ok=True)  # a Docs folder is always one the structure allows
            title = ' '.join(re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|#\[\]^]', ' ', it['title']).split()).strip(' .') or 'Untitled'
            name = self._free_name(rel, f'{title[:120].rstrip(" .")}.md')
            new_rel = f'{rel}/{name}'
            f = it['fields']
            today = datetime.now().strftime('%Y-%m-%d')
            project = container.split('/')[0] if '/' in container else ''
            atomic_write(self.abs(new_rel), fm.build({
                'fileClass': 'Doc', 'project': f'[[00 {project}]]' if project else '', 'doc_status': 'draft', 'owner': '',
                'tags': list(f.get('labels') or []), 'creation_date': str(f.get('created_at') or '')[:10] or today, 'updated_date': today,
            }, it['body']))
            old_stem, new_stem = os.path.splitext(os.path.basename(it['path']))[0], os.path.splitext(name)[0]
            self._relink(old_stem, new_stem, now_stamp())
            parent = next((i for i in self.items() if f.get('related_to') and i['id'] == f['related_to']), None)
            if parent and 'docs' in self.structure.allowed_fields(parent['type']):
                self.update(parent['key'], {'docs': [*(parent['fields'].get('docs') or []), f'[[{new_stem}]]']})
            self.delete(it['key'])
            return {'path': new_rel}

    def _relink_docs_folder(self, old, new):
        """A folder moved or renamed: the items that link it (or a folder in it) in their `docs` follow it, each file
        copied first to .task-manager/backup/<stamp>-rename/ as _relink does. Not on a vault that does not match its
        structure (its items are read-only): there the link shows as not found until it is fixed. A link is a path
        (`Docs/Guide.md`) or, in Projects, a wikilink with its folders (`[[Acme Web/Docs/Guide]]`)."""
        if not getattr(_writing, 'matched', True):
            return 0

        def moved(d):
            for pre in ('', '[['):
                if isinstance(d, str) and d.startswith(f'{pre}{old}/'):
                    return f'{pre}{new}/{d[len(pre) + len(old) + 1:]}'
            return d
        hits = [(it, [moved(d) for d in docs]) for it in self.items()
                for docs in [it['fields'].get('docs') or []] if any(moved(d) != d for d in docs)]
        if not hits:
            return 0
        stamp = now_stamp()
        backup = os.path.join(self.root, META_DIR, 'backup', f"{stamp.replace(':', '').replace('T', '-')}-rename")
        for it, docs in hits:
            copy = os.path.join(backup, it['path'])
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            shutil.copy2(self.abs(it['path']), copy)
            self.update(it['key'], {'docs': docs})
        return len(hits)

    def _touch_doc(self, rel, text):
        """A doc saved from the editor: its `updated_date` is today, when it has the Doc frontmatter."""
        if not self.full_structure.in_docs(rel) or not rel.lower().endswith('.md'):
            return text
        fields = fm.parse(fm.split(text)[0])
        today = datetime.now().strftime('%Y-%m-%d')
        if str(fields.get('fileClass') or '').strip() != 'Doc' or str(fields.get('updated_date') or '') == today:
            return text
        return fm.patch(text, {'updated_date': today})

    def _listed_under(self, rel, listed=None):
        """The attachment paths some item lists that are `rel` or inside it."""
        listed = self._listed_attachments() if listed is None else listed
        return sorted(p for p in listed if p == rel or p.startswith(rel + '/'))

    def _refuse_attachments(self, rel, doing):
        hit = self._listed_under(rel)
        if hit:
            raise StoreError(409, f'{hit[0]} is an attachment of an item: {doing} it from that item'
                             + (f' (and {len(hit) - 1} more)' if len(hit) > 1 else ''))

    def _keeping_structure(self, do, undo):
        """do(); and when the vault matched its structure before but does not after, undo() and refuse (409), naming
        what would not match."""
        before = self.check()['ok']
        do()
        if not before:
            return
        after = self.check()
        if not after['ok']:
            undo()
            found = ' '.join(f"{f['path']}: {f['detail']}" for f in after['blocking'][:3])
            raise StoreError(409, f'That would leave the vault out of its structure, so nothing was changed. {found}',
                             check=after)

    def _missing_folders(self, rel, parents):
        """The folders above `rel` that are not there, deepest first: [] when its folder exists; with `parents` they are
        what a write makes along with it, without it a missing one is refused (404)."""
        made, up = [], os.path.dirname(self.abs(rel))
        while not os.path.isdir(up):
            if os.path.lexists(up) or not parents:
                raise StoreError(404, f'no such folder: {os.path.dirname(rel) or "(the vault)"}')
            made.append(up)
            up = os.path.dirname(up)
        return made

    @writes_files
    def make_folder(self, path, parents=False):
        """A new empty folder at `path`, inside one that exists — or, with `parents`, along with the ones above it that
        do not (a project's first docs root: `<Project>/Docs/<Root>` in one go). → {path}."""
        with self._lock:
            rel = self._rel_path(path)
            full = self.abs(rel)
            if os.path.lexists(full):
                raise StoreError(409, f'already exists: {rel}')
            made = [full, *self._missing_folders(rel, parents)]  # deepest first: what an undo removes

            def do():
                for d in reversed(made):
                    os.mkdir(d)

            def undo():
                for d in made:
                    os.rmdir(d)
            self._keeping_structure(do, undo)
            return {'path': rel}

    SAVE_MAX = 2 * 1024 * 1024  # what the Explorer reads into the page (views/files.js MAX_TEXT): no larger is edited

    @staticmethod
    def disk_rev(full):
        """A file's version as the editor knows it: changes with any write, to the nanosecond, whatever wrote it."""
        st = os.stat(full)
        return f'{st.st_mtime_ns}-{st.st_size}'

    @writes_files
    def save_file(self, path, text, base_rev=None, force=False):
        """A vault file's new text, from the Explorer's editor. → {path, rev, size, mtime}.

        Only a file that is text already (UTF-8, no NUL, at most SAVE_MAX) and stays so. When `base_rev` is given
        and the file changed on disk since (Obsidian, another tab, a sync), refused (409, with its rev) unless `force`.
        A file written with CRLF keeps CRLF (a textarea gives LF). An item's file is saved as any file — the store
        reads it back as it reads an outside edit — and a save that would leave the vault out of its structure (an
        id or a type changed in its frontmatter) is undone and refused (_keeping_structure)."""
        if not isinstance(text, str):
            raise StoreError(400, 'text must be a string')
        with self._lock:
            rel = self._rel_path(path)
            full = self.abs(rel)
            if not os.path.isfile(full):
                raise StoreError(404, f'no such file: {rel}')
            if os.path.getsize(full) > self.SAVE_MAX:
                raise StoreError(400, f'too large to edit here: {rel}')
            with open(full, 'rb') as f:
                old = f.read()
            try:
                if b'\x00' in old:
                    raise UnicodeDecodeError('utf-8', old, 0, 1, 'NUL')
                old_text = old.decode('utf-8')
            except UnicodeDecodeError:
                raise StoreError(400, f'not a text file: {rel}') from None
            if base_rev and not force and self.disk_rev(full) != base_rev:
                raise StoreError(409, f'{rel} changed on disk since it was opened', rev=self.disk_rev(full))
            if '\r\n' in old_text and '\r' not in text:
                text = text.replace('\n', '\r\n')
            if text != old_text:
                text = self._touch_doc(rel, text)
            if len(text.encode('utf-8')) > self.SAVE_MAX:
                raise StoreError(400, 'too large to save here')
            self._keeping_structure(lambda: atomic_write(full, text), lambda: atomic_write(full, old))
            st = os.stat(full)
            return {'path': rel, 'rev': self.disk_rev(full), 'size': st.st_size, 'mtime': int(st.st_mtime)}

    def _free_name(self, folder_rel, name, copy=False):
        """`name` in `folder_rel`, or the first free variant of it: "name (2).ext" … — "name copy.ext", "name copy 2.ext"
        … for a duplicate. Nothing is ever written over."""
        stem, ext = os.path.splitext(name)
        if ext and not stem:  # ".env"-like: all stem
            stem, ext = name, ''
        candidates = ([f'{stem} copy{ext}'] + [f'{stem} copy {n}{ext}' for n in range(2, 1000)]) if copy \
            else ([name] + [f'{stem} ({n}){ext}' for n in range(2, 1000)])
        for c in candidates:
            if not os.path.lexists(os.path.join(self.abs(folder_rel) if folder_rel else self.root, c)):
                return c
        raise StoreError(409, f'no free name for {name}')

    def _parent_folder(self, folder):
        rel = self._rel_path(folder, allow_root=True)
        full = self.abs(rel) if rel else self.root
        if not os.path.isdir(full):
            raise StoreError(404, f'no such folder: {rel or "(the vault)"}')
        return rel, full

    @writes_files
    def create_file(self, path, text='', parents=False):
        """A new file at `path`, in a folder that exists — or, with `parents`, along with the folders above it that do
        not (a project's first doc: `<Project>/Docs/<Doc>.md` in one go) — with `text` (a Markdown file with nothing
        given starts with its name as a heading). Never over an existing one. → {path}."""
        if not isinstance(text, str):
            raise StoreError(400, 'text must be a string')
        with self._lock:
            rel = self._rel_path(path)
            self._new_name(os.path.basename(rel))
            full = self.abs(rel)
            if os.path.lexists(full):
                raise StoreError(409, f'already exists: {rel}')
            made = self._missing_folders(rel, parents)
            if not text and rel.lower().endswith('.md'):
                text = f'# {os.path.splitext(os.path.basename(rel))[0]}\n'

            def do():
                for d in reversed(made):
                    os.mkdir(d)
                atomic_write(full, text, exclusive=True)

            def undo():
                os.remove(full)
                for d in made:
                    os.rmdir(d)
            self._keeping_structure(do, undo)
            return {'path': rel}

    @writes_files
    def duplicate_file(self, path):
        """A copy of a file next to it ("name copy.ext"). Not of an item's file: the copy would carry its id (create
        a new item instead). → {path}."""
        with self._lock:
            rel = self._rel_path(path)
            full = self.abs(rel)
            if not os.path.isfile(full):
                raise StoreError(404, f'no such file: {rel}')
            if self._item_at(rel):
                raise StoreError(409, f'{os.path.basename(rel)} is an item: a copy would carry its id. Create a new item instead.')
            folder = os.path.dirname(rel)
            name = self._free_name(folder, os.path.basename(rel), copy=True)
            dst = os.path.join(os.path.dirname(full), name)
            with open(full, 'rb') as f:
                data = f.read()
            self._keeping_structure(lambda: atomic_write(dst, data, exclusive=True), lambda: os.remove(dst))
            return {'path': f'{folder}/{name}' if folder else name}

    @writes_files
    def upload_file(self, folder, filename, data):
        """A file brought in from the computer (dropped on the Explorer) into `folder`, under its own name or the first
        free variant of it ("name (2).ext"). → {path}."""
        if len(data) > attachments.MAX_BYTES:
            raise StoreError(413, f'a file is at most {attachments.MAX_BYTES // (1024 * 1024)} MB')
        with self._lock:
            folder_rel, full_folder = self._parent_folder(folder)
            name = self._free_name(folder_rel, self._new_name(os.path.basename(str(filename or '').replace('\\', '/'))))
            dst = os.path.join(full_folder, name)
            self._keeping_structure(lambda: atomic_write(dst, data, exclusive=True), lambda: os.remove(dst))
            return {'path': f'{folder_rel}/{name}' if folder_rel else name}

    @writes_files
    def rename_path(self, path, name):
        """Give the file or folder at `path` the name `name`, in the same folder. A Markdown file's `[[old]]` links in
        the vault follow it. → {path} (the new one)."""
        with self._lock:
            rel = self._rel_path(path)
            name = self._new_name(name)
            src = self.abs(rel)
            if not os.path.lexists(src):
                raise StoreError(404, f'no such file or folder: {rel}')
            new_rel = '/'.join([*rel.split('/')[:-1], name])
            if new_rel == rel:
                return {'path': rel}
            dst = self.abs(new_rel)
            if os.path.lexists(dst) and os.path.normcase(dst) != os.path.normcase(src):
                raise StoreError(409, f'already exists: {new_rel}')
            it = self._item_at(rel)
            if it and self.structure.codec:
                raise StoreError(409, f'{it.get("ref") or it["id"] or it["title"]} is named after its title: change its title instead')
            self._refuse_attachments(rel, 'rename')
            self._refuse_items_into_hidden(rel, new_rel)
            self._keeping_structure(lambda: os.rename(src, dst), lambda: os.rename(dst, src))
            if os.path.isdir(dst):
                self._relink_docs_folder(rel, new_rel)
            parent = '/'.join(rel.split('/')[:-1])
            if parent and self.full_structure.in_docs(parent):  # it keeps its place in its Docs folder's order
                order = self._read_order(parent)
                old_name = rel.split('/')[-1]
                if old_name in order:
                    self._write_order(parent, [name if n == old_name else n for n in order])
            old_stem, new_stem = (os.path.splitext(os.path.basename(p))[0] for p in (rel, new_rel))
            if os.path.isfile(dst) and dst.endswith('.md') and old_stem != new_stem:
                self._relink(old_stem, new_stem, now_stamp())
            return {'path': new_rel}

    @writes_files
    def move_path(self, path, to, order=None):
        """Move the file or folder at `path` into the folder `to` ('' is the vault), keeping its name. With `order` (a
        Docs folder's names as they should show, set_order) the folder takes that order too: the same folder only
        reorders. → {path}."""
        with self._lock:
            rel = self._rel_path(path)
            folder = self._rel_path(to, allow_root=True)
            src = self.abs(rel)
            if not os.path.lexists(src):
                raise StoreError(404, f'no such file or folder: {rel}')
            target = self.abs(folder) if folder else self.root
            if not os.path.isdir(target):
                raise StoreError(404, f'no such folder: {folder}')
            if folder == rel or folder.startswith(rel + '/'):
                raise StoreError(400, f'a folder cannot go inside itself: {rel}')
            new_rel = '/'.join(filter(None, [folder, os.path.basename(rel)]))
            if order is not None and not (folder and self.full_structure.in_docs(folder)):
                raise StoreError(400, 'an order is kept only in a Docs folder')
            if new_rel != rel:
                dst = self.abs(new_rel)
                if os.path.lexists(dst):
                    raise StoreError(409, f'already exists: {new_rel}')
                self._refuse_attachments(rel, 'move')
                self._refuse_items_into_docs(rel, new_rel)
                self._refuse_items_into_hidden(rel, new_rel)
                self._keeping_structure(lambda: shutil.move(src, dst), lambda: shutil.move(dst, src))
                if os.path.isdir(dst):
                    self._relink_docs_folder(rel, new_rel)
            if order is not None:
                self._write_order(folder, order)
            return {'path': new_rel}

    @writes_files
    def delete_path(self, path):
        """Delete the file or folder at `path`: an item through delete() (the items' trash); anything else to
        .task-manager/trash/files/. A folder that still holds items is refused: delete them first, each with its own
        relations. → {trashed, path, item?}."""
        with self._lock:
            rel = self._rel_path(path)
            src = self.abs(rel)
            if not os.path.lexists(src):
                raise StoreError(404, f'no such file or folder: {rel}')
            it = self._item_at(rel)
            if it:
                return {**self.delete(it['key']), 'path': rel, 'item': it['key']}
            self._refuse_attachments(rel, 'delete')
            if os.path.isdir(src):
                inside = self._items_under(rel)
                if inside:
                    raise StoreError(409, f'{rel} holds {len(inside)} item{"s" if len(inside) != 1 else ""}: delete '
                                     f'{"them" if len(inside) != 1 else "it"} first (each with its relations)')
            when = datetime.now()
            trash = self._files_trash()
            os.makedirs(trash, exist_ok=True)
            slot, n = None, 0
            while slot is None or os.path.lexists(slot):  # two deletes in one second
                slot = os.path.join(trash, f"{when:%Y%m%d-%H%M%S}{'' if not n else f'-{n}'}")
                n += 1
            os.mkdir(slot)
            dst = os.path.join(slot, os.path.basename(src))

            def undo():
                shutil.move(dst, src)
                os.rmdir(slot)
            self._keeping_structure(lambda: shutil.move(src, dst), undo)
            atomic_write(slot + '.json', json.dumps({'path': rel, 'kind': 'dir' if os.path.isdir(dst) else 'file',
                                                     'deleted_at': f'{when:%Y-%m-%dT%H:%M:%S}'}, ensure_ascii=False))
            return {'trashed': self.rel(slot), 'path': rel}

    def trashed_files(self):
        """The files and folders deleted from the Explorer, most recent first: [{trashed, path, kind, deleted_at}]."""
        trash = self._files_trash()
        if not os.path.isdir(trash):
            return []
        out = []
        for name in os.listdir(trash):
            slot = os.path.join(trash, name)
            if not os.path.isdir(slot):
                continue
            try:
                with open(slot + '.json', encoding='utf-8') as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                inside = os.listdir(slot)
                meta = {'path': inside[0] if inside else name, 'kind': 'file', 'deleted_at': ''}
            out.append({'trashed': self.rel(slot), 'path': meta.get('path') or name, 'kind': meta.get('kind') or 'file',
                        'deleted_at': meta.get('deleted_at') or ''})
        return sorted(out, key=lambda e: e['deleted_at'], reverse=True)

    def _file_slot(self, trashed):
        slot = self.abs(trashed)
        trash = os.path.realpath(self._files_trash())
        if os.path.dirname(slot) != trash or not os.path.isdir(slot):
            raise StoreError(404, f'not in the trash: {trashed}')
        return slot

    @writes_files
    def restore_file(self, trashed):
        """A deleted file or folder back where it was (its folders made again if they went too). → {path}."""
        with self._lock:
            slot = self._file_slot(trashed)
            entry = next((e for e in self.trashed_files() if e['trashed'] == self.rel(slot)), None)
            rel = self._rel_path(entry['path'])
            inside = [n for n in os.listdir(slot)]
            if len(inside) != 1:
                raise StoreError(409, f'{trashed} does not hold one file or folder: restore it by hand')
            src, dst = os.path.join(slot, inside[0]), self.abs(rel)
            if os.path.lexists(dst):
                raise StoreError(409, f'{rel} exists again: not overwritten')
            parent = os.path.dirname(dst)
            made = not os.path.isdir(parent)
            os.makedirs(parent, exist_ok=True)

            def undo():
                shutil.move(dst, src)
                if made:
                    try:
                        os.removedirs(parent)
                    except OSError:
                        pass
            self._keeping_structure(lambda: shutil.move(src, dst), undo)
            os.rmdir(slot)
            if os.path.exists(slot + '.json'):
                os.remove(slot + '.json')
            return {'path': rel}

    @writes_files
    def purge_file(self, trashed):
        """A deleted file or folder gone for good."""
        with self._lock:
            slot = self._file_slot(trashed)
            shutil.rmtree(slot)
            if os.path.exists(slot + '.json'):
                os.remove(slot + '.json')
            return {'purged': trashed}

    @writes
    def delete(self, key, base_rev=None):
        """Move to <root>/.task-manager/trash/ — recoverable, never unlinked. Whatever was related
        to the item (its tasks, notes, activities…) is left with no relation instead of pointing at
        something that no longer exists; the trash remembers which, so a restore can relink them."""
        with self._lock:
            it = self.find(key)
            self._unchanged_since(it, base_rev)
            if self._owns_folder(it['type']):
                return self._delete_project(it)
            # Every child, the hidden ones too (a type this vault turned off): none may keep pointing at a deleted item.
            scanned = self._scan(hidden_too=True)[0]
            children = [c for c in scanned if it['id'] and c['id'] != it['id'] and c['fields'].get('related_to') == it['id']]
            # A goal's items name it in `goal:`: they leave it too, and the trash keeps each one's place for a restore.
            members = [c for c in scanned if it['type'] == 'goal' and it['id'] and c['fields'].get('goal') == it['id']]
            src = self.abs(it['path'])
            trash = self._trash_dir()
            os.makedirs(trash, exist_ok=True)
            when = datetime.now()
            dst, n = None, 0
            while dst is None or os.path.exists(dst):  # two deletes of the same file in one second
                dst = os.path.join(trash, f"{when:%Y%m%d-%H%M%S}{'' if not n else f'-{n}'}-{os.path.basename(src)}")
                n += 1
            shutil.move(src, dst)
            for c in children:  # a relation is not an edit of the item: updated_at stays
                self._patch_fields(c, {'related_to': None})
            for c in members:
                self._patch_fields(c, {'goal': None, 'goal_order': None})
            atomic_write(dst + '.meta.json', json.dumps({
                'id': it['id'], 'type': it['type'], 'path': it['path'], 'deleted_at': f'{when:%Y-%m-%dT%H:%M:%S}',
                # Its project by key: a restore finds its folder by that, even when the project was renamed since.
                **({'project': it['fields']['project']} if it['fields'].get('project') else {}),
                'children': [c['id'] for c in children if c['id']],
                **({'members': [[c['id'], c['fields'].get('goal_order')] for c in members if c['id']]} if members else {})},
                ensure_ascii=False))
        return {'trashed': self.rel(dst), 'restore_to': it['path'], 'unlinked': len(children) + len(members)}

    def _owns_folder(self, item_type):
        codec = self.structure.codec
        return bool(codec and getattr(codec, 'owns_folder', None) and codec.owns_folder(item_type))

    def _trash_slot(self, name, when):
        """A free path in the trash for a file called `name` deleted at `when` (two deletes in one second)."""
        trash = self._trash_dir()
        os.makedirs(trash, exist_ok=True)
        dst, n = None, 0
        while dst is None or os.path.lexists(dst) or os.path.lexists(self._bundle(dst)):
            dst = os.path.join(trash, f"{when:%Y%m%d-%H%M%S}{'' if not n else f'-{n}'}-{name}")
            n += 1
        return dst

    def _delete_project(self, it):
        """A project goes to the trash with its folder: its note where a deleted item's file goes, everything else in
        the folder beside it (_bundle), as one entry. What lives outside the folder and points into it is left
        pointing at nothing — a ticket or note of the project loses its `project`, an item hanging from one of its
        tickets its `related_to` — and the trash remembers each, so a restore puts them back."""
        folder = os.path.dirname(it['path'])
        key = it['id'] or it['fields'].get('project_key')
        scanned = self._scan(hidden_too=True)[0]
        inside = lambda x: x['path'].startswith(folder + '/')
        ids = {x['id'] for x in scanned if inside(x) and x['id']}
        outside = [x for x in scanned if not inside(x) and x['id']]
        detached = [x for x in outside if x['fields'].get('related_to') in ids]
        members = [x for x in outside if key and x['fields'].get('project') == key]
        when = datetime.now()
        dst = self._trash_slot(os.path.basename(it['path']), when)
        shutil.move(self.abs(folder), self._bundle(dst))
        shutil.move(os.path.join(self._bundle(dst), os.path.basename(it['path'])), dst)
        for x in detached:  # a relation is not an edit of the item: updated_at stays
            self._patch_fields(x, {'related_to': None})
        for x in members:
            self._patch_fields(x, {'project': None})
        holds = len(self._with_bundle(dst)) - 1
        atomic_write(dst + '.meta.json', json.dumps({
            'id': it['id'], 'type': it['type'], 'path': it['path'], 'folder': folder, 'deleted_at': f'{when:%Y-%m-%dT%H:%M:%S}',
            'detached': [[x['id'], x['fields']['related_to']] for x in detached],
            'project_members': [x['id'] for x in members]}, ensure_ascii=False))
        return {'trashed': self.rel(dst), 'restore_to': it['path'], 'unlinked': len(detached) + len(members), 'holds': holds}

    def _restore_project(self, src, to, meta):
        """A project back from the trash with its folder (_delete_project): its note at `to`, the rest of its folder
        around it; what lost its link to it gets it back, unless it was given another since. Refused, and nothing
        moved, when its folder's name or its key was taken by another project meanwhile.
        A project deleted before its folder went with it left that folder in the vault, without its note, and the
        vault out of its structure: its note goes back into it — the one restore a vault in that state takes."""
        folder = os.path.dirname(to)
        bundle, dst = self._bundle(src), self.abs(to)
        orphan = not os.path.isdir(bundle) and os.path.isdir(self.abs(folder)) and not os.path.lexists(dst)
        if not orphan:
            if not getattr(_writing, 'matched', True):
                raise StoreError(409, READ_ONLY_MESSAGE, check=self.check())
            self._check_project_folder(folder)
        key = meta.get('id')
        r = self._resolver()
        if key and key in r.projects:
            raise StoreError(409, f'the key {key} is taken by the project {r.projects[key]["name"]} now: change its key first')

        had_bundle = os.path.isdir(bundle)

        def do():
            if had_bundle:
                shutil.move(bundle, self.abs(folder))
            elif not orphan:  # its folder is gone too: the note in a folder of its own again
                os.makedirs(self.abs(folder))
            shutil.move(src, dst)

        def undo():
            shutil.move(dst, src)
            if had_bundle:
                shutil.move(self.abs(folder), bundle)
            elif not orphan:
                os.rmdir(self.abs(folder))
        self._keeping_structure(do, undo)
        by_id = {x['id']: x for x in self._scan(hidden_too=True)[0] if x['id']}
        for child, parent in meta.get('detached') or []:
            if child in by_id and not by_id[child]['fields'].get('related_to'):
                self._patch_fields(by_id[child], {'related_to': parent})
        for mid in meta.get('project_members') or []:
            if mid in by_id and not by_id[mid]['fields'].get('project'):
                self._patch_fields(by_id[mid], {'project': key})
        self._drop_sidecars(src)
        return self.read(self.rel(dst))

    def _restore_place(self, src, to, meta):
        """Where a deleted ticket goes back: where it was, unless its project was renamed since — then in that
        project's folder now (found by the key the trash kept, or by the link in its file). → (to, its project's key
        when the project is still in the vault). A ticket whose project is gone is refused: restore that first."""
        codec = self.structure.codec
        if not codec:
            return to, None
        with open(src, encoding='utf-8') as f:
            raw = fm.parse(fm.split(f.read())[0])
        item_type = meta.get('type') or codec.classify(meta.get('path') or to, raw)
        r = self._resolver()
        key = meta.get('project')
        if not key:
            stem = wikilinks.target(raw.get('project'))
            key = r.project_by_stem.get(stem) if stem else None
        if key and key not in r.projects:
            if item_type in self.structure.extras.get('project_scoped', ()) and to == meta.get('path'):
                raise StoreError(409, f'its project {key} is not in the vault (it may be in the trash too): restore that first')
            return to, None
        if key and to == meta.get('path') and item_type in self.structure.extras.get('project_scoped', ()):
            folder = codec.folder_of(item_type, key, r)
            if folder:
                to = f'{folder}/{os.path.basename(to)}'
        return to, key

    @writes_files  # a project's note back into its own folder is how a vault from an older delete is put right
    def restore(self, trashed, to):
        """Undo a delete: move `trashed` (relative to root, inside the trash) back to `to`. On a vault that does not
        match its structure only one restore goes (_restore_project): the rest are refused as any item write is."""
        to = str(to or '')
        if not self._scannable(to):  # anywhere else it would leave the trash and vanish from the app
            raise StoreError(400, f'cannot restore to {to or "(nothing)"}: it must be a .md path outside hidden folders')
        with self._lock:
            src = self._in_trash(trashed)
            meta = self._trash_meta(src)
            if meta.get('folder') or self._owns_folder(meta.get('type')):
                return self._restore_project(src, to, meta)
            if not getattr(_writing, 'matched', True):
                raise StoreError(409, READ_ONLY_MESSAGE, check=self.check())
            to, project = self._restore_place(src, to, meta)
            dst = self.abs(to)
            if os.path.exists(dst):
                raise StoreError(409, f'already exists: {to}')
            parent = os.path.dirname(dst)
            made = [] if os.path.isdir(parent) else self._missing_folders(to, parents=True)
            os.makedirs(parent, exist_ok=True)

            def undo():
                shutil.move(dst, src)
                for folder in made:  # absolute, deepest first
                    try:
                        os.rmdir(folder)
                    except OSError:
                        pass
            # Never back into a vault it would leave out of its structure (a folder that is no project's any more).
            self._keeping_structure(lambda: shutil.move(src, dst), undo)
            for child_id in meta.get('children') or []:  # relink what the delete detached, unless it was related elsewhere since
                for c in self._scan(hidden_too=True)[0]:  # the hidden ones too: the delete detached them as well
                    if c['id'] == child_id and not c['fields'].get('related_to'):
                        self._patch_fields(c, {'related_to': meta.get('id')})
            places = dict((m[0], m[1]) for m in meta.get('members') or [])  # a goal's items, back in it unless in another since
            for c in self._scan(hidden_too=True)[0] if places else []:
                if c['id'] in places and not c['fields'].get('goal'):
                    self._patch_fields(c, {'goal': meta.get('id'), 'goal_order': places[c['id']]})
            self._drop_sidecars(src)
            item = self.find(self.rel(dst))
            if project and item['fields'].get('project') != project:  # its link names the project as it was called
                self._patch_fields(item, {'project': project})
                item = self.find(self.rel(dst))
            parent = item['fields'].get('related_to')  # what it hung from may be gone since
            if parent and not any(i['id'] == parent for i in self.items()):
                self._patch_fields(item, {'related_to': None})
        return self.read(self.rel(dst))

    @writes_files  # as restore
    def restore_trashed(self, trashed):
        """Restore from the trash view: back to the place it was deleted from."""
        entry = next((e for e in self.trash() if e['trashed'] == trashed), None)
        if not entry:
            raise StoreError(404, f'not in the trash: {trashed}')
        return self.restore(trashed, entry['original_path'])

    @writes
    def purge(self, trashed):
        """Delete one thing from the trash for good, and with it the files it lists that no other item does."""
        with self._lock:
            src = self._in_trash(trashed)
            files = self._orphaned_by([src]) if src.endswith('.md') else []
            # gone for good, but its id stays used (items made before ids.json); a project's, and those of its tickets
            self._mark_ids([i for md in self._with_bundle(src) for i in self._file_ids(md)])
            self._drop_comments(self._with_bundle(src))
            os.remove(src)
            self._drop_sidecars(src)
            if os.path.isdir(self._bundle(src)):
                shutil.rmtree(self._bundle(src))
            gone = self._drop_attachments(files)
        return {'purged': trashed, 'attachments': gone}

    @writes
    def empty_trash(self):
        """Delete everything in the trash for good: the deleted items, the files only they listed, the files
        taken off an item (trash/attachments/) and what the Explorer deleted (trash/files/)."""
        with self._lock:
            files = self._trash_files()
            orphans = self._orphaned_by(files)
            self._mark_ids(self._trashed_ids())
            self._drop_comments(self._trash_mds())
            for path in files:
                os.remove(path)
                self._drop_sidecars(path)
                if os.path.isdir(self._bundle(path)):
                    shutil.rmtree(self._bundle(path))
            gone = self._drop_attachments(orphans)
            removed = self._attachments_trash()
            if os.path.isdir(removed):
                gone += self.removed_attachments()
                shutil.rmtree(removed)
            if self._comment_files() and os.path.isdir(os.path.join(self.root, META_DIR, tm_comments.TRASH)):
                shutil.rmtree(os.path.join(self.root, META_DIR, tm_comments.TRASH))  # the comments deleted one by one
            deleted_files = len(self.trashed_files())
            if os.path.isdir(self._files_trash()):
                shutil.rmtree(self._files_trash())
        return {'purged': len(files), 'attachments': gone, 'files': deleted_files}

    @writes
    def assign_missing_ids(self):
        """Give an id/created/updated to items found without one (e.g. hand-written)."""
        if self.structure.codec:  # Ticketing: a ticket without one is a check finding; a plan or an analysis from before they
            # had ids keeps its old name without one, and tools/migrate_short_ids.py numbers it (a patched id alone would not rename it)
            return []
        assigned = []
        with self._lock:
            items, days = self.scan()
            for it in items:
                if it['id']:
                    continue
                new_id = self.next_id(it['type'], items, days)
                self._mark_ids([new_id])
                path = self.abs(it['path'])
                stamp = datetime.fromtimestamp(os.stat(path).st_mtime).strftime('%Y-%m-%dT%H:%M')
                with open(path, encoding='utf-8') as f:
                    text = f.read()
                vals = {'id': new_id}
                if not it['fields'].get('created_at'):
                    vals['created_at'] = stamp
                vals['updated_at'] = now_stamp()
                atomic_write(path, fm.patch(text, vals))
                it['id'] = new_id  # so the next next_id() sees it
                assigned.append({'path': it['path'], 'id': new_id})
        return assigned

    # ── statuses: each type's, in the three groups (TSK-037) ─────────────────
    def _statuses_path(self):
        return os.path.join(self.root, META_DIR, STATUSES_FILE)

    def _read_statuses(self):
        try:
            with open(self._statuses_path(), encoding='utf-8') as f:
                cfg = json.load(f)
            return cfg if isinstance(cfg, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            self.status_error = f'{META_DIR}/{STATUSES_FILE} could not be read ({e}): the default statuses are used'
            return {}

    def _arranged(self, base):
        """`base` with the statuses this vault arranged. A type turned off keeps its arrangement in the file, for when
        it comes back; a colour of a status no type here has is left out. An arrangement that is not valid any more is
        set aside (status_error), never half applied."""
        cfg = self._read_statuses()
        if not cfg:
            return base
        types = {k: v for k, v in (cfg.get('types') or {}).items() if k in base.types and base.types[k].statuses}
        known = {str(r.get('name')) for rows in types.values() for r in rows if isinstance(r, dict)} | set(base.statuses)
        colors = {k: v for k, v in (cfg.get('colors') or {}).items() if k in known}
        try:
            return base.with_statuses(base.check_statuses({'types': types, 'colors': colors}))
        except StatusConfigError as e:
            self.status_error = f'{META_DIR}/{STATUSES_FILE} is not valid ({e}): the default statuses are used'
            return base

    def _status_counts(self):
        """{type: {status: how many items have it}}, for the types with statuses."""
        counts = {}
        for it in self.items():
            t = self.structure.types.get(it['type'])
            if t and t.statuses and it['fields'].get('status'):
                by = counts.setdefault(it['type'], {})
                by[it['fields']['status']] = by.get(it['fields']['status'], 0) + 1
        return counts

    def status_config(self):
        """Settings → Statuses: each type with statuses, its statuses by group with how many items have each,
        and any status items have that the type does not (written by hand, or left by an older arrangement)."""
        counts = self._status_counts()
        arranged = self.structure.status_config()['types']
        self.vault_transitions()  # reads transitions.json again if it changed, so its error below is today's
        types = []
        for t in self.structure.types.values():
            if not t.statuses:
                continue
            used = counts.get(t.name, {})
            types.append({'type': t.name, 'label': t.plural,
                          'statuses': [{**r, 'count': used.get(r['name'], 0)} for r in arranged[t.name]],
                          'unknown': [{'name': k, 'count': v} for k, v in sorted(used.items()) if k not in t.statuses]})
        return {'types': types, 'colors': dict(self.structure.colors), 'groups': [list(g) for g in self.structure.public()['groups']],
                'locked': self.structure.statuses_locked, 'structure': self.structure.label, 'error': self.status_error,
                'transitions_error': self.transitions_error,
                'saved': os.path.exists(self._statuses_path())}

    @writes
    def save_status_config(self, cfg, remap=None):
        """Arranges the types' statuses (Settings → Statuses). `remap` {type: {old: new}} moves the items (and
        the board's lists) off a status the new arrangement drops or renames; without it, a status still in use cannot go
        (409, with how many items have it). A remapped item keeps its completed_at when it stays closed."""
        base = self.base_structure
        try:
            clean = base.check_statuses(cfg)
        except StatusConfigError as e:
            raise StoreError(400, str(e))
        new = base.with_statuses(clean)
        remap = remap or {}
        if not isinstance(remap, dict):
            raise StoreError(400, 'remap: expected {type: {old: new}}')
        with self._lock:
            moves, stranded = [], {}
            for it in self.items():
                t = self.structure.types.get(it['type'])
                status = it['fields'].get('status')
                if not t or not t.statuses or not status or status not in self.structure.statuses_of(t.name) or status in new.statuses_of(t.name):
                    continue
                to = (remap.get(t.name) or {}).get(status)
                if to is None:
                    stranded.setdefault(t.plural, {}).setdefault(status, 0)
                    stranded[t.plural][status] += 1
                elif to not in new.statuses_of(t.name):
                    raise StoreError(400, f'remap {t.plural}: {to} is not one of its statuses')
                else:
                    moves.append((it['key'], to))
            # The board's lists name a status each: they follow a rename. A list of the default board (never edited) whose
            # status goes is just dropped; one the user made has to say where it goes.
            edited = os.path.exists(self._board_path())
            lists = self.board()['lists']
            by_name = {old: to for m in remap.values() if isinstance(m, dict) for old, to in m.items() if to in new.statuses}
            for l in lists:
                if edited and l.get('status') not in new.statuses and l.get('status') not in by_name:
                    stranded.setdefault('Board lists', {}).setdefault(l.get('status'), 0)
                    stranded['Board lists'][l.get('status')] += 1
            if stranded:
                what = '; '.join(f"{t}: {', '.join(f'{s} ({n})' for s, n in v.items())}" for t, v in stranded.items())
                raise StoreError(409, f'Still in use, so they cannot go without saying where those items move: {what}', stranded=stranded)
            saved = self._read_statuses()
            path = self._statuses_path()
            if saved:  # the arrangement before, kept like the other backups of .task-manager
                stamp = now_stamp().replace(':', '').replace('T', '-')
                os.makedirs(os.path.join(self.root, META_DIR, 'backup'), exist_ok=True)
                atomic_write(os.path.join(self.root, META_DIR, 'backup', f'{stamp}-{STATUSES_FILE}'), json.dumps(saved, indent=2, ensure_ascii=False) + '\n')
            off = {k: v for k, v in (saved.get('types') or {}).items() if k not in base.types}  # types turned off keep theirs
            os.makedirs(os.path.dirname(path), exist_ok=True)
            atomic_write(path, json.dumps({'types': {**off, **clean['types']}, 'colors': clean['colors']}, indent=2, ensure_ascii=False) + '\n')
            self.structure, self.status_error = new, ''
            for key, to in moves:
                self.update(key, {'status': to})
            if any(l.get('status') not in new.statuses for l in lists):
                moved = [{**l, 'status': by_name.get(l['status'], l['status'])} for l in lists]
                kept = [l for l in moved if l['status'] in new.statuses]
                if kept:
                    self.save_board(kept)
        return {**self.status_config(), 'moved': len(moves)}

    # ── transitions: the moves this vault allows (STY-5352) ─────────────────
    def _transitions_path(self):
        return os.path.join(self.root, META_DIR, TRANSITIONS_FILE)

    def vault_transitions(self):
        """{type: {from: {to…}}}: the moves an agent may make here. The structure's (its codec's `transitions`), with this
        vault's own over them from `.task-manager/transitions.json`, `{"transitions": {type: {from: [to…]}}}`: each row
        given replaces that row of the type's table (an empty list is "nowhere"), the rows not given stay. Without the
        file, the structure's table itself. How the file is read and set aside: `_vault_rules`."""
        return self._vault_rules()[0]

    def vault_gates_off(self):
        """frozenset of the gates an agent does not meet in this vault: the file's `"gates_off": [id…]`, each id one of
        the structure's (its codec's `gate_rows`, rules.GATES; STY-5353). Empty without the file, or with a file set
        aside: every gate on."""
        return self._vault_rules()[1]

    def _vault_rules(self):
        """(moves, gates off) from `.task-manager/transitions.json`, over the structure's. A file that cannot be read or is
        not valid is set aside whole, with its reason in `transitions_error` (Settings → Statuses): the structure's moves
        and every gate apply, never half of it. Read again whenever the file changes, so an edit by hand counts from the
        next move."""
        base = getattr(self.structure.codec, 'transitions', None) or {}
        none = (base, frozenset())
        path = self._transitions_path()
        try:
            st = os.stat(path)
        except FileNotFoundError:
            self.transitions_error = ''
            return none
        except OSError as e:
            self.transitions_error = f'{META_DIR}/{TRANSITIONS_FILE} could not be read ({e}): the default moves are used, and every gate'
            return none
        seen = (st.st_ino, st.st_mtime_ns, st.st_size)
        if self._transitions_seen and self._transitions_seen[0] == seen and self._transitions_seen[1] is base:
            return self._transitions_seen[2]
        try:
            with open(path, encoding='utf-8') as f:
                own, off = self._check_transitions(json.load(f), base)
            # The structure's tables with the vault's rows over them, and the tables of the types it gives one (SUP-5317).
            rules, error = ({t: {**base.get(t, {}), **own.get(t, {})} for t in [*base, *(t for t in own if t not in base)]}, off), ''
        except (OSError, ValueError) as e:  # not JSON (a ValueError too), or not what the file must say
            rules, error = none, f'{META_DIR}/{TRANSITIONS_FILE} is not valid ({e}): the default moves are used, and every gate'
        self.transitions_error = error
        self._transitions_seen = (seen, base, rules)
        return rules

    def _check_transitions(self, cfg, base):
        """A transitions.json, checked whole: ({type: {from: {to…}}}, frozenset of gates off), or a ValueError saying the
        first thing wrong. Any type with statuses of its own can be given rows (SUP-5317): one with a table of the
        structure's has those rows replaced, one with none gets a table, and then binds an agent; one with no statuses
        has no moves to give. Every status named must be one the type has; every gate named must be one of the
        structure's. A structure that keeps no tables (base empty: the folder-per-type ones) takes no rows. A type
        turned off in this vault keeps its rows, for when it comes back. Both keys are optional."""
        if not isinstance(cfg, dict):
            raise ValueError('expected an object, {"transitions": {type: {from: [to, …]}}, "gates_off": [gate, …]}')
        extra = sorted(set(cfg) - {'transitions', 'gates_off'})
        if extra:
            raise ValueError(f'{extra[0]} is not a key it knows (only "transitions" and "gates_off")')
        gates = [g for g, *_ in getattr(self.structure.codec, 'gate_rows', None) or () if g]
        off = cfg.get('gates_off', [])
        if not isinstance(off, list) or not all(isinstance(g, str) for g in off):
            raise ValueError('"gates_off" must be a list of gates')
        wrong = [g for g in off if g not in gates]
        if wrong:
            raise ValueError(f'{wrong[0]} is not a gate (the gates: {", ".join(gates) or "none"})')
        table = cfg.get('transitions', {})
        if not isinstance(table, dict):
            raise ValueError('"transitions" must be an object, {type: {from: [to, …]}}')
        out = {}
        for t, rows in table.items():
            if not base:
                raise ValueError(f'{t}: this structure keeps no moves between statuses')
            td = self.structure.types.get(t) or self.full_structure.types.get(t)
            if td is None:
                raise ValueError(f'{t} is not a type (the types: {", ".join(sorted(self.full_structure.types))})')
            if not td.statuses:
                raise ValueError(f'{t} has no statuses, so no moves to give it')
            if not isinstance(rows, dict):
                raise ValueError(f'{t}: expected {{from: [to, …]}}')
            known = td.statuses
            for frm, tos in rows.items():
                if frm not in known:
                    raise ValueError(f'{t}: {frm} is not one of its statuses ({", ".join(known)})')
                if not isinstance(tos, list) or not all(isinstance(to, str) for to in tos):
                    raise ValueError(f'{t}: from {frm}, expected a list of statuses')
                wrong = [to for to in tos if to not in known]
                if wrong:
                    raise ValueError(f'{t}: {wrong[0]} is not one of its statuses ({", ".join(known)})')
                out.setdefault(t, {})[frm] = set(tos)
        return out, frozenset(off)

    # ── board ────────────────────────────────────────────────────────────────
    def _board_path(self):
        return os.path.join(self.root, META_DIR, 'board.md')

    def board(self):
        path = self._board_path()
        if os.path.exists(path):
            fields, _ = self._read(path)
            if isinstance(fields.get('lists'), list) and fields['lists']:
                return {'lists': fields['lists']}
        return {'lists': self._default_lists()}

    @writes
    def save_board(self, lists):
        ids = [l.get('id') for l in lists]
        if not lists or len(set(ids)) != len(ids) or not all(ids):
            raise StoreError(400, 'lists need unique non-empty ids')
        clean = []
        for l in lists:
            if l.get('status') not in self.structure.statuses:
                raise StoreError(400, f"list {l['id']}: status must be one of {list(self.structure.statuses)}")
            entry = {'id': str(l['id']), 'name': str(l.get('name') or l['id']), 'status': l['status']}
            if l.get('wip'):
                entry['wip'] = int(l['wip'])
            clean.append(entry)
        path = self._board_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = '# Board\n\nLists are edited from the app. Order here is column order.\n\n' + \
            '\n'.join(f"- **{l['name']}** (`{l['id']}`) → status {l['status']}" for l in clean) + '\n'
        atomic_write(path, fm.build({'type': 'board', 'lists': clean, 'updated_at': now_stamp()}, body))
        return {'lists': clean}

    # ── custom boards: columns of the user's own, one file each in .task-manager/boards/ (tm/boards.py) ─────────
    # Today's board, the week's and the month's Custom grouping, a list's: where a card sits is kept there, never in the
    # item's file. Today's and the week's were today.md / week.md and each item's today_list / week_list / week_order:
    # read into the board until its first write keeps it (those keys are never written again).
    def _custom_board_file(self, name):
        if not isinstance(name, str) or not boards.NAME_RE.match(name):
            raise StoreError(400, f'not a board name: {name!r}')
        return os.path.join(self.root, META_DIR, boards.DIR, f'{name}.json')

    def _legacy_custom_board(self, name):
        if name not in boards.LEGACY:
            return None
        path = os.path.join(self.root, META_DIR, boards.LEGACY[name][0])
        lists = None
        if os.path.exists(path):
            fields, _ = self._read(path)
            if isinstance(fields.get('lists'), list) and fields['lists']:
                lists = fields['lists']
        return boards.migrate(name, lists, [(it['id'], it['fields']) for it in self.items() if it.get('id') is not None])

    def custom_board(self, name):
        """{name, columns: [{id, name}], cards: {id: [column, order]}} of a custom board (one never saved: Uncategorized
        alone, or what it was before boards had files). A file that cannot be read is a 409 that names it."""
        path = self._custom_board_file(name)
        try:
            with open(path, encoding='utf-8') as f:
                text = f.read()
        except FileNotFoundError:
            b = self._legacy_custom_board(name) or boards.default()
        else:
            try:
                b = boards.parse(text)
            except boards.BoardError as e:
                raise StoreError(409, f'{META_DIR}/boards/{name}.json cannot be read ({e}): fix it or delete it')
        return {'name': name, **b}

    @writes
    def save_custom_board(self, name, columns=None, place=None):
        """A custom board's columns (`columns`: all of them, in order) and cards placed (`place`: {id: [column, order],
        or null to take one out). A deleted column's cards go back to Uncategorized. → the board as kept."""
        current = self.custom_board(name)
        try:
            b = boards.apply(current, columns, place)
        except boards.BoardError as e:
            raise StoreError(400, str(e))
        path = self._custom_board_file(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write(path, boards.dump(b))
        return {'name': name, **b}

    def _unplace(self, name, item_id):
        """Takes an item off a board (Today's, when its day changes): its file, or the board of before written as one
        then. Nothing when the item is on no column. Caller holds the write lock."""
        if item_id is None:
            return
        try:
            b = self.custom_board(name)
        except StoreError:
            return  # a file that cannot be read is left as it is
        if str(item_id) in b['cards']:
            path = self._custom_board_file(name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            atomic_write(path, boards.dump(boards.apply(b, place={str(item_id): None})))

    # The routes of before (GET/POST /api/today, /api/week-board): the columns alone, kept for one release.
    def today_lists(self):
        return {'lists': self.custom_board('today')['columns']}

    def save_today_lists(self, lists):
        return {'lists': self.save_custom_board('today', columns=lists)['columns']}

    def week_lists(self):
        return {'lists': self.custom_board('week')['columns']}

    def save_week_lists(self, lists):
        return {'lists': self.save_custom_board('week', columns=lists)['columns']}

    # ── pins: the ordered list of items shown in the top bar ─────────────────
    # ── labels and people: tags that live on items, plus a history of their own ─────────
    # Each has a registry file in .task-manager/ so a tag can exist before any item uses it
    # (added from its screen) and outlive the items that had it.
    REGISTRIES = {
        'labels': ('# Labels', 'Every label created or used, for suggestions and for the Labels screen.'),
        'people': ('# People', 'Every person named as the sender of an activity or an attendee of a meeting, for suggestions.'),
        'groups': ('# Groups', 'Groups of people reached as one: an email list, a Slack channel… (Contacts → Groups).'),
    }

    def _registry_path(self, kind):
        return os.path.join(self.root, META_DIR, f'{kind}.md')

    def _registry(self, kind):
        if kind == 'people':
            return [r['name'] for r in self._people_records()]
        path = self._registry_path(kind)
        if os.path.exists(path):
            fields, _ = self._read(path)
            return clean_labels(fields.get('names'))
        return []

    @writes
    def _save_registry(self, kind, names):
        if kind == 'people':  # by name: whoever keeps their name keeps the rest of their record
            known = {r['name'].lower(): r for r in self._people_records()}
            return self._save_people([known.get(n.lower()) or people.clean_record(n)
                                      for n in clean_people(names)])
        title, blurb = self.REGISTRIES[kind]
        path = self._registry_path(kind)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = f'{title}\n\n{blurb}\n\n' + ''.join(f'- {n}\n' for n in names)
        atomic_write(path, fm.build({'type': kind, 'names': names, 'updated_at': now_stamp()}, body))

    # People are records (tm/people.py): the public name, the name Calendar gives them, their emails, their Redmine and Slack users.
    # people.md keeps `names` too (the public names), which is all an older copy of the app reads.
    def _people_records(self):
        path = self._registry_path('people')
        if not os.path.exists(path):
            return []
        fields, _ = self._read(path)
        raw = fields.get('people') if isinstance(fields.get('people'), list) else clean_people(fields.get('names'))
        out, seen = [], set()
        for r in map(people.clean_record, raw):
            if r and r['name'].lower() not in seen:
                seen.add(r['name'].lower())
                out.append(r)
        return out

    @writes
    def _save_people(self, records):
        title, blurb = self.REGISTRIES['people']
        path = self._registry_path('people')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = lambda r: ' · '.join([r['name'], *([f"Calendar: {r['calendar_name']}"] if r['calendar_name'] else []), *r['emails'],  # noqa: E731
                                     *[f'{label}: {r[k]}' for k, label in (('redmine', 'Redmine'), ('slack', 'Slack')) if r[k]]])
        body = f'{title}\n\n{blurb}\n\n' + ''.join(f'- {line(r)}\n' for r in records)
        atomic_write(path, fm.build({'type': 'people', 'names': [r['name'] for r in records], 'people': records,
                                     'updated_at': now_stamp()}, body))

    @writes
    def _remember(self, kind, names):
        """Add names to a registry (callers hold the lock)."""
        names = clean_people(names) if kind == 'people' else clean_labels(names)
        if not names:
            return
        known = self._registry(kind)
        fold = str.lower if kind == 'people' else (lambda x: x)
        have = {fold(n) for n in known}
        fresh = [n for n in names if fold(n) not in have]
        if fresh:
            self._save_registry(kind, known + fresh)

    def _remember_people(self, fields):
        """The names `fields` gives (from, attendees, watchers, responsible) that are not a group: each is remembered
        as a person."""
        groups = self._group_names()
        self._remember('people', [n for k in ('from', 'attendees', 'watchers', 'responsible') for n in clean_people(fields.get(k))
                                  if n.lower() not in groups])

    def _group_names(self):
        """Every group's name, lower case: a name on an item is a group's when it is one of these, else a person's."""
        return {g['name'].lower() for g in self._group_records()}

    def _remember_labels(self, names):
        self._remember('labels', names)

    @writes
    def _patch_fields(self, it, values):
        """Rewrite fields of an item's file without touching updated_at: a rename is not an edit of the item."""
        path = self.abs(it['path'])
        with open(path, encoding='utf-8') as f:
            text = f.read()
        atomic_write(path, fm.patch(text, self._disk_values(it, values, text), None))

    @writes
    def _rename_mentions(self, old, new):
        """@[old] → @[new] in every description and comment that mentions them, the rest byte for byte
        (like _patch_fields, not an edit of the item: updated_at stays)."""
        for it in self.items():
            path = self.abs(it['path'])
            with open(path, encoding='utf-8') as f:
                text = f.read()
            if '@[' not in text:
                continue
            _, body = fm.split(text)
            renamed = people.rename_mentions(body, old, new)
            out = text[:len(text) - len(body)] + renamed
            comments = it['fields'].get('comments')
            if isinstance(comments, list) and any(isinstance(c, dict) and '@[' in str(c.get('text')) for c in comments):
                moved = [{**c, 'text': people.rename_mentions(c.get('text'), old, new)} if isinstance(c, dict) else c for c in comments]
                if moved != comments:
                    out = fm.patch(out, {'comments': moved}, None)
            if out != text:
                atomic_write(path, out)
        for path in self._comment_mds():  # a comment's text is its file's body
            with open(path, encoding='utf-8') as f:
                text = f.read()
            if '@[' not in text:
                continue
            _, body = fm.split(text)
            out = text[:len(text) - len(body)] + people.rename_mentions(body, old, new)
            if out != text:
                atomic_write(path, out)

    def _retarget_name(self, it, field, key, new):
        """`field` of item `it` (a list of names) with the name `key` (lower case) made `new`, or dropped (None)."""
        have = clean_people(it['fields'].get(field))
        if not any(n.lower() == key for n in have):
            return
        out = []
        for n in have:
            if n.lower() == key:
                if new is None:
                    continue
                n = new
            if n.lower() not in {o.lower() for o in out}:
                out.append(n)
        self._patch_fields(it, {field: out if out or field != 'from' else None})

    def _retarget_one(self, it, field, key, new):
        """`field` of item `it` (one name, not a list) with the name `key` (lower case) made `new`, or cleared."""
        name = ' '.join(str(it['fields'].get(field) or '').split())
        if name.lower() == key:
            self._patch_fields(it, {field: new or ''})

    def _retarget_contact(self, key, new):
        """A person or a group renamed (new) or removed (None): every activity that has them as sender, every meeting
        that has them as attendee, every item that they watch (TSK-051) and every item they are responsible for
        follows."""
        for it in self.items():
            field = self._people_field(it)
            if field:
                self._retarget_name(it, field, key, new)
            if it['fields'].get('watchers'):
                self._retarget_name(it, 'watchers', key, new)
            if it['fields'].get('responsible'):
                self._retarget_one(it, 'responsible', key, new)

    def _named(self):
        """How many items name each contact (lower case), by how: sender, attendee, watcher, responsible."""
        counts = {'sender': {}, 'attendee': {}, 'watcher': {}, 'responsible': {}}
        for it in self.items():
            field = self._people_field(it)
            for how, names in ((('sender' if field == 'from' else 'attendee'), clean_people(it['fields'].get(field)) if field else []),
                               ('watcher', clean_people(it['fields'].get('watchers'))),
                               ('responsible', clean_people(it['fields'].get('responsible')))):
                for n in names:
                    counts[how][n.lower()] = counts[how].get(n.lower(), 0) + 1
        return counts

    @staticmethod
    def _people_field(it):
        return 'from' if it['type'] == 'activity' else 'attendees' if it['type'] == 'meeting' else None

    def labels(self):
        """Every label with how many items carry it (and of which types), most used first."""
        counts, types = {}, {}
        for it in self.items():
            for l in clean_labels(it['fields'].get('labels')):
                counts[l] = counts.get(l, 0) + 1
                types.setdefault(l, {})[it['type']] = types.setdefault(l, {}).get(it['type'], 0) + 1
        names = list(dict.fromkeys([*self._registry('labels'), *counts]))
        out = [{'name': n, 'count': counts.get(n, 0), 'types': types.get(n, {})} for n in names]
        out.sort(key=lambda x: (-x['count'], x['name'].lower()))
        return {'labels': out}

    @writes
    def add_label(self, name):
        name = clean_label(name)
        if not name:
            raise StoreError(400, 'a label needs a name')
        with self._lock:
            self._remember('labels', [name])
        return self.labels()

    @writes
    def rename_label(self, old, new):
        """Rename a label everywhere it is used; renaming onto an existing label merges them."""
        old, new = clean_label(old), clean_label(new)
        if not new:
            raise StoreError(400, 'a label needs a name')
        with self._lock:
            if old not in [l['name'] for l in self.labels()['labels']]:
                raise StoreError(404, f'label not found: {old}')
            for it in self.items():
                have = clean_labels(it['fields'].get('labels'))
                if old in have:
                    out = []
                    for l in have:
                        l = new if l == old else l
                        if l not in out:
                            out.append(l)
                    self._patch_fields(it, {'labels': out})
            reg = [new if n == old else n for n in self._registry('labels')]
            self._save_registry('labels', list(dict.fromkeys([*reg, new])))
        return self.labels()

    @writes
    def delete_label(self, name):
        """Remove a label from every item that has it, and from the history."""
        name = clean_label(name)
        with self._lock:
            if name not in [l['name'] for l in self.labels()['labels']]:
                raise StoreError(404, f'label not found: {name}')
            for it in self.items():
                have = clean_labels(it['fields'].get('labels'))
                if name in have:
                    self._patch_fields(it, {'labels': [l for l in have if l != name]})
            self._save_registry('labels', [n for n in self._registry('labels') if n != name])
        return self.labels()

    # ── Properties: the vault's frontmatter keys, as Obsidian's Properties view lists them ──────────────────────────
    # A key the app keeps in a file is left alone here: every key of an item's file is the item's (its card edits it;
    # the structure reads more keys than it declares), a doc's own fields are its (Docs), and in any other note
    # `fileClass`, `type` and `id` say what it is and `tags` are Labels'.
    PROP_KEPT = frozenset({'fileClass', 'type', 'id', 'tags'})
    DOC_PROP_KEYS = frozenset({'fileClass', 'project', 'doc_status', 'owner', 'tags', 'creation_date', 'updated_date'})
    PROP_VALUES_MAX = 200  # distinct values listed per key

    def _prop_files(self):
        """Every Markdown note with a frontmatter, Docs too: [(rel, its keys and values, the keys the app keeps in it)].
        Read through the index (tm/index.py): parsed again only when the file changed."""
        items = {it['path'].replace(os.sep, '/') for it in self.items()}
        out = []
        for path, _ in self._md_entries(docs=True):
            rel = self.rel(path).replace(os.sep, '/')
            fields = self.index.value(rel, 'frontmatter', _frontmatter_of)
            if not fields:
                continue
            if rel in items or str(fields.get('type') or '') in self.structure.other_types:
                kept = frozenset(fields)  # an item's, or a work-log day's: the app's file, every key of it
            elif str(fields.get('fileClass') or '').strip() == 'Doc':
                kept = self.DOC_PROP_KEYS
            else:
                kept = self.PROP_KEPT
            out.append((rel, fields, kept))
        return out

    def properties(self):
        """Every frontmatter key of the vault's notes, most used first: {properties: [{key, count, kept, sample, values,
        more}], notes} — `count` the notes that have it, `kept` how many of those the app keeps it in (left alone by a
        rename or a delete here), `sample` its first value that says something (the page infers its type from it, as
        Obsidian does: props.js), `values` its distinct values ({value, count}; a list's items one by one, as text) in the
        notes that do not keep it — in all of them for a key the app keeps everywhere —, at most PROP_VALUES_MAX, `more`
        how many were left out."""
        files = self._prop_files()
        keys = {}
        for _, fields, kept in files:
            for k, v in fields.items():
                e = keys.setdefault(k, {'key': k, 'count': 0, 'kept': 0, 'sample': None, 'values': {}, 'kept_values': {}})
                e['count'] += 1
                e['kept'] += k in kept
                counted = e['kept_values'] if k in kept else e['values']
                if e['sample'] is None and any(map(_prop_text, v if isinstance(v, list) else [v])):
                    e['sample'] = v
                elif e['sample'] is None and v not in (None, '') and e.get('shape') is None:
                    e['shape'] = v  # no value of it says anything yet (a list of maps, an empty list): its shape
                for x in (v if isinstance(v, list) else [v]):
                    t = _prop_text(x)
                    if t:
                        counted[t] = counted.get(t, 0) + 1
        out = []
        for e in keys.values():
            shape, kept_values = e.pop('shape', None), e.pop('kept_values')
            if e['sample'] is None:
                e['sample'] = shape
            values = sorted((kept_values if e['kept'] == e['count'] else e['values']).items(), key=lambda kv: (-kv[1], kv[0].lower()))
            out.append({**e, 'values': [{'value': v, 'count': n} for v, n in values[:self.PROP_VALUES_MAX]],
                        'more': max(0, len(values) - self.PROP_VALUES_MAX)})
        out.sort(key=lambda e: (-e['count'], e['key'].lower()))
        return {'properties': out, 'notes': len(files)}

    @staticmethod
    def _prop_key(key, what='a property'):
        key = str(key or '').strip()
        if not fm.KEY_RE.match(f'{key}:'):
            raise StoreError(400, f'{what} is a name of letters, digits, _ and -, starting with a letter or _')
        return key

    def _prop_rewrite(self, key, change):
        """`change(text, value, kept)` → the new text (or None to leave it) in every note that has `key` and does not keep
        it for the app (`kept`: the keys that note keeps). → {changed, kept}: how many notes were rewritten, how many have it as the app's."""
        changed = kept = 0
        found = False
        for rel, fields, keep in self._prop_files():
            if key not in fields:
                continue
            found = True
            if key in keep:
                kept += 1
                continue
            path = self.abs(rel)
            with open(path, encoding='utf-8') as f:
                text = f.read()
            out = change(text, fields[key], keep)
            if out is not None and out != text:
                atomic_write(path, out)
                changed += 1
        if not found:
            raise StoreError(404, f'no note has the property {key}')
        return {'changed': changed, 'kept': kept}

    @writes
    def rename_property(self, key, new):
        """Rename the key `key` to `new` in every note that has it, in place (same line, same value): a note that already
        has `new`, or keeps either for the app, is left as it is. → properties() and {changed, kept, clashed}."""
        key, new = self._prop_key(key), self._prop_key(new, 'A new name')
        if new == key:
            raise StoreError(400, 'the new name is the same')
        clashed = []

        def change(text, _value, kept):
            if new in kept:  # it would become what the app reads there: an item's field, what the note is, its tags
                clashed.append(1)
                return None
            out, done = fm.rename_keys(text, {key: new})
            if not done:  # the note has `new` already: never two of one key
                clashed.append(1)
                return None
            return out
        with self._lock:
            out = self._prop_rewrite(key, change)
            return {**self.properties(), **out, 'clashed': len(clashed)}

    @writes
    def rename_property_value(self, key, old, new):
        """`old` → `new` wherever `key` holds it: the value itself, or that item of a list — onto a value the list has
        already, the two merge. A value that was a number or true/false is written as one again when `new` reads as one.
        Only that key's line changes (frontmatter.patch). → properties() and {changed, kept}."""
        key = self._prop_key(key)
        old, new = str(old if old is not None else '').strip(), str(new if new is not None else '').strip()
        if not old or not new:
            raise StoreError(400, 'a value needs some text')
        if old == new:
            raise StoreError(400, 'the new value is the same')

        def typed(x):
            return new if isinstance(x, str) or x is None else fm.parse_value(new)

        def change(text, value, _kept):
            if isinstance(value, list):
                if not any(_prop_text(x) == old for x in value):
                    return None
                out = []
                for x in value:
                    y = typed(x) if _prop_text(x) == old else x
                    if _prop_text(y) not in {_prop_text(z) for z in out}:
                        out.append(y)
                return fm.patch(text, {key: out})
            return fm.patch(text, {key: typed(value)}) if _prop_text(value) == old else None
        with self._lock:
            out = self._prop_rewrite(key, change)
            return {**self.properties(), **out}

    @writes
    def delete_property(self, key):
        """Remove `key` (and its value) from every note that has it and does not keep it for the app, the rest of each
        file byte for byte. → properties() and {changed, kept}."""
        key = self._prop_key(key)
        with self._lock:
            out = self._prop_rewrite(key, lambda text, _value, _kept: fm.drop(text, [key]))
            return {**self.properties(), **out}

    # ── Bases: Obsidian's .base files, their views worked out over the index (tm/bases.py) ─────────────────────────
    def _kept_keys(self, rel, fields, items=None):
        """The frontmatter keys the app keeps in a note (see PROP_KEPT): all of an item's, a doc's own, else PROP_KEPT."""
        items = items if items is not None else {it['path'].replace(os.sep, '/') for it in self.items()}
        if rel in items or str(fields.get('type') or '') in self.structure.other_types:
            return None  # every key: an item's file is its card's (a key it does not declare is dropped on its next save)
        if str(fields.get('fileClass') or '').strip() == 'Doc':
            return self.DOC_PROP_KEYS
        return self.PROP_KEPT

    def _base_source(self):
        """What a base reads of the vault: its files (no hidden one), what each note's frontmatter and text say (once per
        version of the file, through the index) and how a [[link]] resolves."""
        store, entries = self, self._entries()
        files = [rel for rel, e in entries.items() if e.kind == 'file' and self._listable(rel)]
        resolve = bases.resolver(files)

        class Source:
            def files(self):
                return files

            def stat(self, rel):
                e = entries.get(rel)
                if e is None:
                    return (None, None, None)
                try:
                    st = os.stat(os.path.join(store.root, rel))
                    born = getattr(st, 'st_birthtime', None) or st.st_ctime
                except OSError:
                    born = None
                return (e.size, e.mtime, born)

            def props(self, rel):
                if not rel.lower().endswith('.md'):
                    return {}
                return store.index.value(rel, 'frontmatter', _frontmatter_of) or {}

            def _facts(self, rel):
                if not rel.lower().endswith('.md'):
                    return {'tags': [], 'links': [], 'embeds': []}
                return store.index.value(rel, 'base_facts', bases.text_facts, utf8=True) or {'tags': [], 'links': [], 'embeds': []}

            def tags(self, rel):
                return self._facts(rel)['tags']

            def links(self, rel):
                return self._facts(rel)['links']

            def embeds(self, rel):
                return self._facts(rel)['embeds']

            def resolve(self, target, from_rel=''):
                return resolve(target, from_rel)

            def backlinks(self, rel):
                return [f for f in files if f != rel and f.lower().endswith('.md')
                        and any(resolve(t, f) == rel for t in self.links(f))]
        return Source()

    def base(self, path, view=None, this=None):
        """One view of a .base file: {path, views: [{name, type}], view, type, columns: [{id, label, kind, editable}],
        rows: [{path, cells, locked?, image?}], groups, group_by, summaries, total, limit, unsupported, errors}.
        `view` its name (the first when none), `this` the note that embeds it (else the base itself). A cell of a
        note's property can be edited (set_note_property) unless the app keeps that key in that note (`locked`: the
        indexes of those cells)."""
        rel = self._rel_path(path)
        if not rel.lower().endswith('.base'):
            raise StoreError(400, f'not a base: {path}')
        self._entries()
        text = self.index.text(rel)
        if text is None:
            raise StoreError(404, f'no such base: {path}')
        try:
            base = bases.Base(bases.parse_yaml(text), self._base_source())
        except bases.BaseError as e:
            return {'path': rel, 'views': [], 'view': None, 'error': f'This base cannot be read: {e}'}
        names = base.view_names()
        index = base.pick(view)
        if index is None:
            raise StoreError(404, f'no view named {view} in {rel}')
        this_rel = rel
        if this:
            try:
                this_rel = self._rel_path(this)
            except StoreError:
                this_rel = rel
        out = base.run(index, this_rel)
        items = {it['path'].replace(os.sep, '/') for it in self.items()}
        for c in out['columns']:
            c['editable'] = c['kind'] == 'note'
        for row in out['rows']:
            if not row['path'].lower().endswith('.md'):
                locked = [i for i, c in enumerate(out['columns']) if c['editable']]
            else:
                fields = self.index.value(row['path'], 'frontmatter', _frontmatter_of) or {}
                kept = self._kept_keys(row['path'], fields, items)
                locked = [i for i, c in enumerate(out['columns']) if c['editable'] and (kept is None or c['id'][5:] in kept)]
            if locked:
                row['locked'] = locked
        return {'path': rel, 'views': names, **out}

    @writes
    def set_note_property(self, path, key, value):
        """Set one frontmatter key of a note, as a base's cell (or Obsidian's Properties) does: only that key's line
        changes (frontmatter.patch); an empty value (None, '', []) removes the key. A key the app keeps in that note is
        refused (an item's fields are its card's, a doc's own fields Docs', tags are Labels'). → {path, key, value}."""
        rel = self._rel_path(path)
        key = self._prop_key(key)
        if not rel.lower().endswith('.md'):
            raise StoreError(400, 'only a Markdown note has properties')
        if isinstance(value, (dict,)):
            raise StoreError(400, 'a property is a text, a number, true/false, a date or a list')
        if isinstance(value, list):
            value = [v for v in value if v not in (None, '')]
            if any(isinstance(v, (dict, list)) for v in value):
                raise StoreError(400, 'a list holds texts, numbers or dates')
        full = self.abs(rel)
        with self._lock:
            if not os.path.isfile(full):
                raise StoreError(404, f'no such note: {path}')
            with open(full, encoding='utf-8') as f:
                text = f.read()
            head = fm.split(text)[0]
            fields = fm.parse(head) if head is not None else {}
            kept = self._kept_keys(rel, fields)
            if kept is None or key in kept:
                raise StoreError(409, f'{key} is kept by the app in this note: change it on its card or in Docs')
            empty = value is None or value == '' or value == []
            if empty:
                out = fm.drop(text, [key]) if key in fields else text
            else:
                out = fm.patch(text, {key: value})
            if out != text:
                atomic_write(full, out)
        return {'path': rel, 'key': key, 'value': None if empty else value}

    def people(self):
        """The people history, most used first: the saved history plus whoever the items name today as sender or
        attendee — but a group's name, which an item may name too, is the group's."""
        display, groups = {}, self._group_names()
        for n in self._registry('people'):
            display.setdefault(n.lower(), n)
        for it in self.items():
            field = self._people_field(it)
            for n in clean_people(it['fields'].get(field)) if field else []:
                display.setdefault(n.lower(), n)
        for k in groups:
            display.pop(k, None)
        named = self._named()
        sender, attendee, watcher, resp = named['sender'], named['attendee'], named['watcher'], named['responsible']
        records = {r['name'].lower(): r for r in self._people_records()}
        out = [{'name': display[k], 'count': sender.get(k, 0) + attendee.get(k, 0) + watcher.get(k, 0) + resp.get(k, 0),
                'sender': sender.get(k, 0), 'attendee': attendee.get(k, 0), 'watcher': watcher.get(k, 0),
                'responsible': resp.get(k, 0),
                'calendar_name': records.get(k, {}).get('calendar_name', ''), 'emails': records.get(k, {}).get('emails', []),
                'redmine': records.get(k, {}).get('redmine', ''), 'slack': records.get(k, {}).get('slack', ''),
                'notes': records.get(k, {}).get('notes', ''), 'when_to_use': records.get(k, {}).get('when_to_use', '')}
               for k in display]
        out.sort(key=lambda p: (-p['count'], p['name'].lower()))
        return {'people': out}

    @writes
    def add_person(self, name, values=None):
        """Add a person by name; with `values` (calendar_name, emails, redmine, slack, notes, when_to_use: as update_person takes them)
        the new person's record is filled in too, and a name someone already has is refused."""
        names = clean_people(name)
        if not names:
            raise StoreError(400, 'a person needs a name')
        values = {k: v for k, v in dict(values or {}).items() if k != 'name'}
        with self._lock:
            if values and names[0].lower() in [p['name'].lower() for p in self.people()['people']]:
                raise StoreError(409, f'{names[0]} is already in People')
            if names[0].lower() in [g['name'].lower() for g in self._group_records()]:
                raise StoreError(409, f'{names[0]} is already a group in Contacts')
            for e in people.clean_emails(values.get('emails')):  # checked before adding: a refused address adds nobody
                owner = next((r for r in self._people_records() if e in r['emails']), None)
                if owner:
                    raise StoreError(409, f"{e} is already {owner['name']}'s")
            self._remember('people', names[:1])
            if values:
                return self.update_person(names[0], values)
        return self.people()

    def _retarget_person(self, old, new):
        """Rename (new given) or remove (new None) a person on every item that names them."""
        key = ' '.join(str(old or '').split()).lower()
        if key not in [p['name'].lower() for p in self.people()['people']]:
            raise StoreError(404, f'person not found: {old}')
        if new and new.lower() in self._group_names():
            raise StoreError(409, f'{new} is already a group in Contacts')
        self._retarget_contact(key, new)
        if new:
            self._rename_mentions(key, new)
        # The record goes with the name: renamed, merged into the person who already has the new name
        # (their emails joined, the empty fields filled), or dropped.
        records = self._people_records()
        mine = next((r for r in records if r['name'].lower() == key), None) or people.clean_record(old)
        records = [r for r in records if r['name'].lower() != key]
        if new:
            target = next((r for r in records if r['name'].lower() == new.lower()), None)
            if target:
                for k in ('calendar_name', 'redmine', 'slack', 'notes', 'when_to_use'):
                    target[k] = target[k] or mine[k]
                target['emails'] = list(dict.fromkeys([*target['emails'], *mine['emails']]))
            else:
                records.append({**mine, 'name': new})
        self._save_people(records)
        self._retarget_member(key, new)

    @writes
    def rename_person(self, old, new):
        names = clean_people(new)
        if not names:
            raise StoreError(400, 'a person needs a name')
        with self._lock:
            self._retarget_person(old, names[0])
        return self.people()

    @writes
    def delete_person(self, name):
        with self._lock:
            self._retarget_person(name, None)
        return self.people()

    @writes
    def update_person(self, name, values):
        """Edit a person: `name` (the public one: renamed on every item, merged if someone has it already),
        `calendar_name`, `emails` (a list or text; each address belongs to one person only), their `redmine`
        and `slack` users (either may be empty), and `notes` and `when_to_use` (free text: what an agent reads)."""
        values = dict(values or {})
        with self._lock:
            key = ' '.join(str(name or '').split()).lower()
            if key not in [p['name'].lower() for p in self.people()['people']]:
                raise StoreError(404, f'person not found: {name}')
            current = ' '.join(str(name).split())
            if 'name' in values:
                new = (clean_people(values['name']) or [None])[0]
                if not new:
                    raise StoreError(400, 'a person needs a name')
                if new != current:
                    self._retarget_person(current, new)
                    current = new
            records = self._people_records()
            rec = next((r for r in records if r['name'].lower() == current.lower()), None)
            if rec is None:  # named on items only, never in the registry
                rec = people.clean_record(current)
                records.append(rec)
            for k in ('calendar_name', 'redmine', 'slack'):
                if k in values:
                    rec[k] = people.clean_name(values[k])
            for k in ('notes', 'when_to_use'):
                if k in values:
                    rec[k] = people.clean_text(values[k])
            if 'emails' in values:
                emails = people.clean_emails(values['emails'])
                for r in records:
                    taken = [e for e in emails if r is not rec and e in r['emails']]
                    if taken:
                        raise StoreError(409, f"{taken[0]} is already {r['name']}'s")
                rec['emails'] = emails
            self._save_people(records)
        return self.people()

    # ── groups (TSK-050): people reached as one, an email list or a Slack channel; Contacts → Groups ──────────
    def _group_records(self):
        path = self._registry_path('groups')
        if not os.path.exists(path):
            return []
        fields, _ = self._read(path)
        out, seen = [], set()
        for g in map(people.clean_group, fields.get('groups') if isinstance(fields.get('groups'), list) else []):
            if g and g['name'].lower() not in seen:
                seen.add(g['name'].lower())
                out.append(g)
        return out

    @writes
    def _save_groups(self, records):
        title, blurb = self.REGISTRIES['groups']
        path = self._registry_path('groups')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = lambda g: ' · '.join([g['name'], g['channel'], *([g['address']] if g['address'] else []),  # noqa: E731
                                     *([f"members: {', '.join(g['members'])}"] if g['members'] else [])])
        body = f'{title}\n\n{blurb}\n\n' + ''.join(f'- {line(g)}\n' for g in records)
        atomic_write(path, fm.build({'type': 'groups', 'groups': records, 'updated_at': now_stamp()}, body))

    def groups(self):
        """Every group, by name, with how many items name it (`count`): as sender, attendee or watcher, as people()."""
        named = self._named()
        out = []
        for g in sorted(self._group_records(), key=lambda g: g['name'].lower()):
            by = {how: named[how].get(g['name'].lower(), 0) for how in ('sender', 'attendee', 'watcher')}
            out.append({**g, 'count': sum(by.values()), **by})
        return {'groups': out}

    def _check_group_name(self, name, records, own=None):
        """A group's name must be free: no other group, and no person, goes by it (items name either by the name alone)."""
        key = name.lower()
        if any(g['name'].lower() == key and g is not own for g in records):
            raise StoreError(409, f'{name} is already a group')
        if key in [p['name'].lower() for p in self.people()['people']]:
            raise StoreError(409, f'{name} is already a person in Contacts')

    @writes
    def add_group(self, name, values=None):
        """Add a group: its `name`, and any of `channel` (email · slack · other), `address`, `members`, `notes`, `when_to_use`."""
        g = people.clean_group({**dict(values or {}), 'name': name})
        if not g:
            raise StoreError(400, 'a group needs a name')
        with self._lock:
            records = self._group_records()
            self._check_group_name(g['name'], records)
            self._save_groups([*records, g])
        return self.groups()

    @writes
    def update_group(self, name, values):
        """Edit a group: any of `name` (a new one, free as add_group wants it), `channel`, `address`, `members`, `notes`,
        `when_to_use`; what is left out stays."""
        values = dict(values or {})
        with self._lock:
            records = self._group_records()
            key = people.clean_name(name).lower()
            g = next((r for r in records if r['name'].lower() == key), None)
            if g is None:
                raise StoreError(404, f'group not found: {name}')
            new = people.clean_group({**g, **{k: v for k, v in values.items() if k in g}})
            if not new:
                raise StoreError(400, 'a group needs a name')
            if new['name'].lower() != key:
                self._check_group_name(new['name'], records, own=g)
            self._save_groups([new if r is g else r for r in records])
            if new['name'] != g['name']:
                self._retarget_contact(key, new['name'])
        return self.groups()

    @writes
    def delete_group(self, name):
        with self._lock:
            records = self._group_records()
            key = people.clean_name(name).lower()
            if not any(r['name'].lower() == key for r in records):
                raise StoreError(404, f'group not found: {name}')
            self._save_groups([r for r in records if r['name'].lower() != key])
            self._retarget_contact(key, None)
        return self.groups()

    @writes
    def person_to_group(self, name):
        """A person who is really a group (an email list a meeting invited, say) made a group under the same name: their
        first email its address (an email list), their notes and when to use them kept, any other email noted. The items
        that name them stay as they are: the name is the group's from now on."""
        with self._lock:
            key = people.clean_name(name).lower()
            p = next((p for p in self.people()['people'] if p['name'].lower() == key), None)
            if p is None:
                raise StoreError(404, f'person not found: {name}')
            emails = p['emails']
            notes = '\n'.join(filter(None, [p['notes'], f"Other addresses: {', '.join(emails[1:])}" if emails[1:] else '']))
            g = people.clean_group({'name': p['name'], 'channel': 'email' if emails else 'other', 'address': emails[0] if emails else '',
                                    'notes': notes, 'when_to_use': p['when_to_use']})
            self._save_people([r for r in self._people_records() if r['name'].lower() != key])
            self._retarget_member(key, None)
            self._save_groups([*self._group_records(), g])
        return {**self.people(), **self.groups()}

    def _retarget_member(self, key, new):
        """A person renamed (new) or removed (None): the groups they are a member of follow (callers hold the lock)."""
        records = self._group_records()
        changed = False
        for g in records:
            if any(m.lower() == key for m in g['members']):
                out = []
                for m in g['members']:
                    m = (new if m.lower() == key else m)
                    if m and m.lower() not in {o.lower() for o in out}:
                        out.append(m)
                g['members'] = out
                changed = True
        if changed:
            self._save_groups(records)

    @writes
    def learn_people(self, new=(), learned=()):
        """What a calendar sync found: `new` people ({name, calendar_name, emails}) and emails `learned` for
        people already known ({name, email}). An address someone already has is never moved, and a group (its name,
        its address) never becomes a person."""
        with self._lock:
            records = self._people_records()
            owner = {e: r for r in records for e in r['emails']}
            by_name = {r['name'].lower(): r for r in records}
            groups = self._group_records()
            group_names = {g['name'].lower() for g in groups}
            group_emails = {people.clean_email(g['address']) for g in groups} - {''}
            for raw in new:
                r = people.clean_record(raw)
                if not r or r['name'].lower() in group_names or group_emails & set(r['emails']):
                    continue
                emails = [e for e in r['emails'] if e not in owner]
                have = by_name.get(r['name'].lower())
                if have:  # the same name twice in one sync: one person, both addresses
                    have['emails'] = list(dict.fromkeys([*have['emails'], *emails]))
                    have['calendar_name'] = have['calendar_name'] or r['calendar_name']
                    r = have
                else:
                    r['emails'] = emails
                    records.append(r)
                    by_name[r['name'].lower()] = r
                owner.update({e: r for e in r['emails']})
            for item in learned:
                r, e = by_name.get(people.clean_name(item.get('name')).lower()), people.clean_email(item.get('email'))
                if r and e and e not in owner and e not in group_emails:
                    r['emails'].append(e)
                    owner[e] = r
            self._save_people(records)
        return self.people()

    # Ordered id lists in .task-manager/: the pins of the top bar and the order of
    # the initiatives in the sidebar. Ids of deleted items are kept until the next
    # save: the UI just skips what it cannot find.
    ID_LISTS = {
        'pins': ('pins.md', '# Pinned', 'Items fixed to the top bar, in order. Edited from the app.'),
        'sidebar': ('sidebar.md', '# Sidebar', 'Projects and initiatives in the sidebar, in the order dragged there. Edited from the app.'),
    }

    def _id_list(self, kind):
        path = os.path.join(self.root, META_DIR, self.ID_LISTS[kind][0])
        if os.path.exists(path):
            fields, _ = self._read(path)
            if isinstance(fields.get('items'), list):
                return {'items': [str(i) for i in fields['items'] if i]}
        return {'items': []}

    @writes
    def _save_id_list(self, kind, ids):
        if not isinstance(ids, list):
            raise StoreError(400, 'items must be a list of ids')
        known = {it['id']: it for it in self.items() if it['id']}
        clean, seen = [], set()
        for i in ids:
            i = str(i or '').strip()
            # A project's id is its key (GADS), which is neither a number nor a long id: an item of the vault counts.
            if not (i in known or self.structure.parse_id(i) or self.structure.is_number(i)):
                raise StoreError(400, f'not an item id: {i}')
            if i not in seen:
                seen.add(i)
                clean.append(i)
        name, heading, about = self.ID_LISTS[kind]
        path = os.path.join(self.root, META_DIR, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = f'{heading}\n\n{about}\n\n' + \
            ''.join(f"- {known[i]['ref'] if i in known else i} {known[i]['title'] if i in known else ''}\n".replace(' \n', '\n') for i in clean)
        atomic_write(path, fm.build({'type': kind, 'items': clean, 'updated_at': now_stamp()}, body))
        return {'items': clean}

    # Launches made from the top bar belong to no item: they are listed in .task-manager/claude-sessions.md,
    # oldest first, with the same entries an item keeps (see clean_claude_sessions).
    def global_claude_sessions(self):
        path = os.path.join(self.root, META_DIR, CLAUDE_SESSIONS_FILE)
        if os.path.exists(path):
            fields, _ = self._read(path)
            if isinstance(fields.get('sessions'), list):
                try:
                    return {'sessions': clean_claude_sessions(fields['sessions'])}
                except StoreError:
                    pass  # a hand-edited file that no longer parses: start over rather than refuse every launch
        return {'sessions': []}

    @writes
    def _save_global_claude_sessions(self, sessions):
        clean = clean_claude_sessions(sessions)
        path = os.path.join(self.root, META_DIR, CLAUDE_SESSIONS_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = '# Claude sessions\n\nTerminals opened from the top bar (no item), oldest first. Edited from the app.\n\n' + \
            ''.join(f"- {s['at']} `{s['id']}` in {s['cwd']}{' — ' + s['instruction'] if s['instruction'] else ''}\n" for s in clean)
        atomic_write(path, fm.build({'type': 'claude-sessions', 'sessions': clean, 'updated_at': now_stamp()}, body))
        return {'sessions': clean}

    @writes
    def add_global_claude_session(self, entry):
        with self._lock:
            return self._save_global_claude_sessions(self.global_claude_sessions()['sessions'] + [entry])

    @writes
    def forget_global_claude_session(self, index):
        with self._lock:
            sessions = self.global_claude_sessions()['sessions']
            if not 0 <= index < len(sessions):
                raise StoreError(404, 'Claude session not found')
            sessions.pop(index)
            return self._save_global_claude_sessions(sessions)

    def pins(self):
        """Ordered item ids pinned to the top bar."""
        return self._id_list('pins')

    @writes
    def save_pins(self, ids):
        return self._save_id_list('pins', ids)

    def sidebar_order(self):
        """Favourite ids (projects and initiatives) in the order the sidebar shows them (the rest follow: favourites.js)."""
        return self._id_list('sidebar')

    @writes
    def save_sidebar_order(self, ids):
        return self._save_id_list('sidebar', ids)

    # ── worklog: one .md per day, entries in the frontmatter ─────────────────
    def worklog(self, date_from=None, date_to=None):
        items, days = self.scan()
        refs = {it['id']: it['ref'] for it in items if it['id']}  # how each entry's item is drawn (TSK-482)
        out = []
        for date, (_, fields) in sorted(days.items()):
            if (date_from and date < date_from) or (date_to and date > date_to):
                continue
            for i, e in enumerate(fields.get('entries') or []):
                if isinstance(e, dict):
                    out.append({**e, 'ref': refs.get(e.get('id'), e.get('id')), 'time': e.get('time') or '00:00', 'date': date, 'index': i})
        return out

    def _day_path(self, date, days):
        if date in days:
            return days[date][0]
        folder = self.abs(self.folders['worklog'])
        return os.path.join(folder, date[:4], f'{date}.md')

    @writes
    def _write_day(self, date, path, entries):
        # The path comes from os.walk, which does not resolve symlinks: resolve it (and keep it inside
        # the root) so a day file that is a link is written through, not swapped for a plain file.
        path = self.abs(self.rel(path))
        known = {it['id']: it for it in self.items() if it['id']}
        titles = {i: it['title'] for i, it in known.items()}
        lines = [f'# Work log — {date}', '']
        for e in entries:
            note = f" — {e['note']}" if e.get('note') else ''
            title = titles.get(e.get('id')) or e.get('title') or ''  # the item may be gone: its title as logged
            lines.append(f"- {e.get('at', '')} · **{e.get('kind')}** · {e.get('time') or '00:00'} · "
                         f"{known[e.get('id')]['ref'] if e.get('id') in known else e.get('id')} {title}{note}".rstrip() + (' _(tentative)_' if e.get('status') == TENTATIVE else ''))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = fm.build({'type': 'worklog', 'date': date, 'entries': entries,
                         'updated_at': now_stamp()}, '\n'.join(lines) + '\n')
        atomic_write(path, text)

    @writes
    def log_work(self, item_id, kind, note='', date=None, kinds=None, time=None, tentative=False, source=None):
        """Log time on an item. A `tentative` entry (proposed, by the worklog proposal command: its `source`) is not
        counted until confirmed (confirm_log), and can be discarded (discard_log)."""
        date = date or datetime.now().strftime('%Y-%m-%d')
        if not DATE_RE.match(date):
            raise StoreError(400, 'date must be YYYY-MM-DD')
        if kinds and kind not in kinds:
            raise StoreError(400, f'kind must be one of {kinds}')
        time = normalize_time(time)
        with self._lock:
            it = self.find(item_id)
            _, days = self.scan()
            path = self._day_path(date, days)
            entries = list(days[date][1].get('entries') or []) if date in days else []
            # The title as it was when logged: once the item is deleted for good, the work log can still
            # say what the time went on. Older entries have none; update_log keeps whatever is there.
            # By its id, however it was named (TSK-482, an old id): what the history and the counts look up.
            entry = {'at': datetime.now().strftime('%H:%M'), 'id': it['id'] or item_id, 'title': it['title'], 'kind': kind, 'time': time}
            if note:
                entry['note'] = note
            if tentative:
                entry['status'] = TENTATIVE
            if source:
                entry['source'] = str(source)[:40]
            entries.append(entry)
            self._write_day(date, path, entries)
        return {**entry, 'date': date, 'index': len(entries) - 1}

    def _tentative_change(self, date, index, change):
        """Apply `change(entries, picked)` to a day's entries, `picked` the indexes of its tentative ones (just
        `index`, when given and tentative; all of them, else), and write the day. → how many were picked."""
        with self._lock:
            _, days = self.scan()
            if date not in days:
                raise StoreError(404, f'no work log for {date}')
            path, fields = days[date]
            entries = list(fields.get('entries') or [])
            tentative = [i for i, e in enumerate(entries) if isinstance(e, dict) and e.get('status') == TENTATIVE]
            if index is not None and index not in tentative:
                raise StoreError(404, 'no tentative entry there')
            picked = [index] if index is not None else tentative
            if picked:
                self._write_day(date, path, change(entries, set(picked)))
        return len(picked)

    @writes
    def confirm_log(self, date, index=None):
        """A tentative work-log entry (one, or every one of the day) made a real one: it counts from now on."""
        def change(entries, picked):
            return [{k: v for k, v in e.items() if k != 'status'} if i in picked else e for i, e in enumerate(entries)]
        return {'confirmed': self._tentative_change(date, None if index is None else int(index), change)}

    @writes
    def discard_log(self, date, index=None):
        """Drop a tentative work-log entry (one, or every one of the day); a confirmed one is never touched."""
        def change(entries, picked):
            return [e for i, e in enumerate(entries) if i not in picked]
        return {'discarded': self._tentative_change(date, None if index is None else int(index), change)}

    @writes
    def update_log(self, date, index, values, kinds=None):
        """Edit one work-log entry: kind, time spent, note and day (`new_date` moves it to another day's file)."""
        values = values or {}
        new_date = values.get('new_date') or date
        if not DATE_RE.match(new_date):
            raise StoreError(400, 'date must be YYYY-MM-DD')
        if 'kind' in values and kinds and values['kind'] not in kinds:
            raise StoreError(400, f'kind must be one of {kinds}')
        with self._lock:
            _, days = self.scan()
            if date not in days:
                raise StoreError(404, f'no work log for {date}')
            path, fields = days[date]
            entries = list(fields.get('entries') or [])
            if not 0 <= index < len(entries):
                raise StoreError(404, 'entry not found')
            entry = dict(entries[index])
            if 'kind' in values:
                entry['kind'] = values['kind']
            if 'time' in values:
                entry['time'] = normalize_time(values['time'])
            else:
                entry.setdefault('time', '00:00')
            if 'note' in values:
                note = str(values['note'] or '').strip()
                if note:
                    entry['note'] = note
                else:
                    entry.pop('note', None)
            if new_date == date:
                entries[index] = entry
                self._write_day(date, path, entries)
                return {**entry, 'date': date, 'index': index}
            entries.pop(index)
            self._write_day(date, path, entries)
            _, days = self.scan()  # the source file may have just changed; the target may not exist yet
            target = list(days[new_date][1].get('entries') or []) if new_date in days else []
            target.append(entry)
            self._write_day(new_date, self._day_path(new_date, days), target)
            return {**entry, 'date': new_date, 'index': len(target) - 1}

    @writes
    def unlog_work(self, date, index):
        with self._lock:
            _, days = self.scan()
            if date not in days:
                raise StoreError(404, f'no work log for {date}')
            path, fields = days[date]
            entries = list(fields.get('entries') or [])
            if not 0 <= index < len(entries):
                raise StoreError(404, 'entry not found')
            removed = entries.pop(index)
            self._write_day(date, path, entries)
        return {'ok': True, 'removed': removed}  # what went, for the page's Undo (restore_log)

    LOG_KEYS = ('at', 'id', 'title', 'kind', 'time', 'note', 'status', 'source')

    @writes
    def restore_log(self, date, index, entry):
        """Put back a work-log entry unlog_work took off (its Undo): the same entry at its place in its day, or last
        when the day has shortened meanwhile (and the day's file again, if it went with it)."""
        if not DATE_RE.match(str(date or '')):
            raise StoreError(400, 'date must be YYYY-MM-DD')
        if not isinstance(entry, dict) or not entry.get('id') or not entry.get('kind'):
            raise StoreError(400, 'not a work log entry')
        entry = {k: entry[k] for k in self.LOG_KEYS if entry.get(k) not in (None, '')}
        entry['time'] = normalize_time(entry.get('time'))
        with self._lock:
            _, days = self.scan()
            entries = list(days[date][1].get('entries') or []) if date in days else []
            index = min(max(int(index), 0), len(entries))
            entries.insert(index, entry)
            self._write_day(date, self._day_path(date, days), entries)
        return {**entry, 'date': date, 'index': index}
