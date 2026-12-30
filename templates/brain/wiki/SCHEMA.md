---
type: "overview"
title: "SCHEMA: how this second brain is kept"
---

# SCHEMA

The contract every page obeys. The agents read it before they change anything; `scripts/check_wiki.py` enforces it.
The layout follows the Open Knowledge Format.

- `people/<name>.md`, `projects/<name>.md`, `ideas/<name>.md`: one page per person, project or idea. Frontmatter
  `type: person`, `project` or `idea`, `title`, `description`.
- `## Facts` on each page: one line per fact, `- YYYY-MM-DD: what is true`, newest last. A fact is never edited or
  removed; a correction is a new dated fact.
- `## Open loops` (optional): `- [ ] something to do`, with `due YYYY-MM-DD` when it has a day, as a date and never
  "by Friday"; `- [x]` when done.
- Links between pages are relative (`[Ada](../people/ada.md)`) and must resolve.
- `log.md`: one line per capture, `- YYYY-MM-DD HH:MM: what was filed (#issue)`, appended, never rewritten.
- `links.md`: one web address per line, `- <https://...> why it matters`. The snapshot job keeps each page's text in
  the private Kaggle store, never in git.
- `index.md`: the front page. Links every person, project and idea, one `- [Name](people/name.md)` line each.
