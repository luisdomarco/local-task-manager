// STY-5320: See more / See less at the clipping height. The decision is seemore.js; mdblock.js measures and asks it.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { SHOW_EXTRA, seeMoreShown } from '../../static/js/seemore.js';

const CLAMP = 240;
// What the page does at the edge: clipped, the page gets shorter and loses its scrollbar, so the text gets wider and
// a line shorter. Not clipped, it is that line taller again.
const heightWhen = (clipped, base) => (clipped ? base - 20 : base);
const settle = (rule, base, rounds = 12) => {
  let shown = false;
  const seen = [];
  for (let i = 0; i < rounds; i += 1) {
    shown = rule(heightWhen(shown, base), shown, CLAMP);
    seen.push(shown);
  }
  return seen;
};

test('a description at the threshold settles instead of going round', () => {
  const oneThreshold = (h, _shown, clamp) => h > clamp + SHOW_EXTRA; // the rule before STY-5320
  const edge = CLAMP + SHOW_EXTRA + 10; // just past where it shows; 20px shorter once clipped
  const before = settle(oneThreshold, edge);
  assert.ok(before.slice(-4).includes(true) && before.slice(-4).includes(false), 'the old rule did go round');
  const after = settle(seeMoreShown, edge);
  assert.deepEqual(after.slice(-6), Array(6).fill(true), 'shown, and it stays shown');
});

test('clearly longer shows it, clearly shorter takes it away', () => {
  assert.equal(seeMoreShown(CLAMP + SHOW_EXTRA + 1, false, CLAMP), true);
  assert.equal(seeMoreShown(CLAMP + SHOW_EXTRA, false, CLAMP), false, 'a few lines are not worth hiding');
  assert.equal(seeMoreShown(CLAMP + 10, true, CLAMP), true, 'inside the band it keeps what it had');
  assert.equal(seeMoreShown(CLAMP + 10, false, CLAMP), false, 'inside the band it keeps what it had');
  assert.equal(seeMoreShown(CLAMP - 1, true, CLAMP), false, 'it fits the clip: the button goes');
});

test('the description measures through it, remembering what it shows', () => {
  const js = readFileSync(new URL('../../static/js/mdblock.js', import.meta.url), 'utf8');
  assert.match(js, /tall = seeMoreShown\(content\.scrollHeight, tall, CLAMP_PX\)/);
  assert.doesNotMatch(js, /scrollHeight > CLAMP_PX/, 'no second threshold of its own');
});
