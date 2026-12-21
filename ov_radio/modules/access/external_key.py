import re
from typing import Any

from ov_radio.errors.invalid_input_error import InvalidInputError


class ExternalKey:
    # One external id of a domain, as a module declares it in EXTERNAL_KEYS; patterns are tried in order
    def __init__(self, name: str, definition: dict[str, Any]) -> None:
        self.name = name
        self.definition = definition
        self.patterns = self.compile_patterns(definition)
        self.groups = self.read_groups(self.patterns)
        self.url = self.read_url(definition)
        self.icon = definition.get("icon")

    def compile_patterns(self, definition: dict[str, Any]) -> list[re.Pattern[str]]:
        pattern_texts = definition.get("patterns")
        if not pattern_texts:
            raise ValueError(f"External key {self.name} has no patterns")
        patterns = []
        for pattern_text in pattern_texts:
            try:
                patterns.append(re.compile(pattern_text))
            except re.error as error:
                raise ValueError(f"External key {self.name} has a pattern that does not compile: {error}") from error
        return patterns

    def read_groups(self, patterns: list[re.Pattern[str]]) -> list[str]:
        # The names of the groups in order, the same for every pattern of the key
        groups = self.list_group_names(patterns[0])
        if not groups:
            raise ValueError(f"External key {self.name} has a pattern without named groups")
        for pattern in patterns:
            if self.list_group_names(pattern) != groups:
                raise ValueError(f"External key {self.name} has patterns with different groups")
        return groups

    def list_group_names(self, pattern: re.Pattern[str]) -> list[str]:
        return sorted(pattern.groupindex, key=pattern.groupindex.get)

    def read_url(self, definition: dict[str, Any]) -> str | None:
        url = definition.get("url")
        if url is None:
            return None
        placeholders = re.findall(r"\{(\w+)\}", url)
        for placeholder in placeholders:
            if placeholder not in self.groups:
                raise ValueError(f"External key {self.name} has a url with the unknown placeholder {placeholder}")
        return url

    def parse_external_id(self, text: str) -> str | None:
        # The first pattern that matches the whole text gives the external id
        for pattern in self.patterns:
            match = pattern.fullmatch(text)
            if match is not None:
                values = {}
                for group in self.groups:
                    values[group] = match.group(group)
                return self.join_values(values)
        return None

    def build_external_id(self, values: dict[str, str]) -> str:
        for group in self.groups:
            if group not in values:
                raise InvalidInputError(f"External key {self.name} misses the value of {group}")
        return self.join_values(values)

    def join_values(self, values: dict[str, str]) -> str:
        # Only the last value may hold a colon, so the id can be split back
        parts = []
        for index, group in enumerate(self.groups):
            value = values[group]
            is_last = index == len(self.groups) - 1
            if not is_last and ":" in value:
                raise InvalidInputError(f"External key {self.name} has a colon in {group}")
            parts.append(value)
        return ":".join(parts)

    def split_external_id(self, external_id: str) -> dict[str, str]:
        # Cuts at the first colons; the last group takes the rest
        colons = len(self.groups) - 1
        parts = []
        rest = external_id
        for _ in range(colons):
            position = rest.find(":")
            if position == -1:
                raise InvalidInputError(f"External id {external_id} of {self.name} has fewer than {colons} colons")
            parts.append(rest[:position])
            rest = rest[position + 1:]
        parts.append(rest)
        values = {}
        for index, group in enumerate(self.groups):
            values[group] = parts[index]
        return values

    def build_external_url(self, external_id: str) -> str | None:
        if self.url is None:
            return None
        values = self.split_external_id(external_id)
        return self.url.format(**values)

    def has_same_definition(self, other: "ExternalKey") -> bool:
        own_patterns = [pattern.pattern for pattern in self.patterns]
        other_patterns = [pattern.pattern for pattern in other.patterns]
        return own_patterns == other_patterns and self.url == other.url and self.icon == other.icon

    def serialize_external_key(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "groups": list(self.groups),
            "url": self.url,
            "icon": self.icon,
        }
