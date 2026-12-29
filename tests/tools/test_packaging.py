"""What the packages need from other files. The packages themselves are tried by packaging/smoke_test.py."""

import sys
from pathlib import Path

import pytest

PACKAGING = Path(__file__).resolve().parents[2] / 'packaging'


@pytest.fixture(autouse=True)
def path_to_the_scripts(monkeypatch):
    monkeypatch.setattr(sys, 'path', [*sys.path, str(PACKAGING)])


def test_a_download_with_another_content_is_refused(httpserver, monkeypatch, tmp_path):
    import sources

    monkeypatch.setattr(sources, 'BUILD_FOLDER', tmp_path)
    httpserver.expect_request('/tool').respond_with_data(b'something else')

    with pytest.raises(ValueError, match='checksum'):
        sources.fetch(sources.Source(httpserver.url_for('/tool'), '0' * 64))

    assert not any(tmp_path.iterdir())


@pytest.mark.gui
@pytest.mark.parametrize(
    ('writer', 'name', 'sizes'),
    [
        ('write_icon_for_windows', 'icon.ico', {16, 24, 32, 48, 64, 128, 256}),
        ('write_icon_for_macos', 'icon.icns', {32, 64, 128, 256, 512}),
    ],
)
def test_the_icon_files_hold_all_sizes(tmp_path, writer, name, sizes):
    import icons
    from PySide6.QtGui import QImageReader

    reader = QImageReader(str(getattr(icons, writer)(tmp_path / name)))

    found = set()
    for number in range(reader.imageCount()):
        reader.jumpToImage(number)
        image = reader.read()
        assert not image.isNull(), reader.errorString()
        found.add(image.width())
    assert found == sizes


@pytest.mark.gui
def test_the_system_finds_the_icon_of_the_window():
    "Wayland compares the name of the desktop file, and the task bar of Windows the id of the shortcut."
    from moodle_dl.gui import app_icon

    assert (PACKAGING / 'linux' / f'{app_icon.DESKTOP_FILE_NAME}.desktop').exists()
    assert f'AppUserModelID: "{app_icon._WINDOWS_APP_ID}"' in (PACKAGING / 'windows' / 'setup.iss').read_text()
