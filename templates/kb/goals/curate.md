Grow the concept pages in kb/concepts/ and the entity pages in kb/entities/ from the source pages in kb/sources/.
Read kb/SCHEMA.md first.

- For each topic that appears in three or more sources and has no concept page, create kb/concepts/<topic>.md.
- For existing concept pages, add what new sources say, with a link to each source like
  `[Title](../sources/<id>.md)`.
- Quote only text that is already quoted in a source page, word for word.
- For each person, tool, company or project named in three or more sources, create or grow kb/entities/<name>.md.
- Keep kb/concepts/index.md listing every concept page, and kb/index.md linking the concept index and every entity.
- Change nothing outside kb/concepts/, kb/entities/ and kb/index.md. Run `cd kb/scripts && python3 check.py` before you finish.
