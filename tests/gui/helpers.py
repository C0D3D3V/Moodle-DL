import os
from pathlib import Path

from tests.fake_moodle import resource_module, section

PDF = b'%PDF-1.4 gui test\n'
WAIT_MS = 30_000


def shot(widget, name: str) -> None:
    from PySide6.QtWidgets import QApplication

    target = os.environ.get('MOODLE_DL_UI_SHOTS')
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        # The layout moves widgets only when it handles its events.
        for _ in range(5):
            QApplication.processEvents()
        widget.grab().save(str(Path(target) / f'{name}.png'))


def wait_for_the_end_of_the_download(qtbot, page) -> None:
    "The file on disk is no sign of the end: it exists, still empty, from the start of its download."
    qtbot.waitUntil(lambda: 'Download complete' in page.stats_label.text(), timeout=WAIT_MS)


def add_course(site):
    url = site.add_file('9/mod_resource/content/1/intro.pdf', PDF)
    site.add_course(
        303, 'Databases', [section(31, 'Intro', [resource_module(701, 'Intro', url, 'intro.pdf', len(PDF), 1)])]
    )


def open_every_page(main_window, qtbot):
    "Yields the name of each page, and of each part of a page that hides the other parts."
    yield 'download'
    page = main_window.config_page
    main_window.act_config.trigger()
    qtbot.waitUntil(lambda: bool(page._course_checkboxes), timeout=WAIT_MS)
    yield 'courses'
    page.tabs.setCurrentWidget(page.options_tab)
    yield 'courses-options'
    main_window.act_settings.trigger()
    yield 'settings'
    main_window.act_notifications.trigger()
    for number in range(main_window.notifications_page.tabs.count()):
        main_window.notifications_page.tabs.setCurrentIndex(number)
        yield f'notifications-{number}'
