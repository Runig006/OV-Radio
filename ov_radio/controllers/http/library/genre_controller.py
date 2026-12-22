from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService


class GenreController(MergeableCrudController):
    PREFIX: str = "genres"
    SERVICE_CLASS: type[BasicCrudService] = GenreService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "aliases",
        "external_ids",
    })
