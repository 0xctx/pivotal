// Tests for the tick Worker (node --test): one dispatch POST per listed repo, with no network.
import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { repos, tick } from "./worker.js";

test("one POST per repo, to the dispatch URL, with the token and the branch", async () => {
  const calls = [];
  const fake = async (url, init) => { calls.push({ url, init }); return { status: 200 }; };
  const out = await tick({ REPOS: "o/a, o/b", GITHUB_TOKEN: "t0k" }, fake);
  assert.deepEqual(calls.map((c) => c.url), [
    "https://api.github.com/repos/o/a/actions/workflows/pivotal.yml/dispatches",
    "https://api.github.com/repos/o/b/actions/workflows/pivotal.yml/dispatches",
  ]);
  for (const { init } of calls) {
    assert.equal(init.method, "POST");
    assert.equal(init.headers.Authorization, "Bearer t0k");
    assert.equal(init.headers.Accept, "application/vnd.github+json");
    assert.deepEqual(JSON.parse(init.body), { ref: "main", inputs: { job: "tick" } });
  }
  assert.deepEqual(out, ["o/a: 200", "o/b: 200"]);
});

test("names that are not owner/repo are skipped", () => {
  assert.deepEqual(repos("o/a,../x,o/b/c, ,https://evil/x,o/ok.repo"), ["o/a", "o/ok.repo"]);
  assert.deepEqual(repos(undefined), []);
});

test("the cron handler waits for the dispatches", async () => {
  let waited = null;
  await worker.scheduled({}, { REPOS: "" }, { waitUntil: (p) => { waited = p; } });
  assert.ok(waited instanceof Promise);
  assert.deepEqual(await waited, []);
});
