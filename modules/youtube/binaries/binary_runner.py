import asyncio
import os
import signal
import sys
from pathlib import Path

from .process_result import ProcessResult

# Bytes a single line of output may have; yt-dlp prints a whole video as one JSON line
LINE_LIMIT_BYTES = 16 * 1024 * 1024


class BinaryRunner:
    # Runs the binaries of the module; a process that times out or is cancelled goes away with what it started

    async def start(self, path: Path, args: list[str], cwd: Path | None) -> asyncio.subprocess.Process:
        # Outside Windows the process leads its own group, so kill_tree reaches its children
        return await asyncio.create_subprocess_exec(
            str(path),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            limit=LINE_LIMIT_BYTES,
            start_new_session=sys.platform != "win32",
        )

    async def run(self, path: Path, args: list[str], timeout_seconds: float, cwd: Path | None) -> ProcessResult:
        process = await self.start(path, args, cwd)
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout_seconds)
        except TimeoutError as error:
            await self.kill_tree(process)
            raise TimeoutError(f"{path.name} did not end in {timeout_seconds} seconds") from error
        except BaseException:
            await self.kill_tree(process)
            raise
        return ProcessResult(process.returncode, self.decode(stdout), self.decode(stderr))

    def decode(self, output: bytes) -> str:
        return output.decode("utf-8", errors="replace")

    async def kill_tree(self, process: asyncio.subprocess.Process) -> None:
        # On Windows taskkill walks the tree; elsewhere the whole group goes
        if process.returncode is not None:
            return
        if sys.platform == "win32":
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
