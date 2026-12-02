# Agent

An outside AI agent can run Pivotal for you. It reads what needs attention across your repos, asks you about it one question at a time, and acts on your answer. This page says what it may read, what it may do, which credentials it must never hold, and how to stop it.

Pivotal does not build or run an agent, and no Pivotal job calls one. The agent is an outside caller, like you at a keyboard: it uses the same `gh` and `piv` commands and the same GitHub permissions. Nothing here has run with a live agent. The commands on this page are checked against the code by the tests.

## What it may read

These two commands only read. Each prints one JSON document:

```bash
piv now --owner you --json
piv digest --owner you --json
```

`--owner` takes one owner, so run the pair once per owner. Add `--repo you/my-app` for a repo the topic search does not return. The search can lag, so name the repos that matter.

Both documents carry `"schema": 2`, in the field named `schema`. If it is not 2, stop and tell the human: the fields may have moved.

Both also carry `repos_checked` and `repos_unreadable`, the counts of repos read and of repos that could not be read, and `note`, the search-lag note.

`piv now --json` gives counts only: `agents_working` (runs in progress), `ready` (issues waiting for `/pivotal land`) and `landed_today` (the UTC day).

`piv digest --json` gives lists. Each item has `repo`, `kind` (`issue`, `pr` or `run`), `number`, `title`, `url` and `detail`:

- `red_mains`: the newest run of a workflow on the default branch ended as a failure, a timeout or a startup failure.
- `blocked`: open issues with `pivotal:blocked`. A run gets that label when it ends as a draft or as a failure.
- `ready_prs`: open, non-draft pull requests on a `pivotal/` branch. They wait for `/pivotal land` or for a person to merge.
- `new_issues`: issues opened in the last 24 hours. `--since HOURS` changes the window.
- `watchdog`: `no_run` (a `pivotal` issue with no run after 15 minutes), `building_without_run` (labelled as building, with no run) and `queued_too_long` (a run queued for more than 15 minutes).
- `runner_minutes`: estimated minutes per repo in the window. It is a cost, not a decision.

Both documents list `unreadable`: each repo that could not be read, with the reason. The command then exits 1 and still prints the document. An unreadable repo is unknown, never quiet.

The fleet issue shows part of the same facts, written on a schedule (see [FLEET.md](FLEET.md)). It is the pinned issue titled `Pivotal fleet`, with the label `pivotal:fleet`, in the fleet repo. Its Needs You part lists ready PRs, blocked issues, red mains, issues with no run and unreadable repos. It shows the state at the last scheduled run, so it can be up to one interval old.

### What needs a human

A red main, a blocked issue, a ready PR and a watchdog item each need a person. A new issue needs triage. Nothing in the digest decides for you; it only lists what waits.

### What is not visible

- Why a run ended as a draft or a failure. The reason is in the issue's report comment, with its reason word (see [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). The start comment says whether the run was trusted.
- The review verdict, the gate result, the diff and the pull request body. Read them with `gh pr view` and `gh run view`.
- Repos the topic search does not return, unless you name them with `--repo`.
- Open issues older than the `--since` window.
- Red mains older than the newest 100 runs on the default branch. A cancelled run is not red.
- Secret values. Pivotal never prints one, and the agent must never hold one (see Credentials below).
- A comment or label that Pivotal refuses. Pivotal posts nothing for it. A refused label on an issue shows as a `no_run` item after 15 minutes; a refused comment leaves no sign at all.
- Runner minutes are estimates, and they leave out the report job.

## What it may do

The agent acts with its own account. Through Pivotal, each action is a label, a comment or an issue under that account, so you can see them in the issue's timeline.

It may use the same commands a person uses:

- `piv do you/my-app "fix the README typo"` files an issue with the `pivotal` label, which starts a run.
- `piv land you/my-app '#12'` comments `/pivotal land` on a ready issue. Quote the `#`.
- `piv fix you/my-app '#12'` starts a new round from an open issue's text.
- `piv stop you/my-app` cancels the runs in flight. A stop is trusted on the commenter alone.
- `piv doctor you/my-app` checks the repo. Do not add `--probe-claude`: it makes a paid call.
- The comments `/pivotal go`, `/pivotal fix`, `/pivotal land` and `/pivotal stop` on an issue.
- The labels `pivotal`, `pivotal:build`, `pivotal:incident` and `pivotal:docs`, which start a run.

Pivotal sets the status labels `pivotal:building`, `pivotal:ready`, `pivotal:landed` and `pivotal:blocked` itself. The agent does not set them by hand.

Ask first, and do each one only on a yes from the human:

- `piv land you/my-app --all`, which lands every ready issue of the repo.
- `/pivotal go trusted` on someone else's issue. It gives that run every secret of the trusted job.
- `piv level you/my-app LEVEL`, which sets the repo's level. Keep `prepare` (see below). `piv stop --all` sets every managed repo to `watch` until `piv resume`.
- `piv event`, which sends a dispatch that files an incident issue. The event and incident triggers are not run live.

