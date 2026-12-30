// Starhop: orbit a planet, tap to leap, and get caught by the next one's gravity. Quick hops chain a combo; linger and your planet goes supernova.
"use strict";

let planets, me, cam, trail, dust, rocks, pops, stars, hops, combo, sinceCatch, lastTop;

function newPlanet(k, x, y, level) {
  const r = k.randInt(16, 30) - Math.min(8, level * 0.3);
  const spin = (1.5 + Math.min(1.8, level * 0.07)) * (k.rand() < 0.5 ? -1 : 1);
  return {
    x, y, x0: x, r,
    g: r + Math.max(36, 74 - level * 1.6), // the gravity ring that catches you
    spin,
    sway: level > 7 && k.rand() < 0.45 ? k.randInt(50, 70 + Math.min(90, level * 4)) : 0,
    phase: k.rand() * 6.3,
    color: k.pick([k.pal.a, k.pal.b, k.pal.c, k.pal.d]),
    fuse: (Math.PI * 2 / Math.abs(spin)) * Math.max(1.05, 1.6 - level * 0.025), // orbit this long and it blows
    held: 0, dead: false,
  };
}

function addAbove(k) {
  const prev = planets[planets.length - 1];
  const level = hops + planets.length;
  let x;
  do x = k.randInt(110, k.W - 110); while (Math.abs(x - prev.x0) < 130 || Math.abs(x - prev.x0) > 430);
  const p = newPlanet(k, x, prev.y - k.randInt(175, 235), level);
  planets.push(p);
  const n = k.randInt(3, 5); // a trail of stardust along the leap between the two
  for (let i = 1; i <= n; i++) {
    const t = i / (n + 1);
    dust.push({ x: k.lerp(prev.x0, x, t) + k.randInt(-30, 30), y: k.lerp(prev.y, p.y, t) + k.randInt(-25, 25), got: false });
  }
  if (level > 14 && k.rand() < 0.5) {
    const left = k.rand() < 0.5;
    rocks.push({ x: k.randInt(0, k.W), y: k.lerp(prev.y, p.y, 0.5), vx: (left ? 1 : -1) * k.randInt(70, 140), r: k.randInt(9, 15) });
  }
}

function pop(k, x, y, text, color) { pops.push({ x, y, text, color: color || k.pal.fg, t: 1 }); }

