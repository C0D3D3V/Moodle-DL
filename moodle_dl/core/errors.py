"Errors of Moodle that a front end treats by their type. For all others, failures.py names the kind."

from moodle_dl.moodle.request_helper import RequestRejectedError, UnencryptedMoodleError

__all__ = ['RequestRejectedError', 'UnencryptedMoodleError']
