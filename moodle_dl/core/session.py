from moodle_dl.config import ConfigHelper
from moodle_dl.core.moved_folder import find_misc_files_folder
from moodle_dl.database import StateRecorder
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.run_options import use_saved_run_options
from moodle_dl.types import MoodleDlOpts, MoodleURL


class Session:
    """
    One working folder: its options, its settings, its database and the way to its Moodle. It keeps no connection open.
    Each thread needs a session of its own.
    """

    def __init__(self, opts: MoodleDlOpts, config: ConfigHelper):
        self.opts = opts
        self.config = config
        self._login: tuple[MoodleURL, str] | None = None
        self._connected: tuple[CoreHandler, int] | None = None
        if opts.log_responses:
            config.folder_of_responses_log = str(find_misc_files_folder(self))

    def load_config(self) -> bool:
        """
        Reads config.json anew, and the run options that no flag of the command line sets.
        @return: Whether another program or somebody by hand has changed config.json
        @raise ConfigHelper.NoConfigError: There is none, or it is damaged. Then the old settings stay.
        """
        has_changed = self.config.load()
        use_saved_run_options(self.opts, self.config)
        # The client was built with the old options.
        self._connected = None
        return has_changed

    def open_database(self) -> StateRecorder:
        "Creates it, or brings it to the current version, if necessary."
        return StateRecorder(self.config, self.opts)

    def connect(self) -> tuple[CoreHandler, int]:
        """
        Asks Moodle for the user and its version only once for each login.
        @return: The client of the saved login, which knows the version of the Moodle, and the id of the user
        @raise ValueError: Nobody is logged in
        """
        login = self.config.get_moodle_URL(), self.config.get_token()
        if self._connected is None or self._login != login:
            self._connected = MoodleService(self.config, self.opts).connect()
            self._login = login
        return self._connected
