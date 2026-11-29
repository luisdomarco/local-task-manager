// The page's own errors, sent to the app's log (POST /api/log, tm/applog.py): an uncaught error, a rejected promise no
// one caught, and an API call that failed (no answer, or the server's own 5xx — a refusal it explains, a 4xx, is an
// answer the page shows, not a failure). At most PER_MINUTE a minute, and the same one once a minute: a loop in the
// page sends a few lines, never a stream (the server limits them again). Only where and what: never an item's text.
import { api, onApiFailure } from './api.js';

export const PER_MINUTE = 5;
const FIELD_MAX = 2000;

/** A limiter: `take(key)` → true when this one may go now. At most `perMinute` in a rolling minute, and the same
 *  `key` only once in it. `now` is injected for tests. */
export function limiter({ perMinute = PER_MINUTE, now = () => Date.now() } = {}) {
  let sent = []; // [{ at, key }] of the last minute
  return {
    take(key) {
      const t = now();
      sent = sent.filter((s) => t - s.at < 60000);
      if (sent.length >= perMinute || sent.some((s) => s.key === key)) return false;
      sent.push({ at: t, key });
      return true;
    },
  };
}

const cut = (v) => { const s = v == null ? '' : String(v); return s.length > FIELD_MAX ? `${s.slice(0, FIELD_MAX)}…` : s; };
/** A path or an address without its query (a search, a filter): only where it was. */
export const noQuery = (s) => cut(s).split('?')[0];

/** The entry POST /api/log takes, from an ErrorEvent-like `{ message, filename, lineno, colno, error }`, a rejection's
 *  `reason`, or a failed call `{ method, url, status, message }`. `where` is the page's route (its hash). */
export function entryOf(kind, e, where = '') {
  if (kind === 'api') return { kind, method: e.method, source: noQuery(e.url), status: e.status, message: cut(e.message), where: noQuery(where) };
  if (kind === 'rejection') {
    const r = e;
    return { kind, message: cut(r instanceof Error ? `${r.name}: ${r.message}` : String(r)), stack: cut(r?.stack || ''), where: noQuery(where) };
  }
  const err = e.error;
  return { kind: 'error', message: cut(e.message || err?.message || 'error'), source: noQuery(e.filename || ''), line: e.lineno || 0,
    col: e.colno || 0, stack: cut(err?.stack || ''), where: noQuery(where) };
}

/** The log's entries ({ at, level, text }, newest first) as the text Settings → Diagnostics shows and Copy copies. */
export const logText = (entries) => entries.map((e) => [e.at, e.level, e.text].filter(Boolean).join(' ')).join('\n');

/** Hook the page's errors to the log, once. `send` and `win` are injected for tests. */
export function installPageLog({ send = (entry) => api.log(entry), win = window, limit = limiter() } = {}) {
  const where = () => win.location?.hash || '';
  const report = (entry) => {
    if (!limit.take(`${entry.kind} ${entry.message} ${entry.source || ''}`)) return;
    try { Promise.resolve(send(entry)).catch(() => {}); } catch { /* never an error about an error */ }
  };
  win.addEventListener('error', (e) => { if (e?.message || e?.error) report(entryOf('error', e, where())); });
  win.addEventListener('unhandledrejection', (e) => report(entryOf('rejection', e?.reason, where())));
  onApiFailure((f) => { if (f.status === 0 || f.status >= 500) report(entryOf('api', f, where())); });
  return report;
}
