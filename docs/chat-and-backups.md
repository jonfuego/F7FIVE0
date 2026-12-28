# Chat and backups

A short note for whoever runs an F7FIVE0 server. It covers Watch together chat:
who can read it, how long it is kept, and where copies of it end up.

## Who can read chat

- Everyone in a room reads that room's chat while they are in it.
- An admin can read the chat of any room, open or ended, in Admin > Rooms >
  Messages. Each read is written to the server log as one line with the admin,
  the room and how many messages were shown. The message text is never logged.
- Tell the people on your server this. An admin's access is part of how chat
  works, not an exception.

## How long chat is kept

- Chat does not expire. Nothing deletes it on a timer.
- A message is deleted when the person who sent it deletes it, or when an admin
  deletes it. A deleted message shows as "Message deleted" and its text is
  removed from the database.
- An admin can delete a whole room once it has ended (Admin > Rooms > Delete
  room). That removes the room, its members and all of its chat.
- A room holds at most 2000 messages. After that, new messages are refused with
  "Chat is full" until some are deleted. Nothing is removed to make space.

## Copies in backups

Every database backup holds all chat that had not been deleted when the backup
was made. Deleting a message or a room does not change backups already taken.
The text stays in those files until they are removed:

- The nightly backup (`scripts/backup-f7five0.ps1`) keeps dumps for
  `RetentionDays` days, 14 by default. A deleted message is gone from the
  nightly backups about 14 days later, or after however many days your server
  is set to keep.
- Each update writes a full backup first (`installer/update.ps1`) and keeps the
  two newest. A deleted message stays in those until two later updates replace
  them.
- Any copy you made yourself (another disk, cloud storage) keeps it for as long
  as you keep that copy.

If a message must be gone everywhere, delete it, then remove or replace the
backups that still hold it.
