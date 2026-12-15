from sqlalchemy.orm import validates


class SearchableName:
    # Fills name_searchable every time name is set, from the API, an importer or a script
    @validates("name")
    def fill_name_searchable(self, key: str, value: str) -> str:
        from ov_radio.casts.searchable import fold_for_search
        self.name_searchable = fold_for_search(value)
        return value
