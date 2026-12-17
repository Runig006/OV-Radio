import asyncio
import shutil
from pathlib import Path

from ov_radio.modules.module_log import LogSeverity, log

from ..binaries.binary_runner import BinaryRunner
from ..binaries.ytdlp_binaries import YtdlpBinaries

LOCAL_HOST = "127.0.0.1"

# Seconds the server may take to answer after it starts, to answer one ping, and to install its packages the first time
START_TIMEOUT_SECONDS = 60.0
PING_TIMEOUT_SECONDS = 2.0
PING_PAUSE_SECONDS = 0.2
INSTALL_TIMEOUT_SECONDS = 900.0
STOP_TIMEOUT_SECONDS = 5.0

# What the README of bgutil-ytdlp-pot-provider says for deno: install once in server/, run from server/node_modules
INSTALL_ARGS = ["install", "--allow-scripts=npm:canvas", "--frozen"]
RUN_ARGS = ["run", "--allow-env", "--allow-net", "--allow-ffi=.", "--allow-read=.", "../src/main.ts"]
NODE_MODULES = "node_modules"

# Last lines of the server kept for the error when it dies at start
TAIL_LINES = 10
STDERR_TAIL_CHARS = 500


class YtdlpPotServer:
    # The PO token server of bgutil-ytdlp-pot-provider, run by the module with its own deno and bound to 127.0.0.1. It
    # starts when a yt-dlp call needs it (one start at a time), starts again if it died, and its output goes to the log.
    # stop() ends it with what it started

    def __init__(self, binaries: YtdlpBinaries, runner: BinaryRunner) -> None:
        self.binaries = binaries
        self.runner = runner
        self.process = None
        self.port = None
        self.readers = []
        self.tail = []
        self.lock = asyncio.Lock()

    def is_running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def build_base_url(self, port: int) -> str:
        return f"http://{LOCAL_HOST}:{port}"

    async def ensure_running(self, port: int) -> str:
        # The base URL of a server that answers; a running one on another port is replaced
        async with self.lock:
            if self.is_running() and self.port == port:
                return self.build_base_url(port)
            if self.process is not None:
                log(LogSeverity.WARNING, f"PO token server restarts: it was on port {self.port}, exit code {self.process.returncode}")
                await self.end_process()
            await self.start_process(port)
            return self.build_base_url(port)

    async def start_process(self, port: int) -> None:
        deno = await self.binaries.deno.ensure()
        server_dir = await self.binaries.pot_server.ensure()
        await self.install_packages(deno, server_dir)

        # cwd is node_modules, as the README says: the permissions of deno are relative to it
        args = RUN_ARGS + ["--port", str(port), "--host", LOCAL_HOST]
        log(LogSeverity.INFO, f"Starting the PO token server on {LOCAL_HOST}:{port}")
        self.tail = []
        self.process = await self.runner.start(deno, args, server_dir / NODE_MODULES)
        self.port = port
        self.readers = [
            asyncio.create_task(self.pump_lines(self.process.stdout, LogSeverity.INFO)),
            asyncio.create_task(self.pump_lines(self.process.stderr, LogSeverity.WARNING)),
        ]
        try:
            await self.wait_until_answers(port)
        except BaseException:
            await self.end_process()
            raise
        log(LogSeverity.INFO, f"PO token server answers on {LOCAL_HOST}:{port}")

    async def install_packages(self, deno: Path, server_dir: Path) -> None:
        # The release holds the source only; its packages are installed once, which needs the network
        node_modules = server_dir / NODE_MODULES
        if node_modules.is_dir():
            return
        log(LogSeverity.INFO, "Installing the packages of the PO token server")
        result = await self.runner.run(deno, INSTALL_ARGS, INSTALL_TIMEOUT_SECONDS, server_dir)
        if result.returncode != 0:
            await asyncio.to_thread(shutil.rmtree, node_modules, True)
            raise RuntimeError(f"deno install of the PO token server exited with {result.returncode}: {result.stderr.strip()[-STDERR_TAIL_CHARS:]}")

    async def pump_lines(self, stream: asyncio.StreamReader, severity: LogSeverity) -> None:
        # Every line of the server goes to the log; the last ones are kept for the error when it dies at start
        while True:
            line = await stream.readline()
            if not line:
                return
            text = line.decode("utf-8", errors="replace").rstrip()
            log(severity, f"PO token server: {text}")
            self.tail.append(text)
            self.tail = self.tail[-TAIL_LINES:]

    async def ping(self, port: int) -> bool:
        # GET /ping answers 200 once the server is up; a refused connection is a server still starting
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(LOCAL_HOST, port), PING_TIMEOUT_SECONDS)
        except (OSError, TimeoutError):
            return False
        try:
            writer.write(f"GET /ping HTTP/1.0\r\nHost: {LOCAL_HOST}:{port}\r\n\r\n".encode("ascii"))
            await writer.drain()
            status_line = await asyncio.wait_for(reader.readline(), PING_TIMEOUT_SECONDS)
        except (OSError, TimeoutError):
            return False
        finally:
            writer.close()
        return status_line.startswith(b"HTTP/") and b" 200" in status_line

    async def wait_until_answers(self, port: int) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_TIMEOUT_SECONDS
        while True:
            if self.process.returncode is not None:
                await asyncio.gather(*self.readers, return_exceptions=True)
                raise RuntimeError(f"The PO token server exited with {self.process.returncode}: {' | '.join(self.tail)[-STDERR_TAIL_CHARS:]}")
            if await self.ping(port):
                return
            if loop.time() >= deadline:
                raise TimeoutError(f"The PO token server did not answer on port {port} in {START_TIMEOUT_SECONDS} seconds")
            await asyncio.sleep(PING_PAUSE_SECONDS)

    async def end_process(self) -> None:
        # The process and what it started, then the tasks that read its output
        if self.process is not None:
            await self.runner.kill_tree(self.process)
        if self.readers:
            done, pending = await asyncio.wait(self.readers, timeout=STOP_TIMEOUT_SECONDS)
            for reader in pending:
                reader.cancel()
        self.readers = []
        self.process = None
        self.port = None

    async def stop(self) -> None:
        async with self.lock:
            if self.process is not None:
                log(LogSeverity.INFO, "Stopping the PO token server")
            await self.end_process()
