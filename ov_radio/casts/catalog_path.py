import re

from sqlalchemy import String, TypeDecorator
from sqlalchemy.engine.interfaces import Dialect

from ov_radio.errors.invalid_input_error import InvalidInputError

# Storage names in refs: lowercase letters, digits and underscores, starting with a letter
STORAGE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def validate_key(value: str) -> str:
    # Replace backslashes with forward slashes FIRST
    normalized = value.replace("\\", "/")

    # Check for empty string
    if not normalized:
        raise InvalidInputError("Path cannot be empty")

    # Check for leading slash (absolute path)
    if normalized.startswith("/"):
        raise InvalidInputError("Path cannot start with /")

    # Check for drive letter (Windows absolute path)
    if len(normalized) >= 2 and normalized[1] == ":":
        raise InvalidInputError("Path cannot contain drive letter")

    # Check for .. segments
    segments = normalized.split("/")
    for segment in segments:
        if segment == "..":
            raise InvalidInputError("Path cannot contain .. segments")

    return normalized


def validate_ref(value: str, known_names: set[str] | None = None) -> str:
    # A ref is "<storage name>://<key>"
    if "://" not in value:
        raise InvalidInputError(f"Invalid ref, missing ://: {value}")

    # Storage name, checked against the known names when given
    name, raw_key = value.split("://", 1)
    if not STORAGE_NAME_PATTERN.match(name):
        raise InvalidInputError(f"Invalid storage name in ref: {value}")
    if known_names is not None and name not in known_names:
        raise InvalidInputError(f"Unknown storage in ref: {value}")

    return f"{name}://{validate_key(raw_key)}"


class CatalogPath(TypeDecorator):
    # Ref string stored in database: "<storage name>://<POSIX key>"
    impl = String(1024)
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        # Convert Python value to database value, syntax only: known names are checked by the models
        if value is None:
            return None

        return validate_ref(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        # Return database value as Python value
        return value
