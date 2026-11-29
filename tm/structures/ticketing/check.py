"""Does a folder have the shape of a Ticketing vault? Pure: it reads, never writes (see tm/structures/check.py for
what blocking and warnings mean, and the shape of the answer).

Blocking: a root type folder missing (Tasks, Notes, Meetings, Inbox, Activities, Work log — Agents, Prompts and
Transcriptions may be missing: each is made with its first item); a top folder that is
neither one of those nor a project (a folder with exactly one `00 <Folder>.md` of fileClass Ticket Project and a
valid, unique project_key); a type folder a project does not know; a ticket in the folder of another type; an id
that is missing, malformed, of another project or type, or used twice; a ticket file not named `<ID> <Title>.md`; an
iCloud placeholder. Only missing folders can be created by the app. A project's type folders may all be missing: each
is made with its first file.

A ticket in no project lives in its type's folder at the top of the vault (`Initiatives/`, `Records/Errors/`…:
definition.PROJECT_ROOT_FOLDERS), each optional, made with its first file; its id is a number, or from before short
ids its type's bare prefix (`INI-001`), never a project's.

`Docs/` — at the top and inside a project — holds documents, never items (TSK-039): it is never missing, never
unexpected, and nothing in it is checked, except a ticket put there by hand, which is a warning (the app does not see it).
"""

import os
import re

from ...attachments import DIR as ATTACHMENTS_DIR
from ...comments import DIR as COMMENTS_DIR, FILE_CLASS as COMMENT_CLASS, STEM_RE as COMMENT_STEM_RE
from ...fsutil import read_error
from ..check import IGNORED_FILES, PLACEHOLDER_RE, ROOT_GUIDES, _finding, _result, _read_fields
from .. import NUMBER_RE
from .definition import (DOCS_FOLDER, ID_RE, INDEX_NOTE, OPTIONAL_ROOT_FOLDERS, PROJECT_KEY_RE, PROJECT_ROOT_TOPS, ROOT_FOLDERS, SPEC,
                         WORKLOG_FOLDER, BY_FILE_CLASS)

# Attachments/ and Comments/: files, never items (tm/attachments.py, tm/comments.py)
SKIP_DIRS = {'node_modules', '__pycache__', ATTACHMENTS_DIR, COMMENTS_DIR}


# Every type a project's own folders may hold, in the order they are listed: declared here, its only reader, since
# the kinds stopped deciding it (STY-5371).
PROJECT_FOLDER_TYPES = ('initiative', 'story', 'spec', 'support', 'plan', 'analysis', 'error', 'learning', 'hotfix', 'prd')
# Every folder a project may have, each made with its first file: a project folder holding another is not one of this
# structure's.
KNOWN_PROJECT_FOLDERS = frozenset(SPEC[t]['folder'] for t in PROJECT_FOLDER_TYPES)


def _check_docs(dirpath, rel_dir, filenames, load, warnings):
    """Files in Docs/ are documents: only a ticket there is pointed out, since the app never shows it."""
    for name in sorted(filenames):
        if not name.endswith('.md') or name.startswith('.') or PLACEHOLDER_RE.search(name):
            continue
        try:
            fields = load(os.path.join(dirpath, name))
        except OSError:
            continue
        t = BY_FILE_CLASS.get(str(fields.get('fileClass') or '').strip())
        if t:
            warnings.append(_finding('item_in_docs', f'{rel_dir}/{name}',
                                     f'A {t} inside a Docs folder: the app does not see it there. Move it to its own folder.'))


