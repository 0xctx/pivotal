# Applies each new db/migrations/*.sql once, in name order, each in one transaction with its schema_migrations row.
# shellcheck shell=sh
# Pivotal runs it in the pinned postgres image when a merge changes db/migrations/; only this box gets the secret.
# Your merge is the gate: read a migration before you merge it. Nothing here is undone on its own.
set -eu
dir="${MIGRATIONS:-db/migrations}"

# A file's SQL without its comments, strings, quoted names and function bodies ($$ ... $$): what is left is commands.
bare() {
  awk -v q="'" 'BEGIN { RS = "\001" } {
    s = $0; n = length(s); i = 1; out = ""
    while (i <= n) {
      c = substr(s, i, 1); two = substr(s, i, 2); before = i > 1 ? substr(s, i - 1, 1) : " "
      if (two == "--") {
        j = index(substr(s, i), "\n"); if (!j) break
        i += j - 1
      } else if (two == "/*") {
        d = 1; i += 2
        while (i <= n && d) { two = substr(s, i, 2); if (two == "/*") { d++; i += 2 } else if (two == "*/") { d--; i += 2 } else i++ }
        out = out " "
      } else if (c == q || c == "\"") {
        e = c == q && before ~ /[eE]/ && (i < 3 || substr(s, i - 2, 1) !~ /[A-Za-z0-9_$]/); i++
        while (i <= n) {
          ch = substr(s, i, 1)
          if (e && ch == "\\") i += 2
          else if (ch != c) i++
          else if (substr(s, i + 1, 1) == c) i += 2
          else break
        }
        i++; out = out " x "
      } else if (c == "$" && before !~ /[A-Za-z0-9_$]/ && match(substr(s, i), /^\$([A-Za-z_][A-Za-z0-9_]*)?\$/)) {
        len = RLENGTH; k = index(substr(s, i + len), substr(s, i, len)); if (!k) break
        i += len + k - 1 + len; out = out " x "
      } else { out = out c; i++ }
    }
    print out
  }' "$1"
}

# Check every file before connecting, so one bad file applies none.
for f in "$dir"/*.sql; do
  [ -e "$f" ] || continue
  name=$(basename "$f")
  case "$name" in
    *[!A-Za-z0-9_.-]*) echo "refused: $name: name a migration with letters, digits, _ . and - only" >&2; exit 1 ;;
  esac
  sql=$(bare "$f")
  case "$sql" in
    *\\*) echo "refused: $name: it holds \\, a psql command, which could run anything" >&2; exit 1 ;;
  esac
  if printf '%s' "$sql" | tr '\n;' ' \n' |
    grep -Eiq '^[[:space:]]*(begin|commit|rollback|abort|end|(start|prepare)[[:space:]]+transaction)([[:space:]]|$)'; then
    echo "refused: $name: it controls the transaction itself; each file already runs in one" >&2; exit 1
  fi
done
if [ "${1:-}" = check ]; then echo "migrations ok"; exit 0; fi  # what scripts/validate.sh runs, with no database

url="${DATABASE_URL:?add the secret DATABASE_URL: any PostgreSQL connection string (https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)}"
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
