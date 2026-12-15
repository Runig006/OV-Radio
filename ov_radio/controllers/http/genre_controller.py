from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService


class GenreController(BasicCrudController):
    PREFIX: str = "genres"
    SERVICE_CLASS: type[BasicCrudService] = GenreService
