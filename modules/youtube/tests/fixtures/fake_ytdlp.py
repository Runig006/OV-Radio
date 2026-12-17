import json
import sys
from pathlib import Path

# Stand-in for yt-dlp: what it does depends on the URL it gets, the last argument

ENTRIES = [
    {"id": "aaaaaaaaaa0", "title": "Title 0 ñ", "duration": 100, "channel": "Chan"},
    {"id": "aaaaaaaaaa1", "title": "Title 1", "duration": 101, "channel": "Chan"},
    {"id": "aaaaaaaaaa2", "title": "x" * 300, "formats": ["f" * 100] * 1000},
]


def list_entries(url: str) -> None:
    if "bot" in url:
        sys.stderr.write("ERROR: [youtube] xx: Sign in to confirm you're not a bot. Use --cookies-from-browser\n")
        sys.exit(1)
    if "missing" in url:
        sys.stderr.write("ERROR: [youtube:tab] The playlist does not exist.\n")
        sys.exit(1)
    sys.stderr.write("WARNING: [youtube] fake warning\n")
    sys.stderr.write("[debug] fake debug line\n")
    for entry in ENTRIES:
        print(json.dumps(entry), flush=True)


def download(arguments: list[str], url: str) -> None:
    # The output template is the argument after -o; the extension is the one of the best audio, a webm here
    video_id = url.split("v=")[1]
    if video_id.startswith("gone"):
        sys.stderr.write("ERROR: [youtube] gone: Video unavailable\n")
        sys.exit(1)
    template = arguments[arguments.index("-o") + 1]
    path = Path(template.replace("%(id)s", video_id).replace("%(ext)s", "webm"))
    path.write_bytes(b"fake audio")
    print(path.as_posix())


arguments = sys.argv[1:]
if "--dump-json" in arguments:
    list_entries(arguments[-1])
else:
    download(arguments, arguments[-1])
