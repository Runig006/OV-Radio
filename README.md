# OV-Radio

## Planned: queues

Not built yet. The collection is finished first.

A playlist is what you keep. A queue is what plays, and it is temporary by nature.

- Playing a playlist copies its songs into the queue, so a sync in the middle does not change what plays.
- A download can point to a queue: each song enters it as soon as it is downloaded.
- Party mode is not a mode: it is a queue that guests can also add songs to.
- Saving a queue creates a playlist with its songs.
- Songs that only came through a queue are marked as temporary. They are deleted with the queue, unless they were kept or
  are in a playlist or in another queue.
- Playlists never expire: `playlists.expires_at` goes away.

### To solve

- **Priority.** Downloads run in order of arrival, 3 at once by default. The ones of a queue must go first and need a
  slot of their own: with every slot taken by playlist syncs, being first in line is not enough.
- **Files that move while they play.** Tagging a song can rename its file, and merging a duplicate sends one to the trash.
  Both should wait until the song stops playing.

### To decide

- When a queue ends. Proposal: one queue per radio, kept in the database so it survives a restart. It ends when something
  else is played or when it is emptied, never by time.
