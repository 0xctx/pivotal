# 🧭 Turn an issue into a spec, a plan and one tested pull request

**An AI agent writes a one-page spec from your idea. Approve it, and agents plan the work, build it in parallel, test
it in a real browser, and open one pull request.**

[**➡️ Use this template**](https://github.com/0xctx/pivotal-issue-to-pr/generate) · [See the demo page](https://0xctx.github.io/pivotal-issue-to-pr/) · [How it works](#how-it-works)

[![The demo page the agents work on: a guestbook](.github/picture.png)](https://0xctx.github.io/pivotal-issue-to-pr/)

The demo app is a guestbook: ask for a change to it. For your own app, also change what knows the guestbook:
`scripts/build.py`, `check_site.py`, `shot.py` and `db_health.py` in the same folder, `tests/test_page.py`,
`AGENTS.md`, and the paths in `writes` and `changes` in [`pivotal.toml`](pivotal.toml).

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Then **Settings** >
   **Pages** > **Source**: **GitHub Actions**, and in **Actions** > **pivotal** > **Run workflow** run the job `site`.
2. **Settings** > **Secrets and variables** > **Actions**: add one free model key, Cloudflare
   Workers AI's: `CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID` ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)).
   With `GEMINI_API_KEY` as well, a stronger model reviews.
3. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
4. Open a [💡 Idea](../../issues/new?template=idea.yml) issue. Merge the spec
   when it arrives, then label the issue `piv`. A build can take an hour or more; **Actions** shows how far it is. When a
   free key's daily allowance runs out, the build waits and starts again on its own.

## How it works

| Step | Who | What happens |
|---|---|---|
| Spec | an agent | writes `docs/prd/<issue>-….md`: who it is for, the one problem, and what can wait |
| Approve | you | edit and merge the spec, then label the issue `piv` (short for plan, implement, validate) |
| Plan | an agent | writes a plan; a reviewer model from another maker must approve it before any code exists |
| Build | agents | up to 4 tickets, each its own issue, built side by side in sealed containers |
| Test | [`scripts/validate.sh`](scripts/validate.sh) | lint, tests, a build, and the page opened in Chromium with a screenshot, with no network and no secrets |
| Merge | you | the tickets land on one pull request, and each ticket's run keeps its screenshot; you read and merge the whole |
| Learn | an agent | each week, reads how the runs went and proposes one better rule for the agents |

- **Two model makers on purpose.** `cross = true` refuses a reviewer from the builder's own maker, so one model's blind
  spots are not checked by the same model.
- **No job can change `scripts/validate.sh`, the lint or the browser check.** Agents do write the tests in `tests/`, so
  read those too. Code never merges without you.
- **The agents' instructions** are [`AGENTS.md`](AGENTS.md) and the five folders in [`skills/`](skills). Edit them
  to fit your project.

## Connect a database

The guestbook shows demo notes until you connect your own free [Supabase](https://supabase.com) project.

1. Make a project. The Free plan has a "Limit of 2 active projects", and "Free projects are paused after 1 week of
   inactivity" ([pricing](https://supabase.com/pricing), read 2026-12-29); the `db-health` job reads the guestbook
   every 3 days to keep it awake.
2. Add its connection string as the secret `DATABASE_URL` ([where to find it](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)), remove
   the `#` in front of the `[jobs.migrate]` lines in [`pivotal.toml`](pivotal.toml), and run the job `migrate`.
3. Press **Connect** in the project: put the project URL and the **publishable** key in [`site.toml`](site.toml). That
   key is made for web pages, and row level security decides what it may do
   ([Supabase docs](https://supabase.com/docs/guides/api/api-keys), read 2026-12-29). The build refuses a secret key.

Each later change is a new file in `db/migrations/`, applied once when you merge it. A `.sql` change never merges on its
own.

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
