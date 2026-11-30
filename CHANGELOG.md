# Changelog

All notable changes to this project are written down here. Versions follow [Semantic Versioning](https://semver.org).

## [1.10.1] — 2026-11-30

- A hotfix and a PRD can be put on hold: both now keep the On hold field (why, and what brings it back) that the pause asks for.

## [1.10.0] — 2026-11-29

- An initiative's kind decides about itself only: every project takes support tickets and hotfixes, and keeps its own settings.
- A project no longer has a kind of its own: the read-only Kind of its initiatives row is gone from its Settings, and a note that still says project_kind is ignored.
- The project-notes migration now takes the same write lock the app does, so it refuses up front, saying what to close, instead of running while the app writes.

## [1.9.0] — 2026-11-29

- An item's Overview shows its tasks, notes and meetings as tables with their list's columns, sorted by a click on a column's name, as its Issues tab does; a phone and a goal's page keep their rows.
- A vault's transitions.json can give moves to any type with statuses, not only the five with a table; a goal now has a cycle for agents (To do → In progress → Done, no longer To do → Done directly); and discarding a PRD or a goal no longer asks for a discard reason they have no field for.

## [1.8.0] — 2026-11-29

- The app keeps a log of what goes wrong — a failed request, an error of the page, each start and stop — and Settings → Diagnostics shows it newest first with Copy, on the Mac and on the iPhone.
- A Projects vault can set its own allowed moves in .task-manager/transitions.json, over the format's; a file that is not valid is set aside with its reason in Settings → Statuses, and the guide for agents publishes the vault's moves.
- A Projects vault can turn off gates of the engine for agents (gates_off in .task-manager/transitions.json, one id per gate); a name that is not a gate sets the file aside, and the guide for agents lists only the gates that are on.

## [1.7.0] — 2026-11-28

- What you capture in the Inbox opens at once, ready to fill in.
- While you edit a description or a doc, its save state is a quiet dot (grey until saved, green once saved) with the words in its tooltip, so the line no longer jumps as you type.
- A description just past the See more limit no longer flickers between clipped and whole.
- Settings → Vaults → Workflow guide: one line saying where you keep how work is run in the vault; its guide for agents opens by pointing to it.
- The vault CLI converts an inbox item into another type: `vault.py convert INB-n TYPE [--set KEY=VALUE]`, as the Inbox's Convert does.
- The vault CLI's --rev now guards move, link, unlink, attach, detach and delete as well as set: a write made from a stale read is refused and nothing is written.
- A Projects vault's guide for agents (AGENTS.md) says the moves each type allows and what reaching a status takes, so an agent learns the gates before it meets them.
- The guide for agents lists every command and flag of the vault CLI, agents and convert included, and a test keeps it from falling behind.
- Putting a ticket on hold, an agent now also says what brings it back (resume when).
- An agent cannot close an initiative that delivers with no story, nor widen one whose tasks are still open.
- A new plan tells its executor how to write the report through the vault's CLI (it named a tool that was never built), and each step names the story or task it delivers.
- A support records the version it shipped in (Changelog, on its Delivery tab), as a story and a hotfix already did.

## [1.6.0] — 2026-11-28

- **A task planned for a day can take a time, a duration and reminders.** Under *Planned*, a specific day adds
  **Time** (when the work starts), **Duration** (30 min unless you say otherwise) and **Reminders**: at the time,
  10 or 30 minutes, 1 or 2 hours or a day before — any of them —, and **Urgent** to ring as an alarm. Meetings have
  Reminders too, before their time. Rows on Today and Planning show the time (*🕑 13:30*).
- **Settings → Reminders**: whether items ring by default, when, whether as an alarm, and the default duration. Kept in
  the vault, so every device reads the same; an item with no reminders of its own follows them live.
- **`GET /api/reminders?hours=72`** lists what is due to ring in every vault, for the Mac and the iPhone to ring it.
- **Reminders ring on the Mac**: a notification, or for an Urgent one an alert that stays until its OK. Once per Mac,
  within 15 minutes when it was asleep; the installed app is woken for them as for scheduled agent runs.
- **A title that begins with a dash is a title, not an instruction.** Everything the Mac is handed to ring a reminder,
  to open the folder dialog or to ask which app opens a file now goes behind a `--`, so a value such as `-e` is read as
  text and never as another piece of script. An item titled `-e` kept its reminder from ringing at all; a dialog prompt
  shaped the same way could have run something.
- **Reminders and Notifications are features a vault can turn off** (Settings → Vaults → Features). Reminders off takes
  the Reminders row and Settings → Reminders with it; Notifications off keeps them but no system notification comes
  from the vault — no reminder rings on the Mac or the iPhone, and Claude's sessions and agent runs tell you only on the
  page.

- **A pause is no longer a way around a readiness gate.** An initiative's gate (its size, regime, a verified premise
  and at least one story) was asked for on one move only, Backlog → ToDo, so *Backlog → OnHold → In progress* started
  the work with none of it: an agent put it on hold with any reason at all and resumed it into In progress, premise
  unverified and no story, and the vault still checked clean. A gate is now a condition of the status reached — ToDo,
  In progress and Review all ask for it, from Backlog and out of OnHold alike — while a status that already passed it
  (ToDo or later, Done included) is not asked again, so resuming paused work needs nothing new. The same shape is
  fixed one level down: *its initiative approved* was written as *not Backlog and not Discarded*, so moving an
  initiative to OnHold was enough for its stories to start under one that was never approved. As before, the gates
  bind an agent's change; in the app you move a status anywhere.

- **A vault of more than 5,000 files no longer loses the rest.** The list the Explorer and Docs draw stopped at 5,000
  entries, and it stopped *before* sorting, so what went missing was whatever the vault's walk reached last — a whole
  project's documents, in a vault of 5,700. Those files said *This file is not in the vault any more* when opened,
  *Search in files* answered *Nothing found* for text that is in them, and *Linked from* left them out with no sign
  at all. Now nothing caps what is read: a search and a backlink list go through every file of the vault, one answer
  of the file list carries 20,000 entries (the tail by name, if ever it is more, and both trees say so), and a
  `#/files/<path>` or `#/docs/<path>` the list does not hold is asked of the server on its own — so a file written in
  Obsidian a moment ago opens too, before the tree has caught up.
- **`GET /api/files/entry?path=…`** answers one path: its entry, and a folder's contents one level down.

- **Add item stays clear of the Mac app's window buttons.** In Safari's desktop app (*Add to Dock*), scrolling the
  sidebar slid Add item up under close · minimise · zoom, where a click did not reach it; the band under the buttons
  no longer scrolls. A window opened in full screen also gets that band when it leaves full screen.
- **Installing it with Claude works from a fresh Mac.** The prompt in `docs/install-with-claude.md` now checks the
  system, installs Python if it is missing, clones or updates the code, runs the tests, installs (or updates) the app,
  adds your vault as a Projects vault through the running app, makes its folders and its first project, optionally
  writes the guide for agents, and opens it. It no longer offers the legacy structure nor writes `config.json` by hand.
- **`POST /api/vaults/add`** adds one vault by its name and folder, checked as Settings → Vaults checks it, without
  sending the whole list back; on a new install it takes the place of the bundled sample.
- **A checklist with blank lines between its items keeps each box beside its text.** In a description or a doc,
  `- [ ] one`, a blank line, `- [ ] two` drew each box on a line of its own with its text under it; it now reads as
  a checklist written without the blank lines.
- **A shared or pasted link stays out of the Subject.** In the Inbox's box (and any capture box) a link shared from the
  iPhone or pasted waits under it as a chip, with its × to leave it out, and becomes the item's link; the Subject keeps
  the share's title or starts with the site's name and a dash (*X — *) for the rest to be written after it. Before, the
  address filled the Subject and had to be deleted by hand.
- **The Inbox a page at a time.** 20 captured items a page, with the pager every list has; triaging or discarding an
  item keeps you on the page you were on.
- **Converting from the Inbox opens nothing.** *Convert to* on a row leaves you triaging, with **Open** in the toast to
  go to the new item; from the item's own card it still takes its place. The row's trash has a wider column of its own.
- **Properties have one order, and a board offers what its list does.** A list's columns, a phone's row, a board's card
  and Display all go Status · Priority · Project / Related to · Planned · Due date · Labels · Updated · ID · Type.
  Display's **Show properties** offers the same set on a list and on its board, each keeping its own pick; a card can
  now show Updated, Type and a type's own fields (Size…). On a phone a row says its status by name, beside its
  priority, instead of a dot before the subject.

- **A phone's priority no longer doubles up when tapped.** Opening a row's priority drew a frame and its chevron
  repeated under the word; it now stays as it looks, as does the status.
- **The Inbox opens first.** A Projects vault now opens a stage at a time — the Inbox, then projects, initiatives,
  tasks and the rest — and a page opened with no address shows a welcome: one **Inbox** button and a bar of how far
  the vault has opened (*Inbox ✓ · Projects…*). The Inbox can be used as soon as its stage is in, a capture typed
  meanwhile stays, and a share goes into the Inbox by itself. A link to a view or an item skips the welcome and opens
  once everything is in. The server answers `GET /api/items?types=inbox,project` from the same single walk of the
  vault, and says which walk it was, so a write between stages makes the page ask for everything again. The welcome
  is only for while it loads: once everything is in, a page still on it goes to Today, as it always did.
