// Ten independent invocations of the existing 4x CPU test, with its unchanged 45 fps bar.
import { spawnSync } from 'node:child_process';
import { readFileSync, writeFileSync, mkdirSync, existsSync, unlinkSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
const kit = join(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(kit, 'test-results');
mkdirSync(out, { recursive: true });
const runs = [];
for (let run = 1; run <= 10; run++) {
  const reportPath = join(out, 'speed.txt');
  if (existsSync(reportPath)) unlinkSync(reportPath);
  const result = spawnSync(process.execPath, ['--test', '--test-name-pattern=slower laptop', 'test/browser/speed.test.mjs'],
    { cwd: kit, encoding: 'utf8', timeout: 240000 });
  const report = existsSync(reportPath) ? readFileSync(reportPath, 'utf8').trim() : 'No completed measurement';
  runs.push({ run, passed: result.status === 0, report });
  console.log(`${run}/10: ${result.status === 0 ? 'PASS' : 'FAIL'}: ${report}`);
  writeFileSync(join(out, 'speed-streak.json'), JSON.stringify(runs, null, 2) + '\n');
  if (result.status !== 0) { console.error(result.stdout, result.stderr); process.exit(1); }
}
