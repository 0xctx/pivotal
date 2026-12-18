# 🛠 Pivotal contrib: AI-prepared fixes for other people's repos, opened by you

[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)

[**➡️ Use this template**](https://github.com/0xctx/pivotal-contrib/generate): your own copy, running in minutes.

**Name a public repo and one of its issues: an agent prepares the fix on that repo's code, a second model
reviews it, and the branch lands on your fork. Nothing is posted upstream until you read the diff and open the pull
request yourself.**

> 💡 **New to Pivotal?** This repo runs itself. One file, [`pivotal.toml`](pivotal.toml), lists the jobs; one GitHub Actions workflow runs them on a schedule, on issues and on merges, each in a sealed container. No server, no database, free on public repos. [⭐ Star Pivotal](https://github.com/0xctx/pivotal) to find it again.

## 🚀 Start (all in the browser)

1. **Use this template** > **Create a new repository** under your personal account. The template holds no key.
2. A model key: **Settings** > **Secrets and variables** > **Actions** > **New repository secret**
   (`CLOUDFLARE_AI_API_KEY` and `CLOUDFLARE_ACCOUNT_ID`, or `GEMINI_API_KEY`;
   [🆓 free model keys](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-which-free-key)).
3. `CONTRIB_TOKEN`: a fine-grained token (**Settings** > **Developer settings** > **Personal access tokens** >
   **Fine-grained tokens**), Repository access **All repositories**, with **Contents: Read and write**. It only pushes to
   your forks; no box, agent or verify ever sees it, and only the apply job uses it.
   [Why this token, step by step](https://github.com/0xctx/pivotal/blob/main/docs/contrib.md#-the-token-contrib_token).

## 🧭 Use it

1. Pick an open, unassigned issue on a public repo you would like to help, and **fork** that repo (keep its name).
2. Here: **Issues** > **New issue** > **🛠 Work on an upstream issue**. Type the repository as `owner/name` and the
   issue number as a number. Not a link: a link would show on the upstream issue.
3. Wait for Pivotal's comment on your issue: what changed, the reviewer's verdict, a **Compare and open the pull
   request** link, and a prepared description.
4. Read the diff. Run the project's tests yourself: they are not run here, because the build box has no network to
   install the project's dependencies. Then open the pull request, or close your issue.

Comment `/pivotal` on your issue to try again after a change upstream. At most `per_week` fixes are prepared a week
(3 here, 5 at most).

## 🤝 What it respects

- **The project's rules.** The agent reads CONTRIBUTING, AGENTS.md and the code of conduct first. If they refuse
  AI-assisted contributions, or the project has an AI policy file at all, nothing is prepared.
- **The maintainers' time.** One small change per issue, in their style, with a test when they have tests. The
  prepared description says it is AI-assisted and reviewed by you.
- **The upstream issue.** Pivotal never opens the pull request, comments, claims or assigns anything upstream, and
  its own text carries no reference that would show there.

**What is public:** your fork, the `pivotal/<number>` branch on it, and your issue here with Pivotal's comment. Make
this repo private to hide the issue; its runs then use your account's Actions minutes.

The full rules: [docs/contrib.md](https://github.com/0xctx/pivotal/blob/main/docs/contrib.md).

## 🩹 If something does not work

- Open the pinned issue **🧭 Pivotal inbox**: what to set up (each with the link that fixes it), what is failing,
  what waits on you, and what is healthy. To check the setup again, run job `doctor`.
- Every run is under **Actions** > **pivotal**. Open the newest one: its summary lists each job, its status and why.
- **"needs setup: add the secret …"**: add that secret under **Settings** > **Secrets and variables** > **Actions**,
  then run the job again.
- **An agent finished but no pull request appeared**: tick **Settings** > **Actions** > **General** > **Allow GitHub
  Actions to create and approve pull requests**.
- **Hear about it right away**: add the secret `PIVOTAL_WEBHOOK`, an [ntfy](https://ntfy.sh) topic URL for phone
  alerts (free, no account) or a Slack or Discord webhook
  ([how](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-settings-you-will-use)).
- More fixes: [🩹 When things go wrong](https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-when-things-go-wrong).

## 🌟 Show it off

Add the topic `made-with-pivotal` to this repo (About, the gear icon, > Topics) and it is listed in
[✨ awesome-pivotal](https://github.com/0xctx/awesome-pivotal) on its next daily run (GitHub may start it late). Badge for your README:

```markdown
[![Made with Pivotal](https://img.shields.io/badge/made%20with-Pivotal-7c5cff)](https://github.com/0xctx/pivotal)
```

## 📚 Learn more

[🚀 Guide](https://github.com/0xctx/pivotal/blob/main/docs/guide.md) ·
[📖 Every key in pivotal.toml](PIVOTAL.md) ·
[🤖 Models](https://github.com/0xctx/pivotal/blob/main/docs/omniroute.md) ·
[🔐 Security](https://github.com/0xctx/pivotal/blob/main/docs/security.md) ·
[🧩 More templates](https://github.com/0xctx/awesome-pivotal#templates)

Runs on [⚡ Pivotal](https://github.com/0xctx/pivotal): your GitHub repo, on autopilot. If this template helped, [⭐ star Pivotal](https://github.com/0xctx/pivotal) so others find it. [MIT licensed](LICENSE).
