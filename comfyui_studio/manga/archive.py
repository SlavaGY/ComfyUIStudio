"""Bounded ZIP access. Page names and non-image members survive a round trip."""

import copy
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MAX_MEMBERS = 10000
MAX_MEMBER = 64 * 1024 * 1024
MAX_TOTAL = 4 * 1024**3


def natural_key(name):
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r"(\d+)", name)]


def inspect_archive(path):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if not entries or len(entries) > MAX_MEMBERS:
            raise ValueError("В CBZ должно быть от 1 до 10 000 файлов.")
        total = 0
        names = set()
        pages = []
        for entry in entries:
            name = entry.orig_filename
            member = PurePosixPath(name)
            if (member.is_absolute() or ".." in member.parts or "\\" in name
                    or ":" in name or "\x00" in name or name.casefold() in names):
                raise ValueError(f"Недопустимое или повторяющееся имя в CBZ: {name}")
            names.add(name.casefold())
            if entry.flag_bits & 1:
                raise ValueError("CBZ с паролем не поддерживается.")
            total += entry.file_size
            if entry.file_size > MAX_MEMBER or total > MAX_TOTAL:
                raise ValueError("CBZ превышает лимит: 64 МБ на файл, 4 ГБ после распаковки.")
            if not entry.is_dir() and member.suffix.lower() in IMAGE_SUFFIXES:
                pages.append(name)
        if not pages:
            raise ValueError("В CBZ нет страниц JPG, PNG, WebP или BMP.")
        return sorted(pages, key=natural_key)


def export_archive(source, destination, replacements):
    """Atomic export; a failed write never replaces an existing destination."""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("Выберите другой файл: исходный CBZ сохраняется отдельно.")
    inspect_archive(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".cbz", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(pending, "w") as result:
            result.comment = original.comment
            for entry in original.infolist():
                # ZipFile.open(..., 'w') mutates header offsets, CRC and sizes.
                # Keep the reader's ZipInfo intact while copying members.
                with result.open(copy.copy(entry), "w", force_zip64=True) as target:
                    replacement = replacements.get(entry.filename)
                    if replacement is not None:
                        with Path(replacement).open("rb") as page:
                            shutil.copyfileobj(page, target, 1024 * 1024)
                    else:
                        with original.open(entry) as page:
                            shutil.copyfileobj(page, target, 1024 * 1024)
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
