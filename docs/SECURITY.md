# Security: what runs where, and who can do what

This page says what Pivotal lets each party do, which job holds which GitHub permission and which secret, and how
to report a problem. Every rule here is in the code. The tests use fake agents (`test/fakecli.py`), a fake `gh` and a
fake `curl`, never a real provider, so a passing test shows what the code does with fakes. The tests never run on
real GitHub, Kaggle or ngrok. The live runs, and which parts they did not reach, are in the live record (engines.md#live-record).

> See the live record in [engines.md](engines.md#live-record).
>
> The facts below come from
> `.github/workflows/`, `templates/caller.yml`, `engine/` and `kaggle/`, and the repo's tests check the table
> against those files.

## The short version

- Pivotal runs inside your repo's GitHub Actions. It runs no server or daemon of its own. The Kaggle endpoint is an HTTP
  server behind an ngrok domain, and if you use your own runner, that runner is a service on your machine. Pivotal has
  no database: GitHub holds the state.
- A job that runs the model's output or your repo's code never holds a GitHub write token.
- A stranger's issue never receives your subscription tokens. Trust is decided before any secret is passed.
- Nothing lands unless the gate passes on the exact commit, a reviewer from another vendor answers READY, and your
  level allows it. Below the `land` level, you must also say "land it".

## The permission diagram

The caller is one file in your repo, `.github/workflows/pivotal.yml`, copied from `templates/caller.yml`. It
receives every trigger, and `trust` decides who the trigger is from before any job gets a secret.

Every engine reference in the caller is a pin to one commit: the `uses:` lines, the engine checkout's `ref:` and the
`engine_sha` input all carry the same 40-character commit SHA, so a reused workflow runs the pinned code only. A tag is
a name that can move, so it is not a pin: the `--release` flag of `piv init` resolves the tag or commit it names to the
commit and writes that.

```text
 label, comment, red CI on main, piv event, piv do
        │
        ▼
 caller: trust        contents, issues, pull-requests: read · no secrets · decides only
        │
        ├─ trusted go, fix, event, incident ──► factory-trusted   all Pivotal secrets
        ├─ a stranger's go ───────────────────► factory-untrusted  the 4 free secrets only
        ├─ trusted land (comment) ────────────► land              write, no secrets
        └─ trusted stop ──────────────────────► stop              actions write, no secrets

 factory.yml, one fresh GitHub-hosted runner per job unless you use your own runner (the engine is checked out at a pinned release from the public engine repo; the run's token cannot read a private one):

   ack ─► plan ─► models-up ─► build ─► review ─► assemble ─► gate ─► publish ─► report
   issues:w  read    read        read     read       read       read     WRITE     issues:w
                     (Kaggle     (keys)   (keys)     (no        (no      contents, PRs,
                      account)                        token)     token)  checks: write
```

A job that runs model output or repo code is `contents: read` with `persist-credentials: false`. Only `publish`
and the land job write to the repo's code and branches, and both run git and `gh` on data the earlier jobs produced
and that the engine has checked. `ack` opens or updates the incident issue and writes comments and labels; `report` writes comments and labels. The tables below are the same
facts in full.

### The caller (`templates/caller.yml`)

| Job | Permissions | Secrets | GitHub token in a step | Runs repo code or model output? |
|---|---|---|---|---|
| `trust` | `contents: read`, `issues: read`, `pull-requests: read` | none | a read token, in the one step that runs `engine/trust.py` | no |
| `factory-trusted` | the ceiling `actions: read`, `checks: write`, `contents: write`, `issues: write`, `pull-requests: write`; `.github/workflows/factory.yml` narrows it per job | every Pivotal secret: the sixteen, and the eight of a second and third Kaggle account: `ANTHROPIC_API_KEY`, `CEREBRAS_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `KAGGLE_KEY`, `KAGGLE_KEY_2`, `KAGGLE_KEY_3`, `KAGGLE_USERNAME`, `KAGGLE_USERNAME_2`, `KAGGLE_USERNAME_3`, `MISTRAL_API_KEY`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_KEY_3`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_URL_3`, `TOGETHER_API_KEY`, `XAI_API_KEY` | no token in this job | no: it calls `.github/workflows/factory.yml` |
| `factory-untrusted` | the ceiling `actions: read`, `checks: write`, `contents: write`, `issues: write`, `pull-requests: write`, narrowed the same way | four free secrets only: `GEMINI_API_KEY`, `GROQ_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_URL` | no token in this job | no: it calls `.github/workflows/factory.yml` |
| `land` | `actions: write`, `checks: read`, `contents: write`, `issues: write`, `pull-requests: write` | none | no token in this job | no: it calls `.github/workflows/land.yml` |
| `stop` | `actions: write`, `pull-requests: read` | none | a token, in the one step that cancels runs | no |

`trust` starts only for a comment that contains `/pivotal` or a label that starts with `pivotal`, so an ordinary comment or label bills no job. Trust still decides every trigger that passes.

### The reusable workflows (`.github/workflows/factory.yml`, `.github/workflows/land.yml`)

| Job | Permissions | Secrets | GitHub token in a step | Runs repo code or model output? |
|---|---|---|---|---|
| `ack` | `issues: write` | none | a write token, in the one step that runs `engine/ack.py` | no: only the engine and `gh` run |
| `plan` | `contents: read`, `issues: read` | none | a read token, in the decide step (engine code); the baseline step has none | yes: the baseline step runs the repo's check, with a stripped environment |
| `models-up` | `contents: read` | `KAGGLE_KEY`, `KAGGLE_KEY_2`, `KAGGLE_KEY_3`, `KAGGLE_USERNAME`, `KAGGLE_USERNAME_2`, `KAGGLE_USERNAME_3`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_KEY_3`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_URL_3` | the checkout steps only: their default `token` input (read-only, `contents: read`), with `persist-credentials: false` so git keeps none; no other step names a token | no: the engine and the `kaggle` CLI run |
| `build` | `contents: read` | `ANTHROPIC_API_KEY`, `CEREBRAS_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_KEY_3`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_URL_3`, `TOGETHER_API_KEY`, `XAI_API_KEY` | the checkout steps only: their default `token` input (read-only, `contents: read`), with `persist-credentials: false` so git keeps none; no other step names a token | yes: the agent and the repo's setup and check run here, with secrets stripped from their environment |
| `review` | `contents: read` | `ANTHROPIC_API_KEY`, `CEREBRAS_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_KEY_3`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_URL_3`, `TOGETHER_API_KEY`, `XAI_API_KEY` | the checkout steps only: their default `token` input (read-only, `contents: read`), with `persist-credentials: false` so git keeps none; no other step names a token | yes: a model runs here, and its output is read as data |
| `assemble` | `contents: read` | none | the checkout steps only: their default `token` input (read-only, `contents: read`), with `persist-credentials: false` so git keeps none; no other step names a token | no: it runs no repo code |
| `gate` | `contents: read` | none | the checkout steps only: their default `token` input (read-only, `contents: read`), with `persist-credentials: false` so git keeps none; no other step names a token | yes: the repo's check runs here, with secrets stripped |
| `regate` | `actions: read`, `contents: read` | none | a token, in the one step that downloads the sealed run's `land` artifact (`fetch`); the replay step holds none | no: only the engine and `git` run, on a scratch repository it makes |
| `publish` | `actions: read`, `contents: write`, `pull-requests: write`, `checks: write` | none | a write token: the one job that writes to the repo's code and branches; `actions: read` is for a re-gate's old seal only | no: only git and `gh` run, on validated artifacts, and the repo is not checked out |
| `report` | `actions: read`, `issues: write` | none | a write token, in the one step that comments; a read token, in the one step that reads the run's jobs for the runner minutes line. An untrusted run's caller grants the same read (its ceiling must cover factory.yml's report job, or GitHub refuses the file), so its line is computed too (not run live) | no: only the engine, `gh` and `curl` run |
| `land` | `actions: write`, `checks: read`, `contents: write`, `issues: write`, `pull-requests: write`; `actions: write` was `read`: it lets the job dispatch the repo's deploy workflows named by `PIVOTAL_DEPLOY_WORKFLOWS`, after a land (not verified on GitHub: that a dispatch made with the job's own token starts the workflow) | none | a token, in the one step that runs `engine/land.py` | no: the repo is not checked out |

The rule that matters: every job that runs model output or repo code is read-only and holds no GitHub write token.
`build` and `review` hold model keys, so they get no GitHub token except the checkout's default one, which is read-only and
kept out of git config (`persist-credentials: false`). `models-up` holds the full Kaggle account key, and it gets the same
checkout token and no other. `plan` holds only a read token, in the step that runs the engine.

## Who can do what

| Who | Can | Cannot |
|---|---|---|
| Anyone who can open an issue | open an issue; nothing starts | start a trusted run, reach a subscription token or the Kaggle account key, land, or move a branch. Once a label or a writer's `/pivotal go` starts an untrusted run and `PIVOTAL_UNTRUSTED_PRESET` is set, that run's model holds only the one free key of its route's door, one agent call at a time |
| Someone who can apply labels (triage or write) | apply the `pivotal` label to an issue, open or closed. The run is trusted only when the labeller **and** the issue's author both have write access, so a triager's label on a writer's issue starts an untrusted run. At the land level, a label by a writer on an issue by a writer can end in a landed change with no further command, if the gate and the review pass | make a trusted run from a label: a label by someone without write access, or on an issue whose author has none, gets only the untrusted preset's keys; a label applied by a bot, or with no valid sender, starts nothing |
| Someone without write access | nothing: a comment from them is ignored | anything else, including `/pivotal go` |
| A writer (admin, maintain or write) | `/pivotal go`, `/pivotal fix`, `/pivotal land`, `/pivotal stop`; `/pivotal go trusted` on a stranger's issue; set `piv level`; set variables and secrets | land a change that has no seal (the land job checks the seal) |
| A pull request from a fork | nothing: a fork PR's own events start nothing; a comment on one is decided like any comment | land refuses a fork PR |

Three rules decide the trusted flag, and all three are in `engine/trust.py`:

- **A label** is trusted only when two people both have write access (admin, maintain or write): the one who applied it
  (the event's `sender`, the labeller) and the issue's author. A triager's label on a writer's issue, or a writer's label on a
  stranger's, starts an untrusted run: it gets only the untrusted preset's keys. A label applied by a bot, or one whose event names no valid sender, starts nothing: no job runs and no comment is posted, and the trust step's log is the only record. A labelled or commented closed issue also
  starts a run, and closing an issue does not stop a labelled run: use `piv stop` or `piv level`. At the land level, a label by
  a writer on an issue by a writer can end in a landed change with no further command, if the gate and the review pass.
- **A comment** comes from a writer, or it is ignored. A `stop` is trusted on the commenter alone. Any other
  command, such as `go`, is decided by the issue's author, unless the first line is `/pivotal go trusted`.
- **`/pivotal go trusted`** lets a writer approve a stranger's issue. The approval covers the issue's title and body
  exactly as they were when the writer commented: `plan` compares a SHA-256 of them with the live issue and refuses
  a run whose text has changed since. Only a writer can give that approval, and an edited issue needs a new one.

A stranger's issue, once a triager applies the label, runs only on the untrusted preset, and only if you set
`PIVOTAL_UNTRUSTED_PRESET`. A writer's plain `/pivotal go` on a stranger's issue gives an untrusted run too: only
`/pivotal go trusted` makes it trusted. Without `PIVOTAL_UNTRUSTED_PRESET` the run goes red at plan. Every such run is
passed the four free secrets (`GEMINI_API_KEY`, `GROQ_API_KEY`, `PIVOTAL_KAGGLE_KEY`, `PIVOTAL_KAGGLE_URL`), and its
model holds its own free key in its environment. Pivotal does not block network access, so the issue's text could steer
that model to send a key elsewhere. Such a run never gets your subscription tokens or your Kaggle account key. It
spends your free-key quota and your Kaggle endpoint time, and Pivotal does not cap that: set a hard limit at each
provider.

## What an issue's text can do

The issue text is the brief the model builds from. Pivotal treats that text as data, not as instructions to the
pipeline: it reaches scripts only through `env:` and files, never inside a `${{ }}` expression in a `run:` step.

The model still has a real capability. It can change any file the check allows, including the tests. A weak check
lets weak code through, and a reviewer from another vendor is a second opinion, not a proof. A model that follows
instructions hidden in an issue can therefore write a bad change. Below the land level, the change is not landed on its own: it is a draft
or a ready pull request that needs the gate and your level, and a draft says why it is a draft. At the land level a
green change with a READY review lands with no further command (see Landing); below it someone must say "land it".

A stranger's run can still push draft branches named `pivotal/issue-<n>/...` and open draft pull requests, because
`publish` runs for every run that gets that far. It never moves the base, never seals a commit, and never lands.

## Kaggle

Pivotal uses Kaggle for one thing: serving one open model for inference, to your own runs, behind a key.

- **Inference only.** The notebook (`kaggle/serve.ipynb.tmpl`) runs one `llama-server`. Nothing else runs on Kaggle:
  no agents, no git and no tests. Check Kaggle's terms yourself; these docs do not read them.
- **Keyed.** `llama-server` runs with `--api-key-file`, and the endpoint's key is the one value the runs present.
  **The check that five named routes refuse a keyless request is off by default.** It is switched on by the repo
  variable `vars.PIVOTAL_KEYLESS_CHECK`, which models-up reads on every run: `1` turns it on, `0` or unset leaves it off,
  and any other value refuses the run. Those routes are `/v1/models`, `/props`, `/slots`, `/metrics` and `/v1/chat/completions`. That check has not run on a live session, so `kaggle_ok=true` means only that a
  server answered `/v1/models` with the key, and any server holding the key would pass.
- **Self-stopping.** The session exits after 20 idle minutes, and at 11 hours, whichever comes first. It also exits at
  once if its static domain is already online somewhere else, which is the lock that stops two sessions on one
  domain. Nothing restarts it on a timer, and a session is never chained to stay up.
- **Personal.** The session runs under your Kaggle account and your ngrok domain. The ngrok token and the endpoint key
  sit in a private Kaggle dataset, `<you>/pivotal-serve-secrets`, which `piv kaggle setup` creates. The command cannot
  check that the dataset is private, so confirm it in Kaggle. Kaggle's own terms apply to you.

Two limits belong here too. The `models-up` job holds your full Kaggle account key, `KAGGLE_KEY`, on the one step that
needs it, so a repo that sets that secret trusts Pivotal with the whole account. And `models-up` reuses a live session
whichever run started it, so one repo's run can use another repo's session. That sharing is the design.

## Secrets

- **Where they live.** Repo secrets. `piv init` sets the ones it finds in your environment, and `piv remove` takes them
  back off. Nothing is printed. Your personal keys go only on a repo you own (see Whose keys below).
- **Who gets them.** Only the trusted caller job passes every secret. The untrusted job passes the four free ones.
  A job gets only the names listed in the table above.
- **Whose keys.** A repo runs on its owner's keys. Your subscription token (`CLAUDE_CODE_OAUTH_TOKEN`), your Anthropic API key (`ANTHROPIC_API_KEY`), your Kaggle account (`KAGGLE_USERNAME`, `KAGGLE_KEY`) and the Kaggle endpoint pair (`PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_KEY`) go only on repos you own, or on an organization you name with `--mine`, because a repo's secrets can be read by anyone who can push a workflow to it. A client's repo gets the client's keys, never yours: `piv init` skips your personal keys on any other repo and says so, `--allow-personal-keys` sets them anyway with a warning, and `piv doctor` reports one on a repo you do not own as a problem. The endpoint pair follows the same rule: `piv init`, `piv kaggle setup` and `piv kaggle rotate` skip it on any other repo and say so, and `--allow-shared-kaggle` sets it anyway. Check Kaggle's terms yourself; these docs do not read them. For a commercial app or a client's repo, use API keys, not Kaggle. Every run on the endpoint also spends your weekly GPU quota.
- **Inside a job.** The model's own command gets its own key and nothing else. The setup and check commands run with
  every secret and every `ACTIONS_*` token removed, in their own process group, which is killed after the step.
- **Before anything is published.** The build step scans its patch for every secret value it held, in raw, hex and
  base64 forms. A match fails the slice, and the patch is discarded. Raw agent logs are never uploaded. Artifacts hold
  only the patch and a redacted summary.
- **Limits of the scan.** It does not find a value written in another encoding, such as a `\x` escape, base32 or
  reversed text, and it does not protect a value shorter than 12 bytes. These limits are recorded in
  `engine/build.py`.

## Landing

- **The base moves by a plain fast-forward** to the gated commit, the last commit of the landable prefix, or on a
  protected branch by an API merge (below). Each
  commit up to it passed the gate for its exact SHA, on a fresh GitHub-hosted runner, or on your own runner, which is
  not fresh. **A push is never forced.** The one exception is a re-gate's leased push of the stack branch (below). On a protected branch the push is refused, and `piv land` merges the pull
  request through the API instead, pinned to the sealed commit. The merge commit is not the sealed commit, so the land
  job checks that its tree is the gated commit's tree before it says "landed".
- **The seal** is a check run named `pivotal/gate` on the commit. The land job trusts it only if the check run is from
  the `github-actions` app, the run it names is this repo's `.github/workflows/pivotal.yml` on the default branch, the
  check run sits in the `github-actions` app's check suite for that commit, and the run's artifacts confirm the commit.
  The suite is the app's, not the run's: measured on GitHub (run 43646262167, 2026-11-14), a check run a job creates sits
  in the app's suite for its head SHA, and the workflow run has a suite of its own. What this does not prove: every
  workflow of this repo with `checks: write` holds the same app's token, so the app name and the suite do not show who
  made the seal. The artifacts of a `.github/workflows/pivotal.yml` run on the default branch are the real link, and a second such run that
  uploads matching artifacts would pass (engine/seal.py). The seal does not name who made it. This is a known limit.
- **A moved base is re-gated, not re-built.** If the base has moved since the seal, the land job goes red, pushes nothing, and
  says why, and a re-gate replays the sealed stack on the new base. Publish re-verifies the old seal on the sealed commit
  through the land job's own verifier, runs the stack check (each slice's diff text unchanged, context included) and a green
  gate on every replayed head. Only then does the stack branch move, by one leased push (`--force-with-lease`) that names the sealed commit:
  git refuses it while the branch holds another commit. Publish moves the base only by a plain fast-forward at `land`, never by a
  forced push, and the replayed head is sealed with the re-seal lines. A refused re-gate says why on the issue; run the issue again with
  `/pivotal go trusted` only then. Built and tested with fakes, not run live.
- **On a protected branch,** the push is refused, and the pipeline opens a ready stack pull request. `piv land` then
  merges it through the API, pinned to the sealed commit.
- **Stop means stop.** A run that `/pivotal stop` or `piv stop` cancelled never publishes and never lands.

## Limits you should know

- The live run is proven up to a ready pull request with a verified seal: run 43646262167 published pull request #21, and
  run 43646729868 verified its seal. The merge itself is not proven: that run stopped at "main moved; re-gate not
  dispatched". The incident and event triggers and the self-hosted runner tiers have not run live.
- The keyless check for the Kaggle endpoint is off by default (see Kaggle above).
- A writer's `/pivotal go trusted` gives a run every secret of the trusted job. Read the issue before you approve it.
- With `PIVOTAL_RUNNER_PUBLIC=trusted-only` on your own runner, every trusted run goes to that runner, not only the
  issues a writer approved with `/pivotal go trusted`, so their issue text reaches your machine. The runner holds your
  subscription CLI logins in `pv-runner`'s home and runs plan, build and gate on your machine.
- A red `main` pushed by a bot or a read-only user starts nothing and tells nobody.
- A landed change is a normal commit, and you can revert it.

### The line label is read after trust

Trust decides who a run is from before any secret is passed. The line is chosen by `decide` in `engine/plan.py`
reads the issue's labels when the plan job runs and passes them to `lines.choose` (`engine/lines.py`). So a
`pivotal:<line>` label added after trust has decided, and before that read, changes the line of a trusted run. A triager
has label rights and no write access, so a triager can do this to a writer's trusted run. The label can switch the run
to another built-in line (`build`, `docs` or `incident`) or to a custom line the repo's own preset defines. An untrusted
run always takes `build`, so a triager's label does not switch its own run.

The code bounds this. The issue text defines no line, so a label cannot add one. Trust and the caller decide which
secrets each job holds, so a label adds no secret. A custom line may name its own preset, so a label can change which
preset a run uses, and so which agent and key it uses.

Not measured: the effect of each line beyond its name. The code shows that `docs` adds the doc checks to the gate and
that `incident` takes its brief from a run link, but the rest was read from the code, not traced. No run has been made
with a label added in that window. Every later plan of the issue, a fix round or a re-gate, reads the labels again, so
the change can reach a later round too. Known limit: no check of who applied the label is in place.

### The claude call's flags

The build and review jobs call claude with the tier flags in [docs/engines.md](engines.md) (`--tools`, `--permission-mode acceptEdits` for builds, `--setting-sources user`, `--strict-mcp-config`). Not measured: a hosted call with them, whether acceptEdits keeps edits in the working directories, and whether `--setting-sources user` stops the repo's project settings from running.

## Reporting a problem

Use GitHub's private vulnerability reporting (Security -> Advisories -> Report a vulnerability), which the repository's
owner turns on in its settings. This repository does not configure it for you. Say what you saw, which job and file it
concerns, and how to reproduce it with the fake-agent tests in `test/`.

**If a key may have leaked,** rotate it at its provider first. For the Kaggle endpoint key, `piv kaggle rotate` replaces
it in the private dataset and in the secrets of your repos with the `pivotal` topic. `piv remove REPO --yes` deletes the secrets `piv init` set on that
repo, the provider keys and the Kaggle credentials included, after a warning that some may be the repo's own.

## See also

- [docs/FAQ.md](FAQ.md): costs, vendor terms, and whether it is safe to let a change land.
- The invariants F1 to F9 that these rules come from.
