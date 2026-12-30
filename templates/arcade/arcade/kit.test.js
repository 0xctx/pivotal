// Tests for the Arcade kit and a smoke run of every kit game: 600 frames each against a stub canvas, with keys held.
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
  assert.ok(Object.keys(kit.FAMILIES).includes(kit.palette("surprise me", 7).family));
});

test("a style may be named in the words a request uses", () => {
  for (const [words, family] of [["BBS door", "ansi"], ["Game Boy", "gameboy"], ["8-bit", "pixel"],
    ["low-poly 3D", "lowpoly"], ["synthwave", "synthwave"], ["vector", "vector"], ["Terminal", "terminal"]]) {
    assert.equal(kit.palette(words, 5).family, family, words);
  }
});

test("a fixed style keeps its real colours whatever the seed", () => {
  assert.equal(kit.palette("gameboy", 1).a, kit.palette("gameboy", 6).a);
  assert.equal(kit.palette("ansi", 3).ansi[14], "#ffff55");
  assert.notEqual(kit.palette("neon", 1).a, kit.palette("neon", 6).a);
});

test("engines get the palette as hex, rgb and numbers, matching the css colours", () => {
  const p = kit.palette("gameboy", 1);
  assert.match(p.hex.bg, /^#[0-9a-f]{6}$/);
  assert.equal(p.num.bg, parseInt(p.hex.bg.slice(1), 16));
  assert.deepEqual(kit.palette("minimal", 0).rgb.fg.length, 3);
  assert.deepEqual(kit.palette("neon", 0).rgb.fg, [247, 247, 247]); // hsl(0, 0%, 97%)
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
    lerp: (a, b, t) => a + (b - a) * t, glow() {}, poly() {}, burst() {}, shake() {}, flash() {}, sfx() {}, music() {},
    grid: (cols = 80, rows = 25) => ({ cols, rows, cw: 960 / cols, ch: 540 / rows, clear() {}, put() {}, box() {} }),
    clear() {}, rect() {}, circle() {}, line() {}, text() {}, beep() {}, over() { k.ended = true; },
  };
  return k;
}

const games = path.join(__dirname, "..", "games");
const kitGames = fs.readdirSync(games).filter((slug) =>
  JSON.parse(fs.readFileSync(path.join(games, slug, "game.json"), "utf8")).engine === "kit");
for (const slug of kitGames) {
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

test("the key that was down when the round ended does not skip the game over screen", () => {
  const stub = () => new Proxy({}, { get: (o, p) => (p in o ? o[p] : () => undefined), set: (o, p, v) => { o[p] = v; return true; } });
  const on = {}, frames = [], said = [];
  const ctx = stub();
  ctx.fillText = (s) => said.push(s);
  const el = () => ({ dataset: {}, style: { setProperty() {} }, classList: { add() {} }, addEventListener() {}, focus() {},
    getContext: () => ctx });
  const screen = el();
  const box = { console, Math, setInterval() {}, performance: { now: () => 0 }, addEventListener: (n, f) => { on[n] = f; },
    requestAnimationFrame: (f) => frames.push(f), parent: { postMessage() {} },
    document: { body: { ...el(), dataset: { slug: "x" } }, getElementById: () => screen, querySelectorAll: () => [] } };
  box.window = box;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "kit.js"), "utf8"), box);
  let now = 0, dead = false, rounds = 0;
  const frame = (ms = 16) => { now += ms; said.length = 0; frames.shift()(now); };
  const space = () => { on.keydown({ code: "Space", key: " ", preventDefault() {} }); on.keyup({ code: "Space" }); };
  box.Arcade.run({ setup() { rounds++; dead = false; }, update(k) { if (dead) k.over("Crashed"); }, draw() {} });
  frame();
  space(); frame();
  const playing = rounds;
  dead = true; space(); frame(); // dies on the frame Space goes down
  space(); frame(100); // and the player is still tapping
  assert.equal(rounds, playing);
  assert.ok(said.includes("Crashed"));
  space(); frame(800);
  assert.equal(rounds, playing + 1);
});