- **Comments are files of their own** (Projects vaults). Each comment is `Comments/<ref>/<when>.md`, named by the moment
  it was written to the millisecond, with a link to its item that Obsidian follows; the item's file is no longer
  rewritten when you comment, so Obsidian, git and a sync see one new file per comment. Activity reads them when it
  shows them and says who wrote each (*You* or *Agent*); deleting one goes to the trash with Undo; converting, renaming,
  deleting and restoring an item take its comments along. Comments from before stay in the item's file, read only,
  until `tools/migrate_comments.py` moves them (plan, a copy compared, then in place, resumable: docs/migrate-comments.md); the vault's check points them out. Initiatives and Tasks vaults are as
  they were.

- **A vault opens sooner.** The check before a vault's one-off upgrades, at every start, no longer reads the Docs
  folders (they only give warnings): about 4× less on a vault of 2,000 notes, most of the wait on the iPhone.
- **A link with no title is named after its site.** Shared or pasted alone in the Inbox's box (iPhone or desktop), a
  link whose page gave no title gets its site's name as its subject — *X* for x.com, *pepita* for pepita.com — for you
  to write over, and the address in its link; before, the address showed as its title too. With a title, the title.

- **Editing or adding an item looks only at that item.** The items of the vault are read once per walk of its folders
  and kept with it (the list, the links between them, the lookup by id or ref); after a write only the file it changed
  is read again, and the vault's check before a write no longer opens every item to see whether it changed. On a vault
  of 3,000 docs and 1,150 pictures: editing an item went from 68 ms to 20 ms, creating one from 71 ms to 23 ms.

- **Writes on a big vault faster again.** A write reads its items several times (a create: its next id, its parent,
  its links, the item itself); those reads now share one walk of the item folders, kept while none of those folders
  changed, and the walks before and after the write leave the Docs folders and Attachments/ to the page's next poll.
  On a vault of 3,000 docs and 1,150 pictures, creating an item went from 240 ms to 80 ms (about 1 s two changes ago).
- **A lighter poll and a quick vault status.** The page's ask every 4 s walks only the folders where items live; the
  whole folder every 10 s, or on each ask while files are on screen (so a document edited in Obsidian shows within 10 s
  at most). The vault's status no longer reads every document nor lists the files nobody lists, but in Settings →
  Vaults, which shows those warnings. Measured on the same vault: the poll 103 → 9 ms, the status 470 → 13 ms, a read
  of the items 85 → 18 ms — on an iPhone, less work every 4 s while the app is open.

- **Faster on a big vault.** Adding or editing an item no longer reads every document and picture of the vault: a
  write checks only what could stop it (not the Docs folders, which only ever give warnings), reads again only the
  folders where items live, and the page no longer asks for the vault's status (half a second on a vault of thousands
  of files) after each of its own changes. Measured on a vault of 3,000 docs and 1,150 pictures: creating an item went
  from about 1 s to 0.24 s, and the page's reload after it lost another half second.
- **A link shared with no title can be added.** Enter in the Inbox's box with only a link (what X shares) did nothing;
  the item is now kept with no subject and the link as its `url` (`INB-87.md`), and the lists draw the link until it
  gets a subject. A shared page's name, when it has one, is still its subject.

- **A list's row on a phone shows its priority and when it is planned.** Under the title, after the id: the priority
  (when it has one), Planned (else Due, else Date; red when late) and where it belongs, cut with … when it does not
  fit. The title has the first line to itself.
- **An initiative's Kind comes first.** It is the first row of its Properties, a line above the priority, on its card,
  its page and the create form. In the create form the starting text now follows the kind picked (a Simple
  initiative's own text, not the type's), as the fields already did.
- **Capture a link or a picture, and share to the Inbox.** The Inbox's capture box takes a picture or file pasted,
  dropped or picked with its paperclip (a photo on a phone), attached to the item it creates; a link typed in it is
  the item's address, as before. What another app shares opens the Inbox with the box filled in: through the installed
  app's share sheet on Android and ChromeOS, and through a Shortcut on the iPhone and the Mac (README, *Share to Task
  Manager*).
- **Pictures and files in a doc.** A doc's editor has a paperclip to add a picture or file, and takes one pasted or
  dropped on the text: it is copied beside the doc and embedded (`![[Pasted image ….png|300]]`) or linked
  (`[[spec.pdf]]`) where the caret is, as Obsidian does. An embed alone on its line (a picture, a note, a base) no
  longer leaves the next line unformatted when no blank line separates them.
- **Settings uses the whole width.** Each section fills the page beside its column, instead of stopping at a reading
  width.
- **Coming back shows what changed meanwhile.** After the Mac slept, the server no longer trusts what it read
  before sleeping (its clock for "how long ago" stopped while asleep); the page asks what changed as soon as it is
  focused, shown again or restored, and after a minute or more away loads everything again. Two loads of the page no
  longer overlap, so an older answer cannot land over a newer one.
- **Settings has a column of its own.** Its sections are listed on the left, grouped by theme (Workspace,
  Appearance, Claude & agents, The app), instead of a row of tabs; the addresses (`#/settings/<section>`) are the same.
  On a phone, Settings is that list, and each section opens with *‹ Settings* to go back.
- **Discard from the Inbox list.** Each captured row has a trash at its end, shown on hover: it moves the item to the
  trash, with Undo in the toast.
- **Esc in a description saves what is on screen, at once.** It saves the editor's text itself (not only what its
  input events had reported), waits only for the file to be written instead of a full reload of the vault, and never
  closes the card while you are in the editor (an Esc that closed the link menu used to close the card too); in full
  screen with Live, the first Esc leaves the editor, as with Source.
- **More of Obsidian's Markdown.** `![[Note]]`, `![[Note#Heading]]` and `![[Note#^id]]` embed that note (or that
  part) in a box, its name a link; footnotes (`[^1]`, inline `^[…]`) are listed under the text, a click on the mark
  going to its note and back; `%%comments%%` and block ids are not shown; a code block has a Copy button; and a link to
  a note shows it in a card when the mouse rests on it.
- **draw.io diagrams.** A `.drawio` file opens in Docs and the Explorer as its diagram (pages, layers, zoom), drawn by
  draw.io's own viewer, vendored and offline; `![[x.drawio]]` embeds it in a doc or a description. The viewer runs in a
  sandboxed frame with no network.
- **The vault's guide for agents teaches its formats.** AGENTS.md now names each index (`.base`) with what a note needs
  to be in it and the properties it shows, so an agent adds a note to an index by its properties instead of editing a
  list; the words architectures and entities are written in (schemes, harnesses, architectures, entity types and
  levels); and the custom boards with their columns. `tools/vault.py` gets `base` (an index's rows) and `board`
  (read a board, place a card).
- **Obsidian Bases.** A `.base` file opens in Docs and the Explorer as its views — a table, cards or a list, tabs to
  switch them — worked out from the notes' properties as Obsidian does: its filters, formulas, sort, groups, limit and
  summaries. A click on a column sorts it; a click on a note's property edits it in that note. `![[x.base]]` (or
  `![[x.base#View]]`) embeds it in a doc or a description. What Obsidian has and the app does not is named, never
  guessed. `tools/bookmarks_to_base.py` turns a hand-written bookmarks index into one.
