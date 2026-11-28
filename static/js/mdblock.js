// A markdown text block (the item's description, an activity's resolution, the create form's description): rendered
// in a bordered box that opens the editor on a click, and back to the text once left. Out of panel.js so the create form
// (create.js, which panel.js imports) draws its description the same way.
import { sourceOffset } from './clickmap.js';
import { toggleTask } from './mdextras.js';
import { drawRendered } from './mdview.js';
import { lfOffset } from './livemd.js';
import { mdEditor } from './mdeditor.js';
import { isPhone, isTouch } from './phone.js';
import { pref, setPref } from './prefs.js';
import { paintSaveDot, saveDot } from './savestate.js';
import { seeMoreShown } from './seemore.js';
import { toast } from './state.js';
import { foldHead, h, icon, renderMarkdown } from './ui.js';
import { docsReady, linkPaths, linkRefs, linkVault } from './vaultlinks.js';

// Height at which a rendered description gets clipped behind "See more" (keep in sync with .md-wrap.clamped).
const CLAMP_PX = 240;

/** The text node and offset under a point (each browser has its own call), or null. */
function caretAtPoint(x, y) {
  if (document.caretPositionFromPoint) {
    const p = document.caretPositionFromPoint(x, y);
    return p ? { node: p.offsetNode, offset: p.offset } : null;
  }
  const r = document.caretRangeFromPoint?.(x, y);
  return r ? { node: r.startContainer, offset: r.startOffset } : null;
}

/** A click on rendered Markdown → { offset in its source, y of the click }, or null when it cannot be placed. */
function clickInSource(rendered, source, e) {
  const at = caretAtPoint(e.clientX, e.clientY);
  if (!at || at.node.nodeType !== Node.TEXT_NODE || !rendered.contains(at.node)) return null;
  const before = document.createRange();
  before.setStart(rendered, 0);
  before.setEnd(at.node, at.offset);
  const ratio = before.toString().length / Math.max(1, rendered.textContent.length);
  const offset = sourceOffset(source, at.node.textContent, at.offset, ratio);
  return offset < 0 ? null : { offset, y: e.clientY };
}

/** The nearest element around `el` that scrolls vertically. */
function scrollerOf(el) {
  for (let p = el.parentElement; p; p = p.parentElement) {
    if (p.scrollHeight > p.clientHeight && /(auto|scroll)/.test(getComputedStyle(p).overflowY)) return p;
  }
  return null;
}

/**
 * A markdown text block: rendered in a bordered box that opens the editor on click (with
 * Markdown / Both / View and Done — or a click outside it), long text clipped behind "See more". What you type saves
 * itself AUTOSAVE_MS after you stop (and on blur); the title row's dot says whether it is saved. The
 * item's description and an activity's resolution are two instances of it.
 *   configure({ label, emptyText, placeholder, title })  what to call it, set per item (title: the item's, for full screen)
 *   write(text) → Promise<string>                 saves a draft, returns the saved text
 *   heading() → nodes                             the title row's content (default: icon + label)
 *   fold: key                                     its title folds the block (the item's description), open or folded
 *                                                 kept under `<key>.open` for every item (its head: ui.js foldHead)
 */
const AUTOSAVE_MS = 800;
const TAP_PX = 10; // a touch that moved less than this is a tap, not a scroll
const RETRY_MS = [2000, 5000, 10000, 30000]; // a save that failed for any reason but a conflict (server down…) tries again, then every 30s