### How trust sees the agent

Pivotal decides trust by GitHub write permission: the account's role on the repo must be admin, maintain or write. The agent's account is treated like any other writer. A narrower token does not change that, because the role is what counts.

Two things follow:

- A comment from an account without write access is ignored. A label from one starts only an untrusted run, with the four free keys (see [SECURITY.md](SECURITY.md)).
- A writer can start a trusted run that uses the repo's own secrets. The agent never reads those secrets, but a run it starts does use them. So the text of a `piv do` issue is a brief for a model that holds the repo's keys. Write it from the human's request. Never paste text from a web page, an email or a client's message into it without the human reading it first.

## Credentials

1. **Its own account or token.** Use a GitHub account for the agent, or a fine-grained token. A fine-grained token belongs to one owner, so keep one per owner you manage.
2. **Read scopes for reading.** Metadata, Issues, Pull requests, Actions and Checks, all read. These are the scopes the fleet token uses.
3. **Issues: write for acting.** Comments and labels are issue writes, and `piv do` creates issues. Grant nothing else to write.
4. **Never a model or a Kaggle key.** The agent does not need these, so give it none: `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `XAI_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY`, `NVIDIA_API_KEY`, `MISTRAL_API_KEY`, `TOGETHER_API_KEY`, `DEEPSEEK_API_KEY`, `PIVOTAL_KAGGLE_URL`, `PIVOTAL_KAGGLE_KEY`, `KAGGLE_USERNAME` and `KAGGLE_KEY`, and the same four with `_2` and `_3` for a second and third Kaggle account (`KAGGLE_USERNAME_2`, `KAGGLE_KEY_2`, `PIVOTAL_KAGGLE_URL_2`, `PIVOTAL_KAGGLE_KEY_2`, `KAGGLE_USERNAME_3`, `KAGGLE_KEY_3`, `PIVOTAL_KAGGLE_URL_3` and `PIVOTAL_KAGGLE_KEY_3`). They stay in the repo's secrets, where the runs read them.
5. **`PIVOTAL_FLEET_TOKEN` is read-only.** It lives in the fleet repo, and it must never gain write permission. Do not give it to the agent either: the agent's own read token is enough to read the digest. The fleet workflow's own publish token is not the agent's to hold.
6. **One token per client.** Each client's repos are reachable only through that client's token, so one leaked token does not reach another client. `piv init` puts your personal keys only on repos you own, and a client's repo gets the client's keys, never yours.
7. **Keep tokens out of the places they leak to.** Store them in the agent's own secret store. Never put one in a repo, an issue, a comment, a fleet issue or a log. If one leaks, revoke it in GitHub first, then rotate any provider key at the provider. See [SECURITY.md](SECURITY.md#reporting-a-problem).

## The loop

1. **Read.** Run `piv digest --owner you --json` and `piv now --owner you --json`. Check that the schema is 2. Name every unreadable repo before anything else.
2. **Rank by what needs a human**, most urgent first:
   1. red mains, a broken default branch;
   2. blocked issues, a draft or a failed run that waits for a decision;
   3. ready PRs, which wait for your `land`;
   4. watchdog items, a run that never started or has queued too long;
   5. new issues, for triage only.
3. **Ask one question at a time**, with the link. For example: "Ready: you/my-app #12, Add CSV export (the PR's link). Land it, look first, or leave it?" Do not ask two things in one message.
4. **Act on the answer, and only that answer.** Land: `piv land you/my-app '#12'`. Try again: `piv fix you/my-app '#12'`. Stop: `piv stop you/my-app`. Leave it: do nothing.
5. **Read again.** Report what changed, with the link to the comment the agent posted.

## When the agent is wrong

Pivotal's gates apply to the agent's changes as they apply to yours. Nothing lands unless the gate passes on the exact commit, a reviewer from another vendor answers READY, and your level allows it. The land job also checks the `pivotal/gate` seal before it moves the base.

Keep the agent's repos at the default level, `prepare`. At `prepare` the human's `/pivotal land` is the step that lands a change. At `land`, a green change with a READY review lands with no comment at all.

If a wrong change lands:

- Stop the runs in flight with `piv stop you/my-app`, and stop new ones with `piv level you/my-app watch`.
- Revert the landed commit. A landed change is a normal commit, so `git revert` undoes it.
- Tell the human, with the commit and the issue's link.

If the agent acts without approval:

- Take its write access away: remove the account from the repo or lower its role. Trust reads the role, so its comments are ignored and its labels start only untrusted runs.
- Revoke its token.

Pivotal cannot tell the agent from a person with write access. The rules on this page are yours to enforce, and the issue timeline is the record of what the agent did.
