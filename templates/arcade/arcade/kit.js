// The Arcade runtime every game runs on: seeded styles, controls and touch, juice (particles, shake, sound, music), text mode, score and sharing.
"use strict";

(function () {
  const W = 960, H = 540;

  // The 16 colours of a DOS or BBS screen, in their usual order (black, blue, green, cyan, red, magenta, brown, grey,
  // then the bright eight). The ansi style draws with them; every style has them in pal.ansi.
  const ANSI = ["#000000", "#0000aa", "#00aa00", "#00aaaa", "#aa0000", "#aa00aa", "#aa5500", "#aaaaaa",
                "#555555", "#5555ff", "#55ff55", "#55ffff", "#ff5555", "#ff55ff", "#ffff55", "#ffffff"];

  // Style families. bg, fg and accents are [hue, saturation, lightness]; a game's seed (its issue, requester and
  // folder) turns the hue, so two games in one style still differ. fixed keeps a style's real colours (a Game Boy is
  // green). glow lights shapes up; crt lays scanlines over the screen; pixel keeps edges sharp; outline draws shapes
  // as lines.
  const FAMILIES = {
    neon:      { bg: [250, 45, 7],  fg: [0, 0, 97],    accents: [[320, 100, 62], [185, 100, 55], [55, 100, 60], [265, 100, 70]], font: "'Trebuchet MS', sans-serif", glow: true },
    synthwave: { bg: [270, 60, 9],  fg: [40, 100, 85], accents: [[320, 100, 60], [190, 100, 55], [35, 100, 60], [280, 90, 65]], font: "'Trebuchet MS', sans-serif", glow: true },
    pixel:     { bg: [230, 30, 13], fg: [50, 90, 88],  accents: [[10, 85, 58], [100, 65, 50], [200, 85, 60], [45, 95, 55]], font: "monospace", pixel: true },
    gameboy:   { bg: [80, 60, 78],  fg: [110, 50, 14], accents: [[95, 45, 56], [105, 40, 34], [110, 50, 14], [95, 45, 56]], font: "monospace", pixel: true, fixed: true, crt: true },
    vector:    { bg: [0, 0, 2],     fg: [0, 0, 95],    accents: [[160, 100, 60], [50, 100, 60], [200, 100, 65], [0, 100, 65]], font: "'Courier New', monospace", glow: true, crt: true, outline: true },
    ansi:      { bg: [0, 0, 0],     fg: [0, 0, 67],    accents: [[180, 100, 50], [300, 100, 67], [60, 100, 67], [120, 100, 67]], font: "'Courier New', monospace", fixed: true, crt: true },
    terminal:  { bg: [140, 30, 5],  fg: [130, 90, 62], accents: [[130, 90, 55], [90, 90, 55], [170, 80, 50], [50, 90, 55]], font: "'Courier New', monospace", crt: true, glow: true },
    paper:     { bg: [42, 45, 92],  fg: [220, 30, 18], accents: [[5, 70, 50], [210, 70, 42], [140, 45, 38], [35, 85, 50]], font: "Georgia, serif", outline: true },
    pastel:    { bg: [300, 60, 96], fg: [260, 25, 30], accents: [[340, 80, 78], [190, 70, 72], [50, 90, 72], [270, 70, 80]], font: "'Trebuchet MS', sans-serif" },
    minimal:   { bg: [220, 15, 97], fg: [220, 25, 12], accents: [[220, 90, 55], [10, 85, 58], [160, 60, 42], [40, 95, 52]], font: "system-ui, sans-serif" },
    lowpoly:   { bg: [205, 60, 82], fg: [230, 35, 18], accents: [[15, 85, 60], [165, 55, 45], [45, 90, 58], [330, 60, 62]], font: "system-ui, sans-serif" },
  };
  // Other words a request may use for a style.
  const ALIASES = { "8-bit": "pixel", "8bit": "pixel", "retro": "pixel", "game boy": "gameboy", "bbs": "ansi",
                    "door": "ansi", "dos": "ansi", "text": "terminal", "crt": "terminal", "outrun": "synthwave",
                    "80s": "synthwave", "wireframe": "vector", "3d": "lowpoly", "low-poly": "lowpoly",
                    "low poly": "lowpoly", "modern": "minimal", "clean": "minimal", "sketch": "paper",
                    "hand-drawn": "paper", "cute": "pastel", "kawaii": "pastel" };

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
    if (named) return named;
    const alias = Object.keys(ALIASES).find((a) => s.includes(a));
    return alias ? ALIASES[alias] : names[seed % names.length];
  }

  function palette(style, seed) {
    const name = familyOf(style, seed);
    const f = FAMILIES[name];
    const turn = f.fixed ? 0 : (seed % 7) * 25 - 75; // -75..75 degrees
    const hsl = ([h, sat, l], t) => `hsl(${(h + t + 360) % 360}, ${sat}%, ${l}%)`; // commas, so engines read it too
    const accents = f.accents.map((c) => hsl(c, turn));
    const parts = { bg: [f.bg, turn / 3], fg: [f.fg, 0], a: [f.accents[0], turn], b: [f.accents[1], turn],
                    c: [f.accents[2], turn], d: [f.accents[3], turn] };
    const rgb = {}, hex = {}, num = {};
    for (const [k, [[h, sat, l], t]] of Object.entries(parts)) { // the same colours as engines like them
      rgb[k] = toRgb((h + t + 360) % 360, sat / 100, l / 100);
      num[k] = (rgb[k][0] << 16) | (rgb[k][1] << 8) | rgb[k][2];
      hex[k] = "#" + num[k].toString(16).padStart(6, "0");
    }
    return { family: name, bg: hsl(f.bg, turn / 3), fg: hsl(f.fg, 0), a: accents[0], b: accents[1], c: accents[2],
             d: accents[3], hex, rgb, num, ansi: ANSI.slice(), font: f.font, pixel: !!f.pixel, glow: !!f.glow,
             crt: !!f.crt, outline: !!f.outline };
  }

  function toRgb(h, s, l) { // HSL to [r, g, b] in 0..255
    const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
    const f = (n) => l - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1));
    return [f(0), f(8), f(4)].map((v) => Math.round(v * 255));
  }

  const SFX = { // name: [start Hz, end Hz, seconds, wave, with noise]
    coin: [880, 1760, 0.12, "square"], jump: [300, 700, 0.15, "square"], hit: [220, 60, 0.18, "sawtooth"],
    boom: [120, 30, 0.5, "sawtooth", true], power: [300, 1200, 0.4, "triangle"], blip: [660, 660, 0.05, "square"],
    lose: [440, 80, 0.7, "sawtooth"], select: [520, 780, 0.08, "triangle"],
  };

  const api = { W, H, ANSI, FAMILIES, SFX, hash, rng, palette, familyOf };
  if (typeof module !== "undefined") module.exports = api;
  if (typeof document === "undefined") return;

  // ---- The frame, shared by kit games and engine games ----
  const body = document.body;
  const screen = document.getElementById("screen");
  const seed = hash(`${body.dataset.issue || 0}:${body.dataset.by || ""}:${body.dataset.slug || ""}`);
  const pal = palette(body.dataset.style, seed);
  body.style.setProperty("--game-bg", pal.bg);
  if (pal.pixel) screen.classList.add("pixel");
  if (pal.crt) body.classList.add("crt");

  const memory = {};
  const store = { // a sandboxed frame has no storage; the best score then lasts for the visit
    get: (key) => { try { return localStorage.getItem(key); } catch { return memory[key]; } },
    set: (key, v) => { try { localStorage.setItem(key, v); } catch { memory[key] = v; } },
  };
  const bestKey = `arcade-best-${body.dataset.slug || "game"}`;
  let best = Number(store.get(bestKey) || 0);

  // A round ended: keep the best, and tell the game page, which offers to share the score. Only numbers cross.
  function finish(score) {
    const n = Math.max(0, Math.min(1e9, Math.floor(Number(score) || 0)));
    const isBest = n > best;
    if (isBest) { best = n; store.set(bestKey, String(best)); }
    try { parent.postMessage({ arcade: "over", score: n, best }, "*"); } catch { /* not framed */ }
    return isBest;
  }

  // Keys and touch. A kit game reads `key`; an engine game hears the touch buttons as real key events on the screen.
  const key = { left: false, right: false, up: false, down: false, action: false };
  const edge = new Set(), taps = new Set(); // edge: a kit game's presses this frame; taps: an engine game's, until read
  let typed = "";
  const KEYS = { ArrowLeft: "left", KeyA: "left", ArrowRight: "right", KeyD: "right", ArrowUp: "up", KeyW: "up",
                 ArrowDown: "down", KeyS: "down", Space: "action", Enter: "action", KeyZ: "action" };
  const SYNTH = { left: ["ArrowLeft", 37], right: ["ArrowRight", 39], up: ["ArrowUp", 38], down: ["ArrowDown", 40],
                  action: ["Space", 32, " "] };
  let kitGame = false;
  const set = (name, down) => {
    if (down && !key[name]) { edge.add(name); taps.add(name); }
    key[name] = down;
  };
  function press(name, down) {
    if (kitGame) return set(name, down);
    const [code, keyCode, k] = SYNTH[name];
    const ev = new KeyboardEvent(down ? "keydown" : "keyup", { key: k || code, code, bubbles: true, cancelable: true });
    for (const p of ["keyCode", "which"]) Object.defineProperty(ev, p, { get: () => keyCode });
    screen.dispatchEvent(ev);
  }
  addEventListener("keydown", (e) => { // real keys, and an engine game's touch buttons as they bubble up
    if (KEYS[e.code]) set(KEYS[e.code], true);
    // keep arrows and Space from scrolling the game page; not for Phaser, which skips a key already handled
    if (KEYS[e.code] && body.dataset.engine !== "phaser") e.preventDefault();
    if (audio) ac(); // a key is a gesture: sound made before one starts now
    if (kitGame && e.key.length === 1) typed += e.key;
  });
  addEventListener("keyup", (e) => { if (KEYS[e.code]) set(KEYS[e.code], false); });
  for (const b of document.querySelectorAll("[data-key]")) {
    const name = b.dataset.key;
    b.addEventListener("pointerdown", (e) => { if (audio) ac(); press(name, true); e.preventDefault(); });
    for (const ev of ["pointerup", "pointerleave", "pointercancel"]) b.addEventListener(ev, () => press(name, false));
  }
  screen.tabIndex = 0;
  screen.addEventListener("pointerdown", () => { screen.focus(); if (audio) ac(); if (kitGame) set("action", true); });
  screen.addEventListener("pointerup", () => { if (kitGame) set("action", false); });

  // Sound: effects and a chiptune loop seeded per game, made on the fly (no files).
  let audio = null, musicOn = false, musicNext = 0, musicStep = 0;
  function ac() {
    try {
      audio = audio || new AudioContext();
      if (audio.state === "suspended") audio.resume();
    } catch { audio = null; }
    return audio;
  }
  function tone(f0, f1, dur, type = "square", vol = 0.07, at = 0, noise = false) {
    const a = ac();
    if (!a) return;
    const t = a.currentTime + at, g = a.createGain();
    g.gain.setValueAtTime(vol, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    g.connect(a.destination);
    if (noise) {
      const buf = a.createBuffer(1, Math.floor(a.sampleRate * dur), a.sampleRate), d = buf.getChannelData(0);
      for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
      const n = a.createBufferSource();
      n.buffer = buf; n.connect(g); n.start(t);
    }
    const o = a.createOscillator();
    o.type = type;
    o.frequency.setValueAtTime(f0, t);
    o.frequency.exponentialRampToValueAtTime(Math.max(20, f1), t + dur);
    o.connect(g); o.start(t); o.stop(t + dur);
  }
  const sfx = (name) => { const s = SFX[name] || SFX.blip; tone(s[0], s[1], s[2], s[3], s[4] ? 0.12 : 0.07, 0, !!s[4]); };
  const SCALES = [[0, 3, 5, 7, 10], [0, 2, 4, 7, 9], [0, 2, 3, 7, 8], [0, 4, 7, 11, 14]];
  const mr = rng(seed ^ 0x9e3779b9);
  const scale = SCALES[seed % SCALES.length], root = 110 * 2 ** ((seed % 7) / 12), tempo = 0.13 + (seed % 4) * 0.015;
  const riff = Array.from({ length: 16 }, () => (mr() < 0.75 ? scale[Math.floor(mr() * scale.length)] : null));
  const bass = [0, 0, scale[3] - 12, scale[2] - 12];
  function musicTick() {
    if (!musicOn || !audio) return;
    while (musicNext < audio.currentTime + 0.25) {
      const at = musicNext - audio.currentTime, i = musicStep % 16, n = riff[i];
      if (n !== null) { const f = root * 2 * 2 ** (n / 12); tone(f, f, tempo * 0.9, "square", 0.025, at); }
      if (i % 4 === 0) { const f = root / 2 * 2 ** (bass[(musicStep >> 4) % 4] / 12); tone(f, f, tempo * 3.5, "triangle", 0.06, at); }
      musicNext += tempo;
      musicStep++;
    }
  }

  // ---- Kit games: Arcade.run({ setup, update, draw }) ----
  function run(game) {
    kitGame = true;
    const ctx = screen.getContext("2d");
    screen.width = W; screen.height = H;
    if (pal.pixel) ctx.imageSmoothingEnabled = false;
    let parts = [], shake = 0, flash = null, last = performance.now(), mode = "title", overText = "", overAt = 0, newBest = false;
    const k = {
      W, H, ctx, pal, key, t: 0, score: 0, best, typed: "",
      rand: rng(seed),
      pressed: (name) => edge.has(name),
      randInt: (lo, hi) => lo + Math.floor(k.rand() * (hi - lo + 1)),
      pick: (list) => list[Math.floor(k.rand() * list.length)],
      clamp: (v, lo, hi) => Math.max(lo, Math.min(hi, v)),
      lerp: (a, b, t) => a + (b - a) * t,
      dist: (a, b) => Math.hypot(a.x - b.x, a.y - b.y),
      addScore: (n) => { k.score += n; },
      glow: (on, color) => { ctx.shadowBlur = on ? (typeof on === "number" ? on : 18) : 0; ctx.shadowColor = color || pal.a; },
      clear: (color) => {
        ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.shadowBlur = 0;
        ctx.fillStyle = color || pal.bg; ctx.fillRect(0, 0, W, H); ctx.restore();
      },
      rect: (x, y, w, h, color) => {
        if (pal.outline) { ctx.strokeStyle = color || pal.fg; ctx.lineWidth = 2; ctx.strokeRect(x, y, w, h); return; }
        ctx.fillStyle = color || pal.fg; ctx.fillRect(x, y, w, h);
      },
      circle: (x, y, r, color) => {
        ctx.beginPath(); ctx.arc(x, y, Math.max(0, r), 0, Math.PI * 2);
        if (pal.outline) { ctx.strokeStyle = color || pal.fg; ctx.lineWidth = 2; ctx.stroke(); return; }
        ctx.fillStyle = color || pal.fg; ctx.fill();
      },
      line: (x1, y1, x2, y2, color, width) => {
        ctx.strokeStyle = color || pal.fg; ctx.lineWidth = width || 2; ctx.lineCap = "round";
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      },
      poly: (points, color, fill = !pal.outline) => {
        ctx.beginPath();
        points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
        ctx.closePath();
        if (fill) { ctx.fillStyle = color || pal.fg; ctx.fill(); } else { ctx.strokeStyle = color || pal.fg; ctx.lineWidth = 2; ctx.stroke(); }
      },
      text: (s, x, y, opts = {}) => {
        ctx.fillStyle = opts.color || pal.fg;
        ctx.font = `${opts.bold ? "bold " : ""}${opts.size || 24}px ${opts.font || pal.font}`;
        ctx.textAlign = opts.align || "left";
        ctx.textBaseline = "middle";
        ctx.fillText(String(s), x, y);
      },
      burst: (x, y, color, count = 16, speed = 220) => {
        for (let i = 0; i < count; i++) {
          const a = Math.random() * Math.PI * 2, v = speed * (0.3 + Math.random());
          parts.push({ x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 0.4 + Math.random() * 0.5,
                       r: 2 + Math.random() * 3, color: color || pal.a });
        }
      },
      shake: (power = 8) => { shake = Math.max(shake, power); },
      flash: (color, seconds = 0.15) => { flash = { color: color || pal.fg, t: seconds, max: seconds }; },
      beep: (freq = 440, seconds = 0.08, type = "square") => tone(freq, freq, seconds, type),
      sfx,
      music: (on = true) => window.Arcade.music(on),
      grid: (cols = 80, rows = 25) => {
        const cw = W / cols, ch = H / rows, font = `${Math.floor(ch * 0.9)}px 'Courier New', monospace`;
        const g = {
          cols, rows, cw, ch,
          clear: (bg) => k.clear(bg || pal.ansi[0]),
          put: (col, row, s, fg, bg) => {
            const str = String(s);
            if (bg) { ctx.fillStyle = bg; ctx.fillRect(col * cw, row * ch, cw * str.length, ch); }
            ctx.fillStyle = fg || pal.ansi[7]; ctx.font = font; ctx.textAlign = "left"; ctx.textBaseline = "middle";
            for (let i = 0; i < str.length; i++) ctx.fillText(str[i], (col + i) * cw + cw * 0.05, row * ch + ch / 2);
          },
          box: (col, row, w, h, fg, bg) => {
            g.put(col, row, "╔" + "═".repeat(w - 2) + "╗", fg, bg);
            for (let r = 1; r < h - 1; r++) g.put(col, row + r, "║" + " ".repeat(w - 2) + "║", fg, bg);
            g.put(col, row + h - 1, "╚" + "═".repeat(w - 2) + "╝", fg, bg);
          },
        };
        return g;
      },
      over: (message) => {
        if (mode !== "play") return;
        mode = "over"; overText = message || "Game over"; overAt = last;
        newBest = finish(k.score);
        k.best = best;
        sfx("lose");
      },
    };
    const title = body.dataset.title || game.title || "Game";
    const controls = body.dataset.controls || "Arrows or WASD to move, Space to act";
    const start = () => {
      k.score = 0; k.t = 0; parts = []; shake = 0; flash = null;
      k.rand = rng(seed + Math.floor(Math.random() * 1e9));
      ac();
      game.setup?.(k);
      mode = "play";
    };
    const overlay = (big, small, hint) => {
      ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.shadowBlur = 0;
      ctx.globalAlpha = 0.72; ctx.fillStyle = pal.bg; ctx.fillRect(0, 0, W, H); ctx.globalAlpha = 1;
      if (pal.glow) k.glow(24, pal.a);
      k.text(big, W / 2, H / 2 - 64, { align: "center", size: 60, bold: true, color: pal.a });
      k.glow(false);
      k.text(small, W / 2, H / 2 + 6, { align: "center", size: 24 });
      if (Math.floor(performance.now() / 500) % 2) k.text(hint, W / 2, H / 2 + 70, { align: "center", size: 22, color: pal.b });
      ctx.restore();
    };
    try { game.setup?.(k); } catch { /* the title then shows without the game behind it */ }
    function frame(now) {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      k.typed = typed;
      typed = "";
      if (mode === "play") {
        k.t += dt;
        game.update?.(k, dt);
        parts = parts.filter((p) => (p.life -= dt) > 0);
        for (const p of parts) { p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= 0.98; p.vy = p.vy * 0.98 + 300 * dt; }
      }
      shake = Math.max(0, shake - 40 * dt);
      ctx.save();
      if (shake) ctx.translate((Math.random() - 0.5) * shake * 2, (Math.random() - 0.5) * shake * 2);
      try { game.draw?.(k); } catch (e) { if (mode === "play") throw e; }
      for (const p of parts) { ctx.globalAlpha = Math.min(1, p.life / 0.4); k.circle(p.x, p.y, p.r, p.color); }
      ctx.globalAlpha = 1;
      k.glow(false);
      ctx.restore();
      if (flash) {
        flash.t -= dt;
        ctx.globalAlpha = Math.max(0, flash.t / flash.max) * 0.6; ctx.fillStyle = flash.color; ctx.fillRect(0, 0, W, H);
        ctx.globalAlpha = 1;
        if (flash.t <= 0) flash = null;
      }
      if (mode === "play") {
        if (game.hud !== false) k.text(`${k.score}`, W - 24, 32, { align: "right", size: 28, bold: true });
      } else if (mode === "title") {
        overlay(title, controls, "Press Space or tap to play");
        if (edge.has("action")) start();
      } else {
        overlay(overText, `Score ${k.score} · Best ${k.best}${newBest ? " · NEW BEST!" : ""}`, "Space or tap to play again");
        if (edge.has("action") && now - overAt > 600) start(); // a tap meant for the game does not skip the score
      }
      edge.clear();
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  // Words over an engine game's screen, for engines without text of their own: a line of HUD, and a banner.
  const hudEl = document.getElementById("hud"), bannerEl = document.getElementById("banner");
  function hud(text) { hudEl.textContent = String(text ?? ""); }
  function banner(big, small) {
    bannerEl.hidden = !big;
    bannerEl.firstElementChild.textContent = String(big ?? "");
    bannerEl.lastElementChild.textContent = String(small ?? "");
  }
  body.style.setProperty("--game-fg", pal.fg);
  body.style.setProperty("--game-a", pal.a);

  window.Arcade = {
    ...api, run, pal, seed, screen, press, key, hud, banner, rand: rng(seed), sfx,
    tapped: (name) => taps.delete(name), // true once per press, however short, for a game that reads keys each frame
    music: (on = true) => {
      musicOn = !!on;
      if (on && ac()) { musicNext = audio.currentTime + 0.05; musicStep = 0; }
    },
    get best() { return best; },
    over: (score) => finish(score), // an engine game calls this when a round ends, with its score
  };
  setInterval(musicTick, 100); // an engine game's music keeps time without the kit's frame loop

  // A game runs only in an opaque origin, as the sandboxed frame of its page gives it (no same origin: it cannot
  // reach the page, storage or the network). Opened on its own, or framed by another site without the sandbox,
  // play.html shows a link to the game page instead of running the game. An engine has loaded before this file.
  addEventListener("DOMContentLoaded", () => {
    if (self.origin !== "null") {
      body.classList.add("direct");
      return;
    }
    const s = document.createElement("script");
    s.src = "game.js";
    body.append(s);
    window.focus();
    screen.focus();
  });
})();
