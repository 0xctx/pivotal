---
name: one-problem-prd
description: Turn an idea issue into a short PRD about one person and one problem, with everything else under Later.
---

# One-problem PRD

An agent here works in a sealed box and cannot ask questions, so every question becomes a written assumption.

Write `docs/prd/<issue number>-<short-slug>.md` from the issue the goal gives you. Its first three sections are fixed,
in this order:

1. `## Who`: one kind of person, described by what they are doing when the problem hits them.
2. `## The one problem`: one or two sentences. What goes wrong for them today, in their words, not a feature list.
3. `## Later`: one bullet per idea that does not serve the one problem. Test each idea you meet in the issue, or
   think of, with "Whose day does this make worse, and how?" If the answer is not the person in Who and the
   problem above, it goes here, with that answer in a few words.

Then `## Done when`: three to five checks a reviewer can see on the page or in a test, each tied to the one problem.
Add `## Assumptions` when the issue leaves a choice open: name what you chose and why, so a person can disagree.

Stay under 120 lines. Do not write code, a plan or tickets: the `piv` job does that once a person merges the PRD.
`python3 scripts/check_prd.py` must pass.
