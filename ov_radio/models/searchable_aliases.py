from typing import Any

from sqlalchemy.orm import validates

# Between and around the folded aliases in aliases_searchable: a whole alias is a search for '|alias|'
ALIAS_SEPARATOR = "|"


def build_aliases_searchable(aliases: list[str] | None) -> str:
    # The folded aliases between bars, '|heroes del silencio|hds|', or '' without any
    from ov_radio.casts.searchable import fold_for_search
    folded_aliases = []
    for alias in aliases or []:
        folded_alias = fold_for_search(alias)
        if folded_alias != "" and folded_alias not in folded_aliases:
            folded_aliases.append(folded_alias)
    if not folded_aliases:
        return ""
    return ALIAS_SEPARATOR + ALIAS_SEPARATOR.join(folded_aliases) + ALIAS_SEPARATOR


class SearchableAliases:
    # Fills aliases_searchable every time aliases is set, from the API, a merge or a script
    @validates("aliases")
    def fill_aliases_searchable(self, key: str, value: Any) -> Any:
        self.aliases_searchable = build_aliases_searchable(value)
        return value
