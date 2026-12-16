from typing import Any

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column


class ExternalIdColumns:
    # Provider, the domain of the service (youtube.com) or a plain name when it has none, and its own id; a whole URL only
    # where it has nothing shorter. The link is never stored, the front builds it
    provider: Mapped[str] = mapped_column(String(50))
    external_id: Mapped[str] = mapped_column(String(512))

    # Module that gave it or "manual"; extras like {"language": "es"} for Wikipedia, {"type": "master"} for Discogs
    source: Mapped[str | None] = mapped_column(String(50))
    extras: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
