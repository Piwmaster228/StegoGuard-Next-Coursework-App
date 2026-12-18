"""Discover a bounded list of input files without opening image data."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from uuid import UUID, uuid4

from ..batch import BatchItem, MAX_BATCH_ITEMS, path_key
from ..contracts import FileStamp


EXTENSIONS = {".png", ".jpg", ".jpeg"}


@dataclass(frozen=True)
class BatchLoad:
    paths: tuple[Path, ...] = ()
    directory: Path | None = None
    recursive: bool = False
    existing: frozenset[str] = frozenset()
    id: UUID = field(default_factory=uuid4)


@dataclass
class Discovery:
    items: list[BatchItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    limited: bool = False
    duplicates: int = 0
    redirects: int = 0
    errors: int = 0

    def issue(self, message):
        self.errors += 1
        if len(self.notes) < 20:
            self.notes.append(message)


def redirected(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def folder_entries(root, recursive, report, keep_going):
    directories = [root]
    while directories and keep_going():
        folder = directories.pop()
        try:
            if redirected(folder.lstat()):
                report.redirects += 1
                continue
            with os.scandir(folder) as entries:
                for entry in entries:
                    if not keep_going():
                        return
                    path = Path(entry.path)
                    relative = path.relative_to(root)
                    is_image_path = path.suffix.casefold() in EXTENSIONS
                    try:
                        if os.name == "nt" and is_image_path:
                            # Windows DirEntry.stat reports zero device and inode numbers.
                            info = path.lstat()
                        else:
                            info = entry.stat(follow_symlinks=False)
                    except OSError as exc:
                        report.issue(f"{relative}: {exc.strerror or 'ошибка доступа'}")
                        continue
                    if redirected(info):
                        report.redirects += 1
                    elif recursive and stat.S_ISDIR(info.st_mode):
                        directories.append(path)
                    elif stat.S_ISREG(info.st_mode) and is_image_path:
                        yield BatchItem(path, FileStamp.from_stat(info), relative)
        except OSError as exc:
            report.issue(f"{folder.relative_to(root)}: {exc.strerror or 'ошибка доступа к каталогу'}")


def manual_entries(paths, report):
    for selected in paths:
        path = Path(os.path.abspath(selected))
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                report.issue(f"{path.name}: требуется обычный файл")
                continue
            stamp = FileStamp.from_stat(info)
        except OSError as exc:
            report.issue(f"{path.name}: {exc.strerror or 'ошибка доступа'}")
            stamp = None
        yield BatchItem(path, stamp)


def discover(request: BatchLoad, keep_going=lambda: True, limit=MAX_BATCH_ITEMS):
    report = Discovery()
    seen = set(request.existing)
    entries = (folder_entries(Path(os.path.abspath(request.directory)), request.recursive, report, keep_going)
               if request.directory is not None else manual_entries(request.paths, report))
    try:
        for item in entries:
            if not keep_going():
                break
            key = path_key(item.path)
            if key in seen:
                report.duplicates += 1
                continue
            if len(seen) >= limit:
                report.limited = True
                break
            seen.add(key)
            report.items.append(item)
    finally:
        entries.close()
    if request.directory is not None:
        report.items.sort(key=lambda item: (item.relative_path.as_posix().casefold(), item.relative_path.as_posix()))
    return report
