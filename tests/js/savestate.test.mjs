// STY-5319: an editor's save state is a dot alone — grey until saved, green once it is — its words in its tooltip.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { SAVE_STATES, paintSaveDot, saveLabel } from '../../static/js/savestate.js';

const source = (path) => readFileSync(new URL(`../../static/${path}`, import.meta.url), 'utf8');
const fakeEl = () => ({ dataset: {}, title: '', attrs: {}, setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; } });

test('each state says what it is, and why when it did not land', () => {
  assert.equal(saveLabel('saved'), 'Saved');
  assert.equal(saveLabel('saved', 'Reloaded from disk'), 'Reloaded from disk');
  assert.equal(saveLabel('saving'), 'Saving…');
  assert.equal(saveLabel('unsaved'), 'Not saved yet');
  assert.equal(saveLabel('unsaved', 'it changed on disk'), 'Not saved yet — it changed on disk');
  assert.equal(saveLabel('failed', 'retrying in 4s'), 'Not saved — retrying in 4s');
  assert.equal(saveLabel(''), '');
});

test('the dot carries its state for the colour and its words for the tooltip and a screen reader', () => {
  const el = fakeEl();
  paintSaveDot(el, 'unsaved');
  assert.deepEqual([el.dataset.state, el.title, el.attrs['aria-label']], ['unsaved', 'Not saved yet', 'Not saved yet']);
  paintSaveDot(el, 'saved');
  assert.deepEqual([el.dataset.state, el.title], ['saved', 'Saved']);
  paintSaveDot(el, '');
  assert.deepEqual([el.dataset.state, el.title, el.attrs['aria-label']], ['none', '', undefined]);
  paintSaveDot(el, 'bogus');
  assert.equal(el.dataset.state, 'none', 'an unknown state says nothing');
  assert.ok(SAVE_STATES.includes('failed'));
});

test('green only once saved; grey and the same size otherwise; nothing to say keeps its place', () => {
  const css = source('css/app.css');
  const rule = css.match(/^\.save-dot \{[^}]*\}/m)[0];
  assert.match(rule, /width: 8px; height: 8px/, 'a fixed size: it never changes the width of its line');
  assert.match(css, /\.save-dot\[data-state="saved"\] \{ background: var\(--st-done-dot\)/);
  assert.match(css, /\.save-dot\[data-state="none"\] \{ visibility: hidden; \}/, 'unseen, not gone: showing it moves nothing');
});

test('the three editors draw the dot, and no word of the old status is left', () => {
  for (const path of ['js/mdblock.js', 'js/views/files.js', 'js/agentfile.js']) {
    const js = source(path);
    assert.match(js, /saveDot\(/, `${path} draws the dot`);
    assert.match(js, /paintSaveDot\(/, `${path} paints it as the save goes`);
    assert.doesNotMatch(js, /'● unsaved'|'● not saved|'Saving…'|status\.textContent|querySelector\('\.unsaved'\)/, `${path} still writes a word`);
  }
});

test('what the Inbox captures opens (SUP-5295)', () => {
  assert.match(source('js/views/inbox.js'), /quickAddBar\(\{ type: 'inbox' \}, \{[^]*?onCreated: openItem,/);
});
