import re

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import InfoStatus, Song
from ov_radio.services.crud.song_service import SongService

from ..matching.recording_info import MUSICBRAINZ_PROVIDER, RECORDING_KEY_TYPE

# The recording the user chose is the user's, as one written by hand: the tagging reads it and never drops it
PICKED_SOURCE = "manual"

RECORDING_ID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class CandidatePicker:
    # Writes the recording the user chose into the song, in place of any other recording it has, and leaves the song
    # PENDING: the tagging reads that recording instead of searching

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.song_service = SongService(session)

    async def pick_recording(self, song: Song, provider: str, key_type: str, external_id: str) -> None:
        recording_id = self.read_recording_id(provider, key_type, external_id)
        await self.check_owner(song, recording_id)

        external_ids = []
        for current in song.external_ids:
            if self.is_recording(current.provider, current.key_type):
                continue
            entry = {
                "provider": current.provider,
                "key_type": current.key_type,
                "external_id": current.external_id,
                "source": current.source,
            }
            external_ids.append(entry)
        external_ids.append({
            "provider": MUSICBRAINZ_PROVIDER,
            "key_type": RECORDING_KEY_TYPE,
            "external_id": recording_id,
            "source": PICKED_SOURCE,
        })
        item = {
            "id": song.id,
            "info_status": InfoStatus.PENDING,
            "external_ids": external_ids,
        }
        await self.song_service.save([item])

    def read_recording_id(self, provider: str, key_type: str, external_id: str) -> str:
        if not self.is_recording(provider, key_type) or RECORDING_ID_PATTERN.fullmatch(external_id) is None:
            raise InvalidInputError(f"{external_id} is not a recording of {MUSICBRAINZ_PROVIDER}")
        return external_id

    def is_recording(self, provider: str, key_type: str) -> bool:
        return provider == MUSICBRAINZ_PROVIDER and key_type == RECORDING_KEY_TYPE

    async def check_owner(self, song: Song, recording_id: str) -> None:
        # An id is unique among all songs, deleted ones too
        owners = await self.song_service.find_songs_by_external_ids(MUSICBRAINZ_PROVIDER, RECORDING_KEY_TYPE, [recording_id])
        for owner in owners:
            if owner.id == song.id:
                continue
            if owner.deleted_at is not None:
                raise InvalidInputError(f"The deleted song {owner.id} already has that recording")
            raise InvalidInputError(f"Song {owner.id} already has that recording")
