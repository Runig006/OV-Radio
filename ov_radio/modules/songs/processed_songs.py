from dataclasses import dataclass


@dataclass
class ProcessedSongs:
    # What a meta module answers of the songs it was given: the ones that failed, by id, with the error, and the ones it
    # merged into another song, by id, with the id of the one that stays; the others are done
    failed: dict[int, str]
    merged: dict[int, int]
