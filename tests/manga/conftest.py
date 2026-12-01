import zipfile

import pytest
from PySide6.QtGui import QColor, QImage

from comfyui_studio.manga.inference import png_bytes
from comfyui_studio.manga.project import Project


@pytest.fixture
def chapter(tmp_path, qapp):
    image = QImage(300, 400, QImage.Format.Format_RGB32)
    image.fill(QColor("#bbbbbb"))
    source = tmp_path / "chapter.cbz"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("pages/10.png", png_bytes(image))
        archive.writestr("pages/2.png", png_bytes(image))
        archive.writestr("ComicInfo.xml", "<ComicInfo><Title>試験</Title></ComicInfo>")
        archive.comment = b"archive comment"
    return source


@pytest.fixture
def project(chapter, tmp_path):
    return Project.create(chapter, tmp_path / "chapter.manga")
