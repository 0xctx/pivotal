# The check every piv change must pass, with no network: lint, tests, build, SQL advice, and the page in Chromium.
# shellcheck shell=sh
set -eu
echo "== lint"
python3 scripts/check_site.py
python3 scripts/check_prd.py
echo "== tests"
python3 -m unittest discover -s tests
echo "== build"
python3 scripts/build.py
echo "== sql (the first line is a check, the rest is advice: your merge decides)"
sh db/migrate.sh check
python3 scripts/sql_lint.py
echo "== page"
python3 scripts/shot.py
