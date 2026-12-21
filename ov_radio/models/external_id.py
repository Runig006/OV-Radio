from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column


class ExternalIdColumns:
    # Provider: service domain (youtube.com) or plain name. Key type: how the module categorizes the id (e.g. "recording", "id").
    # External id: the plain text value. Each module that declares a provider builds and parses the text from an object of fields,
    # and the registry compares the whole triple (provider, key_type, external_id) for uniqueness and searches.
    provider: Mapped[str] = mapped_column(String(50))
    key_type: Mapped[str] = mapped_column(String(50))
    external_id: Mapped[str] = mapped_column(String(512))

    # Module that gave it or "manual".
    source: Mapped[str | None] = mapped_column(String(50))
