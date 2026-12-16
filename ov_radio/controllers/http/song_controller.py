from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService


class SongController(BasicCrudController):
    PREFIX: str = "songs"
    SERVICE_CLASS: type[BasicCrudService] = SongService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_MANAGE
