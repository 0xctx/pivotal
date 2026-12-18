// Tests for the tracker's chart helpers: range filter, ticks, number format, change and layout.
import { test } from "node:test";
import assert from "node:assert/strict";
import { change, fmt, inRange, layout, niceTicks } from "./chart.js";

const P = [["2026-12-01T00:00:00Z", 10], ["2026-12-10T00:00:00Z", 12], ["2026-12-11T00:00:00Z", 15]];
const NOW = Date.parse("2026-12-11T12:00:00Z");

test("range keeps only recent points, 0 keeps all", () => {
  assert.equal(inRange(P, 7, NOW).length, 2);
  assert.equal(inRange(P, 0, NOW).length, 3);
});

test("ticks cover the data with round steps, even for a flat line", () => {
  const t = niceTicks(12.3, 47.9);
  assert.ok(t[0] <= 12.3 && t[t.length - 1] >= 47.9);
  assert.ok(niceTicks(5, 5).length >= 2);
});

test("numbers read short", () => {
  assert.equal(fmt(189991), "190k");
  assert.equal(fmt(13.5), "13.5");
  assert.equal(fmt(2500000), "2.5M");
});

test("change is against the first point in range", () => {
  assert.equal(change(P, 7, NOW), 25);
  assert.equal(change(P.slice(0, 1), 7, NOW), null);
});

test("layout maps the first and last points to the box edges", () => {
  const L = layout(P, { left: 0, right: 100, top: 0, bottom: 50 });
  assert.equal(L.xs[0], 0);
  assert.equal(L.xs[2], 100);
  assert.ok(L.path.startsWith("M0.0,"));
});
