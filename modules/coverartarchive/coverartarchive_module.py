from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.processed_songs import ProcessedSongs

from .saving.cover_saver import CoverSaver


class CoverartarchiveModule(Module):
    # Covers of the albums that have none, from the MusicBrainz id of the album
    REQUIRES = ("musicbrainz.org",)

    # region Module

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        saver = CoverSaver(self.version, self.get_work_dir())
        failed = await saver.save_song_covers(song_ids, context.session)
        return ProcessedSongs(failed=failed, merged={})

    # endregion
