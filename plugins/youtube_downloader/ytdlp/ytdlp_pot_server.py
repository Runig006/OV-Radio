import asyncio
import shutil
from pathlib import Path

from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.temporary_error import TemporaryError

from .ytdlp_binaries import YtdlpBinaries

LOCAL_HOST = "127.0.0.1"

# Seconds the server may take to answer after it starts, to answer one ping, and to install its dependencies the first time
START_TIMEOUT_SECONDS = 60.0
PING_TIMEOUT_SECONDS = 2.0
PING_PAUSE_SECONDS = 0.2
INSTALL_TIMEOUT_SECONDS = 900.0
STOP_TIMEOUT_SECONDS = 5.0

# What the README of bgutil-ytdlp-pot-provider says for Deno: install once in server/, run from server/node_modules
INSTALL_ARGS = ["install", "--allow-scripts=npm:canvas", "--frozen"]
RUN_ARGS = ["run", "--allow-env", "--allow-net", "--allow-ffi=.", "--allow-read=.", "../src/main.ts"]
NODE_MODULES = "node_modules"

TAIL_LINES = 10
STDERR_TAIL_CHARS = 500


class YtdlpPotServer:
    # The PO token server of bgutil-ytdlp-pot-provider, run by the module itself with its own deno and bound to 127.0.0.1.
    # It starts when a yt-dlp call needs it (one start at a time), starts again if it died, and its output goes to the
    # logger of the module. stop() ends it with what it started.

    def __init__(self, context: ModuleContext, binaries: YtdlpBinaries) -> None:
        self.context = context
        self.binaries = binaries
        self.process: asyncio.subprocess.Process | None = None
        self.port: int | None = None
        self.readers: list[asyncio.Task] = []
        self.tail: list[str] = []
        self.lock = asyncio.Lock()

    def is_running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def make_base_url(self, port: int) -> str:
        return f"http://{LOCAL_HOST}:{port}"

    async def ensure_running(self, port: int) -> str:
        # The base URL of a server that answers; a running one on another port is replaced
        async with self.lock:
            if self.is_running() and self.port == port:
                return self.make_base_url(port)
            if self.process is not None:
                if self.process.returncode is None:
                    self.context.logger.info("PO token server moves to port %s", port)
                else:
                    self.context.logger.warning("PO token server had exited with %s, starting it again", self.process.returncode)
                await self.end_process()
            await self.start_process(port)
            return self.make_base_url(port)

    async def install_dependencies(self, deno: Path, server_dir: Path) -> None:
        # The release holds the source only; the packages are installed once, which needs the network
        node_modules = server_dir / NODE_MODULES
        if node_modules.is_dir():
            return
        self.context.logger.info("Installing the packages of the PO token server")
        result = await self.context.run_binary(deno, INSTALL_ARGS, INSTALL_TIMEOUT_SECONDS, server_dir)
        if result.returncode != 0:
            await asyncio.to_thread(shutil.rmtree, node_modules, True)
            raise TemporaryError(f"deno install of the PO token server exited with {result.returncode}: {result.stderr.strip()[-STDERR_TAIL_CHARS:]}")

    async def start_process(self, port: int) -> None:
        deno = await self.binaries.deno.ensure()
        server_dir = await self.binaries.pot_server.ensure()
        await self.install_dependencies(deno, server_dir)

        # cwd is node_modules, as the README says: the permissions of deno are relative to it
        args = [*RUN_ARGS, "--port", str(port), "--host", LOCAL_HOST]
        self.context.logger.info("Starting the PO token server on %s:%s", LOCAL_HOST, port)
        self.tail = []
        self.process = await self.context.start_binary(deno, args, server_dir / NODE_MODULES)
        self.port = port
        self.readers = [
            asyncio.create_task(self.pump(self.process.stdout, False)),
            asyncio.create_task(self.pump(self.process.stderr, True)),
        ]
        try:
            await self.wait_until_answers(port)
        except BaseException:
            await self.end_process()
            raise
        self.context.logger.info("PO token server answers on %s:%s", LOCAL_HOST, port)

    async def pump(self, stream: asyncio.StreamReader, is_error: bool) -> None:
        # Every line of the server goes to the log of the module; its stderr is where it says what went wrong
        while True:
            line = await stream.readline()
            if not line:
                return
            text = line.decode("utf-8", errors="replace").rstrip()
            if not text:
                continue
            self.tail.append(text)
            del self.tail[:-TAIL_LINES]
            if is_error:
                self.context.logger.warning("PO token server: %s", text)
            else:
                self.context.logger.info("PO token server: %s", text)

    async def ping(self, port: int) -> bool:
        # A GET /ping that answers 200; anything else, including a refused connection, is "not yet"
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(LOCAL_HOST, port), PING_TIMEOUT_SECONDS)
            writer.write(f"GET /ping HTTP/1.0\r\nHost: {LOCAL_HOST}\r\n\r\n".encode("ascii"))
            await writer.drain()
            status_line = await asyncio.wait_for(reader.readline(), PING_TIMEOUT_SECONDS)
        except (OSError, TimeoutError):
            return False
        finally:
            if writer is not None:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
        return status_line.startswith(b"HTTP/") and b" 200" in status_line

    async def wait_until_answers(self, port: int) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_TIMEOUT_SECONDS
        while True:
            if self.process.returncode is not None:
                await asyncio.gather(*self.readers, return_exceptions=True)
                raise TemporaryError(f"The PO token server exited with {self.process.returncode}: {' | '.join(self.tail)[-STDERR_TAIL_CHARS:]}")
            if await self.ping(port):
                return
            if loop.time() >= deadline:
                raise TemporaryError(f"The PO token server did not answer on port {port} in {START_TIMEOUT_SECONDS} seconds")
            await asyncio.sleep(PING_PAUSE_SECONDS)

    async def end_process(self) -> None:
        # The process and what it started, then the tasks that read its output
        process = self.process
        if process is not None and process.returncode is None:
            try:
                await self.context.kill_process_tree(process)
            except (OSError, ProcessLookupError):
                pass
            await process.wait()
        if self.readers:
            _, pending = await asyncio.wait(self.readers, timeout=STOP_TIMEOUT_SECONDS)
            for reader in pending:
                reader.cancel()
        self.readers = []
        self.process = None
        self.port = None

    async def stop(self) -> None:
        async with self.lock:
            if self.process is not None:
                self.context.logger.info("Stopping the PO token server")
            await self.end_process()
