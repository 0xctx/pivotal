// Comet Dodge, the demo game: slide left and right, dodge falling comets, grab stars. Shows the whole kit API.
"use strict";

let ship, comets, stars, spawn;

Arcade.run({
  title: "Comet Dodge",
  setup(k) {
    ship = { x: k.W / 2, y: k.H - 60, r: 18 };
    comets = [];
    stars = [];
    spawn = 0;
  },
  update(k, dt) {
    const speed = 420;
    if (k.key.left) ship.x -= speed * dt;
    if (k.key.right) ship.x += speed * dt;
    ship.x = k.clamp(ship.x, ship.r, k.W - ship.r);

    spawn -= dt;
    if (spawn <= 0) {
      const level = 1 + k.t / 20;
      comets.push({ x: k.randInt(20, k.W - 20), y: -30, r: k.randInt(12, 26), v: k.randInt(160, 260) * level });
      if (k.rand() < 0.3) stars.push({ x: k.randInt(20, k.W - 20), y: -20, r: 10, v: 180 });
      spawn = Math.max(0.18, 0.7 - k.t / 60);
    }
    for (const c of comets) c.y += c.v * dt;
    for (const s of stars) s.y += s.v * dt;
    comets = comets.filter((c) => c.y < k.H + 40);
    stars = stars.filter((s) => {
      if (k.dist(s, ship) < s.r + ship.r) { k.addScore(10); k.beep(880, 0.06); return false; }
      return s.y < k.H + 20;
    });
    if (comets.some((c) => k.dist(c, ship) < c.r + ship.r - 4)) k.over("Crashed!");
    k.addScore(dt * 5 > k.rand() ? 1 : 0);
  },
  draw(k) {
    k.clear();
    for (const c of comets) { k.circle(c.x, c.y, c.r, k.pal.a); k.line(c.x, c.y - c.r, c.x, c.y - c.r * 3, k.pal.c, 3); }
    for (const s of stars) k.circle(s.x, s.y, s.r, k.pal.b);
    k.circle(ship.x, ship.y, ship.r, k.pal.fg);
    k.rect(ship.x - 4, ship.y + ship.r - 2, 8, 10, k.pal.d);
  },
});
