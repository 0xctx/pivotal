---
name: prime
description: Use it for every task, first. Read the rules, the PRD and the code you will touch before you change anything.
---

# Prime

An agent here works in a sealed box and cannot ask questions, so every question becomes a written assumption.

Before you write anything:

1. Read `AGENTS.md`: its rules beat your habits.
2. Read `/task/history.json` if it exists: recent commit subjects and how the last runs went. A run of this job
   that failed verify or used every round is a warning: check that part twice.
3. Read the approved PRD, `docs/prd/<issue number>-….md` (the task starts with the issue's number;
   for a ticket, `k/n for #N`, use N). When it differs
   from the issue, the PRD wins: a person merged it. Its `## Later` list is out of scope: do not build any of it.
4. Read the files you will change and their tests. Note the patterns they use (names, error messages, how the page
   writes text) and follow them.
5. List the files you will touch before you touch them. If that list grows past what the goal needs, stop and cut.
