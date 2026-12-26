from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.services.crud.song_service import SongService

from ..matching.recording_matcher import DURATION_TOLERANCE_SECONDS

MUSICBRAINZ_PROVIDER = "musicbrainz.org"
RECORDING_KEY_TYPE = "recording"


class SongMerger:
    # Merges two songs of the same recording: one is kept, the other is deleted. What cannot be merged safely
    # gets a comment on the song instead; two blocked songs are left alone, without a comment
    def __init__(self, session: AsyncSession, module_name: str, comment_access: ModuleCommentAccess) -> None:
        self.session = session
        self.module_name = module_name
        self.comment_access = comment_access
        self.song_service = SongService(session)

    async def merge_song(self, song_id: int, recording_id: str) -> dict[int, int]:
        # Looked up now: an earlier merge of the same pack may have changed who has the recording. Answers the song
        # merged away, by id, with the one that stays; empty when none was
        holders = await self.song_service.find_songs_by_external_ids(MUSICBRAINZ_PROVIDER, RECORDING_KEY_TYPE, [recording_id])
        if not holders or holders[0].id == song_id:
            await self.session.commit()
            return {}
        holder_id = holders[0].id

        songs = await self.song_service.find_locked_by_ids([song_id, holder_id])
        song_by_id = {}
        for song in songs:
            song_by_id[song.id] = song
        if song_id not in song_by_id or holder_id not in song_by_id:
            await self.session.commit()
            return {}
        song = song_by_id[song_id]
        holder = song_by_id[holder_id]
        if song.deleted_at is not None or holder.deleted_at is not None:
            await self.session.commit()
            return {}

        # Two blocked songs: nothing is written to them, not even the comment
        if song.block_meta and holder.block_meta:
            await self.session.commit()
            return {}
        kept, removed = self.choose_kept(song, holder)
        reason = self.find_blocker(kept, removed)
        if reason is not None:
            await self.comment_not_merged(song, holder_id, reason)
            return {}
        log(LogSeverity.INFO, f"Merging song {removed.id} into song {kept.id}: same recording {recording_id}")
        await self.song_service.merge(kept.id, [removed.id])
        return {
            removed.id: kept.id,
        }

    def choose_kept(self, song: Song, holder: Song) -> tuple[Song, Song]:
        # The blocked one; else the one placed in the catalog; else the oldest
        if song.block_meta:
            return song, holder
        if holder.block_meta:
            return holder, song
        song_placed = song.file_status in CATALOG_FILE_STATUSES
        holder_placed = holder.file_status in CATALOG_FILE_STATUSES
        if song_placed and not holder_placed:
            return song, holder
        if holder_placed and not song_placed:
            return holder, song
        if (holder.created_at, holder.id) < (song.created_at, song.id):
            return holder, song
        return song, holder

    def find_blocker(self, kept: Song, removed: Song) -> str | None:
        if kept.file is None:
            return "the one to keep has no file"
        if removed.file_status == FileStatus.DOWNLOADING:
            return "it is still downloading"
        if kept.duration is None or removed.duration is None:
            return "they do not last the same"
        if abs(kept.duration - removed.duration) > DURATION_TOLERANCE_SECONDS:
            return "they do not last the same"
        return None

    async def comment_not_merged(self, song: Song, holder_id: int, reason: str) -> None:
        comment = f"Same recording as song {holder_id}, not merged: {reason}"
        item = {
            "id": song.id,
            "module_comments": self.comment_access.build_module_comments(song, comment),
        }
        await self.song_service.save([item])
