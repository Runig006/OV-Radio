from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.services.crud.user_service import UserService


async def find_work_user_id(session: AsyncSession, user_id: int | None) -> int | None:
    # The only place that says who a work is made for, whatever makes it: the user of the request, the one of the work that
    # runs, or the one that added the source. The accounts the work uses are that user's. None when nobody asked, or when
    # the user is not there any more
    if user_id is None:
        return None
    users = await UserService(session).find_by_ids([user_id])
    if not users:
        return None
    return users[0].id
