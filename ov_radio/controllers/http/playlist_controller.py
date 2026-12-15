from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService


class PlaylistController(BasicCrudController):
    PREFIX: str = "playlists"
    SERVICE_CLASS: type[BasicCrudService] = PlaylistService
