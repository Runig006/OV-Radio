import os
import re
import subprocess
from pathlib import Path

from py7zz.core import find_7z_binary

from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_log import LogSeverity, log

# The first bytes of ZIP, RAR and 7z files: the archives an upload can be, extracted with the 7-Zip binary
ARCHIVE_SIGNATURES = (b"PK\x03\x04", b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c")

# The audio suffixes: the ones the tray of the front takes
AUDIO_SUFFIXES = (
    ".mp3",
    ".flac",
    ".wav",
    ".m4a",
    ".aac",
    ".ogg",
    ".oga",
    ".opus",
    ".wma",
    ".aif",
    ".aiff",
    ".ape",
    ".wv",
    ".mka",
    ".webm",
)

# Size of the audio of an archive once extracted, all together: 8 GiB
MAX_EXTRACTED_SIZE = 8 * 1024 ** 3


# Lists and extracts the audio of the archives of the uploads, with the 7-Zip binary
class ArchiveReader:
    def __init__(self, path: Path, file_name: str) -> None:
        self.path = path
        self.file_name = file_name

    def is_archive(self) -> bool:
        with open(self.path, "rb") as file:
            head = file.read(8)
        for signature in ARCHIVE_SIGNATURES:
            if head.startswith(signature):
                return True
        return False

    def check(self) -> None:
        # Lists the archive without a password: refuses it when it has no audio, is encrypted or is too big
        process = self.run_7z(["l", "-slt", "-ba", "-sccUTF-8", "-p", str(self.path)])
        self.raise_if_failed(process)
        entries = self.parse_entries(self.decode(process.stdout))
        audio_entries = []
        for entry in entries:
            if self.is_audio_entry(entry):
                audio_entries.append(entry)
        for entry in audio_entries:
            if entry.get("Encrypted", "") == "+":
                raise InvalidRefError(f"{self.file_name} has a password: upload it without one")
        if not audio_entries:
            raise InvalidRefError(f"{self.file_name} has no audio files")
        total_size = 0
        for entry in audio_entries:
            total_size += self.read_size(entry)
        if total_size > MAX_EXTRACTED_SIZE:
            raise InvalidRefError(f"{self.file_name} is too big once extracted")

    def extract(self, folder: Path) -> list[Path]:
        # Only the audio is written into the folder; the audio files found there, in natural order
        arguments = ["x", "-y", "-bd", "-sccUTF-8", "-p", "-ssc-", f"-o{folder}", str(self.path)]
        for suffix in AUDIO_SUFFIXES:
            arguments.append(f"-ir!*{suffix}")
        process = self.run_7z(arguments)
        self.raise_if_failed(process)

        audio_paths: list[Path] = []
        for dirpath, _dirnames, filenames in os.walk(folder):
            for file_name in filenames:
                path = Path(dirpath) / file_name
                if path.is_symlink():
                    continue
                if path.suffix.lower() in AUDIO_SUFFIXES:
                    audio_paths.append(path)
        audio_paths.sort(key=self.build_sort_key)
        return audio_paths

    def build_sort_key(self, path: Path) -> list[list[tuple[int, int, str]]]:
        # Natural order of the parts of the path, case ignored: numbers as numbers, digits before text. The folder
        # is the same prefix for every file, so the whole path sorts like the part relative to it
        key: list[list[tuple[int, int, str]]] = []
        for part in path.parts:
            part_key: list[tuple[int, int, str]] = []
            for token in re.split(r"([0-9]+)", part.lower()):
                if token.isdecimal():
                    part_key.append((0, int(token), ""))
                else:
                    part_key.append((1, 0, token))
            key.append(part_key)
        return key

    def run_7z(self, arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
        binary = find_7z_binary()
        return subprocess.run([binary, *arguments], capture_output=True, stdin=subprocess.DEVNULL)

    def raise_if_failed(self, process: subprocess.CompletedProcess[bytes]) -> None:
        # Code 1 is only a warning: the archive is read anyway
        if process.returncode in (0, 1):
            return
        text = self.decode(process.stdout) + self.decode(process.stderr)
        log(LogSeverity.ERROR, f"7-Zip failed with code {process.returncode} on {self.file_name}: {text}")
        if "encrypted archive" in text or "Wrong password" in text:
            raise InvalidRefError(f"{self.file_name} has a password: upload it without one")
        if "Missing volume" in text:
            raise InvalidRefError(f"{self.file_name} is split in parts: upload it as a single file")
        raise InvalidRefError(f"{self.file_name} cannot be opened: it is damaged or some part of it is missing")

    def decode(self, data: bytes) -> str:
        return data.decode("utf-8", errors="replace")

    def parse_entries(self, text: str) -> list[dict[str, str]]:
        # One dict per block of "Key = value" lines; the blocks are separated by blank lines
        entries: list[dict[str, str]] = []
        entry: dict[str, str] = {}
        for line in text.splitlines():
            if line.strip() == "":
                if entry:
                    entries.append(entry)
                entry = {}
                continue
            key, _separator, value = line.partition("=")
            entry[key.strip()] = value.removeprefix(" ")
        if entry:
            entries.append(entry)
        return entries

    def is_folder(self, entry: dict[str, str]) -> bool:
        return "D" in entry.get("Attributes", "")

    def is_audio_entry(self, entry: dict[str, str]) -> bool:
        if self.is_folder(entry):
            return False
        suffix = Path(entry.get("Path", "")).suffix.lower()
        return suffix in AUDIO_SUFFIXES

    def read_size(self, entry: dict[str, str]) -> int:
        size_text = entry.get("Size", "")
        if size_text == "":
            return 0
        return int(size_text)
