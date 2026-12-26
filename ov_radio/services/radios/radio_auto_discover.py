import logging
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.workers.pipelines.discover_worker import get_discover_worker

logger = logging.getLogger(__name__)


class RadioAutoDiscover:
    # The automatic discover of the radios: when the queue ahead of the song that is on runs short, a discover is queued by
    # itself, its suggest, finds and imports with the own accounts of the user the radio has for it. It is asked after
    # anything that moves the song or takes songs out of the queue, and it never raises into whoever asks

    async def check_radio(self, session: AsyncSession, radio_id: int) -> None:
        try:
            await self.queue_when_short(session, radio_id)
        except InvalidInputError as error:
            logger.info("The automatic discover of the radio %s cannot run: %s", radio_id, error)
        except Exception:
            logger.exception("The automatic discover of the radio %s failed", radio_id)
            await session.rollback()

    async def queue_when_short(self, session: AsyncSession, radio_id: int) -> None:
        service = RadioService(session)
        radios = await service.find_plain_by_ids([radio_id])
        if not radios or not radios[0].auto_discover:
            return
        radio = radios[0]
        if await service.count_songs_ahead(radio_id) >= radio.auto_discover_below:
            return
        await get_discover_worker().queue_discover(
            radio_id,
            radio.auto_discover_count,
            radio.auto_discover_module,
            radio.auto_discover_user_id,
            radio.auto_discover_user_id,
        )


@lru_cache
def get_radio_auto_discover() -> RadioAutoDiscover:
    # Process-wide checker
    return RadioAutoDiscover()
