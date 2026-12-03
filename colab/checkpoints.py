"""Save a stopped Colab runtime's local Omega memory to Google Drive."""

import gzip
import json
import os
import stat
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4


_MARKER = ".omega-colab-checkpoint.json"


def _latest(directory):
    return max(directory.glob("omega-colab-*.tar.gz"), default=None)


def _open_regular(path, *, dir_fd=None):
    def opener(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)

    if not stat.S_ISREG(os.stat(path, dir_fd=dir_fd, follow_symlinks=False).st_mode):
        raise ValueError(f"Expected a regular file at {path}")
    stream = open(path, "rb", opener=opener)
    meta = os.fstat(stream.fileno())
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink > 1:
        stream.close()
        raise ValueError(f"Expected a regular file with a single link at {path}")
    return stream


def _mark(memory, directory, archive):
    state = {"directory": str(directory), "archive": archive.name if archive else None}
    pending = NamedTemporaryFile(mode="w", dir=memory, delete=False)
    try:
        with pending:
            json.dump(state, pending)
        os.replace(pending.name, memory / _MARKER)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def _checked_entry(entry):
    parts = PurePosixPath(entry.name).parts
    if (not parts or entry.name.startswith("/") or ".." in parts or parts[0] == _MARKER
            or not (entry.isdir() or entry.isreg()) or entry.mode & 0o7000):
        raise ValueError(f"Unsupported entry in Omega memory: {entry.name!r}")
    return entry


def _restore_entry(entry, destination):
    safe = tarfile.data_filter(_checked_entry(entry), destination)
    return safe.replace(mode=0o700 if entry.isdir() or entry.mode & 0o100 else 0o600)


def _write_archive(output, memory):
    def fail(exc):
        raise exc

    for root, directories, files, root_fd in os.fwalk(memory, onerror=fail):
        relative = Path(root).relative_to(memory)
        for name in directories:
            entry = output.gettarinfo(Path(root) / name, str(relative / name))
            if not entry.isdir():
                raise ValueError(f"Unexpected directory link at {entry.name!r}")
            output.addfile(_checked_entry(entry))
        for name in files:
            if relative == Path(".") and name == _MARKER:
                continue
            with _open_regular(name, dir_fd=root_fd) as source:
                entry = output.gettarinfo(arcname=str(relative / name), fileobj=source)
                output.addfile(_checked_entry(entry), source)


def _pristine(memory):
    if not any(memory.iterdir()):
        return True
    # History, prompts, and channel state use the checkout's physical memory directory.
    # Include ignored files so an existing local vector database is also detected.
    status = subprocess.run(
        ["git", "-C", str(memory.parent), "status", "--porcelain", "--ignored",
         "--untracked-files=all", "--", memory.name],
        capture_output=True,
    )
    return status.returncode == 0 and not status.stdout


def prepare_memory(memory_dir: Path, backup_dir: Path) -> Path | None:
    """Restore on a fresh VM. Subsequent runs in this VM keep their live state."""
    memory = Path(memory_dir)
    directory = Path(backup_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if memory.is_symlink():
        raise ValueError(f"Unexpected symlink at {memory}")
    memory.mkdir(parents=True, exist_ok=True)
    marker = memory / _MARKER
    if marker.is_symlink():
        raise ValueError(f"Unexpected symlink at {marker}")
    if marker.exists():
        with _open_regular(marker) as state:
            baseline = json.load(state)
        if baseline["directory"] != str(directory):
            raise RuntimeError("This local memory is already associated with another backup directory.")
        return None

    archive = _latest(directory)
    if archive is None:
        _mark(memory, directory, None)
        return None
    if not _pristine(memory):
        raise RuntimeError(f"Restore stopped to preserve existing local files in {memory}.")
    with TemporaryDirectory(dir=memory.parent) as temp:
        new = Path(temp) / "restored"
        new.mkdir(mode=0o700)
        with _open_regular(archive) as packed, gzip.GzipFile(fileobj=packed) as content:
            with tarfile.open(fileobj=content, mode="r|") as source:
                source.extractall(new, filter=_restore_entry)
            # Consume the gzip trailer so truncated uploads fail before the directory swap.
            while content.read(64 * 1024):
                pass
        _mark(new, directory, archive)
        original = Path(temp) / "original"
        memory.rename(original)
        try:
            new.rename(memory)
        except BaseException:
            original.rename(memory)
            raise
    return archive


def save_memory(memory_dir: Path, backup_dir: Path) -> Path:
    """Publish a complete immutable checkpoint after stopping every Omega writer."""
    memory = Path(memory_dir)
    directory = Path(backup_dir).resolve()
    marker = memory / _MARKER
    if memory.is_symlink() or not marker.is_file():
        raise RuntimeError("Prepare the memory directory before saving a checkpoint.")
    with _open_regular(marker) as state:
        baseline = json.load(state)

    def check_baseline():
        current = _latest(directory)
        if (baseline["directory"] != str(directory)
                or baseline["archive"] != (current.name if current else None)):
            raise RuntimeError("The Drive checkpoint changed in another session. Local memory was preserved.")

    check_baseline()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    archive = directory / f"omega-colab-{stamp}-{uuid4().hex}.tar.gz"
    with NamedTemporaryFile(dir=directory, prefix=".omega-", delete=False) as pending:
        temporary = Path(pending.name)
    try:
        with tarfile.open(temporary, "w:gz", compresslevel=1) as output:
            _write_archive(output, memory)
        check_baseline()
        temporary.rename(archive)
        _mark(memory, directory, archive)
    finally:
        temporary.unlink(missing_ok=True)
    return archive
