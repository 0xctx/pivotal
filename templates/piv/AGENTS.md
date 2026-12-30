# AGENTS.md: the rules every agent in this repo follows. Only a person merges a change to this file.

## The repo
- `site/` is the guestbook page: `index.html`, `app.js` (an ES module), `style.css`, `demo.json`.
- `scripts/build.py` builds `_site/` and writes the page's policy and `config.js` from `site.toml`.
- `db/migrations/` holds the database changes, one numbered `.sql` file each; `db/migrate.sh` applies them.
- `docs/prd/` holds one PRD per idea. `tests/` holds the tests `scripts/validate.sh` runs.

## Rules
- After a change to the page, the tests or the database, run `sh scripts/validate.sh`; it must pass. Where there is no
  Chromium, `PIVOTAL_NO_BROWSER=1` leaves the browser part to Pivotal. Never edit it or the checks it runs.
- The page writes data with `textContent` only: no `innerHTML`, no inline script or style, no event attributes.
- The page reaches only its own origin and the one Supabase project in `site.toml`. Add no other address.
- Only the publishable key (`sb_publishable_...`) ever goes in the page. A secret key never goes in any file.
- A database change is a new file in `db/migrations/`, numbered after the last one. Never edit a file that ran.
- Every table keeps row level security on, with a policy and a `grant ... to anon` for each thing the page may do.
- Python is the standard library only. No new dependency, no network call in a test.
- Build only what the PRD's one problem needs. Its Later list is out of scope.
- Keep each file's first line a sentence saying what the file is for.
