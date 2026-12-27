SECONDS_FOR_WORKERS_AT_EXIT = 5


def gui_main(opts):
    "Entry point for the GUI. Called from main.py when --gui is passed."
    import logging
    import os
    import sys

    from PySide6.QtWidgets import (  # noqa: F401 (validates PySide6 availability)
        QApplication,
    )

    from moodle_dl.gui.app import create_app
    from moodle_dl.gui.workers import AsyncWorker

    app = create_app(opts)
    exit_status = app.exec()
    if not AsyncWorker.wait_for_running(SECONDS_FOR_WORKERS_AT_EXIT):
        logging.warning('A background task did not end in time and is stopped')
        logging.shutdown()
        # A normal exit destroys the running thread, and then Qt aborts the process.
        os._exit(exit_status)
    sys.exit(exit_status)
