"What the page Download advises after files could not be downloaded."

from collections.abc import Collection

from PySide6.QtCore import QCoreApplication

from moodle_dl.failures import DownloadFailureKind, can_a_scan_help

_FOR_THE_BROWSER = {
    DownloadFailureKind.REFUSED,
    DownloadFailureKind.BAD_STATUS,
    DownloadFailureKind.WEB_PAGE,
    DownloadFailureKind.ELSEWHERE,
}
# The browser can load it too, but the password must not go where Moodle-DL has refused to send the login.
_UNENCRYPTED = DownloadFailureKind.UNENCRYPTED


def is_scan_worth_it_after(kinds: Collection[DownloadFailureKind]) -> bool:
    "Whether a new scan can bring at least one file, now or after the user has done something."
    return not set(kinds) <= {*_FOR_THE_BROWSER, _UNENCRYPTED, DownloadFailureKind.ONCE_ONLY}


def advise_after_failures(kinds: Collection[DownloadFailureKind]) -> str:
    "@param kinds: One for each failed file, at least one"
    translate = QCoreApplication.translate
    is_one = len(kinds) == 1
    unhelped = [kind for kind in kinds if not can_a_scan_help(kind)]
    if len(unhelped) < len(kinds):
        if is_one:
            return translate('FailedFiles', 'Scan again to try it once more.')
        advice = translate('FailedFiles', 'Scan again to try them once more.')
        if unhelped:
            advice += ' ' + translate('FailedFiles', 'For {} of them you have to do something first.').format(
                len(unhelped)
            )
        return advice
    if set(kinds) == {_UNENCRYPTED}:
        if is_one:
            return translate(
                'FailedFiles',
                'Another scan does not help. Tell the support of your university that the file has no encryption. If'
                ' you open it in your browser, do not log in on a page without https.',
            )
        return translate(
            'FailedFiles',
            'Another scan does not help. Tell the support of your university that the files have no encryption. If you'
            ' open them in your browser, do not log in on a page without https.',
        )
    if set(kinds) <= {*_FOR_THE_BROWSER, _UNENCRYPTED}:
        if is_one:
            return translate(
                'FailedFiles',
                'Another scan does not help. Try to open the file in your browser. If that does not work either, ask'
                ' your teacher.',
            )
        advice = translate(
            'FailedFiles',
            'Another scan does not help. Try to open the files in your browser. If that does not work either, ask your'
            ' teacher.',
        )
        if _UNENCRYPTED in kinds:
            advice += ' ' + translate('FailedFiles', 'Do not log in there on a page without https.')
        return advice
    return _advise_for_one_reason(kinds, is_one) or (
        translate('FailedFiles', 'You have to do something first. The reason says what is wrong.')
        if is_one
        else translate('FailedFiles', 'You have to do something first. The reasons say what is wrong.')
    )


def _advise_for_one_reason(kinds: Collection[DownloadFailureKind], is_one: bool) -> str:
    "@return: Empty if there are several reasons, or if only the reason itself says what to do"
    translate = QCoreApplication.translate
    if len(set(kinds)) > 1:
        return ''
    advice = {
        DownloadFailureKind.NOT_WRITABLE: translate(
            'FailedFiles', 'Moodle-DL may not write to your folder. Check its rights, then scan again.'
        ),
        DownloadFailureKind.DISK_FULL: translate('FailedFiles', 'The disk is full. Free up space, then scan again.'),
        DownloadFailureKind.FILE_IN_USE: translate(
            'FailedFiles', 'The file is open in another program. Close it there, then scan again.'
        )
        if is_one
        else translate('FailedFiles', 'The files are open in another program. Close them there, then scan again.'),
        DownloadFailureKind.NEEDS_BROWSER_LOGIN: translate(
            'FailedFiles', 'This file needs a new login. Log out and log in again, then scan again.'
        )
        if is_one
        else translate('FailedFiles', 'These files need a new login. Log out and log in again, then scan again.'),
        DownloadFailureKind.ONCE_ONLY: translate(
            'FailedFiles',
            'Moodle-DL does not try this again by itself, because teachers see each view. You can choose it under'
            ' Missing files.',
        ),
    }
    return advice.get(next(iter(kinds)), '')
