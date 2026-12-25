<p align="center">
    <img src="branding/ov-radio-logo.png" alt="OV-Radio" width="420">
</p>

<p align="center">
    Your own music library: it downloads your playlists, tags them and serves them to any Subsonic player.
</p>

## What it does

- **Downloads.** A playlist has sources (a YouTube or YouTube Music playlist, a local folder) and OV-Radio keeps it in
  sync: new songs are downloaded, converted to Opus and placed in the catalog.
- **Tags.** Every song is matched with its MusicBrainz recording. Albums get their covers and artists their photos, and
  Wikidata adds links and genres. A song it is not sure of keeps its info and says why.
- **Plays anywhere.** An OpenSubsonic server at `/rest`, so Symfonium, Feishin, DSub and the like can browse, stream and
  keep songs offline.
- **Talks to agents.** An MCP server at `/mcp` to search the library and fix artists, albums and songs.
- **One key, many doors.** Each user makes API keys in the web app and switches on which modules each key opens.
- **Storage.** A local folder or any S3 bucket.

## Modules

Everything outside the core is a module in `modules/`, switched on and off from the web app.

| Module | What it does |
| --- | --- |
| `youtube` | Downloads from YouTube and YouTube Music through yt-dlp, which it fetches and keeps up to date in its `bin/` |
| `local` | Imports songs from a local folder or an archive |
| `musicbrainz` | Identifies each song with its MusicBrainz recording and merges duplicates |
| `coverartarchive` | Album covers from the Cover Art Archive |
| `wikidata` | Links (Wikipedia, Spotify, website) for artists and albums, genres for songs without one, and artist photos |
| `subsonic` | OpenSubsonic API at `/rest` |
| `mcp` | MCP server at `/mcp`, with an API key as Bearer token |

## Running it

The backend is Python (FastAPI, SQLAlchemy, Alembic); the web app is Vue.

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt -r modules/mcp/requirements.txt -r modules/local/requirements.txt -r modules/youtube/requirements.txt
.venv/bin/alembic upgrade head
.venv/bin/uvicorn ov_radio.main:app
```

```
cd frontend
npm install
npm run dev
```

The settings come from the environment (or a `.env` file):

| Variable | Example |
| --- | --- |
| `OV_RADIO_DATABASE_URL` | `sqlite+aiosqlite:///db/ov-radio.sqlite3` or `mysql+asyncmy://user:password@host/database` |
| `OV_RADIO_STORAGE_URLS` | `{"local": "file:///music"}` |
| `OV_RADIO_WORK_DIR` | `work` |
| `OV_RADIO_SECRET_KEY` | a long random string |

The first user is `admin` with the password `123456`: change it on the first login.

Tests: `python -m ov_radio.testing`, or `python -m ov_radio.testing <module>` for one module.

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
- **Two discovers at once.** The check that a radio is not discovering and the save of the new suggest take no lock: an
  autodiscover and a manual one at the same moment may both queue theirs.
- **A finder that fails ends the search.** When one finder raises, the ones after it are not asked.
- **The same download twice.** A download is the same one only with the same payload: the same video found with a hint
  and pasted without one, or found for two radios, makes two works. The song is not duplicated, the work is done twice.

### To decide

- When a queue ends. Proposal: one queue per radio, kept in the database so it survives a restart. It ends when something
  else is played or when it is emptied, never by time.

<p align="center">
    <a href="https://github.com/Runig006"><img src="branding/ov6-logo.png" alt="OV6" width="120"></a>
</p>
