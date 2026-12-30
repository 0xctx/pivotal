---
name: learn
description: Turn the history of recent runs into one small change to the rules or a skill, proposed for a person to merge.
---

# Learn

An agent here works in a sealed box and cannot ask questions, so every question becomes a written assumption.

In `/task/history.json`, `other_jobs` lists how the other jobs' recent runs went: status, rounds, verify, verdict. Find
what went wrong more than once: every round used, verify failed, NEEDS FIXES at the end. For that one pattern:

1. Name its cause: an unclear plan, missing context, or a missing check.
2. Propose the smallest fix: one rule in `AGENTS.md` (missing context), one line in `skills/plan` (unclear plan), or
   one line in `skills/validate` naming a check to run (missing check). `scripts/validate.sh` is not yours to change.
3. Replace a rule rather than add one. `AGENTS.md` stays under 60 lines and every skill keeps its name and
   description: `python3 scripts/check_skills.py` must pass.

One pattern, one change. When the history shows nothing repeated, change nothing and say so.
