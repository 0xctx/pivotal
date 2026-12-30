// Hyperlane: a synthwave racer in three.js. Switch lanes, jump the low walls, grab the orbs, and outrun the sunset as the road speeds up.
"use strict";

const P = Arcade.pal, LANES = [-2.2, 0, 2.2];
const renderer = new THREE.WebGLRenderer({ canvas: Arcade.screen, antialias: true });
renderer.setSize(960, 540, false);
const scene = new THREE.Scene();
scene.background = new THREE.Color(P.bg);
scene.fog = new THREE.Fog(P.bg, 20, 70);
const camera = new THREE.PerspectiveCamera(62, 960 / 540, 0.1, 200);
camera.position.set(0, 2.4, 6.5);
camera.lookAt(0, 0.8, -12);

// The road: a glowing grid that scrolls, two edge rails, and a striped sun on the horizon.
const grid = new THREE.GridHelper(80, 40, new THREE.Color(P.a), new THREE.Color(P.b));
grid.position.z = -30;
scene.add(grid);
for (let x = -15.6; x <= 15.6; x += 2.4) { // lines running to the horizon; the two road edges brightest
  const edge = Math.abs(Math.abs(x) - 3.6) < 0.1;
  const rail = new THREE.Mesh(new THREE.BoxGeometry(edge ? 0.08 : 0.03, 0.02, 120), new THREE.MeshBasicMaterial({ color: edge ? P.a : P.b }));
  rail.position.set(x, 0.03, -50);
  scene.add(rail);
}
const sun = new THREE.Mesh(new THREE.CircleGeometry(16, 48), new THREE.MeshBasicMaterial({ color: P.c, fog: false }));
sun.position.set(0, 9, -120);
scene.add(sun);
for (let i = 0; i < 6; i++) {
  const bar = new THREE.Mesh(new THREE.PlaneGeometry(36, 0.5 + i * 0.35), new THREE.MeshBasicMaterial({ color: P.bg, fog: false }));
  bar.position.set(0, 7 - i * 2.2, -119);
  scene.add(bar);
}

// The ship: a low-poly arrow with bright edges.
const shipGeo = new THREE.ConeGeometry(0.55, 1.6, 3);
shipGeo.rotateX(-Math.PI / 2);
shipGeo.scale(1.3, 0.45, 1); // a flat wedge
const ship = new THREE.Mesh(shipGeo, new THREE.MeshBasicMaterial({ color: P.d, transparent: true, opacity: 0.5 }));
ship.add(new THREE.LineSegments(new THREE.EdgesGeometry(shipGeo), new THREE.LineBasicMaterial({ color: P.fg })));
scene.add(ship);

const boxGeo = new THREE.BoxGeometry(1.7, 1.1, 0.8), lowGeo = new THREE.BoxGeometry(1.9, 0.45, 0.5);
const orbGeo = new THREE.IcosahedronGeometry(0.35, 0);
let things = [], lane = 1, x = 0, y = 0, vy = 0, speed = 0, dist = 0, score = 0, spawn = 0, mode = "title";

function edged(geo, color) {
  const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.35 }));
  m.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({ color })));
  return m;
}

function add(kind, laneIndex, z) {
  const m = kind === "wall" ? edged(boxGeo, P.a) : kind === "low" ? edged(lowGeo, P.d) : edged(orbGeo, P.c);
  m.position.set(LANES[laneIndex], kind === "wall" ? 0.55 : kind === "low" ? 0.22 : 0.8, z);
  scene.add(m);
  things.push({ kind, lane: laneIndex, m });
}

function start() {
  for (const t of things) scene.remove(t.m);
  things = []; lane = 1; x = 0; y = 0; vy = 0; speed = 14; dist = 0; score = 0; spawn = 0.5; mode = "play";
  Arcade.banner(""); Arcade.music(true); Arcade.sfx("select");
}

function crash() {
  mode = "over";
  Arcade.music(false); Arcade.sfx("boom");
  const best = Arcade.over(score);
  Arcade.banner("WRECKED", `Score ${score} · Best ${Arcade.best}${best ? " · NEW BEST!" : ""} · Space to race again`);
}

Arcade.banner("HYPERLANE", "← → switch lanes · Space jumps the low walls · press Space");
Arcade.hud("");
let last = 0;
renderer.setAnimationLoop((now) => {
  const dt = Math.min(0.05, (now - last) / 1000 || 0);
  last = now;
  const hit = Arcade.tapped; // each press once, even a tap shorter than a frame
  for (const k of ["left", "right", "up"]) if (mode !== "play") hit(k); // presses on the title do not carry into a race
  if (mode !== "play" && hit("action")) start();
  else if (mode === "play") {
    if (hit("left")) { lane = Math.max(0, lane - 1); Arcade.sfx("blip"); }
    if (hit("right")) { lane = Math.min(2, lane + 1); Arcade.sfx("blip"); }
    if ((hit("action") || hit("up")) && y === 0) { vy = 7.5; Arcade.sfx("jump"); }
    speed += dt * 0.45;
    dist += speed * dt;
    score = Math.floor(dist / 4);
    spawn -= dt;
    if (spawn <= 0) { // a row ahead: a wall, a low wall to jump, or orbs; never all three lanes walled
      const open = Math.floor(Arcade.rand() * 3);
      for (let i = 0; i < 3; i++) {
        const r = Arcade.rand();
        if (i === open) { if (r < 0.5) add("orb", i, -80); }
        else if (r < 0.45) add("wall", i, -80);
        else if (r < 0.7) add("low", i, -80);
      }
      spawn = Math.max(0.42, 1.3 - speed * 0.025);
    }
  }
  x += (LANES[lane] - x) * Math.min(1, dt * 12);
  vy -= 22 * dt;
  y = Math.max(0, y + vy * dt);
  if (y === 0) vy = 0;
  ship.position.set(x, 0.45 + y, 2);
  ship.rotation.z = (LANES[lane] - x) * -0.25;
  const move = mode === "play" ? speed * dt : speed * 0.15 * dt;
  grid.position.z = -30 + ((grid.position.z + 30 + move) % 2);
  for (const t of things) {
    t.m.position.z += move;
    t.m.rotation.y += t.kind === "orb" ? dt * 3 : 0;
    if (mode !== "play" || t.got || Math.abs(t.m.position.z - 2) > 0.6 || t.lane !== lane) continue;
    if (t.kind === "orb") { t.got = true; t.m.visible = false; dist += 40; Arcade.sfx("coin"); }
    else if (t.kind === "wall" || y < 0.5) crash();
  }
  things = things.filter((t) => t.m.position.z < 10 || (scene.remove(t.m), false));
  if (mode === "play") Arcade.hud(`${score}`);
  sun.rotation.z += dt * 0.05;
  renderer.render(scene, camera);
});
