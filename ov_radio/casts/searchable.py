import unicodedata


def fold_for_search(text: str) -> str:
    # "Canción, Ñandú!" becomes "cancion nandu": no case, accents or punctuation
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    characters = []
    for character in decomposed:
        category = unicodedata.category(character)
        if category == "Mn":
            continue
        if category[0] == "P" or category[0] == "S":
            characters.append(" ")
            continue
        characters.append(character)
    words = "".join(characters).split()
    return " ".join(words)
