import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

// The page's errors to the app's log (pagelog.js): what is sent, how often, and never a query.
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
globalThis.location = { href: 'http://localhost:3100/#/today', search: '', hash: '#/today' };
globalThis.history = { replaceState: () => {} };
let answer = { ok: true, status: 200, json: async () => ({}) };
const fetched = [];
globalThis.fetch = async (url, opts) => { fetched.push({ url, body: opts.body }); if (answer === 'down') throw new TypeError('Failed to fetch'); return answer; };

const { entryOf, installPageLog, limiter, logText, noQuery } = await import('../../static/js/pagelog.js');
const { api } = await import('../../static/js/api.js');

const fakeWindow = () => {
  const win = new EventTarget();
  win.location = { hash: '#/find?q=secret' };
  return win;
};
const errorEvent = (message, extra = {}) => Object.assign(new Event('error'), { message, filename: 'http://localhost:3100/js/x.js?v=1', lineno: 3, colno: 9, ...extra });

describe('page log', () => {
  it('lets a few through a minute, the same one once, and more again the next minute', () => {
    let t = 0;
    const limit = limiter({ perMinute: 3, now: () => t });
    assert.deepEqual(['a', 'a', 'b', 'c', 'd'].map((k) => limit.take(k)), [true, false, true, true, false]);
    t = 59999;
    assert.equal(limit.take('e'), false);
    t = 60000; // the first one is a minute old
    assert.equal(limit.take('e'), true);
    assert.equal(limit.take('a'), true); // and the same key again
  });

  it('keeps where it happened and never the query', () => {
    assert.equal(noQuery('/api/files/search?q=my words'), '/api/files/search');
    const e = entryOf('error', { message: 'boom', filename: '/js/a.js?v=2', lineno: 4, colno: 1, error: { stack: 'at f' } }, '#/find?q=x');
    assert.deepEqual(e, { kind: 'error', message: 'boom', source: '/js/a.js', line: 4, col: 1, stack: 'at f', where: '#/find' });
    const r = entryOf('rejection', new TypeError('nope'), '#/inbox');
    assert.equal(r.message, 'TypeError: nope');
    assert.match(r.stack, /TypeError: nope/);
    assert.equal(entryOf('rejection', 'just a string').message, 'just a string');
    assert.equal(entryOf('error', { message: 'x'.repeat(3000) }).message.length, 2001);
  });

  it('sends an uncaught error and a rejection, rate-limited', () => {
    const win = fakeWindow();
    const sent = [];
    installPageLog({ send: (x) => sent.push(x), win, limit: limiter({ perMinute: 2 }) });
    win.dispatchEvent(errorEvent('boom'));
    win.dispatchEvent(errorEvent('boom')); // the same, again: not sent
    win.dispatchEvent(Object.assign(new Event('unhandledrejection'), { reason: new Error('late') }));
    win.dispatchEvent(errorEvent('a third')); // past the minute's two
    assert.deepEqual(sent.map((x) => [x.kind, x.message, x.where]), [['error', 'boom', '#/find'], ['rejection', 'Error: late', '#/find']]);
    assert.equal(sent[0].source, 'http://localhost:3100/js/x.js');
  });

  it('a send that fails is not an error of its own', () => {
    const win = fakeWindow();
    installPageLog({ send: () => { throw new Error('no'); }, win });
    win.dispatchEvent(errorEvent('boom'));
    installPageLog({ send: () => Promise.reject(new Error('no')), win });
    win.dispatchEvent(errorEvent('other'));
  });

  it('reports a call with no answer or a 5xx, not a refusal, and never a call to the log itself', async () => {
    const win = fakeWindow();
    const sent = [];
    installPageLog({ send: (x) => sent.push(x), win, limit: limiter({ perMinute: 10 }) });
    answer = { ok: false, status: 409, statusText: 'Conflict', json: async () => ({ error: 'changed on disk' }) };
    await api.items().catch(() => {});
    answer = { ok: false, status: 500, statusText: 'Internal', json: async () => ({ error: 'internal error: KeyError' }) };
    await api.itemsOf(['story']).catch(() => {});
    await api.log({ message: 'x' }).catch(() => {}); // the log's own failure: not reported
    answer = 'down';
    await api.items().catch(() => {});
    assert.deepEqual(sent.map((x) => [x.method, x.source, x.status, x.message]), [
      ['GET', '/api/items', 500, 'internal error: KeyError'],
      ['GET', '/api/items', 0, "Can't reach the app's server: is it running?"],
    ]);
    answer = { ok: true, status: 200, json: async () => ({}) };
  });

  it('shows and copies the entries as lines, newest first', () => {
    assert.equal(logText([{ at: '2026-11-29 10:00:01', level: 'ERROR', text: 'b\n  at x' }, { at: '2026-11-29 10:00:00', level: 'INFO', text: 'a' }, { at: '', level: '', text: 'cut' }]),
      '2026-11-29 10:00:01 ERROR b\n  at x\n2026-11-29 10:00:00 INFO a\ncut');
  });
});
