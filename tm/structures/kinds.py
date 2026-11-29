"""Initiative kinds: what an initiative is (a product, an agentic system, a simple piece of work), and what that gives
it. Data only, like the rest of tm/structures: the Store, the codec, the vault check and the rules all read it from
here, so a kind is declared in one place.

An initiative's note says its kind (`initiative_kind`). One that says none reads as `NEW_KIND`, the same kind a new one
is born as, so the absence means one thing wherever it is read. No file is rewritten for it.

**A kind decides about its own initiative and nothing else**: its stories and its PRD, its readiness (size, regime,
premise) and the code it lives in. It says nothing about the project that holds it — any project takes support tickets
and hotfixes, and its settings are its own (STY-5368). `project_kind`, which every project used to say, is read by
nobody: it is kept unchangeable on the notes that still carry it until they are migrated (docs/migrate-project-keys.md).
A project's folders follow from nothing: each is made with its first file.
"""

from dataclasses import dataclass, field

# Every type a project's own folders may hold, in the order they are listed.
PROJECT_FOLDER_TYPES = ('initiative', 'story', 'spec', 'support', 'plan', 'analysis', 'error', 'learning', 'hotfix', 'prd')
# The field an initiative says its kind in, and the one a project said it in before (read as its initiatives' kind).
KIND_KEY = 'initiative_kind'
LEGACY_KIND_KEY = 'project_kind'
# The types that hang from a delivering initiative only (a story, a PRD, a plan of it).
INITIATIVE_DELIVERY_TYPES = ('story', 'prd', 'plan')
# An initiative's readiness for delivery (its readiness gate: rules.starting_work).
READINESS = ('size', 'regime', 'premise', 'premise_verified')


@dataclass(frozen=True)
class Kind:
    id: str                    # what `initiative_kind` says: 'product'
    label: str                 # what the create form offers
    delivers: bool = False     # its own stories, its PRD, its readiness and the code it lives in — nothing of its project's
    # The fields of a type an initiative of this kind does not have, {type: keys}: neither shown nor asked, and the
    # rules that read them do not apply to it.
    hidden: dict = field(default_factory=dict)

    def hides(self, type_name, key):
        return key in self.hidden.get(type_name, ())

    def public(self):
        """What GET /api/structure says of it."""
        return {'id': self.id, 'label': self.label, 'delivers': self.delivers, 'widens': list(WIDENS.get(self.id, ())),
                'hidden': {t: list(keys) for t, keys in self.hidden.items()}}


# The kinds, in the order the create form offers them.
# - product: an application with end users. system: an agentic system. Both deliver, alike: the label says what it is.
# - simple: an initiative and its tasks, notes and meetings, nothing delivered.
KINDS = {k.id: k for k in (
    Kind('product', 'Product', delivers=True),
    Kind('system', 'Agentic system', delivers=True),
    Kind('simple', 'Simple', hidden={'initiative': (*READINESS, 'origin', 'prd', 'plan', 'repo', 'managed_by')}),
)}
# A new initiative's kind when it does not say, and what a note that says none reads as: one meaning for the absence,
# whether it is being written or read. It is widened when it needs stories.
NEW_KIND = 'simple'
# What a kind may become once made: only wider, never back to simple (its stories, PRD and readiness would be left).
WIDENS = {'simple': ('product', 'system'), 'product': ('system',), 'system': ('product',)}


def kind_of(value):
    """The Kind a kind field names; one that names none (or one no longer known) is read as NEW_KIND."""
    return KINDS.get(str(value or '').strip()) or KINDS[NEW_KIND]


def initiative_kind_of(fields):
    """An initiative's Kind: what its own `initiative_kind` says, else NEW_KIND. Its project is not consulted — the
    kind is the item's (STY-5368)."""
    return kind_of((fields or {}).get(KIND_KEY))


def text_kinds(type_name):
    """The kinds a type's default text may have a text of its own for (Settings → Vaults → Default texts), in KINDS'
    order: an initiative, every kind; a story, a PRD, a plan, the delivering ones (none hangs from a simple one); any
    other type, none (its text is the same whatever initiative it is in)."""
    if type_name == 'initiative':
        return list(KINDS)
    if type_name in INITIATIVE_DELIVERY_TYPES:
        return [k for k, v in KINDS.items() if v.delivers]
    return []


def widens(old, new):
    """Whether an initiative of kind `old` may become `new` (the same kind always may)."""
    return old == new or new in WIDENS.get(old, ())


def has_delivering_initiative(initiatives):
    """Whether any of these initiatives, of any status, is of a delivering kind — what tells whether a story, a PRD or a
    plan can be added on a project's page at all (it goes under one of them). `initiatives`: their fields. It is not a
    permission of the project: a project takes every type of its folders (STY-5368).

    Asked by the page, which mirrors it (`static/js/rules.js hasDeliveringInitiative`), and declared here because a
    rule about kinds is declared in this file and nowhere else. The Store does not ask it: what reaches it already
    names the initiative the item hangs from, and that one is checked by `initiative_has`."""
    return any(initiative_kind_of(f).delivers for f in initiatives)


def initiative_has(type_name, initiative_fields):
    """Whether an initiative may have an item of a type hang from it: a story, a PRD, a plan only if it delivers."""
    return type_name not in INITIATIVE_DELIVERY_TYPES or initiative_kind_of(initiative_fields).delivers