def check(root, load=None, docs=True):
    """`docs` False: the Docs folders are not read (what is in them only ever gives warnings): the check every write runs
    needs only what blocks, and on a vault with thousands of documents reading them all was most of a write's time."""
    load = load or _read_fields
    blocking, warnings, missing = [], [], []
    if not os.path.isdir(root):
        blocking.append(_finding('missing_root', '.', 'The vault folder does not exist.'))
        return _result(blocking, warnings, [])

    root_folders = [*ROOT_FOLDERS.values(), WORKLOG_FOLDER]
    for rel in root_folders:
        if not os.path.isdir(os.path.join(root, rel)):
            missing.append(rel)
            blocking.append(_finding('missing_folder', rel, f'Missing the "{rel}" folder.'))

    projects = {}  # folder -> project key
    keys = {}
    for name in sorted(os.listdir(root)):
        full = os.path.join(root, name)
        if name.startswith('.') or name in SKIP_DIRS or name in IGNORED_FILES:
            continue
        if not os.path.isdir(full):
            if PLACEHOLDER_RE.search(name):
                blocking.append(_finding('placeholder', name, 'Not downloaded from iCloud yet: open the vault in Finder so it downloads.'))
            elif name == INDEX_NOTE or name.endswith('.base') or name in ROOT_GUIDES:
                pass
            else:
                warnings.append(_finding('loose_file', name, 'A file at the top of the vault: the app ignores it.'))
            continue
        if name in root_folders or name in OPTIONAL_ROOT_FOLDERS.values() or name == DOCS_FOLDER:  # Agents/, Prompts/, Transcriptions/, Docs/: known when there
            continue
        note = os.path.join(full, f'00 {name}.md')
        fields = None
        if os.path.isfile(note):
            try:
                fields = load(note)
            except OSError as e:
                blocking.append(_finding('unreadable', f'{name}/00 {name}.md', read_error(e)))
                continue
        if not fields or str(fields.get('fileClass') or '').strip() != 'Ticket Project':
            if name in PROJECT_ROOT_TOPS:  # Initiatives/, Records/…: the tickets in no project, known when there
                continue
            blocking.append(_finding('unexpected_folder', name,
                                     f'Neither a folder of this structure nor a project (a project has "00 {name}.md" with fileClass: Ticket Project).'))
            continue
        key = str(fields.get('project_key') or '').strip()
        if not PROJECT_KEY_RE.match(key):
            blocking.append(_finding('bad_project', f'{name}/00 {name}.md', f'project_key "{key}" must be 2 to 4 capital letters.'))
            continue
        if key in keys:
            blocking.append(_finding('bad_project', f'{name}/00 {name}.md', f'project_key {key} is also the key of "{keys[key]}".'))
            continue
        keys[key] = name
        projects[name] = key
        known_top = {f.split('/')[0] for f in KNOWN_PROJECT_FOLDERS} | {DOCS_FOLDER}
        for sub in sorted(os.listdir(full)):
            if sub.startswith('.') or not os.path.isdir(os.path.join(full, sub)):
                continue
            if sub not in known_top:
                blocking.append(_finding('unexpected_folder', f'{name}/{sub}', 'A folder a project does not have.'))

    # Every file: where it is, what it is, its id and its name.
    expected = {}  # type -> function(project folder) -> folder it belongs in
    seen_ids = {}
    refs = set(keys)  # what a folder of Comments/ may be named: every item's ref (a project's key)
    in_file = []  # the items that still keep their comments in their own file (`comments:`)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith('.') and d not in SKIP_DIRS)
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, '/')
        if rel_dir == '.':
            continue
        top = rel_dir.split('/')[0]
        if rel_dir.split('/')[:1] == [DOCS_FOLDER] or (top in projects and rel_dir.split('/')[1:2] == [DOCS_FOLDER]):
            if docs:
                _check_docs(dirpath, rel_dir, filenames, load, warnings)
            else:
                dirnames[:] = []  # nor its subfolders
            continue
        for name in sorted(filenames):
            rel = f'{rel_dir}/{name}'
            if PLACEHOLDER_RE.search(name):
                blocking.append(_finding('placeholder', rel, 'Not downloaded from iCloud yet: open the vault in Finder so it downloads.'))
                continue
            if name in IGNORED_FILES or name.startswith('.') or name.endswith('.base'):
                continue
            if not name.endswith('.md'):
                warnings.append(_finding('not_markdown', rel, 'Not a Markdown file: the app ignores it.'))
                continue
            try:
                fields = load(os.path.join(dirpath, name))
            except OSError as e:
                blocking.append(_finding('unreadable', rel, read_error(e)))
                continue
            if fields.get('type') == 'worklog':
                if rel_dir != WORKLOG_FOLDER and not rel_dir.startswith(WORKLOG_FOLDER + '/'):
                    warnings.append(_finding('outside_folder', rel, f'A work-log day outside "{WORKLOG_FOLDER}".'))
                continue
            t = BY_FILE_CLASS.get(str(fields.get('fileClass') or '').strip())
            if not t:
                warnings.append(_finding('untyped', rel, 'No fileClass of this structure: the app ignores it.'))
                continue
            spec = SPEC[t]
            if isinstance(fields.get('comments'), list) and fields['comments']:
                in_file.append(rel)
            if spec['scope'] == 'note':
                if top not in projects or rel != f'{top}/00 {top}.md':
                    blocking.append(_finding('wrong_folder', rel, 'A project note outside its own project folder.'))
                continue
            if spec['scope'] == 'root':
                home = spec['folder']
                # an entity sits in its architecture's own folder, one level down (`Agents/AGT-3/`); Agents/ itself too
                own = spec['under_parent'] and rel_dir.startswith(home + '/') and '/' not in rel_dir[len(home) + 1:]
                if rel_dir != home and not own:
                    where = f'"{home}" or a folder in it' if spec['under_parent'] else f'"{home}"'
                    blocking.append(_finding('wrong_folder', rel, f'A {t} belongs in {where}.'))
                    continue
                prefix = spec['code']
            elif top not in projects and rel_dir == spec['folder']:  # a ticket in no project: its type's folder at the top
                prefix = spec['code']
            else:
                if top not in projects or rel_dir != f"{top}/{spec['folder']}":
                    blocking.append(_finding('wrong_folder', rel, f"A {t} belongs in a project's \"{spec['folder']}\" folder, "
                                                                  f"or in \"{spec['folder']}\" at the top when it is in no project."))
                    continue
                prefix = f"{projects[top]}-{spec['code']}"
            # Its id: a number (a short id, one counter per vault: `id: 482`, the file `STY-482 <Title>.md`) or, in a vault
            # from before short ids, the long one (`ACME-STY-001`, the file named by it).
            item_id = str(fields.get('id') or '').strip()
            if not item_id and spec['legacy_title']:
                refs.add(os.path.splitext(name)[0])  # known by its file's name (tm/comments.py folder_name)
                continue  # a plan or an analysis from before they had ids: named as it was (tools/migrate_short_ids.py)
            short = bool(NUMBER_RE.match(item_id))
            m = ID_RE.match(item_id)
            if not item_id:
                blocking.append(_finding('missing_id', rel, f"A {t} without an id (a number, drawn {spec['code']}-<n>)."))
            elif not short and (not m or m.group(1) != prefix):
                blocking.append(_finding('bad_id', rel, f"Id \"{item_id}\" is not a valid id here: a number, or {prefix}-NNN from before short ids."))
            elif item_id in seen_ids:
                blocking.append(_finding('duplicate_id', rel, f'Id "{item_id}" is also used by {seen_ids[item_id]}.'))
            else:
                seen_ids[item_id] = rel
                named = f"{spec['code']}-{item_id}" if short else item_id
                refs.add(named)
                if not re.match(re.escape(named) + r'( .+)?\.md$', name):  # `INB-87.md`: one with no title (a shared link)
                    blocking.append(_finding('bad_name', rel, f'Its file must be named "{named} <Title>.md".'))
    if in_file:
        warnings.append(_finding('comments_in_file', in_file[0],
                                 f'{len(in_file)} item(s) keep their comments in their own file, read only: move them to '
                                 f'{COMMENTS_DIR}/ with tools/migrate_comments.py.'))
    if docs:
        _check_comments(root, refs, load, warnings)
    return _result(blocking, warnings, missing)