export function mdBlock({ fk, minHeight, write, fetchTheirs = null, heading = null, cls = '', fold = null }) {
  let saved = '';
  let autosave = null; // the pending save of what is being typed
  let retries = 0; // failed saves in a row (not conflicts): how long until the next try
  let changed = false; // the file changed on disk while a draft was open: the user picks which text wins
  let inflight = null; // the save in progress: a second flush waits for it instead of sending the same text again
  let draft = null; // unsaved text, or null when clean
  let editing = false;
  let mde = null; // the editor, while editing
  let linkedDocs = false; // the vault's docs asked for, to draw its [[links]]
  let expanded = false; // long text shown in full ("See less") instead of clipped ("See more")
  // While editing, a press anywhere outside the block finishes, as Done does. On a touch screen a tap, not a press: a
  // finger that scrolls the card presses outside the block too, so only a pointer let go where it went down (within
  // TAP_PX, and not cancelled by a scroll) counts. Pointer events, not `click`: WebKit on iOS fires no click for a tap
  // on what is not clickable (a card's blank space), so a click listener never heard most taps outside.
  let outside = null; // [[type, listener]…] on the document, capture phase
  const stopOutside = () => { if (outside) for (const [type, fn] of outside) document.removeEventListener(type, fn, true); outside = null; };
  const watchOutside = (finish) => {
    stopOutside();
    let start = null;
    outside = !isTouch() ? [['pointerdown', finish]] : [
      ['pointerdown', (e) => { start = { x: e.clientX, y: e.clientY }; }],
      ['pointercancel', () => { start = null; }],
      ['pointerup', (e) => {
        const from = start;
        start = null;
        if (from && Math.hypot(e.clientX - from.x, e.clientY - from.y) < TAP_PX) finish(e);
      }],
    ];
    for (const [type, fn] of outside) document.addEventListener(type, fn, true);
  };
  let cfg = { label: 'Description', emptyText: 'Add a more detailed description…', placeholder: '', title: '' };
  const el = h('div', { class: `body-wrap ${cls}` }); // kept across re-renders so the textarea never loses focus
  // Full screen: the block covers the card (on a page, the window) until Close or Esc. Only a class on `el`,
  // never a re-render, so an open editor keeps its text, caret and focus. The first Esc still leaves the
  // editor (mdeditor.js onEscape: Done); the next one, caught here before the card's own Esc, leaves full screen.
  const escFull = (e) => {
    if (!el.isConnected) { document.removeEventListener('keydown', escFull, true); return; }
    if (e.key !== 'Escape' || e.target.closest?.('textarea, .mde')) return; // the editor's Esc (Source or Live) is Done first
    e.preventDefault(); e.stopPropagation();
    setFull(false);
  };
  const setFull = (on, focus = true) => {
    el.classList.toggle('full', on);
    if (on) document.addEventListener('keydown', escFull, true);
    else document.removeEventListener('keydown', escFull, true);
    if (focus) (el.querySelector('textarea') || el.querySelector(on ? '.body-full-close' : '.full-btn'))?.focus({ preventScroll: true });
  };

  // Close: on a phone, where the text is only edited in full screen, it is Done as well — saved, back to reading.
  const leaveFull = () => {
    if (!(editing && isPhone())) { setFull(false); return; }
    blk.flush().then((ok) => { if (ok) { editing = false; setFull(false, false); blk.render(); } });
  };

  const setStatus = (state, why) => paintSaveDot(el.querySelector('.save-dot'), state, why); // savestate.js: a dot, its words in its title
  const blk = {
    el,
    configure(next) { cfg = { ...cfg, ...next }; },
    reset(text = '') { stopOutside(); clearTimeout(autosave); retries = 0; saved = text || ''; draft = null; editing = false; expanded = false; changed = false; setFull(false, false); el.replaceChildren(); },
    /** The file changed on disk under an open draft: show the choice instead of silently overwriting. */
    markChanged() { if (!changed) { changed = true; blk.render(); } },
    isChanged: () => changed,
    clearDraft() { clearTimeout(autosave); draft = null; },
    hasUnsaved: () => draft !== null && draft !== saved,
    isEditing: () => editing,
    ready: () => el.childNodes.length > 0,
    async flush() {
      // A blur and a click can both ask to save the same text. Only one goes out: the other waits for it and then
      // looks again, because the file's version has moved on and a second send would conflict with the first.
      clearTimeout(autosave);
      // What is on screen is what is saved: the editor's text, not only what its input events reported (an accent
      // still being composed, a keystroke the editor had not passed on yet when Esc or a click came).
      // Line breaks aside: a textarea reads a CRLF file as LF, and opening one must not rewrite it.
      if (editing && mde) {
        const now = mde.get();
        const lf = (t) => String(t).replace(/\r\n?/g, '\n');
        if (typeof now === 'string' && lf(now) !== lf(draft ?? saved)) draft = now;
      }
      if (inflight) { await inflight; return blk.flush(); }
      if (!blk.hasUnsaved()) { draft = null; return true; }
      const sending = draft;
      setStatus('saving');
      inflight = (async () => {
        try {
          saved = await write(sending);
          if (draft === sending) draft = null; // typed more meanwhile: that stays a draft
          changed = false;
          retries = 0;
          setStatus(blk.hasUnsaved() ? 'unsaved' : 'saved');
          return true;
        } catch (e) {
          if (e.status === 409) { setStatus('unsaved', 'it changed on disk'); blk.markChanged(); return false; }
          // Not saved and nothing to choose: keep the draft and try again on our own, without waiting for a keystroke.
          const wait = RETRY_MS[Math.min(retries++, RETRY_MS.length - 1)];
          setStatus('failed', `retrying in ${wait / 1000}s`);
          clearTimeout(autosave);
          autosave = setTimeout(() => { if (blk.hasUnsaved() && el.isConnected) blk.flush(); }, wait);
          return false;
        } finally { inflight = null; }
      })();
      return inflight;
    },
    render() {
      const text = draft ?? saved;
      const touch = isTouch();
      stopOutside();
      // `at` ({ offset, y }): opened by a click on the text — the caret goes where it was, and that line stays under
      // the pointer. Without it (an empty block) the editor opens at the top.
      const startEdit = (at = null) => {
        editing = true;
        // On a phone the text is only edited in full screen: the tap that opens the editor opens that too.
        if (isPhone()) setFull(true, false);
        blk.render();
        if (!mde) return;
        // The click's offset is in the text as saved; the editor counts a CRLF line break as one character.
        const pos = at ? lfOffset(text, at.offset) : 0; // the value was set after creation: without this the caret sits at the end
        mde.select(pos, pos, { scroll: false });
        if (!at) { el.scrollIntoView({ block: 'nearest' }); return; }
        requestAnimationFrame(() => { // once the editor has its height
          const line = mde.rectAt(pos);
          const box = line ? scrollerOf(mde.el) : null;
          if (box) box.scrollTop += line.top - at.y;
          else el.scrollIntoView({ block: 'nearest' });
        });
      };
      // "Reload" takes what is on disk and drops the draft; "Keep mine" saves the draft over it.
      const notice = changed ? h('div', { class: 'body-conflict', role: 'alert' },
        h('span', {}, `This ${cfg.label.toLowerCase()} changed on disk while you were editing it.`),
        h('button', { class: 'btn small', onmousedown: (e) => e.preventDefault(), onclick: async () => {
          const theirs = fetchTheirs ? await fetchTheirs() : null;
          if (theirs === null) return;
          saved = theirs; draft = null; changed = false; editing = false; blk.render();
        } }, 'Reload (drop mine)'),
        h('button', { class: 'btn small primary', onmousedown: (e) => e.preventDefault(), onclick: async () => {
          try { saved = await write(draft ?? saved, true); draft = null; changed = false; editing = false; blk.render(); } catch { /* toasted */ }
        } }, 'Keep mine')) : null;
      // Folded (`fold`), only this row shows; its title is the ▸/▾ that opens it (leaving the editor first, saving).
      // In a tab of its own (a project's page: cfg.tabbed) it never folds, and the tab names it.
      const foldKey = cfg.tabbed ? null : fold;
      el.classList.toggle('in-tab', !!cfg.tabbed); // its copy and full-screen buttons over the box's corner (app.css)
      const open = !foldKey || pref(`${foldKey}.open`, true) !== false;
      const title = cfg.tabbed ? [] : heading ? heading() : [icon('text', 15), cfg.label];
      // The save state, a dot (savestate.js): in the title row, or — while editing a block whose copy and full-screen
      // buttons sit over its corner (a tab's) — at the end of the editor's toolbar. Not on a phone, whose toolbar scrolls
      // sideways: there the title row is a row of its own above it.
      const inBar = editing && !!cfg.tabbed && !isPhone();
      const status = saveDot(blk.hasUnsaved() ? 'unsaved' : '');
      const toggle = h('div', { class: 'body-tabs' },
        h('h4', {}, ...(foldKey ? [foldHead({
          open, class: 'body-fold', what: `the ${cfg.label.toLowerCase()}`,
          title: title.map((n) => (typeof n === 'string' ? h('span', { class: 'fold-title' }, n) : n)),
          onToggle: async (next) => {
            if (editing && !(await blk.flush())) return; // a save that needs a choice keeps it open
            editing = false;
            setPref(`${foldKey}.open`, next);
            blk.render();
          },
        })] : title)),
        inBar ? null : status,
        text.trim() ? h('button', {
          class: 'btn icon', title: `Copy the ${cfg.label.toLowerCase()} (Markdown)`,
          onmousedown: (e) => e.preventDefault(), // while editing: no blur, no save
          onclick: async () => {
            const now = (editing ? mde?.get() : null) ?? draft ?? saved; // what is on screen, typed or not
            try { await navigator.clipboard.writeText(now); toast(`${cfg.label} copied`); } catch { toast(`Could not copy the ${cfg.label.toLowerCase()}`, true); }
          },
        }, icon('copy', 14)) : null,
        h('button', { class: 'btn icon full-btn', title: 'Full screen', onmousedown: (e) => e.preventDefault(), onclick: () => setFull(true) }, icon('maximize', 14)));
      // Shown only in full screen (CSS): the item's title and the way back.
      const fullHead = h('div', { class: 'body-full-head' }, h('h2', {}, cfg.title || cfg.label),
        h('button', { class: 'btn ghost body-full-close', title: 'Exit full screen (Esc)', onmousedown: (e) => e.preventDefault(), onclick: () => leaveFull() },
          'Close', icon('restore', 14)));
      if (!open) { el.replaceChildren(fullHead, toggle); return; }
      let content;
      mde = null;
      if (editing) {
        mde = mdEditor({
          value: text, minHeight, label: cfg.label, fk, highlight: 'markdown', trailing: inBar ? status : null,
          placeholder: cfg.placeholder,
          // Esc is Done: back to the text as it reads once all is saved, waiting for a save still on its way.
          onEscape: () => done(),
          onInput: (v) => {
            draft = v;
            setStatus('unsaved');
            clearTimeout(autosave);
            autosave = setTimeout(() => blk.flush(), AUTOSAVE_MS); // a 409 here shows the Reload / Keep mine choice
          },
        });
        content = mde.el;
        mde.on('blur', () => blk.flush());
        mde.on('keydown', (e) => {
          if ((e.metaKey || e.ctrlKey) && (e.key === 's' || e.key === 'Enter')) { e.preventDefault(); done(); }
        });
        // Everything typed is already saved (or about to be): leaving saves what is pending and closes the editor.
        // On a phone, where editing is full screen only, leaving the editor leaves full screen too.
        const done = () => blk.flush().then((ok) => { if (ok) { editing = false; if (isPhone()) setFull(false, false); blk.render(); } });
        // A press outside the block (not in full screen, where the block is all there is) saves and leaves the
        // editor, back to the text as it reads. A save that needs a choice (changed on disk) keeps it open.
        watchOutside((e) => {
          if (!el.isConnected) { stopOutside(); return; }
          if (el.contains(e.target) || el.classList.contains('full') || e.target.closest?.('.menu')) return; // a menu of its toolbar (colours)
          stopOutside();
          done();
        });
        el.replaceChildren(fullHead, toggle, ...(notice ? [notice] : []), content, h('div', { class: 'body-actions' }, touch
          ? h('button', { class: 'btn primary body-done', onmousedown: (e) => e.preventDefault(), onclick: () => done() }, 'Done')
          : h('span', { class: 'muted small' }, 'Saves as you type · a click outside, ⌘↵ or Esc leaves the editor')));
        return;
      } else if (!text.trim()) {
        content = h('button', { class: 'body-empty', onclick: () => startEdit() }, cfg.emptyText);
      } else {
        content = h('div', { class: 'md' });
        // renderMarkdown() sanitizes with DOMPurify (and fails closed without it). [[docs]] and refs (STY-482) are links.
        content.innerHTML = renderMarkdown(linkVault(text));
        linkPaths(content);
        linkRefs(content);
        drawRendered(content); // diagrams, bases, embedded notes, Copy on code (mdview.js)
        // The docs' names come with the vault's file tree: a [[link]] drawn before it came is drawn again once it has.
        if (/\[\[/.test(text) && !linkedDocs) {
          linkedDocs = true;
          docsReady().then(() => { if (!editing && el.isConnected) blk.render(); });
        }
        // Make checklist boxes clickable: the n-th box toggles the n-th "[ ]"/"[x]" marker.
        content.querySelectorAll('input[type=checkbox]').forEach((box, n) => {
          box.disabled = false;
          box.addEventListener('change', () => {
            draft = toggleTask(text, n);
            blk.flush();
          });
        });
      }
      if (editing || !text.trim()) { el.replaceChildren(fullHead, toggle, ...(notice ? [notice] : []), content); return; }

      // A long description is clipped with a "See more" toggle; measured before the next paint.
      const wrap = h('div', { class: 'md-wrap', title: touch ? null : 'Click to edit' }, content);
      // One click anywhere in the box opens the editor, unless it was a link, a checklist box, or the end of a text
      // selection. A tap too: a finger that scrolls fires no click, so scrolling past the text never opens it.
      wrap.addEventListener('click', (e) => {
        if (e.target.closest('input, a') || window.getSelection().toString()) return;
        startEdit(clickInSource(content, text, e));
      });
      const more = h('button', { class: 'btn small ghost see-more', hidden: true, onclick: () => {
        expanded = !expanded;
        wrap.classList.toggle('clamped', !expanded);
        more.textContent = expanded ? 'See less' : 'See more';
      } });
      el.replaceChildren(fullHead, toggle, ...(notice ? [notice] : []), wrap, more);
      // Measured whenever the text gets a size, not once on the next frame: drawn in a tab not shown yet or a page not
      // yet in the window it measures 0 then, and would stay unclipped. Its own height is the same clipped or not, but
      // clipping it can take the page's scrollbar away and so make it wider and shorter: seemore.js keeps a band
      // between showing and hiding, so a text right at the edge settles instead of going round (STY-5320).
      let tall = false;
      const measure = () => {
        tall = seeMoreShown(content.scrollHeight, tall, CLAMP_PX);
        wrap.classList.toggle('clamped', tall && !expanded);
        more.textContent = expanded ? 'See less' : 'See more';
        more.hidden = !tall;
      };
      new ResizeObserver(measure).observe(content);
    }
  };
  return blk;
}
