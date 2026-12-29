from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication

from moodle_dl.core.web_login import WebLogin


def copy_text_for_support(web_login: WebLogin) -> str:
    "For a Moodle whose settings do not let an app in. @return: What to tell the user"
    text = QCoreApplication.translate(
        'Login',
        'Hello, I would like to use our Moodle ({}) with an app, but the login in the browser does not come back to the'
        ' app. Could you set "Type of login" to "Via a browser window"? In Moodle it is in the site administration'
        ' under "Mobile app", "Mobile authentication". Then it also works with a second factor. Thank you.',
    )
    QGuiApplication.clipboard().setText(text.format(web_login.site.url_for_links))
    return QCoreApplication.translate('Login', 'Copied. Send it to the support of your university.')