def _check_comments(root, refs, load, warnings):
    """Comments/ (tm/comments.py): a folder per item, named by its ref, and in it only comments. What else is there is
    pointed out, never blocking: the app does not show it."""
    top = os.path.join(root, COMMENTS_DIR)
    if not os.path.isdir(top):
        return
    for folder in sorted(os.listdir(top)):
        path = os.path.join(top, folder)
        if folder.startswith('.') or not os.path.isdir(path):
            continue
        if folder not in refs:
            warnings.append(_finding('comments_orphaned', f'{COMMENTS_DIR}/{folder}',
                                     f'Comments of "{folder}", which is no item of this vault: no page shows them.'))
        for name in sorted(os.listdir(path)):
            rel = f'{COMMENTS_DIR}/{folder}/{name}'
            if name.startswith('.') or name in IGNORED_FILES or PLACEHOLDER_RE.search(name):
                continue
            if not name.endswith('.md') or not COMMENT_STEM_RE.match(name[:-3]):
                warnings.append(_finding('not_a_comment', rel, 'Not a comment (named <when>.md, as the app writes them): the app ignores it.'))
                continue
            try:
                fields = load(os.path.join(path, name))
            except OSError:
                continue
            if str(fields.get('fileClass') or '').strip() != COMMENT_CLASS:
                warnings.append(_finding('not_a_comment', rel, f'No "fileClass: {COMMENT_CLASS}": not a comment the app wrote.'))
