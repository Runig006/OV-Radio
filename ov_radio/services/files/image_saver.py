from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.files.backend_builder import get_file_service


class ImageSaver:
    # Puts a picture in its row. The file is staged before the lock, and the row is decided under it. A downloaded
    # picture never takes the place of one put meanwhile by a person; the one a person puts takes the place of any

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save_image(self, service: BasicCrudService, row_id: int, column: str, path: Path) -> None:
        # A downloaded picture: a row that has one keeps it and the new one goes away
        ref = await get_file_service().stage(path)
        rows = await service.find_locked_by_ids([row_id])
        if len(rows) == 0 or getattr(rows[0], column) is not None:
            await self.session.commit()
            await get_file_service().remove(ref)
            return
        await service.save([{"id": row_id, column: ref}])

    async def put_image(self, service: BasicCrudService, row_id: int, column: str, path: Path) -> None:
        # The picture a person puts; the old one goes to the trash when the worker is done. What is not a picture is a
        # 422 and a row that does not exist a 404, before and after the file is converted
        await self.check_row_exists(service, row_id)
        ref = await get_file_service().stage_picture(path)
        rows = await service.find_locked_by_ids([row_id])
        if len(rows) == 0:
            await self.session.commit()
            await get_file_service().remove(ref)
            raise self.build_missing_error(service, row_id)
        await service.save([{"id": row_id, column: ref}])

    async def remove_image(self, service: BasicCrudService, row_id: int, column: str) -> None:
        # The row is left without picture, the file goes to the trash when the worker is done; a row without one stays
        # as it is
        rows = await service.find_locked_by_ids([row_id])
        if len(rows) == 0:
            raise self.build_missing_error(service, row_id)
        if getattr(rows[0], column) is None:
            await self.session.commit()
            return
        await service.save([{"id": row_id, column: None}])

    async def check_row_exists(self, service: BasicCrudService, row_id: int) -> None:
        # Without the lock, so a picture for nothing is not converted; no transaction stays open while it is
        found = await service.find_by_ids([row_id])
        await self.session.commit()
        if not found:
            raise self.build_missing_error(service, row_id)

    def build_missing_error(self, service: BasicCrudService, row_id: int) -> NotFoundError:
        return NotFoundError(f"{service.repository.model.__name__} {row_id} does not exist")
