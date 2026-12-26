from enum import StrEnum

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, query_expression, relationship

from ov_radio.database.base import Entity
from ov_radio.models.radio_user import RadioUser
from ov_radio.database.searchable_name import SearchableName
from ov_radio.models.user import User

# Limits of the numbers of the discover, for the manual one and the automatic one
MIN_DISCOVER_COUNT = 1
MAX_DISCOVER_COUNT = 50
MIN_AUTO_DISCOVER_BELOW = 1
MAX_AUTO_DISCOVER_BELOW = 20


class RadioMode(StrEnum):
    # Seen only by the users it is shared with
    PRIVATE = "private"
    # Seen and listened to by every user of the app
    PUBLIC = "public"
    # Public, and listened to by anybody with its link, without login
    PARTY = "party"


class AutoDiscoverAccount(StrEnum):
    # What a save of the automatic discover does with the user whose accounts it uses
    # Leaves it as it is
    KEEP = "keep"
    # The user who saves becomes the one
    MINE = "mine"
    # Nobody: the accounts of the server
    NONE = "none"


class Radio(SearchableName, Entity):
    __tablename__ = "radios"

    # Name with its searchable variant filled by SearchableName
    name: Mapped[str] = mapped_column(String(255))
    name_searchable: Mapped[str] = mapped_column(String(255), index=True)

    # Visibility and party link: a public one is read by everybody, the others only by the users it is shared with; the
    # token of a party is the secret of its link, and the mode is worked out from both, never stored
    public: Mapped[bool] = mapped_column(default=False)
    party_token: Mapped[str | None] = mapped_column(String(64), unique=True)

    # Automatic discover: when the queue ahead of the song that is on has fewer than auto_discover_below songs, a discover of
    # auto_discover_count songs is queued by itself; auto_discover_user_id is the user whose accounts its modules use, null for
    # the accounts of the server. auto_discover_module is the name of the only module that suggests the songs, null for the
    # default one. The count and the module are also the ones the manual discover of the dialog starts at
    auto_discover: Mapped[bool] = mapped_column(default=False)
    auto_discover_below: Mapped[int] = mapped_column(default=3)
    auto_discover_count: Mapped[int] = mapped_column(default=5)
    auto_discover_module: Mapped[str | None] = mapped_column(String(64))
    auto_discover_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    # Songs it has, deleted ones out; only filled by the queries of its repository
    song_count: Mapped[int | None] = query_expression()

    # Relationships
    radio_users: Mapped[list[RadioUser]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=RadioUser.id,
    )
    auto_discover_user: Mapped[User | None] = relationship(
        lazy="raise",
        viewonly=True,
        foreign_keys=[auto_discover_user_id],
    )

    def get_mode(self) -> RadioMode:
        if self.public and self.party_token is not None:
            return RadioMode.PARTY
        if self.public:
            return RadioMode.PUBLIC
        return RadioMode.PRIVATE
