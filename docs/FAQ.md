# FAQ

Short answers to the questions people ask first. The rules themselves are in [docs/SECURITY.md](SECURITY.md).

> See the live record in [engines.md](engines.md#live-record).
>
> Every rule is checked against the code
> and its fake-agent tests. No minute, GPU-hour or cost for a Pivotal run is measured in these docs, and no end-to-end run time is recorded. The Kaggle serve's time to healthy is measured and dated in docs/engines.md.

## Costs

**Does it cost anything when nothing is running?**
Between runs, nothing runs. After a run, a Kaggle session can stay up for a while and use Kaggle's GPU quota. Its exit
rules are in the Kaggle section below.

**What do runs cost on GitHub?**
- A **public** repo's runs use GitHub-hosted runners for free.
- A **private** repo's runs use your Actions minutes, from your plan's monthly quota. Overage is billed per minute.
  GitHub sets both, so check its current pricing for your plan.
- Your own runner runs only plan, build and gate, on your machine. Ack, models-up, review,
  assemble, publish, report, trust, stop and land stay on GitHub-hosted runners and use Actions minutes on a private
  repo. A quiet run keeps plan hosted too.
- Where the minutes come from: the report comment of each run has a `runner minutes:` line, which counts the run's jobs
  (each job rounded up to a whole minute, as GitHub bills) and splits them into hosted and self-hosted. It is estimated, and
  it excludes the report job itself. `piv digest` sums it per repo and in total for its window. Only the hosted minutes are
  billed. The line says `unknown` when the run's jobs cannot be read: the report job reads them with `actions: read`, which
  both callers grant, so a run's line is computed unless that read fails (not run live).
- How many minutes one run takes: **Not measured.**

**What does Kaggle cost?**
Kaggle sets a weekly GPU limit and changes it: check Kaggle's current limit. How many GPU-hours one run takes: **Not measured.**

**What about the model keys?**
- The shipped presets use a Gemini key (`GEMINI_API_KEY`) for their Gemini entries. The `free-kaggle` preset tries a Groq model first (`GROQ_API_KEY`), then Gemini, and its last reviewer is Gemini through OpenRouter, which bills per token.
- A Claude token uses your Claude plan's limits. Codex, Grok and OpenRouter keys bill their own usage.
- Pivotal does not meter spend across providers, so set a hard credit limit at each provider.
- The cost per run: **Not measured.**

**Is any dollar figure in these docs?**
No. Prices change, so the docs point you to each provider's current pricing.

## Vendor terms and subscription tokens

**Can I use my Claude or ChatGPT subscription with Pivotal?**
You can use your own token from your own plan, on your own repos. The `claude` worker takes `CLAUDE_CODE_OAUTH_TOKEN`,
which `claude setup-token` makes. The plan records that Anthropic's GitHub Actions page
([code.claude.com/docs/en/github-actions](https://code.claude.com/docs/en/github-actions)) describes setup-token for
personal use. This build has not confirmed it; whether your plan allows it is for you to check.

**What does a vendor's terms allow?**
Pivotal does not decide that. Each vendor sets its own terms for automated use. This build has not re-checked those
terms, so read them before you put a subscription token in Actions.

**Does Pivotal share, pool or resell a subscription?**
No. Your token is used only in your repo's jobs. Only the agent that needs it holds it. Pivotal does not block network
access, so a steered model could send it elsewhere; the scan covers the patch only and not every encoding. A stranger's
issue never gets it:
an untrusted run is passed only the four free secrets. A writer's `/pivotal go trusted` does give that one run the
trusted job's secrets, so approve only issues you have read.

**Can I use a Gemini key from the free tier?**
The shipped `free-kaggle` preset reviews with a Gemini key, and the Quickstart says where to get one. Whether the
free tier allows this use is for you to check. The terms are linked in the reviewer rows of [docs/engines.md](engines.md), read 2026-11-21.

## Safety

**Is it safe to let a change land?**
A change lands only when all of these hold:
- your check passes on the exact commit, on a fresh GitHub-hosted runner, or on your own runner, which is not fresh.
  The check command is `PIVOTAL_CHECK`, and at `prepare` and `land` the base must also be green (the baseline);
- a reviewer from a different vendor answers READY on the patch. The commit that lands is that patch re-applied on the
  stack, so the review binds the patch's sha256 and the files it changes, not that commit;
- the land job re-checks the seal: a `pivotal/gate` check run that `publish` creates, and only when the run's artifacts
  confirm the commit. The land job checks that the check run is from the `github-actions` app, that its run is this
  repo's `.github/workflows/pivotal.yml` on the default branch, that the check run sits in the `github-actions` app's check suite for that commit, and
  that the artifacts confirm the commit;
- your level allows the landing. At the default level, `prepare`, you must still say "land it".

The four levels, and what each one lands:
- `watch`: nothing starts, so nothing lands.
- `ask`: work starts only on a `go` or `fix` that you ask for. You land it yourself, with `/pivotal land` or `piv land`.
- `prepare` (the default): as `ask`, and red CI and events start work too. You land it with one "land it" on a ready,
  green change.
- `land`: as `prepare`. The pipeline lands the change under the gate, and that needs a reviewer from another vendor in
  the preset. On a protected branch the push is refused and the pipeline opens a ready stack pull request, which "land
  it" merges through the API.

A level whose requirement is not met is held at the level below, and the run says why. An incident's fix is always a
draft, never a ready pull request: with a red base it is a draft with the reason `baseline_red`, and with a green base
it is a draft with the reason `already_green`.

What this does not prove: the model can change the tests, a weak check lets weak code through, and a review is a
second model's opinion. A landed change is a normal commit, so `git revert` undoes it.

> See the live record in [engines.md](engines.md#live-record).

These parts of the landing are not yet checked
on a live run:
- which rule the land job used to verify the seal in run 43711778363: the Live record does not say. The suite the job reads
  was measured on run 43646262167 (2026-11-14). Only the publish job holds `checks: write`, by design. The seal does not name who
  made it. This is a known limit;
- that `gh run download --name <n> --dir <d>` extracts one artifact directly into `<d>`, and that `--paginate --slurp`
  and `total_count` behave as the code reads them;
- how branch protection and a merge queue answer a push and the merge API, and that the merge endpoint accepts
  `merge_method=merge` on the repo;
- that a fast-forward push to the base behaves as the code expects on a real remote.

**Can a stranger make Pivotal do work in my repo?**
A stranger can open an issue, and nothing starts. A stranger alone cannot start work. A label from someone with triage
or write access starts a run. It is trusted only when that person and the issue's author both have write access, so a
triager's label on a writer's issue runs untrusted. A writer's comment, a red CI run on main that a writer pushed, and a
`piv event` from a writer also start work. A stranger's issue runs only on the untrusted preset, and only once you set
`PIVOTAL_UNTRUSTED_PRESET`. Such a run can produce draft pull requests, and it does not land by itself. It can land only
after a writer approves it with `/pivotal go trusted`, and then it follows your level like any trusted run. A writer can
also mark a draft ready and merge it by hand in GitHub, which skips the gate. Such a run also spends your free-key quota
and Kaggle endpoint time, and Pivotal does not cap that. At the land level, a label by a writer on an issue by a writer
can end in a landed change with no further command, if the gate and the review pass. The full table is in
[docs/SECURITY.md](SECURITY.md).

**Can a stranger read my secrets?**
Not your subscription tokens and not your Kaggle account key. A stranger's issue, once a triager labels it or a writer
comments `/pivotal go`, and once you set `PIVOTAL_UNTRUSTED_PRESET`, runs with four free secrets: `GEMINI_API_KEY`,
`GROQ_API_KEY`, `PIVOTAL_KAGGLE_KEY` and `PIVOTAL_KAGGLE_URL`. The model in that run holds its own key in its
environment. Pivotal does not block network access and scans only the patch, so the issue's text could steer the model
to send a key elsewhere. Use free keys with a hard limit, or leave `PIVOTAL_UNTRUSTED_PRESET` unset. A failed or unclear
permission lookup counts as untrusted.

**What if something goes wrong while a run is going?**
- `piv stop you/my-app` cancels the runs in flight. A cancelled run never publishes.
- `piv level you/my-app watch` stops new runs from starting. `piv level you/my-app prepare` puts it back.
- `piv stop --all` sets every repo to `watch`, and `piv resume` undoes that.

**Where is the state kept?**
On GitHub: issues, labels, pull requests, check runs, repo variables and secrets, and run artifacts with a
seven-day retention. On Kaggle: the private dataset `<you>/pivotal-serve-secrets`, which holds the ngrok token and the
endpoint key, and the session. Nothing is kept on your machine unless you use your own runner: then the subscription CLIs keep their logins in
`pv-runner`'s home. `piv` holds no state of its own.

## Kaggle

**What does Kaggle run for Pivotal?**
One open model, behind a key, for inference only. The notebook runs one `llama-server`. Nothing else runs on Kaggle:
no agents, no git and no tests.

**How long does a Kaggle session run?**
After a run, it exits after 20 idle minutes, or at 11 hours, whichever comes first. A session that is not healthy within
15 minutes of loading is a failed start. It also exits at once if its domain is
already online in another session. Nothing restarts it on a timer.

**What are Kaggle's limits for this?**
- The weekly GPU limit (Kaggle sets it and changes it; check Kaggle's current figure). A refused push skips
  the Kaggle entries in that run, and the run report says so. The next run tries the push again, so a run after
  Kaggle's weekly reset can use Kaggle.
- Kaggle's queues: a busy time can delay a start.
- The time from a start to a healthy endpoint is **Not measured.** Pivotal's
  own live run is not measured. [docs/engines.md](engines.md) records a time to healthy taken on 2026-11-01 with sysop's
  serve module, which is a different measurement.
- Kaggle's terms are not read in these docs. Check them yourself before you use Kaggle for Pivotal.

**Is the Kaggle endpoint protected?**
Its protection is the key, and the check that the other routes refuse a keyless request is off by default. See
[docs/SECURITY.md](SECURITY.md#kaggle).

**Can one repo use more than one Kaggle account?**
Not by default: one shared Kaggle account is still the default. A pool of up to three
accounts behind one repo is built and tested with fakes and is not run live. The steps and the limits are in
[docs/engines.md](engines.md#pooling-accounts).

**How do I change the Kaggle key on my repos?**
Run `piv kaggle rotate`: it sets the new key on your repos with the `pivotal` topic that have no account mark (the default
account). Use `--owner ORG` for an organisation's repos, and `--account NAME` for a repo of another account (docs/engines.md,
Pooling accounts).

## Using it

**Do I need a server?**
No server of Pivotal's own. The pipeline is GitHub Actions in your repo, and `piv` is a GitHub CLI extension that holds
no state. Two things can be a server or a service of yours: the Kaggle endpoint, an HTTP server behind an ngrok domain,
and your own runner, if you use one.

**Can I run it on my own machine?**
Yes, with your own runner. With it, plan, build and gate run on your machine, and only build's
subscription CLIs run there; review is GitHub-hosted. The other jobs stay on GitHub-hosted runners. Before you use it on a public repo, read
the "Where a job runs" section below, including its "One exception" paragraph.

**Where a job runs**
Decided in `.github/workflows/factory.yml`, not by a variable alone. Self-hosted is used only when all of these hold:

- `PIVOTAL_RUNNER=self-hosted`;
- the run is trusted;
- the repo is private, or `PIVOTAL_RUNNER_PUBLIC=trusted-only` is set.

Untrusted work on a public repo always runs on GitHub-hosted VMs, so a stranger's issue never reaches
a machine that holds your logins. The choice is made in the `ack` job (`engine/where.py`), which always runs hosted;
the `plan`, `build` and `gate` jobs take it as their `runs-on` (a quiet run, which starts nothing, keeps `plan` hosted).
`models-up`, `review`, `assemble`, `publish` and `report` are GitHub-hosted.

One exception to "a stranger's issue never reaches your machine": a writer's `/pivotal go trusted` comment makes that
issue trusted (`engine/trust.py`), so with `PIVOTAL_RUNNER_PUBLIC=trusted-only` its text reaches your runner. Say it
only for an issue you have read.

**Is there a demo?**
`piv demo` exists. The GIF is not recorded: [docs/demo.tape](demo.tape) is the script for one, and `piv demo` runs through a
Kaggle session, so no recording has been made.

**What has run live, and what has not?**
- Run live on real GitHub, Kaggle and ngrok (free-kaggle; the Live record has the run ids): the pipeline to a ready pull request, and `piv land` (run 43711778363). Not run live: the incident and event triggers, the self-hosted runners, `piv demo`, the moved-base replay, a review on the one-key preset, and the Kaggle account pool.

**What does pinned mean? Why a commit?**
Pinned means the caller names one commit, not a tag. Every `uses:` line that calls the engine, the engine checkout's
`ref:` and the `engine_sha` input all carry the same 40-character commit SHA. A tag is a name that can move: if `v1` is
force-pushed, a caller that pinned the tag runs whatever `v1` points at that day, and a caller that pinned the old
commit fails with "ref not found" once that commit is gone. A commit cannot move, so a run today runs the same engine
code as a run last month, and a reused workflow runs the pinned code only.

`piv init you/my-app --check 'npm test' --release v2` pins that tag; `--release` also takes a commit SHA. Without it,
`piv init` pins the latest release's commit. `piv doctor you/my-app` prints the pin: the engine and the first twelve
characters of the commit, and says whether that commit is the latest release (a caller behind it is a problem with a
fix line). To move the pin, re-run `piv init you/my-app --check 'npm test' --update`, or move many
callers at once with `piv upgrade --owner you`.

**How do I move many repos to a new release?**
`piv upgrade --owner you` re-pins every repo of yours with the `pivotal` topic; `piv upgrade you/my-app` moves one, and
`--release v2` names the tag or commit to pin instead of the latest release. It prints one line per repo: `current`,
`updated <old sha12> -> <new sha12>`, `pull request #N opened` when the default branch is protected or refuses the push
(the change goes to a pull request from `pivotal/upgrade-<sha12>`, which you merge to finish the upgrade; a pull request
already open for that pin is reused), or `refused: <why>` (a caller that is not Pivotal's, a repo that cannot be read, a
pull request that cannot be opened). With `--owner` the last line counts them: `N updated, M pull requests opened, K
failed`. It exits 1 when any repo was refused. A caller that pins a fork keeps its fork, and no variable, secret or label
is touched. The recipe is in [docs/EXAMPLES.md](EXAMPLES.md).

**What does the `docs` line check?**
Its gate runs your check, then the links, the code fences and a short list of misspellings and doubled words (not full spelling).

**What does `piv now` show?**
It reads your repos and prints one line, with the counts filled in:
`⚡ <N> agents working for you right now · <N> ready for you · <N> landed today (UTC)`. It also says how many repos it
checked. Nothing else runs in the background. `piv digest` lists red mains, ready pull requests and watchdog flags; see
[docs/EXAMPLES.md](EXAMPLES.md).

**What starts a run, besides a comment?**
- A labelled issue: the `pivotal` label, or `pivotal:build`, `pivotal:incident` or `pivotal:docs`; any
  other line label never triggers.
- A red CI run: a failed run of one of the repo's workflows for a push to the default branch files an `incident` issue,
  or updates the open one for the same workflow, with a title and a link, never the failure text. `piv init` writes the
  names of the repo's workflows into the caller's `workflow_run` filter, so a workflow named `Build` or `Release` is
  watched as `CI` is; `piv doctor` says a name the repo does not have is a problem. `piv init you/my-app --check 'npm test' --no-ci` watches none, and a
  red main starts no incident. A push by a bot or a read-only user starts nothing and tells nobody. Built, not run
  on real GitHub.
- An alert: `piv event you/my-app --kind incident --title … --link …` files one event issue with the title and link only.
  `--kind` is required but informational: every dispatch runs as an event. Built, not run on real GitHub. The recipe is
  in [docs/EXAMPLES.md](EXAMPLES.md).
- Another agent or a script: `piv do`.

A comment from anyone without write access does nothing. The comments that start or stop work are listed in
[docs/SECURITY.md](SECURITY.md).

## See also

- [docs/QUICKSTART.md](QUICKSTART.md): your first 15 minutes.
- [docs/SECURITY.md](SECURITY.md): who can do what, and the Kaggle rules.