Arcade.run({
  title: "Starhop",
  setup(k) {
    hops = 0; combo = 1; sinceCatch = 0; trail = []; dust = []; rocks = []; pops = [];
    planets = [newPlanet(k, k.W / 2, 0, 0)];
    planets[0].fuse = 6;
    for (let i = 0; i < 4; i++) addAbove(k);
    me = { on: planets[0], a: Math.PI / 2, ro: planets[0].r + 30, x: 0, y: 0, vx: 0, vy: 0 };
    cam = -k.H * 0.72;
    lastTop = 0;
    stars = Array.from({ length: 90 }, () => ({ x: k.rand() * k.W, y: k.rand() * k.H, z: 0.2 + k.rand() * 0.8 }));
    k.music(true);
  },
  update(k, dt) {
    for (const p of planets) p.x = p.x0 + Math.sin(k.t * 1.3 + p.phase) * p.sway;
    sinceCatch += dt;
    if (me.on) {
      const p = me.on;
      me.a += p.spin * dt;
      me.ro = k.lerp(me.ro, p.r + 30, Math.min(1, dt * 4));
      me.x = p.x + Math.cos(me.a) * me.ro;
      me.y = p.y + Math.sin(me.a) * me.ro;
      p.held += dt;
      if (p.held > p.fuse) {
        p.dead = true;
        k.burst(p.x, p.y - cam, p.color, 60, 420); k.shake(18); k.flash("#ffffff", 0.4); k.sfx("boom");
        return k.over("Supernova!");
      }
      if (k.pressed("action")) {
        const dir = Math.sign(p.spin);
        me.vx = -Math.sin(me.a) * dir * 540;
        me.vy = Math.cos(me.a) * dir * 540;
        me.from = p; me.on = null;
        combo = sinceCatch < 0.9 ? Math.min(8, combo + 1) : 1;
        if (combo > 1) pop(k, me.x, me.y - 20, `combo x${combo}`, k.pal.c);
        k.sfx("jump");
      }
    } else {
      me.x += me.vx * dt;
      me.y += me.vy * dt;
      for (const p of planets) {
        if (p === me.from || p.dead || k.dist(me, p) > p.g) continue;
        me.on = p; me.ro = k.dist(me, p);
        me.a = Math.atan2(me.y - p.y, me.x - p.x);
        const turn = (me.x - p.x) * me.vy - (me.y - p.y) * me.vx; // orbit the way you came in
        p.spin = Math.abs(p.spin) * (turn >= 0 ? 1 : -1);
        if (p.y < lastTop) {
          lastTop = p.y; hops++;
          const pts = 10 * combo;
          k.addScore(pts); pop(k, p.x, p.y - p.g - 10, `+${pts}`, k.pal.b);
          if (hops % 10 === 0) { k.flash(k.pal.c, 0.3); k.sfx("power"); pop(k, p.x, p.y - p.g - 40, `${hops} planets!`, k.pal.c); }
          else k.sfx("coin");
        }
        sinceCatch = 0;
        k.burst(me.x, me.y - cam, p.color, 18, 180); k.shake(4);
        break;
      }
      const sy = me.y - cam;
      if (me.x < -30 || me.x > k.W + 30 || sy > k.H + 30 || sy < -60) { k.sfx("hit"); return k.over("Lost in space"); }
    }
    for (const d of dust) {
      if (!d.got && Math.hypot(d.x - me.x, d.y - me.y) < 22) {
        d.got = true; k.addScore(2 * combo); k.sfx("blip"); k.burst(d.x, d.y - cam, k.pal.d, 6, 90);
      }
    }
    for (const r of rocks) {
      r.x += r.vx * dt;
      if (r.x < -40) r.x = k.W + 40;
      if (r.x > k.W + 40) r.x = -40; // rocks wrap round the sides
      if (Math.hypot(r.x - me.x, r.y - me.y) < r.r + 6) {
        k.burst(me.x, me.y - cam, k.pal.a, 40, 300); k.shake(14); k.sfx("boom");
        return k.over("Hit by a rock");
      }
    }
    const target = (me.on ? me.on.y : me.y) - k.H * 0.68;
    cam = Math.min(cam, k.lerp(cam, target, Math.min(1, dt * 3)));
    while (planets[planets.length - 1].y > cam - k.H * 0.6) addAbove(k);
    planets = planets.filter((p) => p.y < cam + k.H + 200 || p === me.on);
    dust = dust.filter((d) => d.y < cam + k.H + 60);
    rocks = rocks.filter((r) => r.y < cam + k.H + 60);
    trail.push({ x: me.x, y: me.y });
    if (trail.length > 26) trail.shift();
    for (const p of pops) { p.t -= dt; p.y -= 40 * dt; }
    pops = pops.filter((p) => p.t > 0);
  },
  draw(k) {
    k.clear();
    const ctx = k.ctx;
    for (const s of stars) { // three depths of stars drifting at their own pace
      const y = (((s.y - cam * s.z * 0.25) % k.H) + k.H) % k.H;
      ctx.globalAlpha = 0.3 + s.z * 0.6;
      k.rect(s.x, y, s.z * 2.4, s.z * 2.4, k.pal.fg);
    }
    ctx.globalAlpha = 1;
    for (const d of dust) {
      if (d.got) continue;
      const tw = 3 + Math.sin(k.t * 8 + d.x) * 1.5;
      k.glow(12, k.pal.d);
      k.poly([[d.x, d.y - cam - tw * 2], [d.x + tw, d.y - cam], [d.x, d.y - cam + tw * 2], [d.x - tw, d.y - cam]], k.pal.d);
    }
    for (const p of planets) {
      if (p.dead) continue;
      const y = p.y - cam;
      ctx.setLineDash([6, 10]);
      ctx.lineDashOffset = -k.t * 30 * Math.sign(p.spin);
      ctx.globalAlpha = me.on === p ? 0.25 : 0.5;
      k.glow(0);
      ctx.strokeStyle = p.color; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(p.x, y, p.g, 0, Math.PI * 2); ctx.stroke();
      ctx.setLineDash([]); ctx.globalAlpha = 1;
      k.glow(26, p.color);
      k.circle(p.x, y, p.r, p.color);
      k.glow(0);
      k.circle(p.x - p.r * 0.3, y - p.r * 0.3, p.r * 0.35, "rgba(255,255,255,0.35)");
      if (me.on === p) { // the fuse: the arc left before it blows
        const left = 1 - p.held / p.fuse;
        ctx.strokeStyle = left < 0.3 ? k.pal.a : k.pal.fg; ctx.lineWidth = 4;
        ctx.beginPath(); ctx.arc(p.x, y, p.r + 9, -Math.PI / 2, -Math.PI / 2 + left * Math.PI * 2); ctx.stroke();
        if (left < 0.3 && Math.floor(k.t * 10) % 2) k.circle(p.x, y, p.r + 3, "rgba(255,255,255,0.25)");
      }
    }
    for (const r of rocks) {
      k.glow(10, k.pal.a);
      k.poly([0, 1, 2, 3, 4, 5].map((i) => [r.x + Math.cos(i + k.t) * r.r, r.y - cam + Math.sin(i + k.t) * r.r * 0.8]), k.pal.a);
    }
    k.glow(0);
    for (let i = 1; i < trail.length; i++) {
      ctx.globalAlpha = i / trail.length;
      k.line(trail[i - 1].x, trail[i - 1].y - cam, trail[i].x, trail[i].y - cam, k.pal.b, 1 + (i / trail.length) * 6);
    }
    ctx.globalAlpha = 1;
    k.glow(22, k.pal.fg);
    k.circle(me.x, me.y - cam, 7, k.pal.fg);
    k.glow(0);
    for (const p of pops) {
      ctx.globalAlpha = Math.min(1, p.t * 2);
      k.text(p.text, p.x, p.y - cam, { align: "center", size: 22, bold: true, color: p.color });
    }
    ctx.globalAlpha = 1;
    if (combo > 1) k.text(`x${combo}`, 24, 32, { size: 28, bold: true, color: k.pal.c });
    if (hops === 0 && k.t < 4) {
      k.text("TAP to leap · land in the next ring", k.W / 2, k.H - 40, { align: "center", size: 22, color: k.pal.b });
    }
  },
});
