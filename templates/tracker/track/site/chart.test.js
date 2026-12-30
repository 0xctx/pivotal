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

test("no point is drawn past the first or last tick", () => {
  for (const [lo, hi] of [[270.1, 281.59], [0, 101], [-3.2, 7.9], [1e9, 1.26e9], [5, 5]]) {
    const t = niceTicks(lo, hi);
    assert.ok(t[0] <= lo && t[t.length - 1] >= hi, `${lo}..${hi}: ${t}`);
  }
});

test("numbers read short", () => {
  assert.equal(fmt(189991), "190k");
  assert.equal(fmt(13.5), "13.5");
  assert.equal(fmt(2500000), "2.5M");
  assert.equal(fmt(0.00123), "0.00123");
  assert.equal(fmt(0), "0");
});

test("no two ticks of an axis read the same", () => {
  for (const [lo, hi] of [[189600, 190400], [94010, 94040], [1.2e12, 1.2004e12], [0.0011, 0.0014], [5, 5], [3, 48000]]) {
    const { ticks, labels } = layout([["2026-12-01T00:00:00Z", lo], ["2026-12-02T00:00:00Z", hi]],
      { left: 0, right: 100, top: 0, bottom: 50 });
    assert.equal(new Set(labels).size, ticks.length, `${lo} to ${hi}: ${labels.join(" ")}`);
  }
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

test("two values a rounding error apart draw as a flat line", () => {
  const ticks = niceTicks(0.1 + 0.2, 0.3);
  assert.ok(ticks.length < 12);
  assert.ok(niceTicks(1e16, 1e16 + 2).length < 12);
  assert.ok(niceTicks(0.3, 0.1 + 0.2).length < 12);
});
