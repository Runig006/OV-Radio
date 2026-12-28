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
- **Radios.** A radio is a queue that plays on the server, the same for everybody who has it open. It discovers more
  songs by itself and is shared with a link.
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
| `loudness` | Measures the loudness of every song (EBU R128) and gives it its ReplayGain, in its tags and in the Subsonic API |
| `subsonic` | OpenSubsonic API at `/rest` |
| `mcp` | MCP server at `/mcp`, with an API key as Bearer token |
| `sendspin` | Plays the radios on the Sendspin speakers of the network, in sync with each other |

## Running it

The backend is Python (FastAPI, SQLAlchemy, Alembic); the web app is Vue.

```
python -m venv .venv
.venv/bin/pip install -r requirements.txt -r modules/mcp/requirements.txt -r modules/local/requirements.txt -r modules/sendspin/requirements.txt -r modules/youtube/requirements.txt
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

## Radios

A playlist is what you keep. A radio is what plays: a queue on the server, the same for everybody who has it open.

- **The server plays.** It decides the song and the second, the browsers follow. A radio plays on with nobody
  listening, until it is paused or its queue ends.
- **Filling it.** Songs are added by hand, a source is loaded once into the queue, and a radio made from a playlist
  starts with a copy of its songs: a sync later does not change what plays.
- **Autodiscover.** When few songs are left ahead of the one that is on, a module suggests more and they are found and
  downloaded by themselves: `youtube` suggests new ones, `local` songs of the library.
- **Sharing.** Private, for the users it is shared with; public, for every user; or party, for anybody with its link,
  without login. A guest only listens.
- **Saving it.** Saving a radio creates a playlist with the songs its queue has now.
- **Temporary songs.** A new song that came through a source of a radio or the autodiscover is deleted after 24 hours
  (`radios.song_hours`), unless it is in a playlist or was made permanent. A radio that uses it again gives it its time
  back.

### To solve

- **Priority.** Downloads run in order of arrival, 3 at once by default. The ones of a radio must go first and need a
  slot of their own: with every slot taken by playlist syncs, being first in line is not enough.
- **Files that move while they play.** Tagging a song can rename its file, and merging a duplicate sends one to the trash.
  Both should wait until the song stops playing.
- **A finder that fails ends the search.** When one finder raises, the ones after it are not asked.
- **The same download twice.** A download is the same one only with the same payload: the same video found with a hint
  and pasted without one, or found for two radios, makes two works. The song is not duplicated, the work is done twice.
- **Guests that add songs.** A party is for people to add their own songs. Today a guest only listens: no route of the
  party changes anything.

<p align="center">
    <a href="https://github.com/Runig006"><img src="branding/ov6-logo.png" alt="OV6" width="120"></a>
</p>
