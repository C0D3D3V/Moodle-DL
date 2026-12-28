from moodle_dl.config import ConfigHelper
from moodle_dl.moodle.core_handler import CoreHandler
from moodle_dl.moodle.moodle_service import MoodleService
from moodle_dl.moodle.request_helper import RequestHelper
from moodle_dl.types import MoodleDlOpts, MoodleURL


class Session:
    """
    One working folder: its options, its settings and the way to its Moodle. It keeps no connection open. Each thread
    needs a session of its own.
    """

    def __init__(self, opts: MoodleDlOpts, config: ConfigHelper):
        self.opts = opts
        self.config = config
        self._login: tuple[MoodleURL, str] | None = None
        self._connected: tuple[CoreHandler, int] | None = None

    def connect(self) -> tuple[CoreHandler, int]:
        """
        Asks Moodle for the user and its version only if config.json does not name them, and only once for each login.
        @return: The client of the saved login, which knows the version of the Moodle, and the id of the user
        @raise ValueError: Nobody is logged in
        """
        login = self.config.get_moodle_URL(), self.config.get_token()
        if self._connected is None or self._login != login:
            moodle_url, token = login
            core_handler = CoreHandler(RequestHelper(self.config, self.opts, moodle_url, token))
            user_id, _ = MoodleService(self.config, self.opts).get_user_id_and_version(core_handler)
            self._connected = core_handler, user_id
            self._login = login
        return self._connected
