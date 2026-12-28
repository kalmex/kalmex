// Provider marks: the logos in marks.js are exactly the files in src/logos (simple-icons 16.35.0, LOGOS.md),
// every logo file is used, unknown providers get a letter tile, and brands without a usable logo keep theirs.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { PROVIDER_MARKS, providerMark } from "../src/js/marks.js";

const dir = new URL("../src/logos/", import.meta.url);
const files = readdirSync(dir).filter((f) => f.endsWith(".svg")).sort();
const docs = readFileSync(new URL("../LOGOS.md", import.meta.url), "utf8");
const sources = Array.from(docs.matchAll(/^\| ([-\w]+) \| ([-\w]+\.svg) \|/gm),
  ([, key, file]) => ({ key, file }));

test("every logo in the kit is its file's own drawing, unchanged", () => {
  const keys = Object.keys(PROVIDER_MARKS).filter((key) => PROVIDER_MARKS[key].svg).sort();
  assert.deepEqual(keys, sources.map(({ key }) => key).sort());
  for (const { key, file } of sources) {
    const d = readFileSync(new URL(file, dir), "utf8").match(/<path d="([^"]+)"/)[1];
    assert.equal(PROVIDER_MARKS[key].svg, `<path d="${d}"/>`, `${key} uses ${file} unchanged`);
  }
});

test("letter tiles for brands without a logo and for unknown providers", () => {
  assert.equal(providerMark("openai").letter, "O");
  assert.equal(providerMark("linkedin").letter, "in");
  assert.equal(providerMark("SomeNewAI").letter, "S");
  assert.equal(providerMark("phone").icon, "phone");
  assert.ok(providerMark("googleai").svg && providerMark("google").svg && providerMark("anthropic").svg);
});

test("the logos listed in LOGOS.md are the files", () => {
  assert.deepEqual(files, sources.map(({ file }) => file).sort());
  assert.match(docs, /16\.35\.0/);
});

test("a link leaves the app only for another site's web address", async () => {
  const { leavesApp } = await import("../src/js/sourceLinks.js");
  const here = "http://localhost:8080";
  for (const href of ["https://mail.google.com/mail/u/0/#all/18c", "http://example.com", "http://localhost:3000/x"]) assert.equal(leavesApp(href, here), true, href);
  for (const href of ["/chat?thread=1", "#work", "http://localhost:8080/tasks", "mailto:a@example.com", "tel:+123", "javascript:alert(1)", "", undefined]) assert.equal(leavesApp(href, here), false, String(href));
});
