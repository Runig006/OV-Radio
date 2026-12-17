import json
import os
import tempfile
from pathlib import Path

# The first import of every test, before anything of the app: the settings are read once, so the whole run shares this
# folder, with its database, work, storage and logs, and never touches the ones of .env
TEMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
TEMP_DIR = Path(TEMP.name)

os.environ["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + (TEMP_DIR / "test.db").as_posix()
os.environ["OV_RADIO_WORK_DIR"] = (TEMP_DIR / "work").as_posix()
os.environ["OV_RADIO_STORAGE_URLS"] = json.dumps({"local": "file:///" + (TEMP_DIR / "storage").as_posix()})
os.environ["OV_RADIO_LOGS_DIR"] = (TEMP_DIR / "logs").as_posix()
os.environ["OV_RADIO_SECRET_KEY"] = "test"
