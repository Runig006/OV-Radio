from typing import Any

from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController
from ov_radio.database.base import Entity
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.user import User
from ov_radio.services.crud.shared_crud_service import SharedCrudService


class SharedCrudController(BasicCrudController):
    # The controller of rows shared with users, to edit or to read: playlists and radios. Its service is a
    # SharedCrudService

    # What the model calls the relation to its users, as it is serialized
    USERS_KEY: str

    def add_maker(self, item: dict[str, Any], user_id: int) -> None:
        # Who makes a row edits it, first of its users, whatever the item said about it
        maker = {
            "user_id": user_id,
            "can_edit": True,
        }
        users = [maker]
        given = item.get("users") or []
        if not isinstance(given, list):
            raise InvalidInputError(f"The users of a {self.SERVICE_CLASS.NAME} are a list")
        for user in given:
            if not isinstance(user, dict) or user.get("user_id") != user_id:
                users.append(user)
        item["users"] = users

    async def find_in_order(self, service: SharedCrudService, ids: list[int]) -> list[Entity]:
        # The rows with their users, in the order of the ids
        by_id = {}
        for model in await service.find_by_ids(ids):
            by_id[model.id] = model
        ordered = []
        for row_id in ids:
            ordered.append(by_id[row_id])
        return ordered

    def serialize_for_user(self, models: list[Entity], user: User) -> list[dict[str, Any]]:
        # Each row says whether the user asking may change it: only its editors may
        rows = []
        for model in models:
            values = self.serialize_model(model)
            can_edit = False
            for shared_user in values.get(self.USERS_KEY, []):
                if shared_user["user_id"] == user.id and shared_user["can_edit"]:
                    can_edit = True
            values["can_edit"] = can_edit
            rows.append(values)
        return rows
