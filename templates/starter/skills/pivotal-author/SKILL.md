---
name: pivotal-author
description: How to add or change a job in pivotal.toml from a plain-English request. Use it for every automation request.
---

# Adding a Pivotal job

The request describes something this repo should do on its own. Turn it into the smallest working job.

1. Read `PIVOTAL.md`: every key `pivotal.toml` accepts, with examples. Read the existing `pivotal.toml` too, and copy
   the style of a similar job in it.
2. Pick the kind:
   - **Script job** (`run = "..."`): anything a command can do. Put real code in `scripts/<name>.py` (Python 3.11,
     standard library) rather than a long `run` line. Add `net = "models"` and call `$PIVOTAL_GATE` with
     `$PIVOTAL_MODEL` (see `scripts/ask.py`) when it needs an AI model; `net = "internet"` when it fetches the web.
   - **Agent job** (`agent = "omp"`): when the work is changing code or text with judgement. Put its goal in
     `goals/<name>.md` and give it a `verify` command that proves the change works. For work too big for one
     change, an issue job with `tickets = 4` plans first and splits the work into tickets (see the `piv` job in
     https://github.com/0xctx/pivotal-issue-to-pr/blob/main/pivotal.toml).
3. Pick when it runs: `every = "1d"` (or `6h`; at least `1h`, and GitHub may start it hours late), `after = "other-job"`, `changes = ["docs/**"]`, or an
   `issue = "label"`. A job with none of these runs only by hand. Pivotal has no weekday or clock time: for "every
   Monday at 9", use `every = "7d"` and say so in your summary.
4. Give it the narrowest `writes` that covers what it changes. Never `.github/`.
5. Check your work: `python3 -I /engine/pivotal/cli.py check /work` must print the jobs, with no error and no
   warning. Run a new script once yourself if it needs no secret.
6. A job that needs a key names it with `secrets = ["NAME"]` (scripts) or uses the model keys already set up.
   Prefer the model names already in `[models]`; a new one must be listed in
   `/engine/data/omniroute-models.json` (`grep -n "provider/model" /engine/data/omniroute-models.json`).

Finish with a short summary for the person who asked: what the job does, when it runs, and which secrets (if any)
they must add under Settings > Secrets and variables > Actions before it works.
