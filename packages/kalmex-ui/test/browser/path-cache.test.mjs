import test from 'node:test';
import assert from 'node:assert/strict';
import { launch, openDemo, turn } from './helpers.mjs';

test('cached coordinates stay within a quarter pixel of native SVG, including curves and RTL', async () => {
  const browser = await launch();
  try {
    const {page} = await openDemo(browser);
    for (const dir of ['ltr', 'rtl']) {
      if (dir === 'rtl') await turn(page);
      await page.evaluate(() => window.KalmexUI.stopLights());
      const result = await page.evaluate(() => {
        let checked = 0, mismatches = 0, worst = 0;
        for (const el of window.KalmexUI.framedParts) {
          const lite = el._k.lite;
          if (!lite?.len) continue;
          const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
          path.setAttribute('d', el.querySelector(':scope > svg.k-fr > path.k-edge').getAttribute('d'));
          for (let i = 0; i <= 1000; i++) {
            const distance = lite.len * i / 1000;
            const actual = lite.path.getPointAtLength(distance), expected = path.getPointAtLength(distance);
            checked++;
            const off = Math.hypot(actual.x - expected.x, actual.y - expected.y);
            worst = Math.max(worst, off);
            if (off > 0.25) mismatches++;
          }
        }
        return { checked, mismatches, worst };
      });
      console.log('path cache', dir, JSON.stringify(result));
      assert.ok(result.checked > 10000);
      assert.equal(result.mismatches, 0, JSON.stringify({dir, ...result}));
    }
  } finally { await browser.close(); }
});
