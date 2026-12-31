"What the login page says about a check or a login that did not work."

from PySide6.QtCore import QCoreApplication

from moodle_dl.core.site_check import SiteCheckError, SiteCheckKind
from moodle_dl.error_text import describe_error
from moodle_dl.failures import LoginFailureKind, LoginNeededError, MovedMoodleError


def explain_missing_encryption() -> str:
    return QCoreApplication.translate(
        'Login',
        'Moodle-DL stopped this login, because it would go on without encryption. Others in the same network could read'
        ' your password.',
    )


def explain_failed_check(error: SiteCheckError) -> tuple[str, str]:
    "@return: The text and its level"
    kinds = SiteCheckKind
    if error.kind is kinds.MAINTENANCE:
        text = QCoreApplication.translate('Login', 'This Moodle is under maintenance. Try again later.')
        return f'{text} {error.details}'.rstrip(), 'warning'
    if error.kind is kinds.ONLY_HTTP:
        return QCoreApplication.translate(
            'Login',
            'This Moodle does not encrypt the connection. Others in the same network could read your password. Nothing'
            ' has been sent yet.',
        ), 'warning'
    if error.kind is kinds.SERVER_PROBLEM:
        return _with_details(_explain_problem_of_moodle(), error.details), 'warning'
    texts = {
        kinds.NOT_AN_ADDRESS: QCoreApplication.translate(
            'Login', 'This is not an address of a Moodle. Copy it from your browser.'
        ),
        kinds.KEY_TO_AN_ACCOUNT: QCoreApplication.translate(
            'Login',
            'This is a key to your account and not an address. Show it to nobody. Enter the address of your Moodle'
            ' here.',
        ),
        kinds.NOT_REACHABLE: QCoreApplication.translate(
            'Login',
            'Nothing answers at this address. Check the address and your internet connection. Some Moodles answer only'
            ' in the network of the university or with its VPN.',
        ),
        kinds.CERTIFICATE: QCoreApplication.translate(
            'Login',
            'The connection to this Moodle is not safe: its certificate is not valid. Nothing was sent. Check the'
            ' address, and the date and time of your computer. If your browser warns too, wait until the university'
            ' has repaired it.',
        ),
        kinds.NO_MOODLE: QCoreApplication.translate(
            'Login',
            'A website answers at this address, but it is not a Moodle. Open a course in your browser and copy the'
            ' address from there.',
        ),
        kinds.APPS_OFF: _explain_switched_off_apps(),
    }
    return _with_details(texts[error.kind], error.details), 'error'


def _explain_switched_off_apps() -> str:
    return QCoreApplication.translate(
        'Login',
        'This Moodle does not let apps in, so Moodle-DL can not log in either. Only the university can change that.',
    )


def _explain_problem_of_moodle() -> str:
    return QCoreApplication.translate('Login', 'Moodle has a problem at the moment. Try again later.')


def is_only_for_now(reason: LoginNeededError) -> bool:
    return isinstance(reason, MovedMoodleError) and reason.is_temporary


def explain_other_address(reason: LoginNeededError) -> str:
    "Why the login did not go where the Moodle leads to. Without what to do next"
    if is_only_for_now(reason):
        text = QCoreApplication.translate(
            'Login', 'Your Moodle is redirecting to {} at the moment. Nothing was sent there.'
        )
        return text.format(reason.host)
    if isinstance(reason, MovedMoodleError):
        text = QCoreApplication.translate('Login', 'Your Moodle is now probably at {}. Nothing was sent there.')
        return text.format(reason.host)
    return QCoreApplication.translate(
        'Login',
        'Your Moodle leads to an address without encryption. Others in the same network could read your login. Nothing'
        ' was sent there.',
    )


def explain_unexpected_failure(technical_text: str) -> str:
    return QCoreApplication.translate('Login', 'The login did not work: {}').format(technical_text)


def explain_failed_login(kind: LoginFailureKind, error: Exception) -> str:
    "All kinds but WRONG_PASSWORD, whose advice depends on what else is on the page, and NOT_SAVED."
    kinds = LoginFailureKind
    if kind is kinds.NOT_CONFIRMED:
        return QCoreApplication.translate(
            'Login',
            'Your account is not confirmed yet. Open the mail that Moodle sent you and click the link in it.',
        )
    if kind is kinds.PASSWORD_TO_CHANGE:
        return QCoreApplication.translate(
            'Login',
            'Moodle wants you to change your password. Do that in the browser, then log in here with the new one.',
        )
    if kind is kinds.ACCOUNT_REFUSED:
        return QCoreApplication.translate(
            'Login', 'Your account may not log in with apps. Ask the support of your university.'
        )
    if kind is kinds.REFUSED_TOKEN:
        return QCoreApplication.translate(
            'Login', 'Moodle does not accept this token. It may have expired. Log in another way to get a new one.'
        )
    if kind is kinds.UNENCRYPTED:
        return explain_missing_encryption()
    if kind is kinds.MOVED:
        advice = QCoreApplication.translate('Login', 'Check the address.')
        return f'{explain_other_address(error)} {advice}'
    if kind is kinds.CONNECTION:
        text = QCoreApplication.translate(
            'Login', 'Moodle can not be reached. Check the address and your internet connection.'
        )
    elif kind is kinds.APP_ACCESS:
        text = _explain_switched_off_apps()
    elif kind is kinds.MOODLE_PROBLEM:
        text = _explain_problem_of_moodle()
    else:
        return explain_unexpected_failure(describe_error(error))
    return _with_details(text, describe_error(error))


def _with_details(text: str, details: str) -> str:
    return f'{text}\n{details}'.rstrip()
