-- A first migration: a guestbook table anyone may read, with row level security on. Applied once by db/migrate.sh.
create table guestbook (
  id bigint generated always as identity primary key,
  name text not null check (char_length(name) between 1 and 40),
  message text not null check (char_length(message) between 1 and 280),
  created_at timestamptz not null default now()
);
alter table guestbook enable row level security;
create policy "anyone reads the guestbook" on guestbook for select using (true);
