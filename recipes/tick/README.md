# ⏰ On-time runs: start Pivotal from an outside timer

GitHub starts scheduled workflows late, often by an hour or more, and sometimes drops a tick (one scheduled start)
([guide: Schedule](../../docs/guide.md#schedule)). If a job must run close to its time, let an outside timer start
the workflow. Started with the job name `tick`, it runs every job that is due, exactly as GitHub's own schedule does, and the
`schedule` in your `pivotal.yml` stays as the backup. Pivotal itself does not change.

Both ways below are set up in the browser; check each service's own pricing page. Pick one.

## 🔑 1. Make a token that reaches only Actions

1. GitHub → your picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
   Generate new token**.
2. **Repository access:** *Only select repositories*, and pick the Pivotal repos to tick.
3. **Permissions → Repository permissions → Actions:** *Read and write*. Nothing else.
4. Set an expiry date you will notice, and copy the token.

What this token can do if it leaks: start, cancel or delete runs of those repos, pass inputs to **Run workflow**, read
and delete their logs and artifacts, and turn a workflow off. It cannot change code or read secrets. Do not tick a private repo whose
logs or artifacts must stay private, such as a personal brain repo: whoever holds the token can read them. The exact
permission name is from GitHub's token page.

## 🌐 2a. cron-job.org

1. Sign up at [cron-job.org](https://cron-job.org) and choose **Create cronjob**.
2. **URL:** `https://api.github.com/repos/<owner>/<repo>/actions/workflows/pivotal.yml/dispatches`
3. **Schedule:** how often you want the check, for example every 15 minutes. Your repo's Actions tab shows each
   run's time.
4. **Advanced:** request method **POST**; request body `{"ref":"main","inputs":{"job":"tick"}}`; headers
   `Authorization: Bearer <your token>` and `Accept: application/vnd.github+json`.
5. Save, then press **Test run**. GitHub answers 204 with an empty body
   ([REST docs](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), read
   2026-12-29), and the run appears in your repo's Actions tab.

One cron job per repo.

## ☁️ 2b. A Cloudflare Worker (several repos at once)

1. Cloudflare dashboard → **Workers & Pages → Create → Worker**, name it `pivotal-tick`, deploy, then **Edit code**.
2. Replace the code with [`worker.js`](worker.js) and deploy.
3. **Settings → Variables and Secrets:** add the secret `GITHUB_TOKEN` (your token) and the text variable `REPOS`,
   for example `you/pivotal-bluesky,you/pivotal-charts`. Optional: `REF` if your branch is not `main`.
4. **Settings → Triggers → Cron Triggers:** add one, for example `*/15 * * * *`.
5. The Worker's **Logs** show one line per repo with GitHub's answer.

`worker.js` sends one POST per repo in `REPOS` and skips anything that is not `owner/repo`. Its test is
[`worker.test.js`](worker.test.js) (`node --test`, no network).

## 📜 Is this allowed?

GitHub's terms say Actions are for developing, testing, deploying and publishing the repo's own project, and must not
put a burden on GitHub "disproportionate to the benefits"
([GitHub Terms for Additional Products and Features, Actions](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions),
read 2026-12-17). Tick only as often as a job needs, and use no trick that keeps a repo looking active.
