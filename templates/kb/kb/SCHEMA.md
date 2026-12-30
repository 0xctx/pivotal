---
type: overview
title: "SCHEMA: how this knowledge base is built"
---

# SCHEMA

This is the contract every page obeys. Agents read it before they change or answer from the KB.

- `raw/<video id>.md`: the timestamped transcript (`[hh:mm:ss] text` lines). Written by the transcribe job, never
  edited.
- `sources/<video id>.md`: one page per video, written by the extract job. Frontmatter `type: source`, `id`, `title`,
  `url`, `published`, `topics`. Body: summary, topics, and quotes as `- [hh:mm:ss](url&t=Ns) "exact words": why`.
  Every quote is word for word in the raw transcript; a `"` inside one is written as `'`.
- `concepts/<topic>.md`: one page per idea, grown by the curate agent. Frontmatter `type: concept`, `title`,
  `description`. Body links each source it draws on as `[Title](../sources/<id>.md)`, and quotes only text already
  quoted in a source.
- `concepts/index.md`: lists every concept page.
- `entities/<name>.md`: one page per person, tool, company or project the videos name, grown by the curate agent.
  Frontmatter `type: entity`, `title`, `description`; links and quotes follow the concept rules.
- `index.md`: the front page. Links to the concept index, each entity and a few sources; every link resolves.

The layout follows the Open Knowledge Format.

To answer a question from this KB without a search tool: open `index.md`, then `concepts/index.md`, follow links to the few pages that
matter, and cite the video and timestamp from the source page.

`scripts/check.py` enforces the quote and link rules; the curate job's verify runs it.
