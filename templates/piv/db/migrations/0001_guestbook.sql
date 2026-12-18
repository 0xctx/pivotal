-- The guestbook: anyone may read the notes and add one; the database itself checks each note's length.
create table guestbook (
  id bigint generated always as identity primary key,
  name text not null check (char_length(name) between 1 and 40),
  message text not null check (char_length(message) between 1 and 280),
  created_at timestamptz not null default now()
);
alter table guestbook enable row level security;
create policy "anyone reads the notes" on guestbook for select using (true);
create policy "anyone adds a short note" on guestbook for insert
  with check (char_length(name) between 1 and 40 and char_length(message) between 1 and 280);
