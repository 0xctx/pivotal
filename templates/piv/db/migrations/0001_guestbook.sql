-- The guestbook: anyone may read the notes and add one; the database itself checks each note's length.
create table guestbook (
  id bigint generated always as identity primary key,
  name text not null check (char_length(name) between 1 and 40),
  message text not null check (char_length(message) between 1 and 280),
  created_at timestamptz not null default now()
);
-- Supabase shows a table to the page only when it is granted to anon, the role of the page's key; row level security
-- then decides which rows (supabase.com/changelog/45329, read 2026-12-29).
grant select, insert on guestbook to anon;
alter table guestbook enable row level security;
create policy "anyone reads the notes" on guestbook for select using (true);
create policy "anyone adds a short note" on guestbook for insert
  with check (char_length(name) between 1 and 40 and char_length(message) between 1 and 280);
