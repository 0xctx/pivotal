// A Cloudflare Worker cron trigger that starts each listed repo's Pivotal workflow on time (recipes/tick/README.md).
const REPO = /^[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}$/;

export function repos(list) {
  return String(list || "").split(",").map((r) => r.trim()).filter((r) => REPO.test(r));
}

export async function tick(env, fetcher = fetch) {
  const results = [];
  for (const repo of repos(env.REPOS)) {
    const r = await fetcher(`https://api.github.com/repos/${repo}/actions/workflows/pivotal.yml/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "pivotal-tick",
      },
      body: JSON.stringify({ ref: env.REF || "main", inputs: { job: "tick" } }),
    });
    results.push(`${repo}: ${r.status}`);
  }
  console.log(results.join("\n"));
  return results;
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(tick(env));
  },
};
