# Applies each new db/migrations/*.sql once, in name order, each in one transaction with its schema_migrations row.
# shellcheck shell=sh
# Pivotal runs it in the pinned postgres image when a merge changes db/migrations/; only this box gets the secret.
# Your merge is the gate: read a migration before you merge it. Nothing here is undone on its own.
set -eu
dir="${MIGRATIONS:-db/migrations}"

# Check every file before connecting, so one bad file applies none.
for f in "$dir"/*.sql; do
  [ -e "$f" ] || continue
  name=$(basename "$f")
  case "$name" in
    *[!A-Za-z0-9_.-]*) echo "refused: $name: name a migration with letters, digits, _ . and - only" >&2; exit 1 ;;
  esac
  if grep -q '^[[:space:]]*[\]' "$f"; then
    echo "refused: $name: a line starts with \\, a psql command, which could run anything" >&2; exit 1
  fi
  if grep -Eiq '^[[:space:]]*(begin|commit|rollback|end|start[[:space:]]+transaction)[[:space:]]*(;|$)' "$f"; then
    echo "refused: $name: it controls the transaction itself; each file already runs in one" >&2; exit 1
  fi
done

url="${DATABASE_URL:?add the secret DATABASE_URL: any PostgreSQL connection string (docs/guide.md#-any-postgresql)}"
psql -X -q -v ON_ERROR_STOP=1 -d "$url" -c "set client_min_messages = warning; create table if not exists schema_migrations (
  name text primary key, sha256 text not null, applied_at timestamptz not null default now())"

applied=0
for f in "$dir"/*.sql; do
  [ -e "$f" ] || continue
  name=$(basename "$f")
  sum=$(sha256sum "$f" | cut -d ' ' -f 1)
  have=$(printf "select sha256 from schema_migrations where name = :'name';\n" |
    psql -X -q -t -A -v ON_ERROR_STOP=1 -v name="$name" -d "$url" -f -)
  if [ "$have" = "$sum" ]; then
    continue
  elif [ -n "$have" ]; then
    echo "refused: $name was applied before and has changed since; add a new migration instead" >&2; exit 1
  fi
  { cat "$f"; printf "\ninsert into schema_migrations (name, sha256) values (:'name', :'sum');\n"; } |
    psql -X -q -v ON_ERROR_STOP=1 --single-transaction -v name="$name" -v sum="$sum" -d "$url" -f -
  echo "applied $name"
  applied=$((applied + 1))
done
echo "$applied new migration(s) applied"
