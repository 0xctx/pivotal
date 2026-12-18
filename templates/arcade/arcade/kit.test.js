// Tests for the Arcade kit and a smoke run of every game: 600 frames each against a stub canvas, with keys held.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const kit = require("./kit.js");

test("palette depends on style and seed, and every style resolves", () => {
  const a = kit.palette("neon", 1), b = kit.palette("neon", 2), c = kit.palette("paper", 1);
  assert.equal(a.family, "neon");
  assert.notEqual(a.a, b.a);
  assert.notEqual(a.bg, c.bg);
  assert.ok(["neon", "pixel", "paper", "pastel", "terminal"].includes(kit.palette("surprise me", 7).family));
});

test("the seeded random is repeatable", () => {
  const r1 = kit.rng(42), r2 = kit.rng(42);
  assert.deepEqual([r1(), r1(), r1()], [r2(), r2(), r2()]);
});

function stubKit() {
  const ctx = new Proxy({}, { get: (t, p) => (p in t ? t[p] : () => undefined), set: (t, p, v) => { t[p] = v; return true; } });
  const rand = kit.rng(7);
  const k = {
    W: 960, H: 540, ctx, t: 0, score: 0, best: 0, ended: false,
    pal: kit.palette("neon", 3), key: { left: false, right: true, up: false, down: false, action: true },
    rand, pressed: () => true, randInt: (a, b) => a + Math.floor(rand() * (b - a + 1)),
    pick: (l) => l[Math.floor(rand() * l.length)], clamp: (v, lo, hi) => Math.max(lo, Math.min(hi, v)),
    dist: (a, b) => Math.hypot(a.x - b.x, a.y - b.y), addScore: (n) => { k.score += n; },
    clear() {}, rect() {}, circle() {}, line() {}, text() {}, beep() {}, over() { k.ended = true; },
  };
  return k;
}

const games = path.join(__dirname, "..", "games");
for (const slug of fs.readdirSync(games)) {
  test(`game ${slug} runs 600 frames without throwing`, () => {
    let spec = null;
    const sandbox = { Arcade: { run: (g) => { spec = g; } }, Math, console };
    vm.runInNewContext(fs.readFileSync(path.join(games, slug, "game.js"), "utf8"), sandbox, { timeout: 2000 });
    assert.ok(spec, "game.js must call Arcade.run");
    const k = stubKit();
    spec.setup?.(k);
    for (let i = 0; i < 600 && !k.ended; i++) {
      k.t += 1 / 60;
      spec.update?.(k, 1 / 60);
      spec.draw?.(k);
    }
    assert.ok(Number.isFinite(k.score));
  });
}
