from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import InfoStatus, Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.services.crud.song_service import SongService

from ..matching.recording_info import RecordingInfo
from .catalog_saver import CatalogSaver
from .song_merger import SongMerger

MUSICBRAINZ_PROVIDER = "musicbrainz.org"


class SongTagger:
    # Writes what MusicBrainz says into the songs: title, artists, album and genres whenever the info brings them. A song
    # with block_meta is left alone, also when the user blocks it while MusicBrainz answers; the external ids are added,
    # unique among all songs. A variant (a nightcore, a sped up...) takes the info of its original but none of its ids:
    # they are the original's, and with them both songs would be merged
    def __init__(self, session: AsyncSession, module_name: str, can_merge: bool, comment_access: ModuleCommentAccess) -> None:
        self.session = session
        self.module_name = module_name
        self.can_merge = can_merge
        self.comment_access = comment_access
        self.song_service = SongService(session)

    async def save_infos(self, infos_by_song_id: dict[int, RecordingInfo]) -> dict[int, int]:
        # The songs merged into another one, by id, with the one that stays
        infos = list(infos_by_song_id.values())
        catalog = CatalogSaver(self.session, self.module_name)
        artist_ids = await catalog.save_artists(infos)
        album_ids = await catalog.save_albums(infos, artist_ids)
        genre_ids_by_recording_id = await catalog.save_genres(infos)

        songs = await self.song_service.find_locked_by_ids(list(infos_by_song_id.keys()))
        song_by_id = {}
        for song in songs:
            song_by_id[song.id] = song
        owner_by_triple = await self.find_triple_owners(infos_by_song_id)

        items = []
        merge_by_song_id = {}
        for song_id in infos_by_song_id:
            if song_id not in song_by_id:
                continue
            song = song_by_id[song_id]
            if song.deleted_at is not None or song.block_meta:
                continue
            info = infos_by_song_id[song_id]
            genre_ids = genre_ids_by_recording_id[info.recording_id]
            item = self.build_song_item(song, info, artist_ids, album_ids, genre_ids, owner_by_triple, merge_by_song_id)
            items.append(item)

        await self.save_or_release(items)
        merger = SongMerger(self.session, self.module_name, self.comment_access)
        merged = {}
        for song_id in merge_by_song_id:
            merged.update(await merger.merge_song(song_id, merge_by_song_id[song_id]))
        return merged

    async def save_doubts(self, doubts_by_song_id: dict[int, str]) -> None:
        songs = await self.song_service.find_locked_by_ids(list(doubts_by_song_id.keys()))
        items = []
        for song in songs:
            if song.deleted_at is not None or song.block_meta or song.info_status == InfoStatus.TAGGED:
                continue
            item = {
                "id": song.id,
                "info_status": InfoStatus.UNSURE,
                "module_comments": self.comment_access.build_module_comments(song, doubts_by_song_id[song.id]),
            }
            items.append(item)
        await self.save_or_release(items)

    async def save_failures(self, error_by_song_id: dict[int, str]) -> None:
        songs = await self.song_service.find_locked_by_ids(list(error_by_song_id.keys()))
        items = []
        for song in songs:
            if song.deleted_at is not None or song.block_meta or song.info_status == InfoStatus.TAGGED:
                continue
            item = {
                "id": song.id,
                "info_status": InfoStatus.FAILED,
                "module_comments": self.comment_access.build_module_comments(song, error_by_song_id[song.id]),
            }
            items.append(item)
        await self.save_or_release(items)

    async def save_or_release(self, items: list[dict[str, Any]]) -> None:
        # With nothing to save, the commit still lets the lock go
        if items:
            await self.song_service.save(items)
            return
        await self.session.commit()

    async def find_triple_owners(self, infos_by_song_id: dict[int, RecordingInfo]) -> dict[tuple[str, str, str], Song]:
        # The song that has each external id of the infos, deleted ones too: an id is unique among all songs
        ids_by_key: dict[tuple[str, str], list[str]] = {}
        for info in infos_by_song_id.values():
            for external_id in info.external_ids:
                key = (external_id["provider"], external_id["key_type"])
                ids_by_key.setdefault(key, []).append(external_id["external_id"])

        owner_by_triple = {}
        for (provider, key_type), external_ids in ids_by_key.items():
            songs = await self.song_service.find_songs_by_external_ids(provider, key_type, external_ids)
            for song in songs:
                for song_external_id in song.external_ids:
                    if song_external_id.provider == provider and song_external_id.key_type == key_type:
                        owner_by_triple[(provider, key_type, song_external_id.external_id)] = song
        return owner_by_triple

    def build_song_item(
        self,
        song: Song,
        info: RecordingInfo,
        artist_ids: dict[str, int],
        album_ids: dict[str, int],
        genre_ids: list[int],
        owner_by_triple: dict[tuple[str, str, str], Song],
        merge_by_song_id: dict[int, str],
    ) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": song.id,
            "info_status": InfoStatus.TAGGED,
        }
        self.fill_song_fields(item, info, artist_ids, album_ids, genre_ids)
        if song.variant is not None:
            item["module_comments"] = self.comment_access.build_module_comments(song, None)
            return item
        comment = self.fill_external_ids(item, song, info, owner_by_triple, merge_by_song_id)
        item["module_comments"] = self.comment_access.build_module_comments(song, comment)
        return item

    def fill_song_fields(
        self,
        item: dict[str, Any],
        info: RecordingInfo,
        artist_ids: dict[str, int],
        album_ids: dict[str, int],
        genre_ids: list[int],
    ) -> None:
        item["title"] = info.title
        if info.artists:
            item["artists"] = self.build_artist_entries(info, artist_ids)
        if info.album is not None:
            item["albums"] = [{
                "album_id": album_ids[info.album["musicbrainz_id"]],
                "disc": info.album["disc"],
                "track": info.album["track"],
                "is_primary": True,
            }]
        if genre_ids:
            item["genre_ids"] = genre_ids

    def build_artist_entries(self, info: RecordingInfo, artist_ids: dict[str, int]) -> list[dict[str, Any]]:
        entries = []
        for position, artist in enumerate(info.artists):
            entry = {
                "artist_id": artist_ids[artist["musicbrainz_id"]],
                "is_primary": position == 0,
            }
            entries.append(entry)
        return entries

    def fill_external_ids(
        self,
        item: dict[str, Any],
        song: Song,
        info: RecordingInfo,
        owner_by_triple: dict[tuple[str, str, str], Song],
        merge_by_song_id: dict[int, str],
    ) -> str | None:
        # The ids the song has, and the missing ones of the info that no song has yet. Returns the comment for the song
        external_ids = self.build_existing_external_ids(song)
        own_triples = set()
        for external_id in external_ids:
            own_triples.add((external_id["provider"], external_id["key_type"], external_id["external_id"]))

        comment = None
        for wanted in info.external_ids:
            triple = (wanted["provider"], wanted["key_type"], wanted["external_id"])
            if triple in own_triples:
                continue
            owner = owner_by_triple.get(triple)
            # The song itself may own it, from a former match that it lost: the id is added again
            if owner is None or owner.id == song.id:
                owner_by_triple[triple] = song
                external_ids.append(self.build_external_id(wanted))
                continue
            if wanted["provider"] != MUSICBRAINZ_PROVIDER:
                continue
            if owner.deleted_at is not None:
                comment = f"Same recording as the deleted song {owner.id}"
            elif not self.can_merge:
                comment = f"Same recording as song {owner.id}"
            else:
                merge_by_song_id[song.id] = wanted["external_id"]
        item["external_ids"] = external_ids
        return comment

    def build_existing_external_ids(self, song: Song) -> list[dict[str, Any]]:
        # The ids this module gave come from a match that may have been wrong: the info brings the right ones
        external_ids = []
        for external_id in song.external_ids:
            if external_id.source == self.module_name:
                continue
            entry = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
                "source": external_id.source,
            }
            external_ids.append(entry)
        return external_ids

    def build_external_id(self, wanted: dict[str, Any]) -> dict[str, Any]:
        return {
            "provider": wanted["provider"],
            "key_type": wanted["key_type"],
            "external_id": wanted["external_id"],
            "source": self.module_name,
        }
