from typing import Any

from fastapi import APIRouter, Body, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.controllers.http.library.image_controller import build_picture_response
from ov_radio.database.sessions import get_session
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import Song
from ov_radio.services.crud.radio_service import PARTY_NOT_FOUND, RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.song_stream import SONG_MEDIA_TYPE, build_stream_response

# The answers of the data: nobody keeps them. The file and the cover keep what the normal routes send, but never public
DATA_CACHE_CONTROL = "private, no-store"
FILE_CACHE_CONTROL = "private"


class PartyController(HttpController):
    # The party of a radio: anybody with its link listens to the queue, without a session. It is the only open part of
    # the API. Every route finds the radio by its token first, and a song only if it is in the queue and not deleted;
    # anything else is the same 404. The guest only listens: no route changes anything
    PREFIX: str = "party"
    PUBLIC: bool = True

    # region Endpoints

    async def read_party(
        self,
        token: str,
        response: Response,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        radio = await RadioService(session).find_party_radio(token)
        response.headers["Cache-Control"] = DATA_CACHE_CONTROL
        return {
            "name": radio.name,
            "song_count": radio.song_count,
        }

    async def scroll_songs(
        self,
        token: str,
        response: Response,
        cursor: str | None = Body(default=None, embed=True),
        limit: int = Body(default=50, ge=1, le=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # The queue in order, with what a guest needs to play it and nothing else
        service = RadioService(session)
        radio = await service.find_party_radio(token)
        rows, next_cursor, total = await service.list_songs(radio.id, cursor, limit)
        items = []
        for song, origin in rows:
            items.append(self.serialize_song(song))
        response.headers["Cache-Control"] = DATA_CACHE_CONTROL
        return {
            "items": items,
            "next_cursor": next_cursor,
            "total": total,
        }

    async def stream_song_file(
        self,
        token: str,
        song_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> Response:
        # The file with ranges, by the same function as the normal stream
        song = await self.find_queue_song(session, token, song_id)
        if song.file is None or song.size is None:
            raise NotFoundError(PARTY_NOT_FOUND)
        ref = song.file
        size = song.size

        # The database is not needed while the file is read
        await session.commit()
        response = await build_stream_response(get_file_service(), ref, size, request, SONG_MEDIA_TYPE)
        response.headers["Cache-Control"] = FILE_CACHE_CONTROL
        return response

    async def read_song_cover(
        self,
        token: str,
        song_id: int,
        session: AsyncSession = Depends(get_session),
    ) -> Response:
        # The cover of the song, by the same function as the normal one
        song = await self.find_queue_song(session, token, song_id)
        ref = song.get_cover_ref()
        # The normal route names the ref of a picture whose file is gone, which a guest must not read
        if ref is None or not await get_file_service().exists(ref):
            raise NotFoundError(PARTY_NOT_FOUND)
        return await build_picture_response(session, ref)

    # endregion

    # region Songs

    async def find_queue_song(self, session: AsyncSession, token: str, song_id: int) -> Song:
        service = RadioService(session)
        radio = await service.find_party_radio(token)
        await service.check_party_song(radio.id, song_id)
        songs = await SongService(session).find_by_ids([song_id])
        return songs[0]

    def serialize_song(self, song: Song) -> dict[str, Any]:
        # Only what a guest needs: no path, external id, comment, user or date
        artists = []
        for artist_song in song.artist_songs:
            artists.append(artist_song.artist.name)
        album = song.get_primary_album()
        album_name = None
        if album is not None:
            album_name = album.name
        return {
            "id": song.id,
            "title": song.title,
            "variant": song.variant,
            "artists": artists,
            "album": album_name,
            "duration": song.duration,
            "replaygain_track_gain": song.replaygain_track_gain,
            "has_cover": song.get_cover_ref() is not None,
            "is_playable": song.file is not None and song.size is not None,
        }

    # endregion

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}/{{token}}", tags=[self.PREFIX])
        router.add_api_route("", self.read_party, methods=["GET"], name="party")
        router.add_api_route("/songs", self.scroll_songs, methods=["QUERY"], name="party_songs")
        router.add_api_route("/songs/{song_id}/file", self.stream_song_file, methods=["GET"], name="party_file")
        router.add_api_route("/songs/{song_id}/cover", self.read_song_cover, methods=["GET"], name="party_cover")
        return router
