// Tests for the dashboard logic (node --test).
import { test } from "node:test";
import assert from "node:assert/strict";
import { attention, card, counts, hashFor, ranAgo, reposFromHash, route, summaryUrl, tile, without } from "./logic.js";
import { repoOf } from "./logic.js";

test("a pasted address counts as owner/repo", () => {
  for (const v of ["a/b", " https://github.com/a/b ", "github.com/a/b/", "https://github.com/a/b.git", "http://www.github.com/a/b/issues?q=1"]) {
    assert.equal(repoOf(v), "a/b");
  }
  for (const v of ["", "a", "https://example.com/a/b", "a b/c"]) assert.equal(repoOf(v), "");
});

test("repo list comes from the hash and drops junk", () => {
  assert.deepEqual(reposFromHash("#repos=a%2Fb,c/d,../x,a/b"), ["a/b", "c/d"]);
  assert.deepEqual(reposFromHash(""), []);
  assert.deepEqual(reposFromHash(hashFor(["o/r"])), ["o/r"]);
  assert.deepEqual(reposFromHash("#repos=%E0"), []); // a malformed address is an empty list, not an error
});

test("private repos use the API, public ones raw", () => {
  assert.match(summaryUrl("o/r", ""), /raw\.githubusercontent\.com\/o\/r\/pivotal-data/);
  assert.match(summaryUrl("o/r", "t"), /api\.github\.com\/repos\/o\/r\/contents/);
});

test("a missing secret links straight to the new-secret page", () => {
  const a = attention("o/r", { jobs: { k: { last_status: "needs-setup", reason: "add the secret GROQ_API_KEY or GEMINI_API_KEY" } } });
  assert.deepEqual(a[0].secrets, ["GROQ_API_KEY", "GEMINI_API_KEY"]);
  assert.equal(a[0].fix.href, "https://github.com/o/r/settings/secrets/actions/new");
  assert.equal(a[0].fix.how, "Add a repository secret: GROQ_API_KEY or GEMINI_API_KEY");
  // names a job needs together stay together, never turned into alternatives
  const both = attention("o/r", { jobs: { k: { last_status: "needs-setup",
    reason: "add the secret CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID" } } });
  assert.equal(both[0].fix.how, "Add the repository secrets: CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID");
});

test("attention lists failures first and spots stalls", () => {
  const now = Date.parse("2026-12-10T12:00:00Z");
  const s = { jobs: {
    a: { last_status: "ok", every: "1h", last_start: "2026-12-09T05:00:00Z" },
    b: { last_status: "failed", reason: "exit 1" },
    c: { last_status: "deferred" },
    d: { last_status: "ok", queue: { dead: 2, pending: 3 } },
  } };
  const a = attention("o/r", s, now);
  assert.equal(a[0].job, "b");
  assert.ok(a.some((x) => x.job === "a" && x.text.startsWith("stalled")));
  assert.ok(a.some((x) => x.job === "d" && x.text === "2 dead items"));
  assert.deepEqual(counts(s), { jobs: 4, ok: 2, queued: 3 });
});

test("the landing page is the default; the dashboard keeps its old bookmarks", () => {
  assert.equal(route(""), "home");
  assert.equal(route("#dashboard"), "dashboard");
  assert.equal(route("#repos=o%2Fr"), "dashboard");
  assert.equal(route("#dashboard&repos=o%2Fr"), "dashboard");
});

test("a wall tile shows the newest run and how many jobs are ok", () => {
  const s = { updated: "2026-12-17T10:00:00Z", jobs: { a: { last_status: "ok" }, b: { last_status: "failed" } },
    runs: [{ job: "a", status: "ok", end: "2026-12-17T09:00:00Z" }, { job: "b", status: "failed", end: "2026-12-17T09:30:00Z" }] };
  assert.deepEqual(tile(s), { state: "failing", last: "b: failed", when: "2026-12-17T09:30:00Z", ok: 1, jobs: 2 });
  assert.equal(tile({ jobs: { a: { last_status: "ok" } }, runs: [] }).state, "healthy");
  assert.equal(tile(null).state, "not run yet");
  const now = Date.parse("2026-12-17T10:00:00Z");
  const every = (last_start) => tile({ jobs: { a: { last_status: "ok", every: "1h", last_start } } }, now).state;
  assert.equal(every("2025-12-17T10:00:00Z"), "stalled"); // a repo nobody runs any more is not healthy
  assert.equal(every("2026-12-16T22:00:00Z"), "healthy"); // GitHub's own delays are not a fault
  assert.equal(tile({ jobs: { a: { last_status: "needs-setup" } } }).state, "needs setup");
});

test("a dashboard repo is a wall tile with its counts and newest runs", () => {
  const s = { updated: "2026-12-18T10:00:00Z", jobs: { a: { last_status: "ok", queue: { pending: 2 } }, b: { last_status: "ok" } },
    runs: [1, 2, 3, 4, 5, 6].map((i) => ({ job: "a", status: "ok", end: `2026-12-18T0${i}:00:00Z`, pr: i === 6 ? 9 : null })) };
  const c = card(s, null);
  assert.equal(c.state, "healthy");
  assert.equal(c.line, "2/2 jobs ok · 2 items queued · updated 2026-12-18T10:00:00Z");
  assert.equal(c.runs.length, 5);
  assert.deepEqual(c.runs[0], { text: "a: ok (PR #9)", when: "2026-12-18T06:00:00Z" });
  const e = card(null, "no pivotal-data branch yet (run a job once)");
  assert.equal(e.state, "not run yet");
  assert.equal(e.line, "no pivotal-data branch yet (run a job once)");
  assert.deepEqual(e.runs, []);
  assert.equal(card(null, "HTTP 403").state, "unreadable");
});

test("a demo says when it last ran, and nothing when there is nothing to say", () => {
  const now = Date.parse("2026-12-18T12:00:00Z");
  const s = (...runs) => ({ runs: runs.map(([status, end]) => ({ job: "a", status, end })) });
  assert.deepEqual(ranAgo(s(["failed", "2026-12-18T01:00:00Z"], ["ok", "2026-12-18T09:00:00Z"]), now), { ok: true, text: "ran 3 h ago" });
  assert.deepEqual(ranAgo(s(["failed", "2026-12-15T12:00:00Z"]), now), { ok: false, text: "last run failed, 3 days ago" });
  assert.equal(ranAgo(s(["ok", "2026-12-18T11:30:00Z"]), now).text, "ran less than an hour ago");
  assert.equal(ranAgo(s(["ok", "2026-12-18T09:00:00Z"], ["deferred", "2026-12-18T11:00:00Z"]), now).text, "ran 3 h ago");
  assert.equal(ranAgo(s(["waiting", "2026-12-18T11:00:00Z"]), now), null); // it did no work, so it is no proof of life
  assert.equal(ranAgo(s(), now), null);
  assert.equal(ranAgo(null, now), null);
  assert.equal(ranAgo(s(["ok", ""]), now), null);
});

test("a repo can be removed from the dashboard's list", () => {
  assert.deepEqual(without(["a/b", "c/d"], "a/b"), ["c/d"]);
});
