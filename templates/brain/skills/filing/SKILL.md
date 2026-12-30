---
name: filing
description: File one capture into the wiki as dated facts, open loops and saved links, following wiki/SCHEMA.md.
---

# Filing

Read `wiki/SCHEMA.md` and `wiki/index.md` first. The capture is the issue the goal gives you: its title and body.

1. Decide which people, projects and ideas it is about. Use an existing page when one fits; make a new page only for
   a new person, project or idea, and link it from `wiki/index.md`.
2. Add each new thing that is true as a fact: `- YYYY-MM-DD: ...` at the end of `## Facts`, dated today. Never edit
   or remove an old fact; a correction is a new fact.
3. Something to do becomes `- [ ] ...` under `## Open loops`, with `due YYYY-MM-DD` when the capture names a day:
   turn "by Friday" or "tomorrow" into its date, counting from today (`date -u +%F`).
4. A web address becomes one line in `wiki/links.md`: `- <https://...> why it matters`.
5. Append one line to `wiki/log.md`: `- YYYY-MM-DD HH:MM: what you filed (#issue)`. Every file ends with a newline.

Write only what the capture says; do not guess. Keep the change small: it can merge on its own only when it is.
`python3 scripts/check_wiki.py` must pass.
