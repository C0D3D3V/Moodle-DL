SECONDS_FOR_WORKERS_AT_EXIT = 5
SECONDS_FOR_CANCELLED_WORKERS = 2


def gui_main(opts):
    "Entry point for the GUI. Called from main.py when --gui is passed."
    import logging
    import os
    import sys

    import sentry_sdk
    from PySide6.QtCore import qInstallMessageHandler
    from PySide6.QtWidgets import (  # noqa: F401 (validates PySide6 availability)
        QApplication,
    )

    from moodle_dl.gui.app import create_app
    from moodle_dl.gui.workers import AsyncWorker

    qInstallMessageHandler(_log_qt_message)
    app_and_window = create_app(opts)
    if app_and_window is None:
        return
    app, _held_window = app_and_window
    exit_status = app.exec()
    if not AsyncWorker.wait_for_running(SECONDS_FOR_WORKERS_AT_EXIT):
        logging.warning('A background task did not end in time and is stopped')
        AsyncWorker.cancel_running()
        AsyncWorker.wait_for_running(SECONDS_FOR_CANCELLED_WORKERS)
        sentry_sdk.flush(timeout=1)
        logging.shutdown()
        # A normal exit waits for the threads of yt-dlp and destroys running workers, and then Qt aborts the process.
        os._exit(exit_status)
    # Qt can still write something when Python has ended.
    qInstallMessageHandler(None)
    sys.exit(exit_status)


def _log_qt_message(message_type, context, text: str) -> None:
    "Qt aborts the program after a fatal message, for example if a library of the desktop is missing."
    import logging

    from PySide6.QtCore import QtMsgType

    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
    }
    category = context.category or 'default'
    logging.log(levels.get(message_type, logging.ERROR), 'Qt (%s): %s', category, text)
