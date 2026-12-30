// Dashboard logic with no DOM: parse the repo list, fetch URLs, and decide which jobs need a person. Tested by node.

export const REPO = /^[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}$/;

// "owner/repo" from what a person typed or pasted, such as the repo's address; "" when it is neither.
export function repoOf(text) {
  const v = text.trim().replace(/^(https?:\/\/)?(www\.)?github\.com\//, "").split(/[?#]/)[0].split("/").slice(0, 2).join("/");
  return REPO.test(v.replace(/\.git$/, "")) ? v.replace(/\.git$/, "") : "";
}

export function reposFromHash(hash) {
  const m = /repos=([^&]*)/.exec(hash || "");
  if (!m) return [];
  let text;
  try { text = decodeURIComponent(m[1]); } catch { return []; }
  return [...new Set(text.split(",").map((s) => s.trim()).filter((s) => REPO.test(s)))];
}

export function hashFor(repos) {
  return "#repos=" + encodeURIComponent(repos.join(","));
}

export function summaryUrl(repo, token) {
  return token
    ? `https://api.github.com/repos/${repo}/contents/summary.json?ref=pivotal-data`
    : `https://raw.githubusercontent.com/${repo}/pivotal-data/summary.json`;
}

const EVERY = { m: 60e3, h: 3600e3, d: 86400e3 };

export function everyMs(every) {
  const m = /^(\d+)([mhd])$/.exec(every || "");
  return m ? Number(m[1]) * EVERY[m[2]] : 0;
}

// The secret names a "needs setup" reason asks for, such as "add the secret GROQ_API_KEY or GEMINI_API_KEY".
export function secretsIn(reason) {
  return [...new Set((reason || "").match(/\b[A-Z][A-Z0-9_]{2,63}\b/g) || [])];
}

// The page where a person fixes an entry, and what to click there.
// The engine writes "add the secret A, B or C": a comma joins secrets needed together, "or" joins alternatives,
// so the list is shown as the engine wrote it.
export function fixFor(repo, entry) {
  if (entry.secrets?.length) {
    const names = /add the secrets? (.+)$/.exec(entry.reason || "")?.[1] || entry.secrets.join(", ");
    return { href: `https://github.com/${repo}/settings/secrets/actions/new`,
             how: names.includes(",") ? `Add the repository secrets: ${names}` : `Add a repository secret: ${names}` };
  }
  if (entry.never) {
    return { href: `https://github.com/${repo}/actions/workflows/pivotal.yml`,
             how: "Open Actions > pivotal > Run workflow, and run any job once" };
  }
  return { href: `https://github.com/${repo}/actions`, how: "Open the last run" };
}

// What a person should look at, most urgent first. Each entry: {repo, job, level, text, fix}.
export function attention(repo, summary, now = Date.now()) {
  const out = [];
  for (const [job, s] of Object.entries(summary?.jobs || {})) {
    const add = (level, text, extra = {}) => {
      const e = { repo, job, level, text, ...extra };
      e.fix = fixFor(repo, e);
      out.push(e);
    };
    if (s.last_status === "failed") add(3, `failed: ${s.reason || "see the run"}`);
    else if (s.last_status === "needs-setup") {
      add(3, `needs setup: ${s.reason || ""}`, { secrets: secretsIn(s.reason), reason: s.reason || "" });
    }
    else if (s.last_status === "deferred") add(1, `waits, and tries again on its own: ${s.reason || "a provider limit"}`);
    const dead = s.queue?.dead || 0;
    if (dead) add(2, `${dead} dead items`);
    if (stalled(s, now)) {
      add(2, "stalled: no run for over twice its interval (schedules pause after 60 days without repo activity)");
    }
  }
  return out.sort((a, b) => b.level - a.level);
}

// A job with an interval that has gone quiet. GitHub starts scheduled runs late, by up to half a day, so a missed
// interval counts only once a full day has passed on top of two of them.
export function stalled(s, now = Date.now()) {
  const every = everyMs(s.every);
  const last = Date.parse(s.last_start || "");
  return Boolean(every && last && now - last > 2 * every + 86400e3);
}

export function counts(summary) {
  const c = { jobs: 0, ok: 0, queued: 0 };
  for (const s of Object.values(summary?.jobs || {})) {
    c.jobs += 1;
    if (s.last_status === "ok") c.ok += 1;
    c.queued += (s.queue?.pending || 0) + (s.queue?.failed || 0);
  }
  return c;
}

// Which view a hash shows: the landing page, or the dashboard (old "#repos=" bookmarks still open the dashboard).
export function route(hash) {
  return /^#dashboard\b|(^#|&)repos=/.test(hash || "") ? "dashboard" : "home";
}

// The landing page's one line per demo: how long ago its newest run ended, and whether that run was ok.
export function ranAgo(summary, now = Date.now()) {
  const ends = (summary?.runs || []).filter((r) => ["ok", "failed"].includes(r.status)).map((r) => ({ at: Date.parse(r.end || ""), ok: r.status !== "failed" }))
    .filter((r) => r.at <= now).sort((a, b) => b.at - a.at);
  if (!ends.length) return null;
  const h = Math.floor((now - ends[0].at) / 3600e3);
  const ago = h < 1 ? "less than an hour ago" : h < 48 ? `${h} h ago` : `${Math.floor(h / 24)} days ago`;
  return { ok: ends[0].ok, text: ends[0].ok ? `ran ${ago}` : `last run failed, ${ago}` };
}

// One tile from a public summary.json: overall state, the newest run, and the ok count.
export function tile(summary, now = Date.now()) {
  if (!summary) return { state: "not run yet", last: "", when: "", ok: 0, jobs: 0 };
  const st = Object.values(summary.jobs || {}).map((s) => s.last_status);
  const state = st.includes("failed") ? "failing" : st.includes("needs-setup") ? "needs setup"
    : Object.values(summary.jobs || {}).some((s) => stalled(s, now)) ? "stalled" : "healthy";
  const runs = [...(summary.runs || [])].sort((a, b) => (a.end || a.start || "").localeCompare(b.end || b.start || ""));
  const r = runs[runs.length - 1];
  const c = counts(summary);
  return { state, last: r ? `${r.job}: ${r.status}` : "", when: r ? r.end || r.start || "" : "", ok: c.ok, jobs: c.jobs };
}

// One dashboard tile for your repo: the wall tile's state, a counts line, and the five newest runs.
export function card(summary, err) {
  if (!summary) {
    return { state: err && err.startsWith("no pivotal-data") ? "not run yet" : "unreadable", line: err || "", runs: [] };
  }
  const c = counts(summary);
  const runs = [...(summary.runs || [])].sort((a, b) => (b.end || b.start || "").localeCompare(a.end || a.start || ""))
    .slice(0, 5).map((r) => ({ text: `${r.job}: ${r.status}${r.pr ? ` (PR #${r.pr})` : ""}`, when: r.end || r.start || "" }));
  return { state: tile(summary).state, line: `${c.ok}/${c.jobs} jobs ok · ${c.queued} items queued · updated ${summary.updated || "?"}`, runs };
}

export function without(repos, repo) {
  return repos.filter((r) => r !== repo);
}
