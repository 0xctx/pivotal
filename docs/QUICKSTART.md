# Quickstart: your first 15 minutes

Start in the browser. Make a repo from the template [0xctx/pivotal-starter](https://github.com/0xctx/pivotal-starter), set it up in three phases, and file each change as an issue. The `piv` terminal path is an optional alternative, at the end of this page.

**The browser path has not run end to end live.** Each phase below is by inspection, not yet run live.

To take your own idea through the steps, read the [walkthrough](WALKTHROUGH.md): one idea, in your own words, to a pull request you land.

The proven line, in one table; [docs/engines.md](engines.md#live-record) is the source of truth. The engine version is not recorded for these runs, except where the Live record names one.

| Status | What |
|---|---|
| **Proven live (run id, date)** | Run 43279525237 (2026-11-12, `0xctx/piv-sandbox-private`, preset `free-kaggle`): `trust`, `ack`, `plan`, `models-up` and `build` ran on real GitHub, Kaggle and ngrok, and `pi:kaggle/qwen3.6-35b-a3b` produced a real patch (a README typo). Run 43646262167: `review`, `assemble`, the gate job and `publish`, which published stack pull request #21, ready, with the `pivotal/gate` check passing. Run 43711778363 (2026-11-15): `piv land` merged the sealed commit as `89bf581`. |
| **Built and tested with fakes, not run live** | the incident and event triggers; the self-hosted runner tiers; `piv demo`; a review run on the one-key preset, which had no OpenRouter credits when it was tried (no run id recorded: UNMEASURED); and a merge after the base moved (the land job sends a re-gate dispatch, a live run received it (run 44978175094, engine v1.1), and replaying the stack on the new base is not run). |
| **Known limits** | free reviewer tiers rate-limit, and a run falls through to the next entry; a cold Kaggle start can take several minutes (UNMEASURED: listed under the Live record's not-proven items); a build's provider errors are not read live, since build agents run in text mode (UNMEASURED live). |

>
> No GPU-hour or cost figure for a Pivotal run is measured: the proven row above holds only what the live record in
> [docs/engines.md](engines.md#live-record) shows.
> The times are targets, not measurements: **Not measured.**
> The target is that a fresh reader can finish this Quickstart in 15 minutes or less: a target, not a measurement.

## The browser-first path (no terminal step)

Use this path if you would rather click than type. It starts from the Pivotal starter: a repo made from the template
`0xctx/pivotal-starter`. The starter's own README has the same three phases. They are done in order:

- **(a) once per Kaggle account**
- **(b) once per repo**
- **(c) for each change**

It replaces steps 1 to 4 of the terminal path below, and steps 5 to 7 have browser equivalents in (c). Setup is in the browser, except two cases that
need one terminal command: a second repo for the same Kaggle account, and a repo an organisation owns. Both are named under "Where a terminal is still needed" below.

### (a) Once per Kaggle account

*By inspection, not yet run live.*

You need a Kaggle account with its username (`KAGGLE_USERNAME`) and an API token (`KAGGLE_API_TOKEN`), and an ngrok account
with its free static domain (the address `https://` plus the domain is `PIVOTAL_KAGGLE_URL`) and its authtoken (`NGROK_AUTHTOKEN`).

Then, in the browser:

- Make a fine-grained personal access token for this repo only: `PIVOTAL_SETUP_TOKEN`. Give it the repository permissions
  Secrets and Variables, both Read and write; Metadata: Read comes with them. The run's own token cannot set repository
  secrets, so the setup needs this one.
- Settings, then Secrets and variables, then Actions. Add the secrets `KAGGLE_USERNAME`, `KAGGLE_API_TOKEN`, `NGROK_AUTHTOKEN`,
  `PIVOTAL_KAGGLE_URL` and `PIVOTAL_SETUP_TOKEN`, each with its value.
- Actions, then Kaggle setup, then Run workflow. Leave "rotate" unticked. The run makes the endpoint key itself and never shows
  it, creates the private dataset `<your username>/pivotal-serve-secrets`, and sets `PIVOTAL_KAGGLE_URL` and
  `PIVOTAL_KAGGLE_KEY` on this repo. Its last line names those two secrets when both are set.
- Confirm in Kaggle that the dataset shows as private. The run's log says so too: no Kaggle read reports a dataset's privacy.
- If you do not expect to rotate the key, delete the `PIVOTAL_SETUP_TOKEN` secret and revoke the token in GitHub. Add the token
  again only to run Kaggle setup with rotate ticked.

The run stops before any write when a value is missing or malformed, when the dataset already exists (run it again with rotate
ticked to replace the key), or when you do not own this repo. The endpoint is set only for its owner. Check Kaggle's terms yourself; these docs do not read them.

A second repo for the same Kaggle account cannot use this run: it finds the dataset, and a rotate from it would leave the first
repo on the old key. Replace the key for every repo that holds it in one terminal command: `gh piv kaggle rotate you/app1 you/app2 --only`.
Each repo you leave out keeps the old key, which the endpoint no longer accepts.

### (b) Once per repo, in the browser

*By inspection, not yet run live.*

Browser only, with no command. The starter's caller file is already pinned to the release, so this path never asks for a
commit SHA. The browser steps further down, which copy the caller by hand, do need one.

- Settings, then Actions, then General, then Workflow permissions: allow GitHub Actions to create and approve pull requests.
- Settings, then Secrets and variables, then Actions. Secrets: `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `KAGGLE_USERNAME` and `KAGGLE_KEY`.
  `KAGGLE_KEY` is the same API token you gave `KAGGLE_API_TOKEN` in (a); the factory reads it under this name.
  `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` come from (a) and are not typed.
- The same page, the Variables tab: `PIVOTAL_CHECK` with the value `test -s README.md`, and `PIVOTAL_PRESET` with the value `free-kaggle`.
  Pivotal starts no run without either. Leave `PIVOTAL_LEVEL` unset: unset means `prepare`.
- Issues, then Labels: create the eight labels that `piv init` creates (`pivotal`, `pivotal:building`, `pivotal:ready`,
  `pivotal:landed`, `pivotal:blocked`, `pivotal:build`, `pivotal:incident`, `pivotal:docs`). Without `pivotal:building`, a run is refused.
- The Check workflow runs `test -s README.md` on every push, to any branch. A failed run on the default branch files an incident.
- Settings, then Pages, then Source: GitHub Actions, before any change reaches the default branch. The starter's `Pages` workflow publishes its `site/` folder there, and a failed Pages run on the default branch files an incident too.

### (c) For each change, in the browser

*By inspection, not yet run live.*

Browser only: open the starter's Ask Pivotal issue form, or add the `pivotal` label to an issue. When the report says the change
is ready, read the pull request, then comment `/pivotal land` on the issue. `piv do` adds the same label and `piv land` posts the
same comment. No run has been started from a browser alone, so this step is
browser-only by what it does, not by a run.

The site publishes when a push to the default branch starts the `Pages` workflow. A land made by `/pivotal land` pushes with Pivotal's own token, which starts no workflow. To have a land start the `Pages` workflow, set the repo variable `PIVOTAL_DEPLOY_WORKFLOWS` to `pages.yml` (WALKTHROUGH, section 9). GitHub's workflow dispatch takes a branch or tag for `ref`, never a sha, so the run builds the default branch's tip when it starts, not the sealed commit. A caller written by an earlier version must be re-rendered first: run `piv init you/my-app --check 'test -s README.md' --update` with the same flags as its first setup. Without that, the variable does nothing and prints nothing. Built and tested with fakes, not run live. Without the variable, merge the pull request yourself to see the site. Only GitHub Pages is wired in.

### Where a terminal is still needed

Phases (a), (b) and (c) need none for a repo you own that is the first one of its Kaggle account. Two cases still use the terminal:

- a second repo for the same Kaggle account: `gh piv kaggle rotate you/app1 you/app2 --only`, naming every repo that holds the key;
- a repo an organisation owns: the run refuses it, because the endpoint is set only for the repo's owner. From a terminal,
  `gh piv kaggle setup --mine my-org my-org/app` counts that organisation's repos as yours.

No fresh reader's run of this path is recorded, so the timing note above applies to it too.

## What you need

- **GitHub:** a repo with Actions enabled. Private repos use your Actions minutes; public repos are free.
- **A preset,** chosen by setting the repo variable `PIVOTAL_PRESET` to its name (phase (b) below). The table is generated from `presets/*.json` by `tools/reference.py`. Each row names the secrets its preset reaches, and each entry that no Live record run measured is `UNMEASURED`.
- **Nothing else.** `free-kaggle`, the default, needs no Claude token. agy is not supported.
- **Kaggle.** The default preset builds on a Kaggle GPU, so it needs your Kaggle account and an ngrok domain (phase (a), or `piv kaggle setup` in the terminal path). One shared Kaggle account is still the default. Pooling several accounts behind one repo is built and tested with fakes only, and is not run live ([docs/engines.md](engines.md#pooling-accounts)).

<!-- preset-table:start -->
| Preset | Needs (secrets) | For | UNMEASURED |
|---|---|---|---|
| `claude-sub` | `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Claude subscription (anthropic sonnet and opus, run by the claude agent) builds: optional, uses your Claude plan, not the init default. | `claude:anthropic/sonnet`, `claude:anthropic/opus`, `omp:openrouter/google/gemini-3-flash-preview` |
| `free-api` | `GEMINI_API_KEY`; `GROQ_API_KEY` | Two keys, no Kaggle: GEMINI_API_KEY and GROQ_API_KEY only. | `pi:google/gemini-3.6-flash`, `omp:groq/openai/gpt-oss-120b` |
| `free-kaggle` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Open models first: the free path. | `omp:openrouter/google/gemini-3-flash-preview` |
| `kaggle-haiku` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`; `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Free path first, Claude as the fallback builder. | `claude:anthropic/haiku`, `omp:openrouter/google/gemini-3-flash-preview` |
| `one-key` | `OPENROUTER_API_KEY` | One OpenRouter key (OPENROUTER_API_KEY) reaches both vendors through omp, the default agent. | `omp:openrouter/deepseek/deepseek-v4-flash`, `omp:openrouter/google/gemini-3-flash-preview` |
| `recommended` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GEMINI_API_KEY`; `GROQ_API_KEY` | Build: Kaggle-served Qwen (alibaba, kaggle/catalog.json) through pi, measured (run 43279525237); then Gemini (google, GEMINI_API_KEY) through pi, when the Kaggle entry is skipped because its endpoint is down or refused. | `pi:google/gemini-3.6-flash` |
| `experimental-bonsai` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `bonsai-2-27b`, reviews as free-kaggle | every entry, and the model `bonsai-2-27b` |
| `experimental-gemma` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `gemma-4-26b-a4b-ud-iq4-xs`, reviews as free-kaggle | every entry, and the model `gemma-4-26b-a4b-ud-iq4-xs` |
| `experimental-laguna` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `laguna-xs-2.1-q4km`, reviews as free-kaggle | every entry, and the model `laguna-xs-2.1-q4km` |
| `experimental-lfm` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `lfm2.5-24b-a2b-q4-0`, reviews as free-kaggle | every entry, and the model `lfm2.5-24b-a2b-q4-0` |
| `experimental-mellum` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `mellum-2.1-12b-a2.5b-thinking-q4km`, reviews as free-kaggle | every entry, and the model `mellum-2.1-12b-a2.5b-thinking-q4km` |
| `experimental-qwen` | `PIVOTAL_KAGGLE_URL` and `PIVOTAL_KAGGLE_KEY` (set by the Kaggle setup, or `piv kaggle setup`); `KAGGLE_USERNAME` and `KAGGLE_KEY` (your Kaggle account); `GROQ_API_KEY`; `GEMINI_API_KEY`; `OPENROUTER_API_KEY` | Experimental: Kaggle model `qwen3.8-27b-ud-iq4-xs`, reviews as free-kaggle | every entry, and the model `qwen3.8-27b-ud-iq4-xs` |
<!-- preset-table:end -->

- `recommended`: the Kaggle endpoint pair and your Kaggle account (`KAGGLE_USERNAME`, `KAGGLE_KEY`), `GROQ_API_KEY` and `GEMINI_API_KEY`. The Kaggle Qwen builds (measured, run 43279525237). Gemini builds only when the Kaggle entry is skipped, and that Gemini build is **UNMEASURED**: no run has built with it as a fall-through. A missing `PIVOTAL_KAGGLE_KEY` ends the build red and never reaches Gemini. Reviews are gpt-oss-120b on Groq, then Gemini twice (measured, runs 43562562687 and 43646262167), so a Gemini build is reviewed by Groq alone. No Claude token. For `recommended`, set the repo variable `PIVOTAL_PRESET` to `recommended` and add the secrets above in Settings.

To choose a different agent or model, or to write your own preset, see [MODELS.md](MODELS.md).

## The terminal path (optional)

Use this path if you want the `piv` CLI instead of the browser. It takes the same keys and the same repo settings, and each step runs one command. Put the keys in your shell for the commands below, or let `piv init` ask for them in step 4. It reads the keys from your environment, sends them to GitHub, and never prints them.

```bash
export GROQ_API_KEY=...                          # reviewer keys for the free-kaggle preset
export GEMINI_API_KEY=...
export OPENROUTER_API_KEY=...                    # also the one-key preset's key
```

## 1. Install the extension

```bash
gh extension install 0xctx/gh-piv
gh piv --help
```

The commands below say `piv`. `gh piv` runs the same thing, and `piv` on its own needs a shell alias: `alias piv='gh piv'` in your profile.

Nobody clones the engine: `piv init` pins the caller to a release of `0xctx/pivotal`.

### Where it runs

Nothing runs on your computer. Labelling an issue starts GitHub Actions on GitHub's own machines; they build, review and gate the change and open a pull request. You do not clone anything to use it and you do not run a server.

```text
issue labelled
   ↓
GitHub runner builds
   ↓
another vendor's model reviews
   ↓
your tests gate
   ↓
PR ready for you
   ↓
you comment `/pivotal land`
```

## 2. Create a demo repo with a typo

```bash
gh repo create you/my-app --private --clone
cd my-app
printf '# my-app\n\nA small demo app. Its readme has a teh typo.\n' > README.md
git add README.md
git commit -m "Add a demo readme"
git push -u origin HEAD
```

A private repo's runs use your GitHub Actions minutes. A public repo's runs are free, but strangers can file issues on it,
so keep the demo private. You do not clone the engine: `piv init` pins the caller to a release of `0xctx/pivotal`.

## 3. Kaggle for the free GPU build

The default preset, `free-kaggle`, builds on a Kaggle GPU, so its repo needs a Kaggle endpoint. Set it up with
`piv kaggle setup you/my-app` (see `piv kaggle setup --help`). `piv init` does not set it up.
The `one-key` preset runs entirely on GitHub-hosted runners with no GPU, so it needs no Kaggle; pass `--preset one-key`
in step 4 to use it.

## 4. Set the repo up for Pivotal

```bash
piv init you/my-app --check 'test -s README.md'
piv doctor you/my-app
```

In a terminal, `piv init` asks for each key its preset needs that is not in your environment, before it writes anything. Each key is hidden as you type, and sent to GitHub on stdin only. Press Enter to skip one. It looks like this with no keys set:

```text
GROQ_API_KEY: gpt-oss-120b on Groq, a reviewer. Sign-up page: console.groq.com/keys
GROQ_API_KEY (input hidden, Enter to skip):
GEMINI_API_KEY: a Gemini key, for a reviewer or a builder. Sign-up page: aistudio.google.com/apikey
GEMINI_API_KEY (input hidden, Enter to skip):
OPENROUTER_API_KEY: OpenRouter, billed per token, the last reviewer. Sign-up page: openrouter.ai/keys
OPENROUTER_API_KEY (input hidden, Enter to skip):
secret PIVOTAL_KAGGLE_KEY: not in the environment: run `piv kaggle setup` to make the Kaggle endpoint; init does not ask for it
```

Without a terminal, for example in a script, `piv init` asks nothing: it names each missing key with the command that sets it. To set the keys by hand instead, use the browser steps in [Without `piv init`, in the browser](#without-piv-init-in-the-browser).

- `--check` is the command that gates each change. It is required, and `test -s README.md` (the README is not empty)
  is enough for this demo. A real repo uses its test command, such as `npm test`.
- No `--preset` is needed: `piv init` defaults to the shipped `free-kaggle` preset (open models, the free path; it needs the
  Kaggle endpoint from step 3). For `--preset one-key` (one OpenRouter key, not run live), pass it here.
- `piv init` adds the labels and the `pivotal` topic, sets the variables and the secrets it finds in your environment or is given at the prompt (your personal keys only on a repo you own),
  lets Actions open pull requests, and writes `.github/workflows/pivotal.yml`. It does not run the check; the first run does.
  The caller watches your repo's workflows by name for a red main, and `piv init` prints `red-main trigger: watching <names>`.
  A repo with no workflow besides the caller is refused before anything is written: add your CI workflow, or pass
  `piv init you/my-app --check 'npm test' --no-ci` to leave the red-main trigger off. With `--no-ci` the caller has no
  `workflow_run` trigger at all: that block is not in the file (GitHub refuses a caller with an empty `workflows`
  list), so a red main starts no incident, and `piv init` prints `red-main trigger: off (--no-ci)`.
- `piv doctor` checks the result. Fix every line marked as a problem, each has a fix line under it. Its verdict also says
  `no` when the caller watches a workflow the repo does not have, or none at all: run `piv init you/my-app --check 'npm test' --update` once you
  have added the workflow, or pass `--no-ci` to leave the trigger off.
- The last two lines of `piv doctor` are the verdict: `ready for prepare: yes` means the repo can run the factory at
  prepare, and `ready for land: yes` means it can also land. A `no` names each reason after the colon: a line above it, or a
  setting you have not made yet, such as `PIVOTAL_CHECK`. Land also needs a reviewer from another vendor whose secret is set
  in the repo; without one, a run stops at prepare.

If `piv init` stops with "has no release yet", the engine repo `0xctx/pivotal` has no release for `piv init` to pin. Pass
`--release` with a commit SHA of `0xctx/pivotal` to pin one yourself: this step cannot finish without one.

The demo repo is yours, so the keys its preset uses are set on it: the Kaggle and free model keys you export, not your Claude token.

### What you do once per repo

`piv init owner/repo --check 'your test command'` is the only command, run once from any machine with `gh` logged in (your laptop, a GitHub Codespace, a cloud shell). It works through the GitHub API and needs no clone of the target repo.

It sets:
- one workflow file: `.github/workflows/pivotal.yml` (pinned to a release of `0xctx/pivotal`)
- labels: `pivotal`, `pivotal:building`, `pivotal:ready`, `pivotal:landed`, `pivotal:blocked`, `pivotal:build`, `pivotal:incident`, `pivotal:docs`
- the `pivotal` topic
- repo variables: `PIVOTAL_CHECK`, `PIVOTAL_SETUP`, `PIVOTAL_PRESET`, `PIVOTAL_LEVEL`; and, only when Actions could not open pull requests before, `PIVOTAL_PRIOR_CAN_APPROVE_PRS` set to `false`, which is what it was, so `piv remove` can put it back
- secrets found in your environment: `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `MISTRAL_API_KEY`, `TOGETHER_API_KEY`, `DEEPSEEK_API_KEY`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_KEY`, `KAGGLE_USERNAME`, `KAGGLE_KEY`
- allows Actions to open pull requests

Your personal keys (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `KAGGLE_USERNAME` and `KAGGLE_KEY`) go only on a repo you own. On any other repo `piv init` skips them and says so, and sets the rest. `--mine OWNER`, repeated for each organization you run, counts that owner's repos as yours, and `--allow-personal-keys` sets them anyway, with a warning. `piv doctor --mine OWNER` takes the same flag, so its Personal keys check agrees with init. The Kaggle endpoint pair (`PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_KEY`) follows the same rule, and `--allow-shared-kaggle` sets it anyway. The rule and its reasons are in [the Secrets section](SECURITY.md#secrets).

### Without `piv init`, in the browser

The same setup, by hand:

1. Settings → Actions → General → Workflow permissions: allow "GitHub Actions can create and approve pull requests".
2. Settings → Secrets and variables → Actions: add each variable the list above names (Variables tab) and each secret your preset needs (Secrets tab).
3. Repository main page → gear next to About → Topics: add `pivotal`.
4. Issues → Labels: create the eight labels listed above.
5. Create `.github/workflows/pivotal.yml` from `templates/caller.yml` at a release of `0xctx/pivotal`, with `__PIVOTAL_ENGINE__` replaced by `0xctx/pivotal` and the pin placeholder replaced by that release's commit SHA. The SHA is needed here, so this step cannot be finished from the browser alone.

GitHub's menu names change from time to time; if one is missing, search the repo settings for the item's name.

### Day to day, in the browser or the GitHub app

Open an issue and add the `pivotal` label; read the report comment and the pull request; comment `/pivotal land` (or merge the ready PR). `piv do` and `piv land` are shortcuts for the same two actions.

### Alerts

GitHub notifies you of the report comment as it does for any comment on your issue; for a phone push set the repo variable `PIVOTAL_NTFY` to a topic name and subscribe to it in the ntfy app (implemented and tested with a fake, not run live).

## 5. File the task

```bash
piv do you/my-app "fix the README typo"
```

The output looks like this (the link is different each time):

```text
piv do you/my-app: line build, trigger label pivotal
issue created: https://github.com/you/my-app/issues/<n>
label pivotal added: the run starts when ack comments
waiting for ack's run link
run link: https://github.com/you/my-app/actions/runs/<id>
```

`piv do` files a new issue, adds the `pivotal` label, which starts the run, and waits for the run's first comment.

## 6. Watch the run

```bash
piv now
```

It prints the headline, with the counts filled in:

```text
⚡ <N> agents working for you right now · <N> ready for you · <N> landed today (UTC)
```

Open the run link. Its first comment says `run #N started (free-kaggle, trusted)`. The run then goes through its stages:

1. **plan**: it runs your check on the base and turns the task into one slice, checked against the slice rules.
2. **build**: the Kaggle-served Qwen model changes the repo. Then your check runs on the change.
3. **review**: a different vendor, gpt-oss-120b on Groq first and then Gemini, reads the change and answers READY or NEEDS FIXES.
4. **assemble**, **gate** and **publish**: the change is checked again on a fresh machine for that exact commit, and a
   pull request is opened.

The run ends in one of three states, and the report comment says which one and why:

- **ready for you**: a pull request that is green and reviewed. Go to step 7.
- **draft**: a pull request kept back from landing, with the reason the report gives, such as "open the draft PR and read
  the review verdict before deciding". To try again, `piv fix you/my-app '#1'` starts a new run from the issue's own text,
  not from the draft pull request.
- **failed**: the reason is in the comment. Read `piv doctor you/my-app` for the setup.

A missing or malformed plan or result opens no pull request, and that change is not landed.

## 7. Land it

```bash
piv land you/my-app
```

This comments `/pivotal land` on the one ready issue (add `'#1'` to name it). Pivotal lands only the commit it sealed. If the
base branch has moved since then, Pivotal does not push: nothing lands, the issue stays ready, and the land job goes red with a
comment that says why. The land job sends a re-gate dispatch and a live run received it (run 44978175094, engine v1.1). The factory then replays the stack on the new base,
gates each replayed head and seals it when every gate is green (built and tested with fakes, not run live). When the issue says
the stack was re-sealed, run `piv land` again. When it names a refusal, nothing was sealed: `/pivotal go trusted` (a comment on
the issue) starts a new run from the issue's text. When the base contains the sealed commit, the
issue gets a "landed" comment and closes. Open `README.md` on the default branch: the typo should now read `the`, not `teh`.

## Clean up

```bash
piv remove you/my-app --yes
```

This undoes `piv init` for the repo: the workflow file, the labels, the topic, the variables, and the secrets init set. Those
secrets can include your provider keys and your Kaggle credentials, which the repo may have held before; `piv remove` cannot
tell them from the repo's own, so it warns about them before it removes them. It does not delete the repo. Delete that with `gh repo delete you/my-app --yes` once you are done with it.

## When something is wrong

- `piv doctor you/my-app` names each problem and its fix.
- `piv stop you/my-app` cancels the runs in flight.
- `piv level you/my-app watch` stops new runs from starting. `piv level you/my-app prepare` puts it back.
- The report comment's reason word is explained in [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md).
- An outside agent can read the digest and act on your answers: see [docs/AGENT.md](AGENT.md).
