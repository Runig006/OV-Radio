from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.payloads.download_payload import DownloadPayload
from ov_radio.modules.pipelines.payloads.import_songs_payload import ImportSongsPayload
from ov_radio.modules.pipelines.payloads.import_source_payload import ImportSourcePayload
from ov_radio.modules.pipelines.payloads.meta_payload import MetaPayload
from ov_radio.modules.pipelines.payloads.song_download_payload import SongDownloadPayload
from ov_radio.modules.pipelines.results.download_result import DownloadResult
from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.pipelines.results.song_download_result import SongDownloadResult
from ov_radio.modules.songs.imported_song import ImportedSong
from ov_radio.services.crud.work_service import WorkService

# The steps of an import after it asked for its downloads: meta of what they downloaded, then the end
META_STEP = "meta"
END_STEP = "end"

# The payload of an import: the one of a source, or the one of songs of the library
ImportPayload = ImportSourcePayload | ImportSongsPayload


class ImportFlow:
    # Brings songs into the library: it downloads a source, or songs of the library in packs, then runs every meta
    # module on the songs downloaded for it, in packs, and gives back its songs as its downloads gave them, with their
    # first external ids. When the download of its source failed for good it fails too, giving back what it got.
    # payload: ImportSourcePayload for a source, ImportSongsPayload for songs of the library

    def __init__(self, session_factory: async_sessionmaker, pack_size: int) -> None:
        self.session_factory = session_factory
        self.pack_size = pack_size

    async def import_songs(self, work: Work) -> ChildWorks | ImportResult:
        payload = self.read_payload(work)
        if payload.step is None:
            return self.start_downloads(payload)
        async with self.session_factory() as session:
            children = await WorkService(session).find_child_works([work.id])
        if payload.step == META_STEP:
            meta_works = self.start_meta(payload, children)
            if meta_works is not None:
                return meta_works
        return await self.end_import(work, payload, children)

    def read_payload(self, work: Work) -> ImportPayload:
        # An import with a source is the one of a source; without one, the one of songs of the library
        if work.payload.get("source") is not None:
            return ImportSourcePayload.from_payload(work.payload)
        return ImportSongsPayload.from_payload(work.payload)

    def start_downloads(self, payload: ImportPayload) -> ChildWorks | ImportResult:
        # The source in one download, or the songs in packs
        children = []
        if isinstance(payload, ImportSourcePayload):
            download_payload = DownloadPayload(
                source=payload.source,
                origin=payload.origin,
                hint=payload.hint,
                account_user_id=payload.account_user_id,
            )
            child = {
                "key": "download",
                "type": WorkType.DOWNLOAD,
                "payload": download_payload.to_payload(),
            }
            children.append(child)
        else:
            for start in range(0, len(payload.song_ids), self.pack_size):
                song_download_payload = SongDownloadPayload(
                    song_ids=payload.song_ids[start:start + self.pack_size],
                    account_user_id=payload.account_user_id,
                )
                child = {
                    "key": f"download_{len(children)}",
                    "type": WorkType.SONG_DOWNLOAD,
                    "payload": song_download_payload.to_payload(),
                }
                children.append(child)
        if not children:
            return ImportResult(songs=[], downloaded_ids=[])
        payload.step = META_STEP
        return ChildWorks(payload=payload.to_payload(), works=children)

    def start_meta(self, payload: ImportPayload, children: list[Work]) -> ChildWorks | None:
        # Meta of the songs downloaded, in packs; None when nothing was downloaded
        downloaded_ids = self.read_downloads(payload, children).downloaded_ids
        meta_works = []
        for start in range(0, len(downloaded_ids), self.pack_size):
            meta_payload = MetaPayload(
                song_ids=downloaded_ids[start:start + self.pack_size],
                modules=[],
            )
            child = {
                "key": f"meta_{len(meta_works)}",
                "type": WorkType.META,
                "payload": meta_payload.to_payload(),
            }
            meta_works.append(child)
        if not meta_works:
            return None
        payload.step = END_STEP
        return ChildWorks(payload=payload.to_payload(), works=meta_works)

    async def end_import(self, work: Work, payload: ImportPayload, children: list[Work]) -> ImportResult:
        # A download that failed fails the import, after its result is kept
        imported = self.read_downloads(payload, children)
        error = self.find_download_error(children)
        if error is not None:
            await self.save_partial_result(work, payload, imported)
            raise PermanentError(error)
        return imported

    def read_downloads(self, payload: ImportPayload, children: list[Work]) -> ImportResult:
        # The songs of the source as its download gave them, or the songs of the payload, known by their ids; and the
        # ones downloaded, in the order of the packs. A download that failed gives what it got before
        songs = []
        downloaded_ids = []
        if isinstance(payload, ImportSongsPayload):
            for song_id in payload.song_ids:
                songs.append(ImportedSong(song_id=song_id, external_id=None))
        for child in children:
            if child.result is None:
                continue
            if child.type == WorkType.DOWNLOAD:
                download = DownloadResult.from_payload(child.result)
                songs = download.songs
                downloaded_ids.extend(download.downloaded_ids)
            elif child.type == WorkType.SONG_DOWNLOAD:
                downloaded_ids.extend(SongDownloadResult.from_payload(child.result).downloaded_ids)
        return ImportResult(songs=songs, downloaded_ids=downloaded_ids)

    def find_download_error(self, children: list[Work]) -> str | None:
        for child in children:
            if child.type in (WorkType.DOWNLOAD, WorkType.SONG_DOWNLOAD) and child.last_error is not None:
                return child.last_error
        return None

    async def save_partial_result(self, work: Work, payload: ImportPayload, imported: ImportResult) -> None:
        payload.result = imported
        item = {
            "id": work.id,
            "payload": payload.to_payload(),
        }
        async with self.session_factory() as session:
            await WorkService(session).save([item])
