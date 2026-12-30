// Crypt Door: a BBS door game in 80x25 ANSI text. Explore the crypt one step at a time, grab the gold, fight or flee, and take the stairs down.
"use strict";

const COLS = 80, ROWS = 25, MW = 78, MH = 19, TOP_ROW = 3;
let map, seen, me, foes, loot, depth, gold, hp, log, held, wait, g;

function carve(k) {
  map = Array.from({ length: MH }, () => Array(MW).fill("#"));
  seen = Array.from({ length: MH }, () => Array(MW).fill(false));
  const rooms = [];
  for (let tries = 0; tries < 60 && rooms.length < 8; tries++) {
    const w = k.randInt(6, 14), h = k.randInt(3, 6), x = k.randInt(1, MW - w - 2), y = k.randInt(1, MH - h - 2);
    if (rooms.some((r) => x < r.x + r.w + 2 && r.x < x + w + 2 && y < r.y + r.h + 2 && r.y < y + h + 2)) continue;
    rooms.push({ x, y, w, h, cx: x + (w >> 1), cy: y + (h >> 1) });
    for (let j = y; j < y + h; j++) for (let i = x; i < x + w; i++) map[j][i] = ".";
  }
  for (let n = 1; n < rooms.length; n++) { // join each room to the one before with an L-shaped corridor
    const a = rooms[n - 1], b = rooms[n];
    for (let i = Math.min(a.cx, b.cx); i <= Math.max(a.cx, b.cx); i++) map[a.cy][i] = ".";
    for (let j = Math.min(a.cy, b.cy); j <= Math.max(a.cy, b.cy); j++) map[j][b.cx] = ".";
  }
  return rooms;
}

function level(k) {
  let rooms = carve(k);
  while (rooms.length < 3) rooms = carve(k);
  me = { x: rooms[0].cx, y: rooms[0].cy };
  const last = rooms[rooms.length - 1];
  map[last.cy][last.cx] = ">";
  foes = []; loot = [];
  const free = () => {
    for (let tries = 0; ; tries++) {
      const r = k.pick(rooms.slice(1)), x = k.randInt(r.x, r.x + r.w - 1), y = k.randInt(r.y, r.y + r.h - 1);
      if (tries > 400 || map[y][x] === "." && !foes.some((f) => f.x === x && f.y === y) && !loot.some((l) => l.x === x && l.y === y)) return { x, y };
    }
  };
  for (let i = 0; i < 5 + depth; i++) loot.push({ ...free(), kind: "$", n: k.randInt(5, 15) * depth });
  if (k.rand() < 0.6) loot.push({ ...free(), kind: "♥", n: 1 });
  for (let i = 0; i < 2 + depth; i++) {
    const kind = k.pick(depth > 2 ? ["g", "s", "W"] : ["g", "s"]);
    foes.push({ ...free(), kind, hp: kind === "W" ? 3 : kind === "g" ? 2 : 1, name: { g: "goblin", s: "snake", W: "wraith" }[kind] });
  }
  say(depth === 1 ? "You enter the crypt. Find the stairs > to go deeper." : `Depth ${depth}. The air grows colder.`);
}

function nextToFloor(x, y) {
  for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) if ((map[y + j] || [])[x + i] && map[y + j][x + i] !== "#") return true;
  return false;
}

function say(text) { log = [text, ...log].slice(0, 2); }

function look() {
  for (let j = -6; j <= 6; j++) for (let i = -9; i <= 9; i++) {
    const x = me.x + i, y = me.y + j;
    if (x >= 0 && y >= 0 && x < MW && y < MH && i * i / 81 + j * j / 36 <= 1) seen[y][x] = true;
  }
}

