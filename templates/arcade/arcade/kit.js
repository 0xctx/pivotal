// The Arcade kit every game runs on: canvas, keys and touch buttons, seeded colours per style, sound, score and replay.
"use strict";

(function () {
  const W = 960, H = 540;

  // Palette families by style. A game's seed (its issue and requester) turns the hue, so two games in one style differ.
  const FAMILIES = {
    neon:     { bg: [250, 40, 8],  fg: [0, 0, 96],   accents: [[0, 100, 60], [60, 100, 60], [120, 100, 60], [180, 100, 60]], font: "'Courier New', monospace" },
    pixel:    { bg: [230, 30, 14], fg: [50, 90, 88], accents: [[10, 80, 55], [100, 60, 50], [200, 80, 60], [45, 95, 55]], font: "monospace", pixel: true },
    paper:    { bg: [42, 45, 92],  fg: [220, 30, 18], accents: [[5, 70, 50], [210, 70, 42], [140, 45, 38], [35, 85, 50]], font: "Georgia, serif" },
    pastel:   { bg: [300, 60, 96], fg: [260, 25, 30], accents: [[340, 80, 78], [190, 70, 72], [50, 90, 72], [270, 70, 80]], font: "'Trebuchet MS', sans-serif" },
    terminal: { bg: [140, 30, 5],  fg: [130, 90, 62], accents: [[130, 90, 55], [90, 90, 55], [170, 80, 50], [50, 90, 55]], font: "'Courier New', monospace" },
  };

  function hash(text) {
    let h = 2166136261;
    for (const ch of String(text)) h = Math.imul(h ^ ch.codePointAt(0), 16777619);
    return h >>> 0;
  }

  function rng(seed) {
    let a = seed >>> 0 || 1;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function familyOf(style, seed) {
    const s = String(style || "").toLowerCase();
    const names = Object.keys(FAMILIES);
    const named = names.find((n) => s.includes(n));
    return named || names[seed % names.length];
  }

  function palette(style, seed) {
    const name = familyOf(style, seed);
    const f = FAMILIES[name];
    const turn = (seed % 7) * 25 - 75; // -75..75 degrees
    const hsl = ([h, sat, l], t) => `hsl(${(h + t + 360) % 360} ${sat}% ${l}%)`;
    const accents = f.accents.map((c) => hsl(c, turn));
    return { family: name, bg: hsl(f.bg, turn / 3), fg: hsl(f.fg, 0), a: accents[0], b: accents[1], c: accents[2],
             d: accents[3], font: f.font, pixel: !!f.pixel };
  }

  const api = { W, H, hash, rng, palette, familyOf };
  if (typeof module !== "undefined") module.exports = api;
  if (typeof document === "undefined") return;

  function run(game) {
    const body = document.body;
    const seed = hash(`${body.dataset.issue || 0}:${body.dataset.by || ""}:${body.dataset.slug || ""}`);
    const pal = palette(body.dataset.style, seed);
    const canvas = document.getElementById("screen");
    const ctx = canvas.getContext("2d");
    canvas.width = W; canvas.height = H;
    if (pal.pixel) { ctx.imageSmoothingEnabled = false; canvas.classList.add("pixel"); }
    body.style.setProperty("--game-bg", pal.bg);
    body.style.setProperty("--game-fg", pal.fg);
    body.style.setProperty("--game-a", pal.a);

    const key = { left: false, right: false, up: false, down: false, action: false };
    const edge = new Set();
    const KEYS = { ArrowLeft: "left", KeyA: "left", ArrowRight: "right", KeyD: "right", ArrowUp: "up", KeyW: "up",
                   ArrowDown: "down", KeyS: "down", Space: "action", Enter: "action", KeyZ: "action" };
    const set = (name, down) => {
      if (down && !key[name]) edge.add(name);
      key[name] = down;
    };
    addEventListener("keydown", (e) => { if (KEYS[e.code]) { set(KEYS[e.code], true); e.preventDefault(); } });
    addEventListener("keyup", (e) => { if (KEYS[e.code]) set(KEYS[e.code], false); });
    for (const b of document.querySelectorAll("[data-key]")) {
      const name = b.dataset.key;
      b.addEventListener("pointerdown", (e) => { set(name, true); e.preventDefault(); });
      for (const ev of ["pointerup", "pointerleave", "pointercancel"]) b.addEventListener(ev, () => set(name, false));
    }
    canvas.addEventListener("pointerdown", () => set("action", true));
    canvas.addEventListener("pointerup", () => set("action", false));

    let audio = null;
    const memory = {};
    const store = {  // a sandboxed frame has no storage; the best score then lasts for the visit
      get: (key) => { try { return localStorage.getItem(key); } catch { return memory[key]; } },
      set: (key, v) => { try { localStorage.setItem(key, v); } catch { memory[key] = v; } },
    };
    const bestKey = `arcade-best-${body.dataset.slug || "game"}`;
    const k = {
      W, H, ctx, pal, key, t: 0, score: 0,
      best: Number(store.get(bestKey) || 0),
      rand: rng(seed),
      pressed: (name) => edge.has(name),
      randInt: (lo, hi) => lo + Math.floor(k.rand() * (hi - lo + 1)),
      pick: (list) => list[Math.floor(k.rand() * list.length)],
      clamp: (v, lo, hi) => Math.max(lo, Math.min(hi, v)),
      dist: (a, b) => Math.hypot(a.x - b.x, a.y - b.y),
      addScore: (n) => { k.score += n; },
      clear: (color) => { ctx.fillStyle = color || pal.bg; ctx.fillRect(0, 0, W, H); },
      rect: (x, y, w, h, color) => { ctx.fillStyle = color || pal.fg; ctx.fillRect(x, y, w, h); },
      circle: (x, y, r, color) => { ctx.fillStyle = color || pal.fg; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); },
      line: (x1, y1, x2, y2, color, width) => {
        ctx.strokeStyle = color || pal.fg; ctx.lineWidth = width || 2;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      },
      text: (s, x, y, opts = {}) => {
        ctx.fillStyle = opts.color || pal.fg;
        ctx.font = `${opts.bold ? "bold " : ""}${opts.size || 24}px ${pal.font}`;
        ctx.textAlign = opts.align || "left";
        ctx.textBaseline = "middle";
        ctx.fillText(String(s), x, y);
      },
      beep: (freq = 440, dur = 0.08, type = "square") => {
        try {
          audio = audio || new AudioContext();
          const o = audio.createOscillator(), g = audio.createGain();
          o.type = type; o.frequency.value = freq;
          g.gain.setValueAtTime(0.08, audio.currentTime);
          g.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + dur);
          o.connect(g).connect(audio.destination); o.start(); o.stop(audio.currentTime + dur);
        } catch { /* no sound is fine */ }
      },
      over: (message) => {
        if (mode !== "play") return;
        mode = "over"; overText = message || "Game over";
        if (k.score > k.best) { k.best = k.score; store.set(bestKey, String(k.best)); }
        k.beep(150, 0.4, "sawtooth");
      },
    };

    let mode = "title", overText = "", last = performance.now();
    const title = body.dataset.title || game.title || "Game";
    const controls = body.dataset.controls || "Arrows or WASD to move, Space to act";
    const start = () => { k.score = 0; k.t = 0; k.rand = rng(seed + Math.floor(Math.random() * 1e9)); game.setup?.(k); mode = "play"; };

    function frame(now) {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      if (mode === "play") {
        k.t += dt;
        game.update?.(k, dt);
        game.draw?.(k);
        k.text(`${k.score}`, W - 24, 30, { align: "right", size: 26, bold: true });
      } else {
        k.clear();
        const big = mode === "title" ? title : overText;
        k.text(big, W / 2, H / 2 - 60, { align: "center", size: 54, bold: true, color: pal.a });
        k.text(mode === "title" ? controls : `Score ${k.score} · Best ${k.best}`, W / 2, H / 2 + 10, { align: "center", size: 24 });
        if (Math.floor(now / 500) % 2) k.text("Press Space or tap to play", W / 2, H / 2 + 70, { align: "center", size: 22, color: pal.b });
        if (edge.has("action")) start();
      }
      edge.clear();
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  window.Arcade = { ...api, run };

  // A game runs only in an opaque origin, as the sandboxed frame of its page gives it (no same origin: it cannot
  // reach the page, storage or the network). Opened on its own, or framed by another site without the sandbox,
  // play.html shows a link to the game page instead of running the game.
  addEventListener("DOMContentLoaded", () => {
    if (self.origin !== "null") {
      document.body.classList.add("direct");
      return;
    }
    const s = document.createElement("script");
    s.src = "game.js";
    document.body.append(s);
    window.focus();
  });
})();
