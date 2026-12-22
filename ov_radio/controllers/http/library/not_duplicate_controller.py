from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.not_duplicate_service import NotDuplicateService


class NotDuplicateController(BasicCrudController):
    PREFIX: str = "not-duplicates"
    SERVICE_CLASS: type[BasicCrudService] = NotDuplicateService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "kind",
        "first_id",
        "second_id",
    })
