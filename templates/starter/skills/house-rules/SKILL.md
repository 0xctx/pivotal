---
name: house-rules
description: How changes are made in this repo. Use it for every task.
---

# House rules

- Make the smallest change that does what the issue asks. Do not reformat or rename what you were not asked to.
- Every behaviour you add gets a test under `tests/`, and `python3 -m unittest discover -s tests` passes.
- Python 3.11 standard library only, unless the issue names a package.
- When you use a library you are unsure of, look it up with the `docs` MCP tools (Context7) before writing the code.
  For a change with several steps, plan it with the `think` MCP tools first.
- End with a short summary: what changed, and how you checked it.
