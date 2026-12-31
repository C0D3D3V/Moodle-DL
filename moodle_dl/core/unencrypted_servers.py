"""
Servers without encryption that the user allows by name to get the token. The list is in ConfigHelper, and
find_address_for_secrets() decides with it.
"""

from moodle_dl.moodle.login_guard import NoServerError, read_unencrypted_server

__all__ = ['NoServerError', 'read_unencrypted_server']
