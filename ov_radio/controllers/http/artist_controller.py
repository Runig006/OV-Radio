from ov_radio.controllers.http.basic_crud_controller import BasicCrudController
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.artist_service import ArtistService


class ArtistController(BasicCrudController):
    PREFIX: str = "artists"
    SERVICE_CLASS: type[BasicCrudService] = ArtistService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "external_ids",
    })
