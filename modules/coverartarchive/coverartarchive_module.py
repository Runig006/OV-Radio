from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext

from .saving.cover_saver import CoverSaver


class CoverartarchiveModule(Module):
    # Covers of the albums that have none, from the MusicBrainz id of the album

    # region Module

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> dict[int, str]:
        saver = CoverSaver(self.version, self.get_work_dir())
        return await saver.save_song_covers(song_ids, context.session)

    # endregion
