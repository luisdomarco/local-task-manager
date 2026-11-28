// Whether a long description is clipped behind "See more" (mdblock.js), with a band between showing and hiding
// (STY-5320). With one threshold for both, a text right at it went round in a loop: clipping it made the page shorter,
// its scrollbar went, the text got wider and so shorter, it was no longer long enough, the clip went, the scrollbar
// came back… The button now shows only past `clamp + SHOW_EXTRA` (not worth hiding a few lines) and goes only once the
// text fits under `clamp` itself: a width that moves the text by a line or two never crosses the whole band.
// No imports: tested in node (tests/js/seemore.test.mjs).

export const SHOW_EXTRA = 48; // what must be hidden before it is worth a See more

/** Whether See more shows, for a text `height` px tall, given whether it shows now (`shown`) and the clipped height. */
export function seeMoreShown(height, shown, clamp) {
  return shown ? height > clamp : height > clamp + SHOW_EXTRA;
}
