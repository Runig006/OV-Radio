import re
from typing import Any

ENTITIES = ("songs", "albums", "artists", "genres")
PLACEHOLDER_PATTERN = re.compile(r"\{(\w+)\}")


class ExternalKey:
    # What a module declares about one provider: its icon and its key types, each with the entities that can carry it, the
    # fields the module needs to build and read its ids, and the optional url of the link. The id text itself belongs to the module.
    # The registry keeps one per provider, with the key types of every module that declares it
    def __init__(self, name: str, definition: dict[str, Any]) -> None:
        self.name = name
        self.icon = definition.get("icon")
        self.key_types = self.read_key_types(definition)

    def read_key_types(self, definition: dict[str, Any]) -> dict[str, dict[str, Any]]:
        declared = definition.get("key_types")
        if not isinstance(declared, dict) or not declared:
            raise ValueError(f"External key {self.name} has no key_types")
        key_types = {}
        for key_type, key_type_definition in declared.items():
            key_types[key_type] = self.read_key_type(key_type, key_type_definition)
        return key_types

    def read_key_type(self, key_type: str, definition: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(definition, dict):
            raise ValueError(f"External key {self.name} key type {key_type} is not a dict")

        # Entities, a non-empty subset of the four that have external ids
        entities = definition.get("entities")
        if not isinstance(entities, list) or not entities:
            raise ValueError(f"External key {self.name} key type {key_type} needs a non-empty list of entities")
        for entity in entities:
            if entity not in ENTITIES:
                raise ValueError(f"External key {self.name} key type {key_type} has the unknown entity {entity}")

        # Fields, the names of the object the module builds the id from
        fields = definition.get("fields")
        if not isinstance(fields, list) or not fields:
            raise ValueError(f"External key {self.name} key type {key_type} needs a non-empty list of fields")

        # Url, every placeholder is a field
        url = definition.get("url")
        if url is not None:
            for placeholder in PLACEHOLDER_PATTERN.findall(url):
                if placeholder not in fields:
                    raise ValueError(
                        f"External key {self.name} key type {key_type} has the url placeholder {placeholder} that is no field"
                    )

        return {
            "entities": entities,
            "fields": fields,
            "url": url,
        }

    def find_different_key_type(self, other: "ExternalKey") -> str | None:
        # The first key type both declare in another way; None when every one they share is the same
        for key_type, definition in other.key_types.items():
            if key_type in self.key_types and self.key_types[key_type] != definition:
                return key_type
        return None

    def add_key_types(self, other: "ExternalKey") -> None:
        # The key types of another declaration of the provider that this one does not have yet
        for key_type, definition in other.key_types.items():
            if key_type not in self.key_types:
                self.key_types[key_type] = definition

    def build_external_url(self, key_type: str, values: dict[str, str]) -> str | None:
        url = self.key_types[key_type]["url"]
        if url is None:
            return None
        return url.format(**values)

    def is_for_entity(self, key_type: str, entity: str) -> bool:
        return entity in self.key_types[key_type]["entities"]

    def serialize_external_key(self) -> dict[str, Any]:
        # The key types are copies: what the caller adds to them does not reach the key
        key_types = {}
        for key_type, definition in self.key_types.items():
            key_types[key_type] = dict(definition)
        return {
            "name": self.name,
            "icon": self.icon,
            "key_types": key_types,
        }
