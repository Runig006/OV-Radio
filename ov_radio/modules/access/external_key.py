import re
from typing import Any

ENTITIES = ("songs", "albums", "artists", "genres")
PLACEHOLDER_PATTERN = re.compile(r"\{(\w+)\}")


class ExternalKey:
    # What a module declares about one provider: its icon and its key types, each with the entities that can carry it, the
    # fields the module needs to build and read its ids, and the optional url of the link. The id text itself belongs to the module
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

    def has_same_definition(self, other: "ExternalKey") -> bool:
        return self.icon == other.icon and self.key_types == other.key_types

    def build_external_url(self, key_type: str, values: dict[str, str]) -> str | None:
        url = self.key_types[key_type]["url"]
        if url is None:
            return None
        return url.format(**values)

    def is_for_entity(self, key_type: str, entity: str) -> bool:
        return entity in self.key_types[key_type]["entities"]

    def serialize_external_key(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "icon": self.icon,
            "key_types": self.key_types,
        }
