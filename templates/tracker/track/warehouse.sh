# Copies each series' latest reading into the readings table of your PostgreSQL (DATABASE_URL), once per reading.
# shellcheck shell=sh
# Values reach SQL only as psql variables (-v name=... and :'name'), never pasted into the statement text.
set -eu
url="${DATABASE_URL:?add the secret DATABASE_URL: any PostgreSQL connection string (https://github.com/0xctx/pivotal/blob/main/docs/guide.md#-any-postgresql)}"
psql -X -q -v ON_ERROR_STOP=1 -d "$url" -c "set client_min_messages = warning; create table if not exists readings (
  series text not null, at timestamptz not null, value double precision not null, primary key (series, at))"
sent=0
for f in data/series/*.csv; do
  [ -e "$f" ] || continue
  id=$(basename "$f" .csv)
  last=$(tail -n 1 "$f")
  at=${last%%,*}
  value=${last#*,}
  [ "$at" = time ] && continue
  printf "insert into readings (series, at, value) values (:'id', :'at', :'value') on conflict do nothing;\n" |
    psql -X -q -v ON_ERROR_STOP=1 -v id="$id" -v at="$at" -v value="$value" -d "$url" -f -
  sent=$((sent + 1))
done
echo "$sent series sent to the warehouse"
