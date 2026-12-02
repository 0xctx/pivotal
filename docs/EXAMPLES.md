# Examples: recipes and demos you can run

See the live record in [engines.md](engines.md#live-record). Every example is built and tested with fakes, and the first demo
is also the free-kaggle path that record shows end to end (run 43711778363: a README typo built by the Kaggle-served Qwen,
reviewed READY by Gemini through omp, gated, published and merged by `piv land`); the recipes and the other demos have not run
live. agy is not supported, and codex and grok are UNMEASURED. Only the commands and one sentence per item are kept.

One request is one slice: the plan job turns the request into one slice, checked against the slice rules, and hands it on.

The title is shown on the issue, up to its first 60 characters. The run does not read it: a link run gets a fixed title and the run link, never the alert's text.

---

## Recipes

### 1. Turn an alert into `piv event`

A receiver script calls `piv event` with a title and a link to a run of your repo.

```bash
repo="you/my-app"
title="Alert: ${ALERT_TITLE:0:100}"
run=$(gh run list --repo "$repo" --limit 1 --json url --jq '.[0].url')
gh piv event "$repo" --kind incident --title "$title" --link "$run"
```

At level `prepare` or `land` a run starts; at `ask` the event is quiet.

### 2. Keep several repos green

Init each repo with its check, then read all state from one place.

```bash
piv init you/app-one --check 'npm test' --preset free-kaggle
piv init you/app-two --check 'python3 -m pytest' --preset free-kaggle
piv doctor --all
piv now --owner you
piv digest --owner you --since 24
piv upgrade --owner you
```

`piv digest` lists red mains, ready PRs and watchdog flags (15 minutes); `--json` emits JSON for a script. It also lists `runner minutes (window)`: each repo's estimated runner minutes over its runs in the window, and a total. When the engine
has a new release, `piv upgrade` moves every caller at once and prints one line per repo: `current`,
`updated <old sha12> -> <new sha12>`, `pull request #N opened` (a protected default branch gets a pull request to merge)
or `refused: <why>`, then the counts; `--release v2` names the tag or commit instead of the latest release, and a caller
that pins a fork keeps its fork. It keeps the workflow names each caller already watches, so a list
you edited by hand survives; it does not read the repo's workflows again.

### 3. A performance hill-climb

File an issue with a score command and target; each round runs the command after the check and stops when the score reaches the target.

```bash
piv do you/my-app "make the search endpoint faster" --score 'python3 bench.py' --target 0.9
```

The score command prints one number 0–1 (higher is better); up to five fix rounds run automatically.

### 4. Your own preset

Put a preset JSON in `PIVOTAL_PRESET_JSON` and select it by name.

```json
{"name":"my-mix","summary":"Qwen builds, Claude reviews","kaggle":{"model":"qwen3.6-35b-a3b"},"tiers":{"build":["pi:kaggle/qwen3.6-35b-a3b"],"review":["claude:anthropic/sonnet"]}}
```

```bash
PIVOTAL_PRESET_JSON="$(cat my-mix.json)" python3 -m engine.route --check
gh variable set PIVOTAL_PRESET_JSON --repo you/my-app < my-mix.json
gh piv preset you/my-app my-mix
```

The review tier must use a different vendor from the builder; `piv preset check` refuses an unmeasured worker.

### 5. Your own runner for subscription CLIs

Register a self-hosted runner that runs plan, build and gate on your machine.

```bash
gh piv runner add --org your-org --jobs 2 --dry-run
sudo --preserve-env=GH_TOKEN,HOME gh piv runner add --org your-org --jobs 2 --yes
gh variable set PIVOTAL_RUNNER --repo you/my-app --body self-hosted
gh variable set PIVOTAL_RUNNER_PUBLIC --repo you/my-app --body trusted-only
sudo -iu pv-runner
claude auth login
```

Only trusted work on private repos (or public with `trusted-only`) reaches your machine; the CLIs log in as `pv-runner`. Only
a CLI a shipped preset names runs there: `claude` for the paid `claude-sub` preset, and the free path's `pi` and `omp`, which read
their keys from the environment. Every agent and gate call runs with a HOME of its own, made for that call under the job's work
directory and removed after it, on a self-hosted runner too; `pv-clean.sh`'s refusal to clean the home directory no longer matters for
what an agent writes, because a job never writes to the `pv-runner` login. agy is not supported, and codex and grok are UNMEASURED:
no shipped preset names them and the install pins none of the three. A Kaggle session that a run started can stay up after the run and
use GPU quota for up to 20 idle minutes or 11 hours (the notebook's own exit limits, set in its code; the quota it uses is UNMEASURED).

---

## Demos

### 1. A free Kaggle build and review

A small change built by the Kaggle-served Qwen model, reviewed by Gemini, gated by your check.

```bash
piv init you/my-app --check 'npm test' --preset free-kaggle
piv do you/my-app "fix the README typo"
piv now
```

The build runs on `pi:kaggle/qwen3.6-35b-a3b`; the review falls back through Groq, then Gemini, then Gemini through OpenRouter, all through omp. A ready run's report says **ready for you**; then `piv land you/my-app` lands it.

### 2. A red CI fixed before you wake up

A failed run of a workflow of the repo (`CI` here, or any other workflow the repo has) on the default branch files an
incident and builds a fix. `piv init` names the workflows it watches; `--no-ci` watches none.

```bash
piv init you/my-app --check 'npm test' --preset free-kaggle
# push a breaking change to main
piv doctor you/my-app
piv digest --repo you/my-app
```

The report says `draft` with reason `baseline_red`; you read the draft and decide. The ack job logs `quiet: the level is ask, which starts no incident` and the report job logs `quiet: ack found the level starts no run of this kind`.

### 3. An incident webhook

Your monitoring calls `piv event` with a title and a link to a run of this repo.

```bash
piv event you/my-app --kind incident --title "Uptime check failed: checkout" --link https://github.com/you/my-app/actions/runs/123
```

An issue titled `Event: Uptime check failed: checkout` is filed and a run starts (at `prepare` or `land`). The event recipe logs `quiet: the level is ask, which starts no event`.

### 4. A backlog with `claude-sub` (optional, uses your Claude plan)

Several issues, each its own run, built by Claude Sonnet and reviewed by Gemini through omp. This preset is paid: it uses your
Claude plan, so it is not the `piv init` default.

```bash
piv init you/my-app --check 'npm test' --preset claude-sub
piv do you/my-app "add CSV export to the orders page"
piv do you/my-app "stop the nightly job from logging secrets"
piv digest --repo you/my-app
piv land you/my-app --all
```

Each `piv do` files its own issue and run; `piv land you/my-app --all` lands every ready issue.

### 5. Stop everything

Cancel all runs of a repo, or all repos you manage, and set them to `watch`.

```bash
piv stop you/my-app
piv stop --all
piv resume
```

`piv stop --all` records each repo's old level in `PIVOTAL_PRIOR_LEVEL`; `piv resume` restores them.