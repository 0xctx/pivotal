// The tracker page: one card per series with its latest value, change, a line chart with hover, and a table view.
import { change, fmt, inRange, layout } from "./chart.js";

const NS = "http://www.w3.org/2000/svg";
const W = 520, H = 200, BOX = { left: 48, right: 508, top: 12, bottom: 176 };
let data = null;
let days = 30;

function el(tag, text, attrs = {}) {
  const e = document.createElement(tag);
  if (text) e.textContent = text;
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

function svg(tag, attrs = {}) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

function when(t) {
  return new Date(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function chart(s, points) {
  const wrap = el("div", "", { class: "chart" });
  if (points.length < 2) {
    wrap.append(el("p", points.length ? "First reading taken. The line starts with the next one." : "No readings in this range yet.", { class: "empty" }));
    return wrap;
  }
  const L = layout(points, BOX);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${s.title} over time` });
  for (const [i, t] of L.ticks.entries()) {
    const y = L.y(t);
    root.append(svg("line", { x1: BOX.left, x2: BOX.right, y1: y, y2: y, class: "rule" }));
    const label = svg("text", { x: BOX.left - 6, y: y + 4, class: "tick", "text-anchor": "end" });
    label.textContent = L.labels[i];
    root.append(label);
  }
  for (const [i, anchor] of [[0, "start"], [points.length - 1, "end"]]) {
    const label = svg("text", { x: L.xs[i], y: H - 4, class: "tick", "text-anchor": anchor });
    label.textContent = when(points[i][0]);
    root.append(label);
  }
  root.append(svg("path", { d: L.path, class: "line" }));
  const last = points.length - 1;
  root.append(svg("circle", { cx: L.xs[last], cy: L.ys[last], r: 4, class: "dot" }));
  const cross = svg("line", { y1: BOX.top, y2: BOX.bottom, class: "cross", visibility: "hidden" });
  const mark = svg("circle", { r: 5, class: "dot ring", visibility: "hidden" });
  root.append(cross, mark);
  const tip = el("div", "", { class: "tip", hidden: "" });
  const hit = svg("rect", { x: BOX.left, y: 0, width: BOX.right - BOX.left, height: H, class: "hit" });
  const show = (clientX) => {
    const r = root.getBoundingClientRect();
    const px = ((clientX - r.left) / r.width) * W;
    let i = 0;
    for (let j = 1; j < L.xs.length; j++) if (Math.abs(L.xs[j] - px) < Math.abs(L.xs[i] - px)) i = j;
    cross.setAttribute("x1", L.xs[i]); cross.setAttribute("x2", L.xs[i]); cross.setAttribute("visibility", "visible");
    mark.setAttribute("cx", L.xs[i]); mark.setAttribute("cy", L.ys[i]); mark.setAttribute("visibility", "visible");
    tip.textContent = `${when(points[i][0])} · ${fmt(points[i][1])}${s.unit ? " " + s.unit : ""}`;
    tip.hidden = false;
    tip.style.left = `${(L.xs[i] / W) * 100}%`;
  };
  const hide = () => { cross.setAttribute("visibility", "hidden"); mark.setAttribute("visibility", "hidden"); tip.hidden = true; };
  hit.addEventListener("pointermove", (e) => show(e.clientX));
  hit.addEventListener("pointerleave", hide);
  root.append(hit);
  wrap.append(root, tip);
  return wrap;
}

function table(s, points) {
  const t = el("table", "", { class: "data" });
  const head = el("tr");
  head.append(el("th", "Time"), el("th", s.unit ? `Value (${s.unit})` : "Value"));
  t.append(head);
  for (const [time, v] of points.slice(-50).reverse()) {
    const tr = el("tr");
    tr.append(el("td", when(time)), el("td", fmt(v)));
    t.append(tr);
  }
  return t;
}

function card(s) {
  const points = inRange(s.points, days);
  const c = el("article", "", { class: "card", id: s.id });
  const head = el("div", "", { class: "head" });
  head.append(el("h2", s.title));
  const lastPoint = s.points[s.points.length - 1];
  const big = el("p", lastPoint ? `${fmt(lastPoint[1])}${s.unit ? " " + s.unit : ""}` : "–", { class: "big" });
  const pct = change(s.points, days || 36500);
  if (pct !== null) {
    const up = pct >= 0;
    big.append(el("span", `${up ? "▲" : "▼"} ${Math.abs(pct).toFixed(1)}%`, { class: `delta ${up ? "up" : "down"}` }));
  }
  head.append(big);
  c.append(head, chart(s, points));
  const foot = el("p", "", { class: "foot" });
  const toggle = el("button", "Table", { type: "button" });
  let tableEl = null;
  toggle.addEventListener("click", () => {
    if (tableEl) { tableEl.remove(); tableEl = null; toggle.textContent = "Table"; return; }
    tableEl = table(s, points); foot.after(tableEl); toggle.textContent = "Hide table";
  });
  foot.append(toggle, el("a", "Source", { href: s.source }));
  if (s.error) foot.append(el("span", `⚠ Last reading failed: ${s.error}`, { class: "warn" }));
  c.append(foot);
  return c;
}

function render() {
  const grid = document.getElementById("grid");
  grid.replaceChildren(...data.series.map(card));
}

function notes() {
  if (data.note?.lines?.length) {
    const n = document.getElementById("note");
    n.append(el("h2", `This week, read by AI (${data.note.date})`));
    for (const line of data.note.lines) n.append(el("p", line));
    n.hidden = false;
  }
  if (data.alerts?.length) {
    const a = document.getElementById("alerts");
    a.append(el("h2", "Latest alerts"));
    const ul = el("ul");
    for (const x of data.alerts) ul.append(el("li", `⚠ ${when(x.time)}: ${x.text}`));
    a.append(ul);
    a.hidden = false;
  }
}

for (const b of document.querySelectorAll("[data-range]")) {
  b.addEventListener("click", () => {
    days = Number(b.dataset.range);
    for (const o of document.querySelectorAll("[data-range]")) o.classList.toggle("on", o === b);
    render();
  });
}

try {
  data = JSON.parse(document.getElementById("data").textContent);
  notes();
  render();
} catch {
  document.getElementById("grid").textContent = "The data on this page could not be read.";
}
