// Tests for the KB site's search and prompt (node --test).
import { test } from "node:test";
import assert from "node:assert/strict";
import { makeIndex, search, prompt, tokens } from "./search.js";

const chunks = [
  { u: "sources/a.html", t: "Fair value gaps", x: "A fair value gap is a three candle pattern." },
  { u: "sources/b.html", t: "Order blocks", x: "An order block is the last opposing candle." },
];

test("tokens drop punctuation and single letters", () => {
  assert.deepEqual(tokens("A fair-value GAP!"), ["fair", "value", "gap"]);
});

test("search ranks the matching chunk first", () => {
  const hits = search(makeIndex(chunks), "what is an order block");
  assert.equal(hits[0].u, "sources/b.html");
});

test("no match gives no hits", () => {
  assert.deepEqual(search(makeIndex(chunks), "zebra"), []);
});

test("prompt numbers passages and keeps the question last", () => {
  const p = prompt("why?", chunks);
  assert.match(p, /\[1\] Fair value gaps/);
  assert.ok(p.endsWith("Question: why?"));
});

test("search works in other scripts", () => {
  const index = makeIndex([{ u: "a", t: "Рынок", x: "Блок ордеров и цена" }, { u: "b", t: "市場", x: "注文ブロックの説明" }]);
  assert.equal(search(index, "блок")[0].u, "a");
  assert.equal(search(index, "注文ブロック")[0].u, "b");
});
