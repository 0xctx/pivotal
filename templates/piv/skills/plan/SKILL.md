---
name: plan
description: Shape a plan a reviewer can approve, and tickets that can be built side by side without clashing.
---

# Plan

An agent here works in a sealed box and cannot ask questions, so every question becomes a written assumption.

The plan has at most 60 lines, in this order:

- **Spec**: the path of the PRD, its one problem, and its `## Later` list, copied. The reviewer sees only the issue and
  your plan, so what the PRD left out must be written here. With no PRD, say so.
- **Approach**: two or three sentences, tied to the PRD's one problem.
- **Files**: each file with CREATE or UPDATE, and the existing file whose pattern it follows.
- **Checks**: for each part, the command that proves it (a test name, `sh scripts/validate.sh`).
- **Assumptions**: every open choice, with what you chose. A reviewer refuses the plan when one changes the scope.

Tickets: each is a vertical slice a person could ship alone (a test, the code and the page change together), owns
files no other ticket touches, and has a goal that stands on its own: the builder of ticket 3 never sees ticket 2.
Put the PRD lines each ticket needs into its goal. Fewer, larger tickets beat many that touch the same file.
