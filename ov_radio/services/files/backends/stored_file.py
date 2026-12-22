from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class StoredFile:
    # A file of a storage as its listing gives it, modified_at in UTC. md5 only when the storage knows it without reading
    # the file (the ETag of an S3 object put in one piece), else None
    key: str
    size: int
    modified_at: datetime
    md5: str | None
