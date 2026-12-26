from sqlalchemy import ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, query_expression

from ov_radio.database.base import Entity


# A user a radio is shared with. An editor changes it, fills it, shares it and deletes it, the others only listen to it; a
# radio always keeps one editor at least
class RadioUser(Entity):
    __tablename__ = "radio_users"
    __table_args__ = (UniqueConstraint("radio_id", "user_id"),)

    radio_id: Mapped[int] = mapped_column(ForeignKey("radios.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    can_edit: Mapped[bool] = mapped_column(default=False)

    # Name of the user, for whoever cannot read the users; only filled by the queries of the radio repository
    user_name: Mapped[str | None] = query_expression()
