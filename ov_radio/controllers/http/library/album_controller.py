from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.album_service import AlbumService


class AlbumController(MergeableCrudController):
    PREFIX: str = "albums"
    SERVICE_CLASS: type[BasicCrudService] = AlbumService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "aliases",
        "year",
        "artist_ids",
        "external_ids",
    })
