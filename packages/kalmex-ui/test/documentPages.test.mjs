// documentPages: the one layout the chat's Share draws as JPG and as PDF, both in A4 pages
// (owner, 26 Dec 2026: "jpg report, fit to A4 size"). Every word of the document is laid out once, nothing runs past the
// margins, a page never cuts a heading from what follows it nor a table's row in two, and a table's head stands again on
// the next page.
import test from "node:test";
import assert from "node:assert/strict";
import { PAGE, layoutDocument, paintPage, wrap } from "../src/js/documentPages.js";

const measure = (text) => text.length * 10;          // a monospace stand-in: 10 px a character
const DOC = {
  title: "Bakery waste report",
  text: [
    "## Summary", "", "Waste fell by a third after the new baking plan. ".repeat(12), "",
    "- Bread: down 40 percent", "- Pastry: down 20 percent", "",
    "| Item | Before | After |", "|---|---|---|", "| Bread | 120 | 72 |", "| Pastry | 40 | 32 |", "",
    "## Next steps", "", "Bake to the morning orders. ".repeat(40),
  ].join("\n"),
};
const linksOf = (op) => op.parts.filter((p) => p.href).map((p) => [op.text.slice(p.from, p.to), p.href]);
const texts = (pages) => pages.flatMap((p) => p.ops.filter((o) => o.type === "text").map((o) => o.text));

test("wrap keeps every word and no line is wider than the width", () => {
  const lines = wrap("one two three four five six seven eight nine ten", 120, measure, "f");
  assert.equal(lines.join(" "), "one two three four five six seven eight nine ten");
  for (const l of lines) assert.ok(measure(l) <= 120, l);
});

test("a word longer than a line is cut between two letters, never inside one", () => {
  const word = "\u{1F469}\u200D\u{1F4BB}e\u0301\u4F60\u05E9\u05B8".repeat(6);
  const lines = wrap(word, 100, measure, "f");
  assert.equal(lines.join(""), word);
  assert.ok(lines.length > 1);
  for (const l of lines) assert.doesNotMatch(l, /^[\p{M}\u200D]|\u200D$/u, "no line starts with a mark or ends inside a letter");
});