- **Write a description as it reads: Live, as in Obsidian.** The editor opens in **Live**: headings big, bold bold, a
  checklist with real boxes (a click ticks it), a link its text. The Markdown shows only on the line you are on, and
  the file is saved byte for byte as before. **Source** (the Markdown, as the *Markdown* mode was), **Both** and
  **View** are still there, and the mode you
  pick last is kept for every editor: a description, a doc in the Explorer or Docs, an agent's file, a default text.
  Typing **/** at the start of a line offers a heading, a list, a checklist, a table, a divider or today's date;
  **[[** links a doc (`[[Its name]]`) or an item (its ref, `STY-482`); **@** a person, as before. A `[[doc]]` and the
  ref of an item of the vault are drawn as links where the text is read (⌘-click opens them in Live).
  `[[Doc#A heading]]` opens the doc at that heading, as in Obsidian, and reads *Doc > A heading*.
- **An item's Docs tab is drawn as the Docs page is.** The docs and folders it links, and the docs that mention it,
  are a tree again: under each project's name its folders and files, in their own order, only the branches that lead
  to them — a linked folder whole and open, the way to one folded with how many it holds. A click on a folder folds it
  where it is; the folds are kept per item. What the item links itself has a link mark and its × to unlink it.
- **A project can be pinned.** Its pin (top right of its page) failed with *not an item id*: a project's id is its key
  (`GADS`), which the pins and the sidebar's order took for no id at all. Any item of the vault is pinned now.
- **On a touch screen a tap on the description edits it.** There is no **Edit** button any more: a tap on the text opens
  the editor where you tapped (a link still opens the link, and scrolling past it never does), and **Done** or a tap
  anywhere outside it saves and closes it — before, a tap on the card's blank space did nothing on the iPhone.
- **Settings → Vaults: Default texts is a tab of its own**, beside General, Item types and Features (it was at the foot
  of Item types). A vault with nothing to set there says why.
- **Modern, Comfortable is the default look.** A browser that never picked a theme shows Modern; one that picked
  Classic keeps it.
- **Settings → Vaults: a click on a row opens the vault.** Anywhere on the line, not only its name or ✎; × still asks
  before taking it out, and selecting a folder's path to copy it does not open anything.
- **A phone's lists are tighter, and a card's status sits in the middle.** A list's row is 60px with a one-line subject
  (it was 90 whatever it held), its subject and ID one block with nothing between them — so a screen shows half as many
  rows again —, and the status pill under an item's or a page's title is as far from the title as from the tabs under
  it (it sat close under the title with three times that air below). A computer is unchanged.
- **Files attached from the iPhone app arrive whole.** An image or file added to an item (or dropped in the Explorer)
  from the iPhone app was saved as an empty, 0-byte file: the app's page handed WebKit the file itself, whose bytes
  never reached the app's server. The page now sends the file's bytes, and the server refuses any upload that does not
  add up to the size the page sent — a toast says so and nothing is saved, instead of an empty file. A computer
  behaved right before and still does.
- **The phone pass, finished.** On a phone screen a drag down from a
  card's head closes it; the Graph has **Centre here** while a tap has lit a node; a comment's Edit and Delete are under
  one **⋯**; an Inbox item's *Convert to* sits under its title with the rest. The drawer's top row is at a page
  title's size. A list's row keeps its height with its subject and ID together, centred; a row of what an item holds
  (an Overview's tasks, notes, meetings) is one line — its name cut with "…" in at least 70% of the width, then a
  task's status dot and its priority's bars and word. Properties and a row's status and priority look as on a computer
  (the name left, the value right, no frame until tapped) instead of a form. The description's Edit, copy and full
  screen sit off the box's edge, alike. A computer is unchanged.
- An **initiative** now reaches **`5. Review`** when its delivery ends, and never `6. Done` by itself: closing is a decision, so Review becomes the list of what is waiting for you. Its `completed_at` follows, and from now on it says when you gave the work for done rather than when its last child closed.
- Its **delivery child depends on its kind**: a story for a `product` or a `system`, and a **task** for a `simple` one, which has no stories by design. The rule still fires only from `2. ToDo`, so the preliminaries of an initiative still in Backlog — its analysis, its plan, its research tasks — move nothing.
- A **project** follows its initiatives into work: `ToDo → InProgress` when one of them starts. Never on a close — a project is a place, and it closes when there is no work left to host, which is your call.
- **`objective` is asked of every initiative** to leave `1. Backlog`, a `simple` one included. It is not delivery machinery: it is how an initiative says when it is over, and that is what tells one from an area.
- **Widening a kind now asks for the readiness the initiative was excused from.** A `simple` already in work that becomes a `product` or a `system` would otherwise be one that delivers without ever having passed what a delivering kind is asked, because its gate fired once, as something else. Refused rather than sent backwards. In practice **the premise is what bites**: it only names `size` or `regime` when one is empty, and an initiative is born with `M` and `standard`. Not the same reason the readiness gate lets a `simple` past those two, which is that its kind **hides** them and never evaluates them at all. Its story is not asked for there, and cannot be: a story only hangs from one that already delivers.
- A support ticket waiting on an initiative (`promoted_to`) now closes when that initiative reaches `Done`, not when its last story does.
- Settings → Documentation shows the commit the app runs next to its version, on the iPhone and on the installed Mac app, so you can tell which engine a device has.
- **Impact** shows its value again on an error or learning note. The field drew empty — no number on the card, no tick in its menu — on every one of them, because its 1-5 domain was declared as text while the notes on disk hold a number.
- The commands in a vault's **guide for agents** now name `.task-manager/vault.py`, the vault's own copy of the CLI, instead of the absolute path of whichever copy of the app last wrote the guide. That path was resealed on every write, so the line flipped between the installed app, a checkout and a worktree on one machine, and a vault synced to the iPhone got a bundle path that exists on no Mac and changes with every reinstall — a guide that could send an agent to a copy it should not write real data with. The file put in the vault holds no path at all: it finds the app when it runs (`$TASK_MANAGER_APP`, the app installed under your home, an iOS bundle, the checkout a vault sits in), hands it your arguments, exit code and output unchanged, and says every place it looked when there is none. A vault from before adopts it on its next refresh, or at once with `vault.py agents --on`.
- A support and a hotfix keep the commit their work started from (Baseline), as a story does; a hotfix also keeps who works it (Executor).

## [1.5.0] — 2026-11-12

**Highlights.** **On a phone** every screen is sized for a finger — 16px text, 44px targets, the card on the whole
screen, boards a column at a time — over either look, and a computer is unchanged. **Settings → Themes**: keep the
**Classic** look or take **Modern** (Basecoat, Radix colours), with presets, densities and a look of your own.
**Canvas** grows into a whiteboard for any item: a draw.io-style shapes panel (General, arrows, BPMN 2.0, Flowchart),
a Canvas tab per item, a Canvas page with every canvas, and export to draw.io. **Agents** gain **Routines** (every
schedule in one page) and archived runs. Menus, dialogs, empty lines and fold heads look and behave the same
everywhere, and a project renames and goes to the trash with its folder.

- **A phone gets its own sizes, over Classic or Modern** (phase 1 of the phone pass). On a screen of 760px or less
  that you touch — a narrow window with a mouse is unchanged, as is every computer — text is 16px, buttons, fields and
  menu rows 44px, and the page stays clear of the notch and the home indicator. Fields are 16px on any touch screen,
  so iOS no longer zooms into them, and the page can be pinched again. A centred menu opens over a real dim (a tap on
  it only closes the menu, where it used to open the row underneath), lists to pick from no longer bring the keyboard
  up on their own, a single tap on a palette or picker row acts on it, and what a computer shows on hover shows from
  the start on a touch screen. `static/css/phone.css` is a new last cascade layer (docs/design.md §2 *The phone
  layer*).

- **The phone's shell** (phase 2 of the phone pass). On a phone screen the sidebar drawer's rows are 44px and a tap on
  any link closes it (the page already shown too), Explorer folders open in place, and a long press on a tree row
  opens its menu. The top bar shows the page's title everywhere, with the pinned items and minimized cards behind one
  pin button that lists them. The view bar's chips, the date picker (a day a 44px square across the menu), ⌘K (with a
  Cancel), dialogs (their foot stays above the keyboard), the create form (the whole screen, names above fields) and
  Settings (tabs, swatches, statuses on one row, row actions) are sized for a finger; Settings → Keyboard is left out
  on a touch screen. A computer is unchanged.

- **Lists, boards and planning on a phone** (phase 3 of the phone pass). On a phone screen a list's rows show their
  subject whole on two lines, with a 44px box to tick and status dot, and the bulk bar has *Select all · N* and its ×
  first; Today, Week and Planning show the whole subject with its priority and date under it; boards are a screen
  wide per column, and each card's ⋯ moves it to another column; Month opens a day's entries on a tap; Labels and
  Contacts are two-line rows; quick adds have an Add button. Goals open as a list on a phone. A computer is unchanged.

- **An item, a page, Docs and the Graph on a phone** (phase 4 of the phone pass). On a phone screen an item's card
  takes the whole screen, its resolve, Promote, Escalate and Convert sit under its title, Properties put names above
  values, and its tabs are a finger's height. The description opens with **Edit** and closes with **Done** (scrolling
  no longer closes it), its toolbar stays on screen; a comment's Return makes a new line; typing is not interrupted
  when something else saves. Docs folds its trees under **Browse docs** while a doc is open, and keeps Done on screen
  while one is edited. In the Graph a first tap on a node lights it and its links, a second opens it. A computer is
  unchanged.

- **A phone leaves out what it has none of.** The server says what its platform has (`/api/config` → `platform`,
  `features`); on a phone (`TM_PLATFORM=ios` or `android`) the page drops the Agents mode, the terminal and Claude
  entries, the Canvas, *Open in*, Show in Finder, Export and Settings → App, and an address of a view it dropped goes
  home. Agent items stay as items. `TM_PLATFORM=ios python3 tools/serve_sample.py` shows that page on a Mac. A computer
  is unchanged.

- **An iCloud note not downloaded yet no longer blocks the vault.** A note added on another device reached the Mac as
  a name with no content yet, and reading it failed (*Resource deadlock avoided*), so the structure check stopped the
  whole vault. The app now asks macOS to download such a file when it reads it; one that still cannot be read (offline)
  says *Not downloaded from iCloud yet…*.

- **A title keeps its size on a touch screen.** An item's or a page's title was drawn at 16px on a touch screen, by
  the rule that keeps fields from being zoomed into; it is 24px again.

- **An Inbox item keeps its "Related to"** (Projects vaults). It is the item's own `file_under:` (a link, as
  Obsidian reads it), shown in its card's Properties and kept by the row's picker; *Convert to* makes it the new
  item's parent when the new type can have one, and lists those types first.

- **Enter in a quick add while a word is being composed** (an accent, a suggestion) only ends the word; it no longer
  creates the item half-typed.

- **Routines: everything scheduled, of every agent, in one place.** A **Routines** row in the Agents sidebar (and a tab beside Home and Inbox) lists every agent's schedules, the next to fire first and the paused ones last, with a search; each keeps Run now, Edit…, Go to its agent, Pause / Resume and Delete.

- **Closed items shown can be hidden again, and every list has its pager.** After *Show closed* under a list, the line reads *4 closed shown · Hide closed* (before, nothing took you back but Display). The pager (*1–18 of 18*, pages, Rows per page) shows under every main list — Tasks, Initiatives…, the Agents Inbox, Labels, Trash, Claude history — even when all rows fit on one page.

- **A ticked row stays where it was, its box ticked** (List). Ticking a row counted it in the bulk bar but sent it to
  the last page, with no box shown ticked, when the window was too narrow for the column the list sorts by (Updated).
  The list now keeps its **Order** whatever columns are shown.

- **Archive a run in the Agents Inbox.** ⋯ → *Archive* on a run that ended takes it out of the Inbox and the Home (it is marked read; Undo in the toast) and keeps it on its agent's page, marked *Archived*; ⋯ → *Unarchive* brings it back, and Display → *Archived runs* shows them all. `POST /api/agents/runs/archive` (`ids`, `archived`), refused for a run that is working or waiting for you.

- **An agent's file reads as a document.** Preview shows its frontmatter first as rows — *Name*, *Description*,
  then the rest in the file's order (*Allowed tools* as chips, *Model*…), then *Path* — and its Markdown as Docs does,
  with real headings and list levels. A command's description is its Instructions' first row, no longer a grey line
  under its title.

- **The Agents Inbox's board folds and keeps its width, as every board.** Its columns shared the page's width, so folding the others left one stretched across the page, and only an empty column could fold. It is now the app's board: 272px columns, a fold button on each head, the strip opens it again, columns still move by their head.

- **A goal's description looks like every other description.** Its Overview drew it as a plain text field; it is now the same box as an initiative's or a task's (Markdown, View / Both, copy and full screen, *See more*), still kept in the goal's `description:`. The *Projects* group under it lost the missing room above it: a goal's groups are spaced as any item's.

- **A Markdown editor in View shows only the preview.** In an editor with the source coloured (an item's description), View left the coloured source drawn over the preview.

- **Phase A of the design-system audit** (`plans/design-system-audit.md`):
  - **The Docs page** shows a doc's properties one per row, quiet, as an item's (it was a framed card of fields), and
    *Linked from items* / *Linked from* as the side panel's rows: an item's id reads `STY-31` (it was a bare `31`).
  - **An empty Canvas** (an item's tab, the Canvas page with nothing open, Docs with nothing open) says so in one line,
    with *Create canvas* / *New canvas* as a secondary button under it, instead of a block of paragraphs.
  - **AI Agents**: *Work on it with Claude* and *Add existing session* are each as wide as their text (they split the
    row in halves, which cut the first one's label on a narrow panel).
  - **Delete is one click** (the item's ⋯): it goes to the trash with *Undo* in the toast; it asked twice. Deleting a
    **comment** or a **work-log entry** now has *Undo* too, which puts back the same one at its place (its time kept).
  - **The tabs' + menu** shows each tab's count as the grey pill, not as a keyboard shortcut.

- **A labels or people field counts what it hides again.** Its *+N* read *+-1* with one label: each chip's × was
  counted as a chip, and it took a chip's height.
- **Menus, popovers and pickers close the same way.** Esc closes the one on top and puts you back on its button, a
  click outside closes it, and opening one closes the one before — the item picker (*Change parent*, *Move to another
  item…*) and *Add existing session* used to leave an open menu behind. A view bar popover with no room under its
  button opens above it instead of covering it.
- **One hover, one ×, one small title.** A hovered row tints the same in every list (search, Work log, a tab's rows,
  a canvas's items); every × that removes or closes something — a pinned item's, a terminal's, a filter's — is the
  same 22px square with the same hover; and the small grey titles over a block (Settings, Statuses, an item's
  properties, an agent's Schedule) share one size, Schedule's now as small as the rest. A tab with nothing to count
  shows no empty badge.
- **Cancel looks the same everywhere, and sits before the button it cancels.** It was outlined in one place, plain in
  another and a ghost in a third, sometimes after *Save* or *Remove*: now it is always a ghost button left of the
  action (dialogs, a comment's or a link's edit, Time, Labels, Trash, Settings). *Show 3 closed* under a project's
  groups is a grey link, as *Show* under Today.

- **Empty and loading lines look the same everywhere.** *No activity yet*, *No runs yet*, *Loading…*, *Reading…* and
  the rest are one grey line of the same size in every panel, tab and page (some were larger, some smaller, one a
  tinted box), and a screen reader announces what is loading.

- **Every dialog opens and closes the same way.** Esc, the ✕ and a click outside close any of them, Tab stays inside,
  and the focus goes back to where you were — before, *Capture to Inbox* had no ✕, no focus trap and left the focus
  nowhere, and *Open in Terminal* let Tab walk out of it. A drag that starts in a field and ends outside no longer
  closes a dialog by mistake.

- **One fold head everywhere** (design-system audit, phase B: `foldHead` in `ui.js`). Every header that folds what is
  under it — Overview's work groups, a list's and the work log's groups, Docs', Canvas' and Agents' sections, the
  Graph panel's sections, the shapes families, Settings' *Versions* — is now the same button: one chevron, the
  accent on hover, a focus ring, a tooltip saying what a click does, the count as a pill. The Graph panel's and the
  shapes panel's heads hover like the rest; a shapes family shows its count as a pill while searching.

- **The view bar never runs past its edge.** A list's bar drops *Order:* / *Group:* and List | Board's names at
  744px (was 640) and Filter's and Display's at 580 (was 560): between 640 and 737px its last buttons ran past the
  bar, as at a 1000px window with the sidebar open. The steps are measured with each menu's longest pick.
- **Deleting a project takes its folder to the trash, and a restore brings it all back.** Before, only the project's note went, its folder stayed behind and the vault went read-only. Now the whole folder goes as one row of the Trash (*with 23 items*), what pointed into it from outside is detached and relinked on restore, and Delete forever takes it all. A ticket deleted before its project was renamed goes back into the project's new folder with its project; one whose project is in the trash waits for it. A restore that would break the vault's structure is refused instead. A vault left read-only by a project deleted before this is put right by restoring that project from the Trash.
- **Renaming a project no longer breaks the vault.** A new title renamed the project's note but not its folder, so the vault stopped matching its structure and went read-only. Now the folder is renamed with it (everything in it goes along), links to the project and `docs` links into its folder follow, its page stays open, and a name that is taken is refused without changing anything.
- **Settings → Themes.** Pick how the app looks in this browser: **Classic** (as it always was) or **Modern** (larger
  text and controls, Radix colours, a look of your own), Light, Dark or System, and for Modern a density
  (Comfortable, Compact) and a **look**: a preset (Modern, Ink, Paper, Ocean, Grape, Forest, Terminal) or each option
  on its own — base colour, accent (18 colours or Mono), the sidebar's background, the canvas (plain, tinted,
  gradient), corners, the text's and the headings' font, translucent menus, the icons' weight — with Shuffle, Reset
  and a preview that changes as you choose. In Modern the primary buttons and what is on or checked take the accent.
  It applies at once, is kept in the browser, and every open tab follows it. Modern is built on
  [Basecoat](https://basecoatui.com) (shadcn's look, in plain CSS) and Radix colours, every pair checked for contrast:
  its buttons, chips, selects, menus, tabs, dialogs, notices, checkboxes, switches and empty states are Basecoat's, its
  date picker shadcn's calendar, its tooltips drawn by the app (never cut by a panel); and every screen takes its look
  — the sidebar marks the page you are on in the accent, tables have 40px rows (32 compact), board cards, Agents' runs,
  the graph's settings, the Canvas and a chat's message box are rounded cards with a soft shadow, an item's status is a
  badge in its colour, today is in the accent in Today and Planning, Settings' on/off choices are switches and Markdown
  reads with lighter headings. Classic looks as it always did.

- **A draw.io-style shapes panel on the canvas.** The canvas's left column has **Shapes · Items**: Shapes is 154
  figures in families that fold — General (basic shapes, sticky notes, lines and arrows), Arrows, **BPMN 2.0** (every
  task marker, events, gateways, data, pools and lanes, flows) and Flowchart — with a search across them and a preview
  on hover. Drag one onto the canvas, or click it to add it in the middle. They are drawn draw.io's way (white fill, a
  1px black line), arrows bind to a figure's outline, and a double-click writes its label.

- **A Canvas tab on an item.** In Projects, a project, initiative, story, task and meeting get a **Canvas** tab, last
  and set apart: its own canvases (kept in `Docs/Canvases/<ref>`), with the open items that hang from it beside the
  whiteboard, ready to drag in as cards. An item's tab bar now shows seven tabs at most; the rest wait in **+**, with
  their counts, and a group shows anyway when it holds something or is open.

- **A Canvas page with every canvas.** **Canvas**, under Docs in the sidebar, lists the vault's canvases by whose they
  are — **Free** ones, Goals', then one section per item — each with a **+** to start one, and opens the one picked
  beside them. Its ⋯ → **Move to an item…** moves a canvas to an item's Canvas tab.

- **Export a canvas to draw.io.** The canvas menu (now in the app's style, without Excalidraw's links) has **Export to
  draw.io…**: a `.drawio` file where each figure of the shapes panel is draw.io's own shape, item cards are rounded
  boxes with their id and status, and arrows are edges bound to what they join, elbows and heads kept. **Canvas
  pattern: Plain · Grid** sits under the background colours; new arrows get draw.io's filled, notched head; a 1px line
  is one crisp pixel at 100%; and **Download .excalidraw** replaces *Save to…*.

- **Edit a task's status and priority from Overview.** On an item's Overview the Tasks rows' status and priority are
  the same selects as a list's: a pick changes the task without opening it.

## [1.4.0] — 2026-11-09

**Highlights.** **Agents**: your Claude Code commands become agents you run, watch and schedule — a home, an Inbox of
every run, a page per agent with its figures, runs in a worktree, schedules that wake the app. **Projects** is the
structure a new vault gets, with short ids and **Goals** (a list, a board and a canvas). Every list has the same view
bar — filters, order, groups, columns, boards and saved views — and the vault has an Obsidian-like **Graph** and
**Docs**. A sample vault that looks like a team's week, and a README that shows it all.

- **A README that shows the app.** New screenshots of every main screen, in light: the agents (from a task, any
  prompt, an item's sessions, the Inbox, an agent's page, the home), boards, lists, planning, goals and their canvas,
  the graph, docs and search.
- **A sample vault that looks like a real week.** `tools/seed_sample_vault.py` now adds goals, a team of six, work in
  every status, priority and size, today's and this week's plan, meetings, richer docs, agents and prompts and a week
  of logged time — every status reached through the same rules a person's moves go through. The first items keep
  their ids (STY-5, INI-1…).
- **The Inbox is a table.** As a type's list: search, **Filter** (status, folder, agent, where it was started, seen,
  worktree), **Order** (or a column's head), **Group** (what it asks of you, status, folder, agent, day, where it was
  started; each group folds), **Display** (hide columns) and pages of 20; the board keeps a column per status, an
  empty one folded, and its columns move (drag a head, or Shift+←/→). The view is kept by this browser, the old status, folder and source filters included.
- **An agent's figures in its side panel.** Its last run, runs, success, usual time and cost — and now its **cost per
  run** — are the right panel's first tab, **Overview**, one per row as an item's properties; the page under its head is
  its tabs alone, their content level with the title. *Where* is as tall as Run, and an empty **Favourites** is not
  shown in the sidebar.
- **The Inbox as a board.** *List · Board* in the Inbox's bar: the board has a column per status — Needs you,
  Working, Done, Failed, Stopped — each with its runs as cards. The Inbox and the Agents Home take the whole width.
- **An agent's page, tidier.** Its figures are one slim row and stay in sight however long its instructions are (they
  could vanish); the description has as much room above as below; the actions read ☆ · Run · folder · Schedule… ·
  Open in. An unfolded skill or subagent shows its name, then its path with Preview · Source · Edit, then what it is
  for, then the file. The Schedule dialog's rows sit in from their titles, with a line only between *When* and *Run*,
  and every field ends on the same edge.
- **One width for every right panel.** An item's card, an initiative's, project's or PRD's page and an agent's page
  show their right panel at the same width: 500px on a wide screen, narrowing alike on a smaller one (it was 500, 420
  and 360).
- **An agent's files read and edit as the Explorer's.** On an agent's page, its Instructions and every skill,
  subagent and file it works with (unfold its row) show with **Preview · Source · Edit**: Edit saves as you type, and a
  file changed on disk meanwhile is never written over — it asks. The page takes the whole width; the title looks as
  an item's does, the description sits under the buttons at full width, and *Open in Cursor* is gone from it.
- **Favourites in the Agents mode.** Star an agent (☆ on its page, or *Add to Favourites* in its ⋯) and it is listed
  under **Favourites**, on top of the sidebar's folders, as initiatives are in the Projects mode. What was pinned is
  there already. The *All agents* tab and the Home's *All agents →* are gone: the sidebar lists them.
- **A tidier Schedule dialog.** Its fields are two groups, *When* and *Run*, one choice a row, as Settings lays them
  out; the notes about permissions and a sleeping Mac are gone from it.
- **A vault gone no longer blocks Settings.** A vault whose folder was moved or deleted outside the app made every save
  of Settings fail with *not a directory* — even adding an agent folder. It now stays in Settings → Vaults with *Folder
  not found* (give its new place, or remove it) and the rest saves; a new vault, a new folder or the default vault
  must still exist.
- **A calmer sidebar and cursor.** The Agents mode always shows Home and Inbox, also before any folder is added (no
  text and no button any more: **+** in its bar adds one), and has no *Add item*, which makes vault items. The cursor
  is the arrow over labels and headings, the I-beam only where you type: it no longer flickers as the mouse crosses
  the words. With no folder yet, the Agents page says what it is for in one line, beside *Add folder*.
- **Choose a folder instead of typing it.** On a Mac, every field that asks for a folder — a vault's in Settings →
  Vaults, *Add a folder* in Settings → Claude and Settings → Agents, and the Agents mode's *Add folder* — has
  **Choose…** beside it: a Finder dialog opens at the folder the field names (or your home folder) and the one you pick
  goes into the field. Typing the path still works.
- **A board's columns move.** On any list shown as a board (Projects, Initiatives, Stories, Tasks…, and the Board
  page), drag a column by its header — or a folded one by its strip — to put it elsewhere, or focus its header and
  press Shift+←/→. The order is kept with the board's view and for each grouping on its own (Status, Priority,
  Project…); **Order** only sorts the cards inside each column, never the columns. New columns come after the ones you
  placed; *Group → Reset column order* goes back to the usual order. Dragging cards works as before.
- **A ticket may be in no project, and change or drop its parent.** An initiative, a story, a spec, a support ticket,
  a hotfix or a PRD can be created with no project and no parent, and, with short ids, its Parent (Relations) changes
  either: ✎ offers the projects and what it may hang from in any project or none (picking an item brings that item's
  project along), × on its item lets go of it and keeps its project, × on its project takes it out of every project —
  each with Undo. A ticket in no project lives in its type's folder at the top of the vault (`Initiatives/`,
  `Stories/`, `Records/Errors/`…, made with the first), with what hangs from it moved along; its id has no project key
  (`INI-001` in a vault with long ids). A plan still always hangs from an item, and a plan, analysis, error or learning
  follows its item's project. Long ids still cannot move (docs/migrate-short-ids.md). No project can be named after
  one of these folders.
- **A run's ending reads truer.** A run whose turn finished is *Done* even if its process then ends with an error code
  (closing it in the dock may end it with one), and a run that never finished a turn is no longer *Done*: *Failed* if
  its process crashed, *Stopped* otherwise (it ended cleanly, or the app lost sight of it). Stop is still *Stopped*.
- **An agent's page, rebuilt, and one place to run it.** Run now opens the agent in the dock with `/<name> ` written
  and nothing sent: you type its arguments, pick the mode and model there and send — the page has no composer of its
  own any more, so a run no longer shows two. It starts with what the agent last ran with; the run is listed when its
  first message goes, and closed unsent it leaves nothing (nor its worktree). The page is a head (where it lives, its
  name and description, Run · Schedule… · Open in ▾ · ⋯), a row of figures for the last 30 days (last run, runs,
  success, usual time, cost) and tabs: **Instructions**, then **Skills**, **Subagents**, **Commands** and **Files** —
  what its prompt names in its folder, and what those name in turn, each tab only when it has some, each row unfolding
  into the file — and **Details**. The Home has no launcher any more: an agent starts from its page, or from ▷ in *Your agents*. Also: an `argument-hint` written
  `[topic]` shows as written, not as `['topic']`.
- **Agents has a Home.** `#/runs` opens on one screen of what needs you and what happened: the runs that need you while
  there are any, what runs now (with Stop), the schedules that fire next (with Run now), your agents — the pinned ones,
  then the most run lately — and the latest results, with the last 7 days in one line. The Inbox moves to
  `#/runs/inbox`; the tabs are Home · Inbox · All agents, and the sidebar has a Home row above the Inbox.
- **Agents, made for watching many at once.** `#/runs` is now an **Inbox**: every run of every agent grouped by what
  it asks of you — Needs you, Running, Unread, Earlier — with a search, filters and *Mark all read*. The sidebar's
  Inbox row, the agents' rows and the Agents mode's button show what needs you, and a run that waits for you or ends
  is told (a toast, or a system notification when the tab is behind). An agent's page has a **composer** like a
  chat's: the command and its arguments in one box, Mode · Model · Effort · Where as pickers, then Schedule…, Open in
  ▾ and Run. A run opens **its detail** in the side panel — status, cost, turns, where it ran, Stop, Open in dock — with
  its **Changes**: the files its folder changed since it started, each with its diff. **New worktree** runs an agent
  in a git worktree of its own, on a new branch, so your folder stays as it is (*Remove worktree* keeps the branch).
  And agents can be **scheduled**: every day, every weekday, on some days or every few hours, run by the app whether
  it is open or not (the installed app is woken for them), each run unread in the Inbox when it ends.
- **Agents: run your Claude Code commands from the app.** A third sidebar mode (⌘⇧E goes round Project, Explorer and
  Agents) lists the commands in the `.claude/commands` of any folder you add — a repository, a system, outside every
  vault — by folder and namespace, with a filter, pinned agents on top and hidden ones out of the way. Each agent has a
  page: what it does and the arguments it expects, the mode, model and effort it starts with, the exact message it
  sends, and its definition (its fields, allowed tools and prompt). **Run** starts it as a chat in the dock, in its own
  folder, where its questions and permissions are answered with a click; **Open in ▾** starts it in Terminal, Claude
  Desktop, Cursor or Antigravity instead. On the right, its **Runs**: every run of it on this computer, live ones with
  a dot, each opened again in the dock or elsewhere from its row. Folders are added from the sidebar or in
  Settings → Agents.

- **The README shows the app as it is now**: new screenshots, light only, all on the Projects sample vault — an
  initiative's page, Planning, a story's card, ⌘K, Goals, every item in one list and Docs. The dark variants are gone.
- **Goals has a Canvas**: a whiteboard (Excalidraw) beside List and Board, with the open goals in a column that folds.
  Drag goals in (or click one); each is a card like a board's — title, ID, status, priority, progress — that keeps up
  with its goal and opens it as a card over the canvas. Around them: shapes with text, arrows that stay bound to what
  they join (elbow by default, straight or curved) and leave or meet a shape only at the middle of a side — its four
  dots show on hover, drag from one to draw an arrow, click an arrow and drag an end to point it elsewhere —, sticky notes, colours, frames, and a Library of flow figures (gateways, events,
  task, decision, lane). Several canvases per page, each a `Docs/Canvases/Goals/<Name>.excalidraw.md` file that
  Obsidian's Excalidraw plugin opens too; saved as you draw, safe against edits made elsewhere. Built to go on other
  pages next (a provider: `docs/design.md` → Canvases). New shapes are filled white, so they drag from anywhere
  inside them, not only by their outline.
- **Board cards show their status** (its dot and name) before the priority, as the lists do; *Display → Show on
  cards → Status* turns it off. A board grouped by status leaves it out (its columns say it).

- **Work log is a list**: the bar of every list — search, **Filter** (Kind, Entry, Item type), the date range as a
  button, **Group** (Day, Week, Item, Kind or None) and **Display** (Suggestions, the columns) — and its groups as a
  list's, each with its entries and time. The kind totals and the summary line under the bar are gone: Group by Kind
  gives the totals. Filter, Group and Display are remembered per vault.
- **Contacts has no count beside its title**: People and Groups carry theirs in their tabs.

- **Fields keep the text's size in a narrow window**: the 16px fields (so iOS does not zoom in) are for phones only; a
  desktop window under 760px wide no longer blows up every input, select and Settings with them.

- **A detail always opens on its first tabs**: Overview and Properties (Activity on a narrow screen, where it used to
  open on Time), whatever was open last time; the tab you pick holds while the card or page stays open. A minimized
  card and Back still come back as they were.
- **Work log, Labels, Contacts and Trash look like the lists**: the title with a grey count beside it and the primary
  button at the right, the same search box, rows with ✎ and × on hover, an empty page a quiet grey line instead of a
  box. Contacts' People · Groups are tab links with their icons; Trash's *Empty trash* is a red ghost button; Work log's
  *Suggestions* is Hide · Show.
- **Settings in rows, its fields in a soft grey frame**: always on (a shade darker on hover), Statuses' too, and its
  text at the lists' size, the notes under a section or a field a little smaller; a row's ×,
  an export's download and Show in Finder show on hover; *Item type status* is **Statuses**, whole in its tab; App's
  server facts are property rows. Export works as before.
- **Show hidden files**: the eye by the Explorer's and Docs' filter lists dotfiles too (`.obsidian/`, `.gitignore`,
  `.DS_Store`), dimmed, and they are edited, renamed, moved and deleted like any file; one switch for both, per vault.
  `.git` and `.task-manager` stay sealed (a lock: never opened or changed), and an item is never moved or renamed under a
  hidden name.
- **Docs, as a place of your own**: **+** on a section offers **New doc** or **New folder**, so a doc can start at the
  top of a project's Docs or of *No project* (docs of no project), the Docs folder made with it when it is missing.
- **Docs' panel resizes** as the sidebar does (drag its right edge, ←/→, double-click resets), up to half the window.
  The sidebar, Docs and the terminal dock now share one grip (`resizer.js`).
- **Open in <App>**: a file the page cannot show (`.xlsx`, `.docx`, `.key`, `.zip`…) offers to open it in the app this
  Mac opens it with, named on the button; also *Open in its app* in the tree's menu. What could run (an executable, a
  file Terminal or Script Editor would open, a `.webloc`/`.fileloc` shortcut) is never handed over, and says why.
- A file created in the Explorer or Docs no longer opens as *not in the vault* when the list was already loading.
- **Goals** (a Projects vault): what to put first, across projects. A goal (`Goals/GOL-15 <Title>.md`) has a
  description, labels, start, due, planned, priority and its reason, the basic statuses (closed by hand), Activity, AI
  Agents and Docs, and notes under it. Projects, initiatives, stories and tasks join one goal at most (`goal:`, their
  place in `goal_order`). The **Goals** view, under Planning, shows each goal as a column (Board) or a section (List)
  with its items in order: drag an item into a goal; drag a goal to move it, taking the priority
  of those it lands among. A goal's page shows its progress and **+ Add items**. Lists of tasks, stories, initiatives
  and projects group and filter by Goal and have a Goal column (off by default); goals are planned like any item.
- The item picker (*+ Add items*, *Related to…*) shows each item's short id (`STY-482`).
- **Priority by name**: every card on every board and every row of Today and Planning shows its priority's bars and
  its name (*P2*), not the bars alone; on a phone a row keeps the bars.
- **Status on Today and Planning**: their rows and cards show the status, left of the priority.
- **Rows in columns**: on Today, Planning and Goals a row's status, priority and date sit in columns of one width,
  so they line up down the list, in that order.
- **A goal's page lists every kind it can hold**: Projects, Initiatives, Stories, Tasks and Notes, in that order, even
  when empty; *+ Add project / initiative / story* picks an open one that is in no goal.
- **Goals board**: *No goal* is gone (from the board and the list); **Add a goal** is the board's last column, as
  *Add another list* on other boards.
- **Relations, each link once**: Parent, Goal and every link field show what they name as one row — its name opens it,
  ✎ picks another, × clears it —, no longer a filled picker over the same item. Both are always there: where one
  cannot act (an initiative is always in a project, a story always hangs from one), it is faint and a click says why. An item's card and page no longer draw
  its graph (the Graph view does).
- **A ticket moves to another project** (a vault with short ids): its Parent's ✎ *Move to another project* moves its
  file to that project's folder, with what hangs from it there (an initiative's stories, plans and analyses).
- **Planning's rows on a narrow page**: where a row belongs and its dates give way before its subject does.
- **Planned is edited in place** on every list, as Status and Priority are (red when late, "Not planned" grey); on a
  phone it still reads as text. The selects of a row stay inside their column: Status no longer covers Priority.
- **A status pill lines up**: its dot, its name and its chevron sit on the same pixel row (by an item's title too).
- **Boards, one column width**: every board's columns (the Board page, a list as a board, Today's, Week's and Month's)
  are as wide as `--board-col-w` (272px), set in one place in app.css; a column's count sits right by its name.
- **Cards without ID and labels**: a board's card shows priority, planned and where it hangs; ID, labels and the rest
  come back with *Display → Show on cards*.
- **No Add task on Board, Today and Planning**: they add from their columns and quick adds.
- An inbox item's **Convert to** and an activity's **Mark resolved** move to the left of the Claude button.
- **Projects' list**: the key as the ID column, first, then Status and Priority (editable), Planned, Start, Due, Labels,
  Kind, Execution and Updated; closed projects hide as on other lists; group by status, priority or planned.
- **The Graph, as Obsidian's** (design.md §3 Graph): grey nodes, faint lines and names that come in as you zoom; a hover
  lights a node and its links in violet and dims the rest. The canvas fills the page under its title, and its settings
  float over the top right in four folding sections: **Filters** (a search with `type:`, `status:`, `path:`, `project:`
  and `-not`; Closed, Orphans, a project, the types as pills, the kinds of link), **Groups** (colour by type, or your own
  searches with a colour each), **Display** (arrows, text fade threshold, node size, link thickness, Animate) and
  **Forces** (center, repel, link, distance). All of it is kept per vault; an item's own small graph keeps its colours.
- **Save as view**: by the filter chips and at the foot of Display, a list's or a board's filters, grouping, order and
  display are kept under a name and listed in the sidebar's **Views** (under Favourites); opening one draws its page as
  it was saved, it is lit while the page still shows it, and × removes it with Undo. Per vault, in this browser.
- **Display → Show on cards** on a board: Priority, ID, Planned, Due, Labels, the parent, Project and the outside
  ticket, each on or off (Due, Project and the ticket start off).
- **Project in the bulk bar**, where every ticked item can change it (not a ticket): one Undo, and what an item hangs
  from is let go when it lives in another project.
- **Filter chips** as the mockup draws them: an outlined pill, "Project is" grey and the values dark; Display's pills
  are dark while on.
- **Planning on the lists' line**: one head for Week, Next week and Month — *Planning*, **Day | Week | Month**,
  `‹ This week ›` and the range — in place of the section tabs, and the view bar on Today, Week and Month (no search on
  Today; Show closed None / All; each page's own layouts). Sections and quiet rows instead of boxes:
  - **Today**: Schedule (the day's meetings), Carried over (*Move all to today*), Today with a quick add, and *2 done
    today · Show*; its board of your own columns takes the lists' board look, with Meetings first.
  - **Week**: an agenda — empty days in a row share one line, today underlined, meetings on their day, *Next week*
    at the foot; the Board folds past and empty days into strips and opens on today; the Free board stays.
  - **Month**: a new **Calendar** (the default) — six weeks of days with their meetings, plans and due items, *+N
    more*, drag to plan — beside the horizon Board.
- **Inbox** names its rows *Captured N* as a Planning section. **Work log, Labels, Contacts and Trash** put their search
  in the view bar's muted box, in a bar under the title (Work log's range and Suggestions, Trash's Empty trash there
  too); the Explorer's and Docs' filters are the same box. **Settings** names its sections in small grey capitals.
- Planning, Inbox and the More pages on a phone: the title and Add in the top bar, the bar sliding sideways, Month's
  calendar as dots.

- **One view bar on every list and board** (design.md §3 Lists): search, **Filter** (a field, then its values with
  their counts, *is* or *is not*; what is applied shows as chips under the bar), **Order**, **Group** (also by Label,
  with Order in groups and Show empty groups) and **Display** (show closed, columns, reset), and **List | Board**. It
  replaces the filter drawer, the Open / Closed / All segments and the Board and List's own filter bar
  (`filterbar.js` is gone); a view saved before opens with the same filters.
- **Quiet rows**: 40px, a line between, the id grey and mono, status a dot and its name, where an item belongs as grey
  text; shared columns keep one width and order in every list, and a narrow window drops columns instead of scrolling.
  A row's box shows on hover; the bulk bar floats at the bottom: Status · Priority · Plan · Labels · trash.
- **Any list is a board** (List | Board), and the Board page shows one type at a time. Dragging a card sets what the
  board groups by; closed or empty columns fold into a strip; **Order → Manual** (the default) keeps a card where you
  drop it. Every type now carries `order` (traits.py `base`), not only a task.
- **Sections** (Brief, Meetings, Issues, Records) show their tabs under the section's title, each tab with the same bar.
- **Tomorrow is gone**: Planning has Week · Next week · Month, and planning offers Today, This week, Next week and This
  month; a meeting's Date filter the same. An old `#/tomorrow` link opens Week; `@tomorrow` no longer plans.
- **Lists on a phone**: two-line rows, the list's title and **+** in the top bar, the view bar as sliding chips.
- **The sidebar**: even gaps between its blocks, the Explorer / Project switch at its foot beside the theme switch; a
  list's and a board card's boxes are 14px, as the Filter menu's.
- **Plans and analyses have ids**, as every other type of a Projects vault: `PLN-482`, `ANL-483`, from the vault's one
  counter, the file named by it (`PLN-482 <Title>.md`) and their lists starting with an ID column. A plan is named by its
  own title now, not after its item, and both can relate to other items. One from before keeps its name and works as
  it did, without an id; `tools/migrate_short_ids.py` numbers them with the rest when it moves a vault to short ids.

- **A guide for agents in the vault**: Settings → Vaults → *Guide for agents* (or `tools/vault.py agents --on`) keeps an
  `AGENTS.md` at the vault's top, written from its types and projects, that tells Claude Code, Codex or Cursor opened in
  the folder how to read and write it with `tools/vault.py`; a `CLAUDE.md` points to it when the vault has none. Written
  again when what it says changes; your own text around it is kept. `AGENTS.md` and `CLAUDE.md` at a vault's top are no
  longer warned about.

- **The vault from the shell**: `tools/vault.py` reads and writes a vault with the app closed — `overview`, `find`,
  `show` (every link read from the item), `graph`, `context`, `types`, `check`; `new`, `set`, `move`, `link`, `unlink`,
  `comment` — through the app's own Store, so agents (Claude Code in a vault's folder, scripts) follow the same rules and
  gates as the app. Markdown out, `--json` for scripts; refs in, ids on disk.
- **One writer at a time, across programs**: every write takes the vault's lock (`.task-manager/.lock`) besides the
  app's own, so the app, `tools/vault.py` and a sync writing at once never hand out the same id.

- **Graph**: a view (`#/graph`) of the whole vault as Obsidian draws it — every item and doc a node, every link an edge:
  parent, project, link fields, relations (Blocked by, Precedes…) and the [[links]] in the text. The legend filters
  by type; the toolbar by project, kind of link, closed items and orphans; hover lights up what a node is tied to,
  click opens it, double-click centres the graph on it (`#/graph/STY-482`). Each item's Relations ends with its own
  small graph. `GET /api/graph` answers the vault's graph (tm/graph.py), for the page and for tools.

- **docs/design.md**: the app's design guide — principles, tokens, the patterns and the helpers that draw them, do and
  don't, and how to check a UI change. CLAUDE.md points every UI change to it.
- **The rest of the app in the new style.** **Settings** keeps a reading width, one section under another, each
  setting a row (its name on the left, its control and what it does on the right), with *Save* always in view; in
  Item type status a colour is a dot and a status's name and group show their frame on hover; Vaults are rows, not
  boxes. **Relations** reads like Properties: each group a row with its name on the left, related items as plain rows,
  and *+ Add relation* last. **Inbox** items are rows whose *Related to…* and *Convert to* show their frame on hover.
  The Time tab's records lose their box, an empty tab of children is one line, and an empty page says so on a soft
  tint instead of a dashed box. A card's foot reads *Created Oct 20, 09:54* instead of the raw timestamp.
- Fixed: the Explorer's rows had a broken line under the name column; a stray speck by the select-all box and the
  Planned cells of a list is gone.

- **The create form looks like the card it makes**: the status beside the subject and the properties one per row in the
  side column, the optional ones (priority reason, the ticket, local path…) folded into *+ Add property*. A ticket's
  Delivery, a project's Settings and Area and objective read as rows too, quiet on a card (an empty field says
  *Empty*). The Labels page no longer shows a stray "null".
- **Bulk actions on a type's list**: tick rows (or all), then set their status, priority or plan, or archive them, with
  one Undo.
- **One key on an item**: `x` close or reopen, `t` today, `w` this week, `s` status, `p` priority — on the open card,
  or the card or row focused or under the pointer.
- **Today says how the day goes** under its date: done of planned, time logged, the next meeting.

- **A card and a page read like a page, not a form.** The status is a pill beside the title; the properties — priority,
  planned, due, labels, the type's own fields, the ticket, the local path and the watchers — sit at the top of the side
  column, one per row and without frames until you hover or edit them. The empty ones fold into **+ Add property**.
  The side tabs are **Time** (log work), Activity, AI, Relations and Docs. On an initiative's page its tasks come up
  right under the description. On a narrow screen the properties come right under the title.

- **Quieter colour.** A status is a dot of its colour and its name, which now reads as words (*In progress*, *To do*,
  *On hold*; the files keep `InProgress`…); a priority is signal bars, with only Urgent (P0) still filled red. Board
  lists keep the dot and drop the coloured header; in tables, status, priority and plan show their frame on hover.
- **Carried over reads the same everywhere**: Today, Week and Month show how late a card is (*Yesterday*, *18 d late*,
  *2 wk late*) and one arrow that plans it for now.
- **Week** folds an empty day to one line with its quick add. **Month** fits its six columns in a desktop window.
  **Today** adds from each column on the board (the line on top is List's), puts an empty Meetings column last, and
  opens in List on a phone.
- **Log work** has **+15m · +30m · +1h · +2h**, which log at once; typing a time of nothing is refused there. The
  sample vaults' work logs have real times.
- **Board and All items** filter like the lists: type and search on show, the rest behind the filter button with a
  badge.
- **The sidebar** folds into Plan, Items and More (More folded at first), counts only what is there (Today keeps its
  0), and fits *Task Manager* on one line. *Drop a card here to pin it* shows only while dragging a card.
- **On a phone** the card's head is one row (Pin and Minimize in ⋯), a long subject wraps on every card and page, and
  a type's list shows each row as a small card.

- **Tasks vaults have projects**, a simple version of a Projects vault's: `PRJ-0001` in `projects/` (an optional
  folder), with a key of 2–4 capitals fixed once made, Planned → Active → OnHold → Done, a priority, a due date and the
  folder Claude starts in. Initiatives, tasks, notes, meetings, agents and activities are in one by its key, next to
  their parent: a task can be in a project without an initiative and change project freely. A project has its own page
  with its initiatives, tasks, notes and meetings, and the lists get a Project column and *Group by project*.
- **Three vault structures, with plainer names.** *Folder per type* is now **Initiatives** and *Ticketing* is now
  **Projects** (`config.json` keeps their ids, `folders` and `ticketing`, so nothing to change). New: **Tasks** (`tasks`),
  Initiatives without user stories — a task hangs straight from an initiative — with the same files, ids and folders
  less `stories/`.
- **Projects vaults have Prompts and Transcriptions**, at the top of the vault like the agents (`PRM-001` in `Prompts/`,
  `TRN-001` in `Transcriptions/`, a transcription hanging from its meeting). Both folders are optional: a vault from
  before still matches, and each folder is made with its first item.
- **The dock is a chat.** A Claude session in the dock opens as a conversation: Claude's text as Markdown, each tool
  call on one line that opens to its command, output or diff, and **permission requests as cards** (Allow, Allow for
  this session, Deny) instead of typing in a terminal. The composer carries the permission mode, the model, the plan's
  progress, the context and cost, and Stop. **Chat | Terminal** shows the same session either way, handing it over;
  a resumed chat starts with what was said before.
- The chat's composer is one box that grows up to a third of the dock. **`/`** offers the session's commands and
  **`@`** the files of its folder (not people, as elsewhere), picked with the arrows and Enter; mode and model are
  the app's own menus.
- The chat's model menu names each model with its version (*Opus 5.5*, *Sonnet 5.5*, *Haiku 4.5*…), from the list
  Claude itself gives; an **effort** menu sits next to it. **`#`** or the paperclip **attaches vault items** to a
  message: Claude gets each one's facts and description, and the message shows them as chips.
- The dock lists its sessions down its left side, each with a dot for what it is doing (needs you, working, your
  turn, ended, ended with an error).
- In the chat, **Claude's questions** show their options to click (or your own answer), and **its plan** shows as a
  document to approve — accepting edits or not — or to send back with what to change. A **subagent** stays folded
  under its call instead of filling the thread.
- The chat takes **images**: paste them, drop them on the box or use its image button. Replies and messages have a
  **copy** button, **↑** brings back your last message, thinking is folded, a compaction is noted, and the context shows
  as a **percentage** of the model's window.
- A chat that **needs you or finishes** while you look elsewhere says so: a toast, the tab's title and, from another
  browser tab, a notification.
- An item's card can be **expanded** to the whole content area, beside the sidebar and under the top bar, and back;
  the next card opens as the last one was left.
- The dock is **one layer for every session**, wherever it was opened, above the pages and above an open card, which
  makes room for it.
- A session is **about an item or none**, and the chip in the dock's head changes which (or **→** in a history): its
  record moves to that item's AI tab or to the general History, and the session takes the item's name.

- **Next week** and **Month** join the sidebar after Week. Next week is the Week view fixed on next week. Month is a
  board of this month by horizon: Today · Tomorrow · This week · Next week · Later this month, and what was carried
  over; drag a card onto a column to plan it there.
- **This month** in *Planned*, in the lists' plan filter and as `@month` in quick add: for what has no week yet
  (`plan_month`).
- Week and Next week have a third layout, **Free board**: the week's cards on columns of your own, like Today's, one
  set shared by both views so a card keeps its column from one week to the next.
- **Prioritization is gone**: Month and the Free board take its place. Its columns (`prioritization.md`) and the
  `prio_list` / `prio_order` keys it left in files are no longer read.
- An empty column on Today, Week or Month has room to drop a card on.
- **Fix:** in the chat, **the effort no longer changes on its own with the model** (Claude gives each model its own
  default: the session's goes on, or the nearest below when the model lacks it), and a change of model or effort is
  **kept on the session's record**, so its history shows what it runs. A line in the thread says each change once
  Claude has taken it, one Claude refuses is undone with the reason, and each answer says which model gave it.
  Tables in a reply keep ids whole and scroll on their own.
- The dock and its chat are **light or dark as the app is**; only a session shown as a terminal keeps Claude Code's
  theme. Its head shows the **item as its title** (a chip that reads as a button, which changes it), the session's
  name only when it is about no item, and the folder in the tooltip. Scrolled up in a chat, **New messages ↓** takes
  you down to what came in, and says **Claude needs you** when it is waiting for an answer.
- The dock's **+ starts a session at once**: empty, in the view last picked, about the item open in the card (which
  goes along as a chip with the first message) and with Settings' model and effort. The first message names it in
  its history. The full dialog (a folder, a saved prompt, Terminal.app, an editor) stays on the top bar and the card.
- **One model list** everywhere — the chat, the dialog, Settings' default: Claude's own, the current models first and
  the **older versions** it still offers under their own heading.
- On a phone (or any narrow dock) the sessions are a **menu in the head**, with a dot that turns amber when one needs
  you, and the chat's model and effort read in a few letters (*S 5.5 · Low*).
- **Comments can be edited**: ✎ on a comment opens it in place (Enter or Save, Esc or Cancel), and an edited one says
  so beside its time. **Fix:** a comment being written no longer vanishes when the card refreshes — after a click
  elsewhere saves a field, say — or closes; it stays until you add it.
- The description editor has **text colour** and **highlight**, each with a palette and the system's colour picker
  (written as inline HTML that Obsidian also shows). A click on the description opens the editor **on the word you
  clicked**, instead of at the top.

## [1.3.0] — 2026-10-21

- **The side panel folds from inside it.** Its button sits at the right end of its tabs, and a folded panel is a
  narrow strip with that button to open it again — on a card, in the create form and on a page. Tabs that do not fit
  scroll sideways instead of being cut off.
- **Attachments**: the drop zone comes first, then the title with its count, which folds the list of files
  (*No attachments yet* when there are none). Folded or not is remembered.
- **Ticketing: you move a status anywhere in the app.** The allowed moves and their gates bind a script or an agent,
  which says so when it writes (`"by": "agent"`); the status log records who made each change.
- The description no longer jumps when it saves while you type: the line you are on stays where it is, in full
  screen too.

## [1.2.0] — 2026-10-20

- **Contacts** replaces People: a **People** tab and a **Groups** tab (an email list, a Slack channel or another
  channel, with its address and members). People and groups have notes and *When to use*, which Claude reads when a
  prompt mentions them; a group can be @mentioned like a person.
- **Watchers** on initiatives, stories and tasks: the people and groups to tell when the item's status changes. A
  prompt for Claude lists them with how to reach each one.
- Lists, the Board and All items filter by **several labels**: any of them (OR) or all of them (AND).
- On **Today** and the **Week** a card stays where you drop it. Today and that day of the Week share the order; the
  Board keeps its own.
- The **browser tab** names the screen you are on, or the item open on it.
- **Ticketing — stories.** An initiative is the objective, and its **stories** deliver it (`KEY-STY-NNN`, one branch
  and one pull request each). The initiative goes In progress with its first story and Done with the last; a story
  is ready with its initiative approved, a written acceptance scenario and its spec impact. Stories replace the
  initiative's `kind: umbrella / slice`. A PRD names its initiative in `initiative:` (an older `umbrella:` is still
  read).
- **Ticketing — specs.** A **spec** says what one part of the system does today (`KEY-SPEC-NNN`, with its own section
  in the sidebar): requirements with scenarios, draft · active · retired, active only when its text is valid.
- The **Delivery** tab shows its fields in titled groups, one per row, and a card's type chip shows the type's name.

## [1.1.0] — 2026-10-20

- The description editor and the create form colour Markdown as you type, as Docs already did: headings, bold and
  italic, links, quotes and `code`. The marks stay visible; **View** shows it rendered.
- A fenced block that names its language (```` ```python ````, ```` ```js ````, ```` ```sh ````…) is coloured in that
  language, in the editor and in Docs.
- Full screen scrolls the coloured editor as a whole, the colours following below the fold.

## [1.0.0] — 2026-10-20

The first public release.

- Markdown vaults in two structures: **folder per type** and **Ticketing** (projects as folders), with a sample of each.
- Inbox capture with tokens, Today / Tomorrow / Week planning, a Board, lists per type and pages for initiatives and
  projects, with what hangs from them in tabs.
- Favourites in the sidebar, labels and people, comments with mentions, relations, pins and minimized cards.
- Work log per item and per day; Docs and an Explorer over the vault's files; ⌘K search.
- Claude Code on any item, in the embedded terminal or in Terminal, Claude Desktop, Cursor or Antigravity.
- A Mac app mode (`tools/install_app.py`), exports of the system and of a vault, a trash and atomic writes.
- Settings → Documentation, and a prompt that has Claude Code install the app.
