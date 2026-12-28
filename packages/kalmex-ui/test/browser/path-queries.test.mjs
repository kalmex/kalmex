import test from 'node:test';
import assert from 'node:assert/strict';
import { launch, openDemo } from './helpers.mjs';

// The deck's first paint must not pay for geometry it does not draw. Count the browser's own
// path-geometry queries (not wall-clock time, which a busy machine distorts) while the demo deck
// loads with motion on. Before the outline cache existed the load made about 400 point queries;
// sampling every outline at 0.125 px on first draw made it about 22,000.
const BUDGET = 500;

test('deck load stays within a point-query budget near the uncached base', async () => {
  const browser = await launch();
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: 'no-preference', deviceScaleFactor: 1 });
    await context.addInitScript(() => {
      const proto = SVGGeometryElement.prototype;
      const point = proto.getPointAtLength, total = proto.getTotalLength;
      window.__pathQueries = { point: 0, total: 0 };
      proto.getPointAtLength = function (d) { window.__pathQueries.point++; return point.call(this, d); };
      proto.getTotalLength = function () { window.__pathQueries.total++; return total.call(this); };
    });
    const { page, errors } = await openDemo(browser, { context });
    const result = await page.evaluate(() => ({
      ...window.__pathQueries,
      framed: [...window.KalmexUI.framedParts].length,
      animated: [...window.KalmexUI.framedParts].filter(el => el._k?.lite?.path?.len !== undefined).length
    }));
    console.log('deck load path queries', JSON.stringify(result));
    assert.ok(result.animated > 0, 'the animated outline cache is in use: ' + JSON.stringify(result));
    assert.ok(result.point <= BUDGET, 'point queries on deck load: ' + JSON.stringify(result));
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
