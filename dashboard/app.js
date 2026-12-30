// The landing page and dashboard: three live demos, the other templates, and each of your repos' summary.json. Token in memory only.
import { attention, card, fixFor, hashFor, ranAgo, repoOf, reposFromHash, route, summaryUrl, without } from "./logic.js";

const $ = (id) => document.getElementById(id);
let token = "";
let generation = 0; // a newer render wins: an older one that finishes late drops its results

function el(tag, text, attrs = {}) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

async function fetchSummary(repo) {
  const headers = token ? { authorization: `Bearer ${token}`, accept: "application/vnd.github.raw+json" } : {};
  const r = await fetch(summaryUrl(repo, token), { headers, cache: "no-store" });
  if (!r.ok) {
    throw new Error(r.status === 404
      ? `no pivotal-data branch yet (run a job once)${token ? "" : ", or the repo is private (paste a token above)"}`
      : `unreadable (HTTP ${r.status})`);
  }
  return r.json();
}

async function render() {
  const mine = ++generation;
  const repos = reposFromHash(location.hash);
  const needs = $("needs");
  const all = $("repos");
  const results = await Promise.all(repos.map(async (repo) => {
    try { return [repo, await fetchSummary(repo), null]; } catch (e) { return [repo, null, e.message]; }
  }));
  if (mine !== generation) return;
  needs.replaceChildren();
  all.replaceChildren();
  if (!repos.length) needs.append(el("li", "Add a repo above to start."));
  for (const [repo, s, err] of results) {
    const actions = `https://github.com/${repo}/actions`;
    if (err) {
      const never = err.startsWith("no pivotal-data");
      needs.append(row(repo, "", err, actions, never ? fixFor(repo, { never: true }) : null));
    } else {
      for (const a of attention(repo, s)) needs.append(row(repo, a.job, a.text, actions, a.fix));
    }
    const c = card(s, err);
    const runs = el("ul");
    runs.className = "runs";
    for (const r of c.runs) runs.append(el("li", r.text, { title: r.when }));
    const remove = el("a", "remove", { href: "#" });
    remove.addEventListener("click", (e) => {
      e.preventDefault();
      location.hash = hashFor(without(reposFromHash(location.hash), repo));
    });
    all.append(tileEl(repo, `https://github.com/${repo}`, c.line, c.state, c.state, [runs],
      [el("a", "Actions", { href: actions }), el("a", "repo", { href: `https://github.com/${repo}` }), remove]).li);
  }
  if (!needs.children.length) needs.append(el("li", "Nothing needs you."));
}

function row(repo, job, text, href, fix) {
  const li = el("li");
  li.append(el("a", `${repo}${job ? " / " + job : ""}`, { href }), el("span", `: ${text}`));
  if (fix) {
    const step = el("div", "", "");
    step.className = "fix";
    step.append(el("span", "Fix: "), el("a", fix.how, { href: fix.href }));
    li.append(step);
  }
  return li;
}

$("add").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = repoOf($("repo").value);
  $("repo").setCustomValidity(v ? "" : "Write it as owner/repo, or paste the repo's address");
  if (!v) return $("repo").reportValidity();
  location.hash = hashFor([...new Set([...reposFromHash(location.hash), v])]);
  $("repo").value = "";
});
$("repo").addEventListener("input", () => $("repo").setCustomValidity(""));
$("token").addEventListener("change", (e) => { token = e.target.value.trim(); e.target.value = ""; render(); });
$("refresh").addEventListener("click", render);

// One tile, the same on the wall and the dashboard: a title, a line, a state pill, more, and links at the bottom.
function tileEl(title, href, line, stateText, state, more, parts) {
  const li = el("li");
  const body = el("div");
  body.className = "body";
  const pill = el("span", stateText);
  pill.className = `state ${state.replaceAll(" ", "-")}`;
  const links = el("p");
  links.className = "links";
  parts.forEach((a, i) => links.append(...(i ? [" · ", a] : [a])));
  body.append(el("h3"), el("p", line), pill, ...more, links);
  body.firstChild.append(href ? el("a", title, { href }) : document.createTextNode(title));
  li.append(body);
  return { li, pill };
}

async function wall() {
  let entries = [];
  try { entries = await (await fetch("wall.json", { cache: "no-store" })).json(); } catch { return; }
  for (const t of entries) {
    const repo = `https://github.com/${t.repo}`;
    if (!t.picture) {
      const li = el("li");
      li.append(el("a", t.title, { href: repo }), el("p", t.pitch));
      $("more").append(li);
      continue;
    }
    const { li, pill } = tileEl(t.title, repo, t.pitch, "", "", [],
      [el("a", t.see, { href: t.site || repo }), el("a", "Use this template", { href: `${repo}/generate` })]);
    pill.hidden = true;
    const img = el("img", undefined, { src: t.picture, alt: "" });
    img.addEventListener("error", () => img.remove());
    li.prepend(img);
    $("wall").append(li);
    fetch(summaryUrl(t.repo, ""), { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((s) => {
      const ran = ranAgo(s);
      if (!ran) return; // nothing true to say: say nothing
      Object.assign(pill, { hidden: false, textContent: ran.text, className: `state ${ran.ok ? "healthy" : "failing"}` });
    }, () => {});
  }
}

function show() {
  const view = route(location.hash);
  $("home").hidden = view !== "home";
  $("dashboard").hidden = view !== "dashboard";
  if (view === "dashboard") {
    if (/repos=/.test(location.hash)) { // the header keeps your list, or forgets it once you removed the last repo
      $("dash-link").href = reposFromHash(location.hash).length ? location.hash : "#dashboard";
    }
    render();
  }
}
window.addEventListener("hashchange", show);
show();
wall();