test("every page is A4, the last one too, and holds the lines in their order inside the margins", () => {
  const short = layoutDocument(DOC, { measure });
  assert.equal(short.width, PAGE.width);
  assert.deepEqual(short.pages.map((p) => p.height), [PAGE.height], "a short document is one whole A4 page");
  const long = { ...DOC, text: [DOC.text, DOC.text, DOC.text].join("\n\n") };
  for (const pageHeight of [PAGE.height, 700]) {
    const { pages } = layoutDocument(long, { measure, pageHeight });
    assert.ok(pages.length > 1, "a long document needs more than one page");
    assert.ok(pages.every((p) => p.height === pageHeight));
    const { pages: [whole] } = layoutDocument(long, { measure, pageHeight: 20000 });
    const once = (all) => texts(all).filter((l) => !["Item", "Before", "After"].includes(l));       // a head may stand again
    assert.deepEqual(once(pages), once([whole]), "the same lines in the same order");
    for (const op of pages.flatMap((p) => p.ops)) {
      assert.ok(op.x >= PAGE.margin - 1, `inside the start margin: ${JSON.stringify(op)}`);
      if (op.type !== "text") continue;
      assert.ok(op.x + measure(op.text) <= PAGE.width - PAGE.margin + 1, `inside the end margin: ${op.text}`);
      assert.ok(op.y > PAGE.margin && op.y <= pageHeight - PAGE.margin, `inside the page: ${op.text}`);
    }
  }
  const words = texts(short.pages).join(" ");
  for (const w of ["Bakery waste report", "Summary", "Bread", "Pastry", "120", "72", "Next steps"]) assert.ok(words.includes(w), w);
  assert.doesNotMatch(words, /\||##|\*\*/, "no raw markdown marks");
});

test("a heading is never the last line of a page: not before a text, not before a table, not one of two lines", () => {
  const table = "| Item | Before |\n|---|---|\n" + "| Bread | 120 |\n".repeat(4);
  const text = `${DOC.text}\n\n## Prices\n\n${table}\n${"More words. ".repeat(60)}\n\n### ${"Long heading ".repeat(12)}\n\n${table}`;
  for (let pageHeight = 400; pageHeight <= 1400; pageHeight += 3) {
    const { pages } = layoutDocument({ ...DOC, text }, { measure, pageHeight });
    for (const page of pages.slice(0, -1)) {
      const last = page.ops.filter((o) => o.type === "text").at(-1);
      assert.ok(last && !/^(Next steps|Summary|Prices|Before|(Long heading ?)+)$/.test(last.text), `page height ${pageHeight}: ${last?.text}`);
    }
  }
});

test("a paragraph or a list item that runs over a page leaves no line alone: not its first at the foot, not its last on top", () => {
  const text = Array.from({ length: 6 }, (_, i) => `${i % 2 ? "- " : ""}first${i} ${"Bake to the morning orders. ".repeat(18 + i)} last${i}`).join("\n\n");
  for (let pageHeight = 500; pageHeight <= 1400; pageHeight += 7) {
    for (const page of layoutDocument({ text }, { measure, pageHeight }).pages) {
      const its = texts([page]).filter((l) => l !== "\u2022");
      assert.doesNotMatch(its.at(-1), /^first/, `page height ${pageHeight}`);
      assert.doesNotMatch(its[0], /last\d$/, `page height ${pageHeight}`);
    }
  }
});

const LONG = "Color changes can mean purging material and take extra time, so many colors in one print cost more.";
const TABLE = ["| | First printer | Second printer |", "|---|---|---|",
  ...Array.from({ length: 12 }, (_, i) => `| Row${i} label of three | a${i} ${LONG} z${i} | b${i} ${LONG} y${i} |`)].join("\n");

test("a table that runs over a page has its head again on the next one, and no row is cut in two", () => {
  for (let pageHeight = 700; pageHeight <= 1800; pageHeight += 11) {
    const { pages } = layoutDocument({ title: "T", text: TABLE }, { measure, pageHeight });
    assert.ok(pages.length > 1);
    pages.forEach((page, n) => {
      const its = texts([page]);
      assert.equal(its.filter((l) => l === "First printer").length, 1, `page ${n + 1} of height ${pageHeight} has the head once`);
      if (n) assert.equal(its.find(Boolean), "First printer", "the head stands first");
      const ends = its.flatMap((l) => l.match(/\b[abyz]\d+\b/g) || []);
      for (const end of ends) for (const other of "abyz") assert.ok(ends.includes(other + end.slice(1)), `row ${end} is whole on page ${n + 1}`);
      const [last] = page.ops.filter((o) => o.type === "text").slice(-1);
      assert.ok(last.y <= pageHeight - PAGE.margin);
    });
  }
});

test("a row taller than a whole page goes on over the next pages, every word of it on the paper", () => {
  const words = Array.from({ length: 900 }, (_, i) => `word${i}`).join(" ");
  const { pages } = layoutDocument({ title: "T", text: `| Name | Text |\n|---|---|\n| One | ${words} |\n| Two | end |` }, { measure, pageHeight: 700 });
  assert.equal(texts(pages).join(" ").match(/word\d+/g).join(" "), words);
  for (const op of pages.flatMap((p) => p.ops)) assert.ok(op.y >= PAGE.margin && op.y <= 700 - PAGE.margin, JSON.stringify(op).slice(0, 80));
});

test("a table's columns are as wide as their words need: the table is shorter than with equal columns, and no word is cut", () => {
  const at = (ops, word) => ops.find((o) => o.type === "text" && o.text.startsWith(word));
  const { pages: [{ ops }] } = layoutDocument({ text: TABLE }, { measure, pageHeight: 20000 });
  const [first, second] = [at(ops, "First printer").x, at(ops, "Second printer").x];
  assert.ok(first < PAGE.margin + 340, `the column of short labels is narrower than a third: ${first}`);
  assert.ok(second - first > 340);
  assert.equal(ops.filter((o) => o.text?.includes("label")).length, 12);
  assert.ok(ops.some((o) => /^Row0 label/.test(o.text || "")), "a label is not one word a line");
  const lines = (word) => ops.filter((o) => o.type === "text" && o.x === at(ops, word).x).length;
  assert.ok(lines("First printer") <= 1 + 12 * 3, `3 lines a cell instead of 4: ${lines("First printer")}`);
  assert.ok(ops.filter((o) => o.type === "rule").every((o) => o.w === PAGE.width - 2 * PAGE.margin), "the table is as wide as the text");
  // seven columns, a long word in one of them: every word whole, on the paper
  const seven = `| ${"Head ".repeat(7).trim().split(" ").join(" | ")} |\n|${"---|".repeat(7)}\n| a | b | c | d | e | f | Extraordinarily long |`;
  const wide = layoutDocument({ text: seven }, { measure }).pages[0].ops.filter((o) => o.type === "text");
  assert.ok(wide.some((o) => /^Extraordinarily/.test(o.text)), wide.map((o) => o.text).join(","));
  assert.ok(wide.every((o) => o.x + measure(o.text) <= PAGE.width - PAGE.margin));
  // words that can not all stand whole in a line of the page are still all there
  const huge = `| A | B | C |\n|---|---|---|\n| ${"x".repeat(90)} | ${"y".repeat(90)} | z |`;
  const cut = texts(layoutDocument({ text: huge }, { measure }).pages).join("");
  assert.deepEqual(["x", "y", "z"].map((c) => cut.split(c).length - 1), [90, 90, 1]);
});

test("a report that opens with its own title as a heading shows the title once; another heading stays", () => {
  const count = (doc) => texts(layoutDocument(doc, { measure }).pages).filter((l) => l === "Bakery waste report").length;
  assert.equal(count({ title: "Bakery waste report", text: "## Bakery **waste** report\n\nWaste fell." }), 1);
  assert.equal(count({ title: "Bakery waste report", text: "# bakery waste report\n\nWaste fell." }), 1);
  assert.equal(count({ title: "Other", text: "## Bakery waste report\n\nWaste fell." }), 1);
  const kept = texts(layoutDocument({ title: "Bakery waste report", text: "Intro.\n\n## Bakery waste report" }, { measure }).pages);
  assert.equal(kept.filter((l) => l === "Bakery waste report").length, 2, "only an opening heading is the title again");
});

test("a line says where its links stand, also when a link runs over two lines", () => {
  const text = "Cheapest ([a.example.com](https://a.example.com/x?y=(1))), then [5,289](https://shop.example.org/p_1). Bare: https://www.example.net/a_b.\n\n"
    + "| Shop | Price |\n|---|---|\n| **[C# > a_b](https://b.example.com/2)** | 7 |";
  const ops = layoutDocument({ title: "T", text }, { measure, width: 640 }).pages[0].ops.filter((o) => o.type === "text");
  assert.equal(ops.map((o) => o.text).join(" "), "T Cheapest (a.example.com), then 5,289 (shop.example.org). Bare: example.net. Shop Price C# > a_b (b.example.com) 7");
  assert.deepEqual(ops.flatMap(linksOf), [["a.example.com", "https://a.example.com/x?y=(1)"], ["shop.example.org", "https://shop.example.org/p_1"],
    ["example.net", "https://www.example.net/a_b"], ["b.example.com", "https://b.example.com/2"]]);
  const narrow = layoutDocument({ text: "https://a-long-name.example.com/x" }, { measure, width: 340 }).pages[0].ops;
  assert.ok(narrow.length > 1);
  assert.equal(narrow.map((o) => linksOf(o)[0][0]).join(""), "a-long-name.example.com");
  assert.ok(narrow.every((o) => linksOf(o)[0][1] === "https://a-long-name.example.com/x"));
});

test("bold and italic words keep their look in a line, in a list and in a table, and a line is measured in it", () => {
  const wide = (text, font) => text.length * (font.includes("700") ? 20 : 10);
  const looks = (op) => op.parts.map((p) => [op.text.slice(p.from, p.to), p.font.split(" 2")[0]]);
  const text = "Plain **bold** ***both*** and *italic*.\n\n- **Week 1.** Start\n\n| Price |\n|---|\n| from **7** |";
  const ops = layoutDocument({ text }, { measure: wide }).pages[0].ops.filter((o) => o.parts);
  assert.deepEqual(ops.map(looks), [
    [["Plain ", "400"], ["bold", "700"], [" ", "400"], ["both", "italic 700"], [" and ", "400"], ["italic", "italic 400"], [".", "400"]],
    [["Week 1.", "700"], [" Start", "400"]], [["Price", "700"]], [["from ", "400"], ["7", "700"]]]);
  const bold = layoutDocument({ text: "**aaaa bbbb cccc**" }, { measure: wide, width: 2 * PAGE.margin + 100 }).pages[0].ops;
  assert.deepEqual(bold.map((o) => o.text), ["aaaa", "bbbb", "cccc"], "bold words need more room than plain ones");
  assert.ok(bold.every((o) => o.font.startsWith("700 ")), "a line that is bold from end to end is painted bold");
});

test("a Hebrew document stands on the right side: its lines, its marks and its first column; an English one stays", () => {
  const left = PAGE.margin, right = PAGE.width - PAGE.margin;
  const text = "\u05E9\u05DC\u05D5\u05DD.\n\n1. ChatGPT\n\n| \u05D0 | \u05D1 |\n|---|---|\n| 7 | 8 |";
  const ops = layoutDocument({ text }, { measure }).pages[0].ops.filter((o) => o.type === "text");
  const at = (t) => ops.find((o) => o.text === t);
  assert.ok(ops.every((o) => o.rtl));
  assert.equal(at("\u05E9\u05DC\u05D5\u05DD.").x + 50, right);
  assert.ok(at("1.").x > at("ChatGPT").x + 70, "the mark stands at the right of its text");
  assert.ok(at("\u05D0").x > at("\u05D1").x && at("7").x > at("8").x, "the first column is the right one");
  const english = layoutDocument({ text: "Hello \u05E9\u05DC\u05D5\u05DD.\n\n\u05E9\u05DC\u05D5\u05DD." }, { measure }).pages[0].ops;
  assert.deepEqual(english.map((o) => [!!o.rtl, o.x]), [[false, left], [true, right - 50]]);
});

test("paintPage paints the paper, then each op in its colour", () => {
  const calls = [];
  const ctx = new Proxy({}, { get: (t, k) => (k in t ? t[k] : (...a) => calls.push([k, ...a])), set: (t, k, v) => { t[k] = v; calls.push(["set", k, v]); return true; } });
  const page = layoutDocument({ title: "T", text: "Hello" }, { measure }).pages[0];
  paintPage(ctx, page, PAGE.width, { paper: "#fff", ink: "#111", muted: "#555", accent: "#06c", rule: "#ccc", code: "#eee" });
  assert.deepEqual(calls[0], ["set", "fillStyle", "#fff"]);
  assert.deepEqual(calls[1], ["fillRect", 0, 0, PAGE.width, page.height]);
  assert.ok(calls.some((c) => c[0] === "fillText" && c[1] === "Hello"));
  calls.length = 0;
  const line = { type: "text", y: 9, color: "ink", pieces: [{ text: "see ", x: 1, font: "f" }, { text: "site", x: 5, font: "g", href: "https://example.com" }, { text: ")", x: 9, font: "f" }] };
  paintPage(ctx, { height: 20, ops: [line] }, 20, { paper: "#fff", ink: "#111", accent: "#06c" });
  let ink = "";
  const seen = calls.flatMap((c) => { if (c[1] === "fillStyle") ink = c[2]; return c[0] === "fillText" ? [[c[1], ink]] : []; });
  assert.deepEqual(seen, [["see ", "#111"], ["site", "#06c"], [")", "#111"]], "only the link has the link's colour");
});
