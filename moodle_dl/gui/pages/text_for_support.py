from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

from moodle_dl.core.site_check import parse_address
from moodle_dl.core.web_login import WebLogin


def copy_text_about_switched_off_apps(address: str) -> str:
    "@param address: As the user typed it. @return: What to tell the user"
    text = QCoreApplication.translate(
        'Login',
        'Hello, I would like to use Moodle with an app, but our Moodle ({}) does not allow it. Could you turn on the'
        ' web services for mobile devices? In Moodle it is under Site administration > Advanced features > "Enable web'
        ' services for mobile devices". Thank you.',
    )
    return _copy(text.format(parse_address(address).url_for_links))


def copy_text_for_support(web_login: WebLogin) -> str:
    "For a Moodle whose settings do not let an app in. @return: What to tell the user"
    text = QCoreApplication.translate(
        'Login',
        'Hello, I would like to use our Moodle ({}) with an app, but the login in the browser does not come back to the'
        ' app. Could you set "Type of login" to "Via a browser window"? In Moodle it is in the site administration'
        ' under "Mobile app", "Mobile authentication". Then it also works with a second factor. Thank you.',
    )
    return _copy(text.format(web_login.site.url_for_links))


def copy_text_about_files_without_encryption(address_of_moodle: str, servers: list[str]) -> str:
    "@param servers: Each with its port if it is a special one. @return: What to tell the user"
    text = QCoreApplication.translate(
        'FailedFiles',
        'Hello, our Moodle ({moodle}) lists files at an address without encryption: {addresses}. So apps would have to'
        ' send the login unencrypted. Could you check whether $CFG->wwwroot in the config.php of Moodle begins with'
        ' https? Thank you.',
    )
    addresses = ', '.join(f'http://{server}' for server in servers)
    return _copy(text.format(moodle=address_of_moodle, addresses=addresses))


def _copy(text: str) -> str:
    QGuiApplication.clipboard().setText(text)
    return QCoreApplication.translate('Login', 'Copied. Send it to the support of your university.')
