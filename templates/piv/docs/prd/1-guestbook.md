# A guestbook that shows who visited

## Who

Someone who opens this repo's page after seeing it in a video or a post, and wants to say they were here.

## The one problem

They have no way to leave a short note that the next visitor will see.

## Later

- Avatars or profile pictures: who leaves a note today does not miss one.
- Replies to a note: the next visitor reads notes, they do not hold a conversation.
- Moderation tools: until spam shows up, row level security and length checks are enough.

## Done when

- A note typed in the form shows at the top of the list, as plain text.
- A name over 40 characters or a note over 280 is refused by the database itself, not only by the page.
- With no Supabase project set, the page shows demo notes and says so.
