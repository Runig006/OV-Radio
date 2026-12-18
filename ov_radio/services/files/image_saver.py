from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.files.backend_builder import get_file_service


class ImageSaver:
    # Puts a downloaded picture in its row. The file is staged before the lock, and the row is decided under it: a
    # picture put meanwhile by a person is kept and the new one goes away

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save_image(self, service: BasicCrudService, row_id: int, column: str, path: Path) -> None:
        ref = await get_file_service().stage(path)
        rows = await service.find_locked_by_ids([row_id])
        if len(rows) == 0 or getattr(rows[0], column) is not None:
            await self.session.commit()
            await get_file_service().remove(ref)
            return
        await service.save([{"id": row_id, column: ref}])
