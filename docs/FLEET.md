# Fleet

A fleet repo holds one pinned issue titled "Pivotal fleet". The issue summarises every repo you watch: what needs you, what
is in flight, and what the runner minutes cost this window. `piv fleet setup` installs the workflow that keeps it current,
and `piv digest --publish` renders and writes it.

## The repo

Create one private repo per owner, for example `0xctx/piv-fleet`. It holds no code. The workflow only writes the issue.
The [Quickstart](QUICKSTART.md) covers setting up the repos the fleet watches.

`piv fleet setup` refuses a public repo unless you pass `--public`. The issue lists every repo you watch, with their open
issues and pull requests, so a public fleet repo shows all of that to everyone.

## The token

`PIVOTAL_FLEET_TOKEN` is a secret of the fleet repo, and the workflow uses it to read the repos you watch. Make it a
fine-grained, read-only token for one owner, the owner whose repos the digest reads, with Metadata, Issues, Pull requests,
Actions, Checks: read. Add it under the fleet repo's Settings, then Secrets and variables, then Actions.

piv never prints or stores the token's value. `piv fleet setup` and `piv doctor --fleet` check only that the secret exists,
by its name.

The workflow's own token writes the issue and its pin. It is scoped to `issues: write` and to nothing else, and the read
token never writes.

## The schedule

`piv fleet setup OWNER/FLEET_REPO` writes `.github/workflows/pivotal-fleet.yml`. The workflow is pinned to the latest
release of the engine, as the caller is, so it runs the same digest code that release shipped.

By default it runs every 3 hours at minute 17, which is about 8 runs a day. `--every` takes 1h, 2h, 3h, 4h, 6h, 8h, 12h or
24h. Any of them repeats every day at the same minutes. You can also run it by hand: Actions, then pivotal-fleet, then Run
workflow.

## The minutes it costs

Each run takes at least 1 minute of Actions time. At the default schedule that is about 8 runs a day, so at least 8 minutes
a day. Hosted minutes are free on a public repo. On a private repo they count against your plan's minutes, and a
self-hosted runner is not billed. The fleet issue reports the minutes each repo used over its window, so you can see what
the fleet itself costs.

## Setup

Usage:

```
piv fleet setup OWNER/FLEET_REPO [--every INTERVAL] [--public] [--update]
piv doctor --fleet OWNER/FLEET_REPO
```

1. Create the private fleet repo, for example `0xctx/piv-fleet`.
2. Create the token (see above) and add it to the fleet repo as `PIVOTAL_FLEET_TOKEN`.
3. Run `piv fleet setup 0xctx/piv-fleet`. Add `--every 6h` to change the interval, `--public` for a public fleet repo, or
   `--update` to replace a workflow that differs from the release's. Without `--update`, setup refuses to replace a workflow
   that differs, and writes nothing.
4. Run `piv doctor --fleet 0xctx/piv-fleet`. It prints one line for the fleet repo: the workflow is installed, and the token
   is set. A problem line gives the one command that fixes it.
5. Run the workflow once from the Actions tab to see the first issue without waiting for the schedule.

`piv fleet setup` reads everything first and writes once. A refusal changes nothing in the fleet repo.

## What the issue shows

The issue has three parts. Needs You lists the ready pull requests, the blocked issues, the red mains, the issues with no
run after 15 minutes, and the repos that could not be read. Repos with Activity lists the new issues and the other work in
each repo. Runner Minutes (Window) totals the minutes each repo used in the window.

The issue is updated only when its content changes, and it is pinned after each update. A token that expires within 7 days
is named at the top of the issue.

An outside agent can read the same facts from `piv digest --json` and act on them. [AGENT.md](AGENT.md) says what it may
read and do, and which credentials it must never hold.

## Limits

The fleet posts one issue: there is no notification (ntfy) and no GitHub Pages page. One fleet cannot span several owners, so
each owner runs their own fleet repo and token.
