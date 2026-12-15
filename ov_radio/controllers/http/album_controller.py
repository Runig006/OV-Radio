from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.album_service import AlbumService


class AlbumController(BasicCrudController):
    PREFIX: str = "albums"
    SERVICE_CLASS: type[BasicCrudService] = AlbumService
