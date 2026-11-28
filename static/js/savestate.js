// An editor's save state as a dot alone (STY-5319): grey while what is typed is not saved yet — being typed, on its
// way, or refused — and green once it is. The words ("Saved", "Saving…", "Not saved — retrying in 4s") are its
// tooltip and its accessible name, never text beside it: a word that changed on every keystroke made the line jump.
// The dot keeps its place while it has nothing to say (visibility, not display), so showing it moves nothing either.
// Used by the item's description (mdblock.js), a Docs file (views/files.js) and an agent's file (agentfile.js).
// No imports: the words are tested in node (tests/js/savestate.test.mjs).

/** The states: '' says nothing (the dot keeps its place, unseen); `saved` is green; every other is grey. */
export const SAVE_STATES = ['', 'unsaved', 'saving', 'saved', 'failed'];

/** What a state says, in the tooltip and to a screen reader. `why` is what a failure adds (retrying in 4s, changed
 *  on disk…), or another word for `saved` (Reloaded from disk). */
export function saveLabel(state, why = '') {
  if (state === 'saved') return why || 'Saved';
  if (state === 'saving') return 'Saving…';
  if (state === 'unsaved') return why ? `Not saved yet — ${why}` : 'Not saved yet';
  if (state === 'failed') return why ? `Not saved — ${why}` : 'Not saved';
  return '';
}

/** Paint `el` (a `.save-dot`) for a state: its data-state for the colour, its title and aria-label for the words. */
export function paintSaveDot(el, state = '', why = '') {
  if (!el) return;
  const known = SAVE_STATES.includes(state) ? state : '';
  const label = saveLabel(known, why);
  el.dataset.state = known || 'none';
  el.title = label;
  if (label) el.setAttribute('aria-label', label);
  else el.removeAttribute('aria-label');
}

/** A new dot, painted for `state`. */
export function saveDot(state = '', why = '') {
  const el = document.createElement('span');
  el.className = 'save-dot';
  el.setAttribute('role', 'img');
  paintSaveDot(el, state, why);
  return el;
}
