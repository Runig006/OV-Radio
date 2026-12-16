import json
import os
import sys
import time
from pathlib import Path

# Stand-in for yt-dlp: the test picks what it does with FAKE_YTDLP_MODE and reads what it was called with from FAKE_YTDLP_LOG

PLAYLIST_ENTRIES = [
    {"id": "aaaaaaaaaaa", "title": "Camilo - Luna (Official Video)", "duration": 215.0, "channel": "CamiloVEVO", "uploader": "Camilo", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa"},
    {"id": "bbbbbbbbbbb", "title": "[Private video]", "duration": None, "channel": None, "uploader": None},
    {"id": "ccccccccccc", "title": "Live set", "duration": 3601, "channel": "Some Channel", "uploader": None},
    {"id": "ddddddddddd", "title": "[Deleted video]", "duration": None, "channel": None, "uploader": None},
]

# The listing of the sync tests: a new video, a known one, a private one that is known and one whose download fails
SYNC_ENTRIES = [
    {"id": "fffffffffff", "title": "Artist - Failing song", "duration": 130, "channel": "Artist", "uploader": "Artist"},
    {"id": "nnnnnnnnnnn", "title": "Artist - New song", "duration": 100, "channel": "Artist", "uploader": "Artist"},
    {"id": "kkkkkkkkkkk", "title": "Artist - Known song", "duration": 120, "channel": "Artist", "uploader": "Artist"},
    {"id": "uuuuuuuuuuu", "title": "[Private video]", "duration": None, "channel": None, "uploader": None},
]

# The video the sync download of mode sync_failing_all cannot get
FAILING_ID = "fffffffffff"

VIDEO_ENTRY = {
    "id": "jNQXAC9IVRw",
    "title": "Me at the zoo",
    "duration": 19,
    "channel": "jawed",
    "uploader": "jawed",
    "track": "Zoo Song",
    "artist": "The Elephants",
    "album": "At the Zoo",
    "release_year": 2005,
}


def write_log(arguments: list[str]) -> None:
    log_path = os.environ.get("FAKE_YTDLP_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(arguments) + "\n")


def print_entries(entries: list[dict]) -> None:
    for entry in entries:
        print(json.dumps(entry))


def fetch(arguments: list[str], mode: str) -> None:
    # The output template is the argument after -o; yt-dlp keeps the extension of the best audio, a webm here
    template = arguments[arguments.index("-o") + 1]
    video_id = arguments[-1].split("v=")[-1]
    path = Path(template.replace("%(id)s", video_id).replace("%(ext)s", "webm"))
    if mode == "fetch":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio")
    print(path)


def main() -> None:
    arguments = sys.argv[1:]
    write_log(arguments)
    mode = os.environ.get("FAKE_YTDLP_MODE", "")

    if arguments == ["-U"]:
        if os.environ.get("FAKE_YTDLP_UPDATE") == "sleep":
            time.sleep(60)
        if os.environ.get("FAKE_YTDLP_UPDATE") == "fail":
            print("ERROR: unable to update", file=sys.stderr)
            sys.exit(1)
        print("yt-dlp is up to date")
    elif arguments == ["--version"]:
        if mode == "version_fails":
            print("version exploded", file=sys.stderr)
            sys.exit(3)
        print("2099.01.01")
    elif mode == "playlist":
        print_entries(PLAYLIST_ENTRIES)
    elif mode == "video":
        print_entries([VIDEO_ENTRY])
    elif mode == "sync":
        # A listing without -o, a download with it; the download of FAILING_ID fails the way a busy YouTube does
        if "-o" not in arguments:
            print_entries(SYNC_ENTRIES)
        elif arguments[-1].endswith(FAILING_ID):
            print("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", file=sys.stderr)
            sys.exit(1)
        else:
            fetch(arguments, "fetch")
    elif mode == "sync_permanent_failure":
        # The same listing, but the download of FAILING_ID asks for a sign-in
        if "-o" not in arguments:
            print_entries(SYNC_ENTRIES)
        elif arguments[-1].endswith(FAILING_ID):
            print("ERROR: [youtube] fffffffffff: Sign in to confirm you're not a bot.", file=sys.stderr)
            sys.exit(1)
        else:
            fetch(arguments, "fetch")
    elif mode == "missing_playlist":
        print("ERROR: [youtube:tab] PLabcdefghijk: The playlist does not exist.", file=sys.stderr)
        sys.exit(1)
    elif mode == "unavailable":
        print("ERROR: [youtube] aaaaaaaaaaa: Video unavailable. This video is not available", file=sys.stderr)
        sys.exit(1)
    elif mode == "sign_in":
        print("ERROR: [youtube] aaaaaaaaaaa: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies for the authentication.", file=sys.stderr)
        sys.exit(1)
    elif mode == "failure":
        print("ERROR: unable to download video data: HTTP Error 429: Too Many Requests", file=sys.stderr)
        sys.exit(1)
    elif mode == "garbage":
        print("this is not json")
    elif mode == "sleep":
        time.sleep(60)
    elif mode in ("fetch", "fetch_missing"):
        fetch(arguments, mode)
    else:
        print(f"fake yt-dlp has no mode {mode!r}", file=sys.stderr)
        sys.exit(2)


main()
