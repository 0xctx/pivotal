// Pure chart helpers for the tracker page: range filtering, nice axis ticks, number formats and the SVG line path.

export function inRange(points, days, now = Date.now()) {
  if (!days) return points;
  const from = now - days * 86400000;
  return points.filter(([t]) => Date.parse(t) >= from);
}

export function niceTicks(lo, hi, count = 4) {
  if (!(hi - lo > Math.max(Math.abs(lo), Math.abs(hi)) * 1e-9)) { // equal, or apart by a rounding error
    const pad = Math.abs(lo) * 0.05 || 1;
    lo -= pad; hi += pad;
  }
  const raw = (hi - lo) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const start = Math.floor(lo / step) * step;
  const ticks = [];
  for (let i = 0; i <= 12 && (!i || start + (i - 1) * step < hi); i++) ticks.push(Number((start + i * step).toPrecision(12)));
  return ticks;
}

// A value read short. With the axis step, it keeps the digits that tell one tick from the next.
export function fmt(v, step = 0) {
  const a = Math.abs(v);
  if (step) {
    const [scale, unit] = a >= 1e9 ? [1e9, "B"] : a >= 1e6 ? [1e6, "M"] : a >= 1e4 ? [1e3, "k"] : [1, ""];
    let digits = 0;
    while (digits < 9 && Math.abs((step / scale) * 10 ** digits - Math.round((step / scale) * 10 ** digits)) > 1e-6) digits++;
    return (v / scale).toFixed(digits) + unit;
  }
  if (a && a < 1) return String(Number(v.toPrecision(3)));
  if (a >= 1e9) return `${(v / 1e9).toFixed(a >= 1e10 ? 0 : 1)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(a >= 1e7 ? 0 : 1)}M`;
  if (a >= 1e4) return `${(v / 1e3).toFixed(a >= 1e5 ? 0 : 1)}k`;
  return Number.isInteger(v) ? String(v) : String(Number(v.toFixed(a >= 100 ? 0 : 2)));
}

export function change(points, days, now = Date.now()) {
  if (points.length < 2) return null;
  const last = points[points.length - 1];
  const from = now - days * 86400000;
  const base = points.find(([t]) => Date.parse(t) >= from) || points[0];
  if (base === last || base[1] === 0) return null;
  return ((last[1] - base[1]) / Math.abs(base[1])) * 100;
}

// Map points to the plot box. Returns {x, y, ticks, labels, path, xs, ys}.
export function layout(points, box) {
  const ts = points.map(([t]) => Date.parse(t));
  const vs = points.map(([, v]) => v);
  const ticks = niceTicks(Math.min(...vs), Math.max(...vs));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const t0 = Math.min(...ts), t1 = Math.max(...ts);
  const x = (t) => box.left + (t1 > t0 ? ((t - t0) / (t1 - t0)) * (box.right - box.left) : (box.right - box.left) / 2);
  const y = (v) => box.bottom - ((v - lo) / (hi - lo || 1)) * (box.bottom - box.top);
  const xs = ts.map(x), ys = vs.map(y);
  const path = xs.map((px, i) => `${i ? "L" : "M"}${px.toFixed(1)},${ys[i].toFixed(1)}`).join("");
  return { x, y, ticks, labels: ticks.map((v) => fmt(v, ticks[1] - ticks[0])), path, xs, ys };
}
