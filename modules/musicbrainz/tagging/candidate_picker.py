from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import InfoStatus, Song
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.song_service import SongService

from ..matching.recording_finder import RECORDING_KIND
from ..matching.recording_info import MUSICBRAINZ_PROVIDER

# The recording the user chose is the user's, as one written by hand: the tagging reads it and never drops it
PICKED_SOURCE = "manual"


class CandidatePicker:
    # Writes the recording the user chose into the song, in place of any other recording it has, and leaves the song
    # PENDING: the tagging reads that recording instead of searching

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.song_service = SongService(session)

    async def pick_recording(self, song: Song, provider: str, external_id: str) -> None:
        recording_id = self.read_recording_id(provider, external_id)
        key = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        recording_ref = {
            "kind": RECORDING_KIND,
            "id": recording_id,
        }
        picked_id = key.build_external_id(recording_ref)
        await self.check_owner(song, picked_id)

        external_ids = []
        for current in song.external_ids:
            if self.is_recording(current.provider, current.external_id):
                continue
            entry = {
                "provider": current.provider,
                "external_id": current.external_id,
                "source": current.source,
                "extras": current.extras,
            }
            external_ids.append(entry)
        external_ids.append({
            "provider": MUSICBRAINZ_PROVIDER,
            "external_id": picked_id,
            "source": PICKED_SOURCE,
            "extras": {},
        })
        item = {
            "id": song.id,
            "info_status": InfoStatus.PENDING,
            "external_ids": external_ids,
        }
        await self.song_service.save([item])

    def read_recording_id(self, provider: str, external_id: str) -> str:
        if provider != MUSICBRAINZ_PROVIDER:
            raise InvalidInputError(f"Only a {MUSICBRAINZ_PROVIDER} recording can be picked")
        key = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        # Only an id the patterns of the key give back from its own link, as one written by hand
        is_valid = key.parse_external_id(key.build_external_url(external_id)) == external_id
        if not is_valid or not self.is_recording(provider, external_id):
            raise InvalidInputError(f"{external_id} is not a recording of {MUSICBRAINZ_PROVIDER}")
        return key.split_external_id(external_id)["id"]

    def is_recording(self, provider: str, external_id: str) -> bool:
        if provider != MUSICBRAINZ_PROVIDER:
            return False
        key = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        return key.split_external_id(external_id)["kind"] == RECORDING_KIND

    async def check_owner(self, song: Song, picked_id: str) -> None:
        # An id is unique among all songs, deleted ones too
        owners = await self.song_service.find_songs_by_external_ids(MUSICBRAINZ_PROVIDER, [picked_id])
        for owner in owners:
            if owner.id == song.id:
                continue
            if owner.deleted_at is not None:
                raise InvalidInputError(f"The deleted song {owner.id} already has that recording")
            raise InvalidInputError(f"Song {owner.id} already has that recording")