function step(k, dx, dy) {
  const x = me.x + dx, y = me.y + dy;
  if (map[y][x] === "#") return;
  const foe = foes.find((f) => f.x === x && f.y === y);
  if (foe) {
    foe.hp--;
    k.sfx("hit"); k.shake(4);
    if (foe.hp <= 0) { foes = foes.filter((f) => f !== foe); k.addScore(10 * depth); say(`You slay the ${foe.name}!`); }
    else say(`You hit the ${foe.name}.`);
  } else {
    me.x = x; me.y = y;
    const item = loot.find((l) => l.x === x && l.y === y);
    if (item) {
      loot = loot.filter((l) => l !== item);
      if (item.kind === "$") { gold += item.n; k.addScore(item.n); k.sfx("coin"); say(`You found ${item.n} gold!`); }
      else { hp = Math.min(5, hp + 2); k.sfx("power"); say("A healing draught. You feel better."); }
    }
    if (map[y][x] === ">") { depth++; k.addScore(50 * depth); k.sfx("select"); k.flash(k.pal.ansi[9], 0.3); level(k); look(); return; }
  }
  for (const f of foes) { // every foe within sight closes in; a neighbour strikes instead
    const ax = me.x - f.x, ay = me.y - f.y;
    if (Math.abs(ax) <= 1 && Math.abs(ay) <= 1) {
      if (k.rand() < (f.kind === "W" ? 0.75 : 0.55)) { hp--; k.sfx("hit"); k.flash(k.pal.ansi[4], 0.2); say(`The ${f.name} bites you!`); }
      continue;
    }
    if (Math.abs(ax) > 9 || Math.abs(ay) > 6 || (f.kind === "s" && k.rand() < 0.5)) continue;
    const nx = f.x + Math.sign(ax), ny = f.y + Math.sign(ay);
    for (const [tx, ty] of [[nx, ny], [nx, f.y], [f.x, ny]]) {
      if (map[ty][tx] !== "#" && !(tx === me.x && ty === me.y) && !foes.some((o) => o.x === tx && o.y === ty)) { f.x = tx; f.y = ty; break; }
    }
  }
  look();
  if (hp <= 0) k.over(`Slain on depth ${depth}`);
}

Arcade.run({
  title: "Crypt Door",
  hud: false, // the door draws the score in its own status bar
  setup(k) {
    g = k.grid(COLS, ROWS);
    depth = 1; gold = 0; hp = 5; log = []; held = null; wait = 0;
    level(k); look();
  },
  update(k, dt) {
    const dirs = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] };
    const name = Object.keys(dirs).find((d) => k.key[d]);
    if (!name) { held = null; return; }
    if (k.pressed(name) || held !== name) { held = name; wait = 0.28; step(k, ...dirs[name]); return; }
    wait -= dt;
    if (wait <= 0) { wait = 0.09; step(k, ...dirs[name]); } // hold a key to keep walking
  },
  draw(k) {
    const A = k.pal.ansi;
    g.clear(A[0]);
    g.put(0, 0, " ".repeat(COLS), A[15], A[1]);
    g.put(1, 0, "▓▒░ CRYPT DOOR ░▒▓", A[14], A[1]);
    g.put(21, 0, "Node 1", A[11], A[1]);
    g.put(30, 0, `Depth ${depth}`, A[15], A[1]);
    g.put(41, 0, `Gold ${gold}`, A[14], A[1]);
    g.put(53, 0, `Score ${k.score}`, A[10], A[1]);
    g.put(67, 0, "HP " + "♥".repeat(Math.max(0, hp)) + "·".repeat(Math.max(0, 5 - hp)), A[12], A[1]);
    g.put(0, 1, "─".repeat(COLS), A[8]);
    g.box(0, TOP_ROW - 1, COLS, MH + 2, A[8]);
    for (let y = 0; y < MH; y++) for (let x = 0; x < MW; x++) {
      if (!seen[y][x] || (map[y][x] === "#" && !nextToFloor(x, y))) continue;
      const near = Math.abs(x - me.x) <= 9 && Math.abs(y - me.y) <= 6;
      const c = map[y][x];
      g.put(x + 1, y + TOP_ROW, c === "#" ? "▒" : c === ">" ? ">" : "·", c === ">" ? A[11] : c === "#" ? (near ? A[6] : A[8]) : (near ? A[7] : A[8]));
    }
    for (const l of loot) if (seen[l.y][l.x]) g.put(l.x + 1, l.y + TOP_ROW, l.kind, l.kind === "$" ? A[14] : A[13]);
    for (const f of foes) {
      if (Math.abs(f.x - me.x) <= 9 && Math.abs(f.y - me.y) <= 6) g.put(f.x + 1, f.y + TOP_ROW, f.kind, { g: A[10], s: A[2], W: A[13] }[f.kind]);
    }
    g.put(me.x + 1, me.y + TOP_ROW, "@", A[15], Math.floor(k.t * 3) % 2 ? A[4] : A[0]);
    g.put(1, ROWS - 2, (log[0] || "").padEnd(76), A[15]);
    g.put(1, ROWS - 1, (log[1] || "").padEnd(76), A[8]);
  },
});
