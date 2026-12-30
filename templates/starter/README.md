# 🧪 AI agents and scheduled jobs on GitHub Actions, ready to copy

**Copy this repo and it runs: scripts on a schedule, a small website, and AI agents that turn an issue into a tested,
reviewed pull request.** Three of its jobs need no key; the rest need one free one. No server, and nothing to install.

[**➡️ Use this template**](https://github.com/0xctx/pivotal-starter/generate) · [What it runs](#what-it-runs) · [How it stays safe](https://github.com/0xctx/pivotal/blob/main/docs/security.md)

Everything is in one file you edit in the browser. This job turns any issue you label `pivotal` into a pull request:

```toml
[jobs.factory]
agent = "omp"                                        # an open-source coding agent, in a container with no internet
issue = "pivotal"                                    # the label that starts it
writes = ["**"]
verify = "python3 -m unittest discover -s tests"     # must pass before the pull request opens
```

## Start

1. **Use this template**, keep the copy public, and read on there: its links open your repo. Actions is
   free for public repos. Three jobs run at once with no key; two of them commit `status/hello.txt` and `status/stats.md`.
2. **Settings** > **Secrets and variables** > **Actions**: add one free model key. Cloudflare Workers AI's
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`) or Gemini's (`GEMINI_API_KEY`) runs every agent here
   ([where to get them](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)).
3. **Settings** > **Actions** > **General**: tick **Allow GitHub Actions to create and approve pull requests**, then **Save**.
4. **Actions** > **pivotal** > **Run workflow**, type `hello-agent` in **Job to run now**, then the green **Run workflow**
   button. An agent writes a file, a reviewer checks it in a fresh session, and a pull request opens for you to merge.

Then open an issue such as *"Add a function `slugify(text)` in `slug.py` with tests"* and label it `pivotal`.
**For the website**, set **Settings** > **Pages** > **Source** to **GitHub Actions**, then run the job `readme-site`.

## What it runs

| Job | What it does | Starts |
|---|---|---|
| `hello` | commits a file | the first push, and when `pivotal.toml` changes |
| `stats` | counts this repo's files and lines ([script](scripts/stats.py)) | daily, and after each merge |
| `readme-site` | publishes this README as a web page, once **Settings** > **Pages** > **Source** is **GitHub Actions** | when the README changes |
| `daily-idea` | asks a model for one idea to improve the repo ([script](scripts/ask.py)) | daily |
| `hello-agent` | an agent follows [a standing goal](goals/hello.md) and opens a pull request | when you run it |
| `factory` | an agent builds what an issue asks for, with [a skill](skills/house-rules/SKILL.md) and two MCP servers | the label `pivotal`, or the comment `/pivotal factory` |
| `automate` | an agent adds a new job to `pivotal.toml` from your description | the [New automation](../../issues/new?template=automate.yml) form |

The first three need no key. To change a job, edit [`pivotal.toml`](pivotal.toml) with the pencil icon: every run reads
it fresh. Code never merges without you.

## Next

- **Describe a job in plain words** with the [New automation](../../issues/new?template=automate.yml) form, such as
  *"Once a week, list the last seven days' new issues in docs/weekly.md"*. You get the job as a pull request.
- **Plan bigger work.** [pivotal-issue-to-pr](https://github.com/0xctx/pivotal-issue-to-pr) writes a spec and a plan
  first, then builds in parallel.
- **Use your Claude plan, Cloudflare hosting or a database:** the lines to copy are in the
  [guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-recipes).
- **Run your own GPU model:** uncomment `[gpu]` in `pivotal.toml` and follow the
  [GPU guide](https://github.com/0xctx/pivotal/blob/main/docs/gpu.md).
- **Start jobs on time.** GitHub starts scheduled runs hours apart, whatever the schedule says;
  [an outside timer](https://github.com/0xctx/pivotal/blob/main/recipes/tick/README.md) fixes that.

## Help and more

The pinned **🧭 Pivotal inbox** issue names anything that is missing, with a link that fixes it
([common fixes](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong)). Every key in `pivotal.toml` is in [PIVOTAL.md](PIVOTAL.md).

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal), free on public repos. If it helped, [⭐ star it](https://github.com/0xctx/pivotal).
[More templates](https://0xctx.github.io/pivotal/) · [MIT licensed](LICENSE)
